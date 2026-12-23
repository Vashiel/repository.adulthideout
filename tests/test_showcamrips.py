"""Run: python tests/test_showcamrips.py (synthetic pages, no network)."""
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
from resources.websites.showcamrips import ShowCamRips

ROOT = "https://www.showcamrips.com/"
DETAIL = ROOT + "show-cam-sex-movies/sample"
LOADING = ROOT + "loading_video.php?idd=7&vv=x"
PLAY = ROOT + "play.php?idd=7&vv=x"


class ShowCamRipsTests(unittest.TestCase):
    def setUp(self):
        self.site = ShowCamRips(-1, addon=addon)
        self.pages = {
            DETAIL: '<iframe src="/loading_video.php?idd=7&amp;vv=x"></iframe>',
            LOADING: "// window.location.href = 'play.php?old';\n  window.location.href = 'play.php?idd=7&vv=x';",
            PLAY: r'<video controls src=""></video><script>var mainSrc = "https:\/\/cdn.example\/sample.mp4?a=1\u0026b=2";</script>',
        }
        self.site.session = MagicMock()
        self.site.session.get.side_effect = self.get_page

    def get_page(self, url, headers, timeout):
        self.assertEqual(headers["Referer"], {DETAIL: self.site.base_url, LOADING: DETAIL, PLAY: LOADING}[url])
        self.assertEqual(core_transport._eligible("GET", url, headers), url == DETAIL)
        return MagicMock(status_code=200, text=self.pages[url])

    def test_player_session_and_escaped_mp4(self):
        result = self.site.resolve_recording_stream(DETAIL)
        self.assertEqual(result["url"], "https://cdn.example/sample.mp4?a=1&b=2")
        self.assertEqual(result["headers"]["Referer"], PLAY)
        self.assertEqual(result["extension"], "mp4")
        self.assertTrue(core_transport._eligible("GET", DETAIL, {}))

    def test_html_player_without_redirect(self):
        self.pages[LOADING] = '<video src=""><source src="/media/a.mp4?x=1&amp;y=2"></video>'
        result = self.site.resolve_recording_stream(DETAIL)
        self.assertEqual(result["url"], ROOT + "media/a.mp4?x=1&y=2")
        self.assertEqual(result["headers"]["Referer"], LOADING)

    def test_diagnostics_reuses_session(self):
        self.assertTrue(self.site.diagnostics_use_playback_proxy)
        resolved = self.site.resolve_recording_stream(DETAIL)
        with patch("resources.websites.showcamrips.ProxyController") as controller:
            relay = self.site.create_playback_proxy(DETAIL, resolved["url"], resolved["headers"])
            self.assertIs(relay, controller.return_value)
            self.assertIs(controller.call_args[1]["session"], self.site.session)
            self.assertEqual(controller.call_args[1]["upstream_headers"]["Referer"], PLAY)

    def test_wrong_page_is_not_a_video(self):
        for page in ("", '<a href="https://ads.example/banner.mp4">Catalog</a>',
                     'var mainSrc = "javascript:void(0)";', r'var mainSrc = "bad\q";'):
            self.pages[PLAY] = page
            self.assertIsNone(self.site.resolve_recording_stream(DETAIL))

    def test_foreign_iframe_is_not_requested(self):
        self.pages[DETAIL] = '<iframe src="https://other.example/loading_video.php?id=1"></iframe>'
        self.assertIsNone(self.site.resolve_recording_stream(DETAIL))
        self.assertEqual(self.site.session.get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
