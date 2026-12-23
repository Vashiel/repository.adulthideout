"""Run: python tests/test_classicadultcinema.py (offline, synthetic player data)."""
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

PLUGIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin.video.adulthideout")
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = sys.modules["xbmc"].LOGERROR = 0
sys.modules["xbmcvfs"].translatePath = lambda path: path
addon = MagicMock()
addon.getAddonInfo.side_effect = lambda key: PLUGIN if key == "path" else tempfile.gettempdir()
addon.getSetting.return_value = ""
sys.modules["xbmcaddon"].Addon = lambda *a, **k: addon
sys.path.insert(0, PLUGIN)

from resources.lib import core_transport
from resources.websites import classicadultcinema as cac

DETAIL = "https://classicadultcinema.com/videos/sample"
EMBED = cac.PLAYER_ORIGIN + "/e/sample"
VIDEO = "https://cdn.example/video.mp4"
# Generated independently with Node crypto, with a synthetic two-block key.
PLAYER = "const _p = (function(e) { return {}; })('MDEyMzQ1Njc4OWFiSxNBEQ4XUlJVVkwRVVRWERgXQhUCGxUHQ0UfR1teU1kaRA');"
META = "AwMDAwMDAwMDAwMDAwMDA4JL70SsA2AA94DcQEKI8ZrCKZ/MfgoCbn8NHCJqqyvdCFgRgc7FpvAH5Qg+zem0fg=="
WRAPPED = "mhxUITD7qnBbUvKi3ssxP9wBqylaL7NdCm-uYcRaAE_nr9gVJTtr"


def media(data, status=206):
    response = MagicMock(status_code=status)
    response.__enter__.return_value = response
    response.iter_content.return_value = iter([data])
    return response


class PlayerTests(unittest.TestCase):
    def setUp(self):
        self.site = cac.ClassicAdultCinema(-1, addon=addon)
        self.site.session = MagicMock()
        self.site.session.get.side_effect = self.get_page
        self.site.session.post.return_value.status_code = 200
        self.site.session.post.return_value.json.return_value = {"_bk": WRAPPED, "meta": META}

    def get_page(self, url, **kwargs):
        # The detail page can use Core; the embed must share the POST client.
        eligible = core_transport._eligible("GET", url, kwargs["headers"])
        if url == DETAIL:
            self.assertTrue(eligible)
            return MagicMock(content=f'<iframe src="{EMBED}"></iframe>'.encode())
        self.assertEqual(url, EMBED)
        self.assertFalse(eligible)
        return MagicMock(content=PLAYER.encode())

    @patch.object(cac.requests, "get")
    def test_direct_player(self, get):
        get.return_value = media(b"\x00\x00\x00\x20ftypisom")
        with patch.object(cac.time, "time", return_value=1700000000):
            result = self.site.resolve_recording_stream(DETAIL)
        self.assertEqual(result["url"], VIDEO)
        self.assertEqual(result["headers"]["Referer"], cac.PLAYER_ORIGIN + "/")
        self.assertTrue(core_transport._eligible("GET", DETAIL, {}))
        args, kwargs = self.site.session.post.call_args
        self.assertEqual(args, (cac.PLAYER_ORIGIN + "/api/player/meta",))
        self.assertEqual(kwargs["json"], {"token": "test-token", "direct": 1})
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["headers"]["X-GDP-Proof"],
                         "d6bdd664fa364edb93f0c960535ce42f73172ea57232e28daeebed8ed52f2c56")
        self.assertEqual(get.call_args[1]["headers"]["Range"], "bytes=0-31")

    def test_legacy_player(self):
        self.site._get = MagicMock(return_value='{"_dk":"238545a6d5186368c938b4479d44937517dea9597f00defb6073bbedf383e6de","meta":"' + META + '"}')
        result = self.site._player_meta("var _t = 'legacy+test';", EMBED)
        self.assertEqual(result["cfStreamUrl"], VIDEO)
        self.assertTrue(self.site._get.call_args[0][0].endswith("token=legacy%2Btest"))
        self.site.session.post.assert_not_called()

    @patch.object(cac.requests, "get")
    def test_refused_or_malformed(self, get):
        post = self.site.session.post
        for status, body in [(403, {}), (200, {"requireTurnstile": True}), (200, {"_bk": WRAPPED, "meta": "bad"})]:
            post.return_value.status_code = status
            post.return_value.json.return_value = body
            self.assertIsNone(self.site.resolve_recording_stream(DETAIL))
        self.assertEqual(post.call_count, 3)
        get.assert_not_called()
        self.assertTrue(core_transport._eligible("GET", DETAIL, {}))

    @patch.object(cac.requests, "get")
    def test_mirror_selection(self, get):
        first = "https://cdn.example/missing.mp4"
        candidates = self.site._select_stream_candidates({
            "cfStreamUrls": {"720": first}, "cfStreamFallbacks": {"720": [first, VIDEO]}, "cfStreamUrl": VIDEO,
        })
        self.assertEqual(candidates, [first, VIDEO])
        get.side_effect = [media(b"<html>not a video</html>", 200), media(b"\x00\x00\x00\x20ftypisom"), media(b"", 404)]
        self.assertEqual(self.site._pick_working_candidate(candidates), VIDEO)
        self.assertIsNone(self.site._pick_working_candidate([first]))


if __name__ == "__main__":
    unittest.main()
