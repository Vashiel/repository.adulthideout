"""Run: python tests/test_freeonestube.py. No website or Kodi connection."""
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN = os.path.join(ROOT, "plugin.video.adulthideout")
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = sys.modules["xbmc"].LOGERROR = 0
sys.modules["xbmcvfs"].translatePath = lambda path: path
sys.modules["xbmcvfs"].exists = lambda path: True
addon = MagicMock()
addon.getAddonInfo.side_effect = lambda key: PLUGIN if key == "path" else tempfile.gettempdir()
addon.getSetting.return_value = ""
addon.getLocalizedString.side_effect = lambda n: "Altersnachweis" if n == 31040 else ""
sys.modules["xbmcaddon"].Addon = lambda *a, **k: addon
sys.path.insert(0, PLUGIN)

from resources.websites.freeonestube import Freeonestube

spec = importlib.util.spec_from_file_location(
    "kvat_core", os.path.join(ROOT, "script.adulthideout.kvat", "resources", "lib", "core.py")
)
kvat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kvat)

PAGE = "https://freeonestube.com/video/example/"
SPLASH = '<div class="avs-splash__dialog"><button data-fxgp-ageverif-trigger="1"></button></div>'
GUEST = '<div data-fxgp-avs-verification-bar><button data-fxgp-ageverif-trigger="1"></button></div>'
TEASER = '{"duration":"PT459S","contentUrl":"https://media.freeones.com/trailer_360.mp4"}'
PLAYER = r'{"src":"https:\/\/media.freeones.com\/full.mp4?x=1&amp;y=2"}'
TRAILER = "https://media.freeones.com/freeones-video-generated/s3/mf/KEY/trailer.mp4"
CATALOG = {"slug": "example", "trailer": TRAILER, "quality": "HD"}


def rendition(height):
    return TRAILER.replace("/trailer.mp4", "/{}p.mp4".format(height))


class PlayerTests(unittest.TestCase):
    def setUp(self):
        self.site = Freeonestube(-1, addon=addon)
        self.site.make_request = MagicMock()

    def probe(self, page):
        self.site.make_request.return_value = page
        with patch.object(kvat, "load_website_instance", return_value=self.site):
            return kvat.resolve_and_probe_stream("freeonestube", PAGE)

    def bypass(self, page, catalog=CATALOG, reachable=None):
        self.site._catalog_video = MagicMock(return_value=catalog)
        self.site._probe_mp4 = MagicMock(side_effect=reachable or (lambda url: True))
        with patch.object(kvat, "_probe_playback_proxy", return_value={"status": "PASS"}) as proxy:
            result = self.probe(page)
        return result, proxy

    def test_germany_splash_plays_full_video_from_catalog(self):
        result, proxy = self.bypass(SPLASH)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(proxy.call_args[0][2], rendition(720))
        self.assertEqual(self.site.download_error, "")
        self.assertEqual(self.site.diagnostics_playback_error, "")

    def test_germany_guest_bar_plays_full_video_from_catalog(self):
        result, proxy = self.bypass(GUEST + TEASER)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(proxy.call_args[0][2], rendition(720))

    def test_catalog_bypass_never_returns_the_trailer(self):
        result, proxy = self.bypass(SPLASH)
        self.assertEqual(result["status"], "PASS")
        self.assertNotIn("trailer", proxy.call_args[0][2].lower())

    def test_quality_ladder_falls_back_to_an_existing_rendition(self):
        seen = []

        def reachable(url):
            seen.append(url)
            return url.endswith("/360p.mp4")

        result, proxy = self.bypass(
            SPLASH,
            catalog={"slug": "example", "trailer": TRAILER, "quality": "SD"},
            reachable=reachable,
        )
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(proxy.call_args[0][2], rendition(360))
        self.assertEqual(seen, [rendition(480), rendition(360)])

    def test_rendition_candidates_respect_quality_label(self):
        self.assertEqual(self.site._full_rendition_candidates(TRAILER, "4K")[0], rendition(2160))
        self.assertEqual(self.site._full_rendition_candidates(TRAILER, "Full HD")[0], rendition(1080))
        self.assertEqual(self.site._full_rendition_candidates(TRAILER, "HD")[0], rendition(720))
        self.assertEqual(
            self.site._full_rendition_candidates(TRAILER, "SD"),
            [rendition(480), rendition(360), rendition(240)],
        )

    def test_trailer_extended_variant_is_supported(self):
        extended = TRAILER.replace("trailer.mp4", "trailerExtended.mp4")
        self.assertEqual(
            self.site._full_rendition_candidates(extended, "HD")[0],
            extended.replace("trailerExtended.mp4", "720p.mp4"),
        )
        self.assertEqual(self.site._full_rendition_candidates(TRAILER.replace("trailer.mp4", "teaser.mp4"), "HD"), [])

    def test_open_region_still_uses_page_player_without_catalog(self):
        self.site._catalog_video = MagicMock(return_value={})
        self.site._probe_mp4 = MagicMock(return_value=True)
        page = "var FxgpAgeVerifConfig = {};" + TEASER + PLAYER
        with patch.object(kvat, "_probe_playback_proxy", return_value={"status": "PASS"}) as proxy:
            result = self.probe(page)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(proxy.call_args[0][2], "https://media.freeones.com/full.mp4?x=1&y=2")
        self.site._catalog_video.assert_not_called()

    def test_catalog_lookup_queries_typesense_by_slug(self):
        self.site._api_key = "test-key"
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"results": [{"hits": [{"document": dict(CATALOG)}]}]}
        self.site.session.post = MagicMock(return_value=response)
        self.site._probe_mp4 = MagicMock(return_value=True)
        with patch.object(kvat, "_probe_playback_proxy", return_value={"status": "PASS"}):
            result = self.probe(SPLASH)
        self.assertEqual(result["status"], "PASS")
        search = self.site.session.post.call_args.kwargs["json"]["searches"][0]
        self.assertIn("slug:=`example`", search["filter_by"])
        self.assertEqual(search["include_fields"], "slug,trailer,quality")

    def test_restricted_page_without_catalog_source_never_shows_gate_message(self):
        self.site._catalog_video = MagicMock(return_value={})
        self.site._probe_mp4 = MagicMock(return_value=True)
        result = self.probe(SPLASH)
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(self.site.download_error, self.site.STREAM_UNAVAILABLE)
        self.assertEqual(self.site.diagnostics_playback_error, self.site.STREAM_UNAVAILABLE)
        self.assertNotIn("verification", result["error"].lower())
        self.assertNotIn("Altersnachweis", result["error"])
        self.site._probe_mp4.assert_not_called()

    def test_trailer_is_not_the_movie(self):
        for content in [TEASER, '<source src="https://media.freeones.com/TRAILER.MP4">',
                        '{"src":"https://media.freeones.com/preview-720.mp4?sample=1"}']:
            self.assertIsNone(self.site._player_source(content))

    def test_verified_player_uses_same_proxy_and_clears_previous_failure(self):
        self.probe(SPLASH)
        with patch.object(kvat, "_probe_playback_proxy", return_value={"status": "PASS"}) as proxy:
            result = self.probe("var FxgpAgeVerifConfig = {};" + TEASER + PLAYER)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(proxy.call_args[0][2], "https://media.freeones.com/full.mp4?x=1&y=2")
        self.assertEqual(self.site.download_error, "")
        self.assertEqual(self.site.diagnostics_playback_error, "")

    def test_network_failure_is_not_age_verification(self):
        self.probe(SPLASH)
        result = self.probe("")
        self.assertEqual(result["status"], "FAILED")
        self.assertNotIn("verification", result["error"])

    def test_open_region_player_options_play_full_sources(self):
        content = (
            '<script type="application/ld+json">'
            '{"duration":"PT563S","contentUrl":"https://media.freeones.com/trailer.mp4"}'
            '</script>'
            '<video id="fxgp-vod-scene-player"></video>'
            '<script>const playerOptions = {sources: ['
            '{"label":"720p","res":720,"src":"https:\\/\\/media.freeones.com\\/video\\/720p.mp4","type":"video\\/mp4"},'
            '{"label":"480p","res":480,"src":"https:\\/\\/media.freeones.com\\/video\\/480p.mp4","type":"video\\/mp4"}'
            ']};</script>'
        )
        self.assertEqual(
            self.site._player_source(content.replace("\\/", "/")),
            "https://media.freeones.com/video/720p.mp4",
        )

    def test_jsonld_content_url_is_never_played(self):
        content = (
            '<script type="application/ld+json">'
            '{"contentUrl":"https://media.freeones.com/movie.mp4"}'
            '</script>'
        )
        self.assertIsNone(self.site._player_source(content))

    def test_splash_background_clip_is_not_the_movie(self):
        content = (
            '<video><source src="https://freeonestube.com/wp-content/plugins/'
            'xpressa-access/assets/splashPageBG.webm"></video>'
        )
        self.assertIsNone(self.site._player_source(content))


class CookieTests(unittest.TestCase):
    def setUp(self):
        self.site = Freeonestube(-1, addon=addon)

    def set_settings(self, values):
        addon.getSetting.side_effect = lambda key: values.get(key, "")
        self.addCleanup(lambda: setattr(addon.getSetting, "side_effect", None))

    def test_netscape_file_imports_only_freeonestube_approval_cookies(self):
        content = (
            "# Netscape HTTP Cookie File\n"
            "#HttpOnly_.freeonestube.com\tTRUE\t/\tTRUE\t0\tapproval_token\tsecret\n"
            ".freeonestube.com\tTRUE\t/\tTRUE\t0\tfxgp_avs_geo_policy\tavs-open-age-verif\n"
            ".freeonestube.com\tTRUE\t/\tTRUE\t0\tfxgp_avs_geo_policy_sig\tbadsig\n"
            ".example.com\tTRUE\t/\tTRUE\t0\tother\tvalue\n"
        )
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        self.addCleanup(os.remove, handle.name)
        with handle:
            handle.write(content)
        self.set_settings({"freeonestube_cookie_file": handle.name})

        self.site._apply_approval_cookies()

        self.assertEqual({cookie.name for cookie in self.site.session.cookies}, {"approval_token"})
        site_headers = self.site.session.prepare_request(requests.Request("GET", PAGE)).headers
        media_headers = self.site.session.prepare_request(
            requests.Request("GET", "https://media.freeones.com/video.mp4")
        ).headers
        self.assertIn("approval_token=secret", site_headers.get("Cookie", ""))
        self.assertNotIn("approval_token", media_headers.get("Cookie", ""))

    def test_cookie_header_imports_approval_but_not_geo_policy(self):
        self.set_settings({
            "freeonestube_cookie_header": (
                "Cookie: approval_token=secret; fxgp_avs_geo_policy=avs-open-age-verif; "
                "fxgp_avs_geo_policy_sig=badsig"
            )
        })

        self.site._apply_approval_cookies()

        self.assertEqual({cookie.name for cookie in self.site.session.cookies}, {"approval_token"})

    def test_json_cookie_file_is_supported(self):
        content = json.dumps([
            {"name": "approval_token", "value": "secret", "domain": ".freeonestube.com", "path": "/"},
            {"name": "fxgp_avs_geo_policy", "value": "avs-open-age-verif", "domain": ".freeonestube.com"},
            {"name": "other", "value": "value", "domain": ".example.com", "path": "/"},
        ])
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        self.addCleanup(os.remove, handle.name)
        with handle:
            handle.write(content)
        self.set_settings({"freeonestube_cookie_file": handle.name})

        self.site._apply_approval_cookies()

        self.assertEqual({cookie.name for cookie in self.site.session.cookies}, {"approval_token"})

    def test_reimport_replaces_previous_approval_cookies(self):
        values = {"freeonestube_cookie_header": "approval_token=old"}
        addon.getSetting.side_effect = lambda key: values.get(key, "")
        self.addCleanup(lambda: setattr(addon.getSetting, "side_effect", None))
        self.site._apply_approval_cookies()

        values["freeonestube_cookie_header"] = "approval_token=new"
        self.site._apply_approval_cookies()

        self.assertEqual(
            [(cookie.name, cookie.value) for cookie in self.site.session.cookies],
            [("approval_token", "new")],
        )

    def test_page_request_uses_imported_approval_cookie(self):
        self.set_settings({"freeonestube_cookie_header": "approval_token=secret"})
        response = MagicMock()
        response.text = "page"

        with patch.object(self.site.session, "get", return_value=response):
            self.assertEqual(self.site.make_request(PAGE), "page")

        self.assertIn("approval_token", {cookie.name for cookie in self.site.session.cookies})


if __name__ == "__main__":
    unittest.main()
