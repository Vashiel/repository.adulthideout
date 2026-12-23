"""Run: python tests/test_new_sites_and_fixes_202612.py. Offline unit tests."""
import base64
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN = os.path.join(ROOT, "plugin.video.adulthideout")
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = sys.modules["xbmc"].LOGERROR = 0
sys.modules["xbmcvfs"].translatePath = lambda path: path
sys.modules["xbmcvfs"].exists = lambda path: True
sys.modules["xbmcvfs"].mkdirs = lambda path: True


class _FakeTag:
    def __init__(self):
        self.data = {}
    def setTitle(self, v): self.data["title"] = v
    def setPlot(self, v): self.data["plot"] = v
    def setDuration(self, v): self.data["duration"] = v


class _FakeListItem:
    def __init__(self, label="", path=""):
        self.label = label
        self.path = path
        self.art = {}
        self.props = {}
        self.menu = []
        self.tag = _FakeTag()
    def setArt(self, d): self.art.update(d)
    def setProperty(self, k, v): self.props[k] = v
    def setMimeType(self, v): self.props["mime"] = v
    def setContentLookup(self, v): self.props["lookup"] = v
    def addContextMenuItems(self, items): self.menu.extend(items)
    def getVideoInfoTag(self): return self.tag


sys.modules["xbmcgui"].ListItem = _FakeListItem
sys.modules["xbmcgui"].NOTIFICATION_INFO = 0
sys.modules["xbmcgui"].Dialog = MagicMock
sys.modules["xbmcplugin"].addDirectoryItem = MagicMock()
sys.modules["xbmcplugin"].endOfDirectory = MagicMock()
sys.modules["xbmcplugin"].setContent = MagicMock()
sys.modules["xbmcplugin"].setResolvedUrl = MagicMock()

_TMP_PROFILE = tempfile.mkdtemp(prefix="ah_test_profile_")
addon = MagicMock()
addon.getAddonInfo.side_effect = lambda key: PLUGIN if key == "path" else _TMP_PROFILE
addon.getSetting.return_value = "0"
addon.getLocalizedString.return_value = ""
sys.modules["xbmcaddon"].Addon = lambda *a, **k: addon
sys.argv = ["plugin://plugin.video.adulthideout/", "1", ""]
if PLUGIN not in sys.path:
    sys.path.insert(0, PLUGIN)

from resources.websites.sextb import Sextb
from resources.websites.archivebate import ArchivebateWebsite
from resources.websites.xxdbx import Xxdbx
from resources.websites.absoluporn import Absoluporn
from resources.websites.xvideotube import Xvideotube
from resources.lib import cam_favorites


class SextbTaxonomyTests(unittest.TestCase):
    def test_multiline_gx_tile_gx_item_navbar_and_legacy_links(self):
        site = Sextb(1, addon=addon)
        html_doc = """
        <li class="gx-item"><a href="/genre/all" title="All Genres A-Z"><span>All Genres A-Z</span></a></li>
        <a class="gx-tile gx-item" href="/genre/creampie-op4zbmc6" title="Genre Creampie">
            <span class="gx-tile-img"><img src="https://cdn.example/creampie.webp" alt=""></span>
            <span class="gx-tile-text"><b>Creampie</b><small>150,898 movies</small></span>
        </a>
        <li class="gx-item">
            <a href="https://sextb.net/genre/amateur-av" title="Amateur">
                <span>Amateur</span>
                <small>412</small>
            </a>
        </li>
        <a href="/genre/big-tits">Big Tits</a>
        """
        items = site._extract_taxonomy_links(html_doc, "genre")
        self.assertEqual(
            items,
            [
                ("Creampie (150,898 movies)", "https://sextb.net/genre/creampie-op4zbmc6", "https://cdn.example/creampie.webp"),
                ("Amateur (412)", "https://sextb.net/genre/amateur-av", ""),
                ("Big Tits", "https://sextb.net/genre/big-tits", ""),
            ],
        )

        studio_html = '<a class="navbar-menu-ditem" href="/studio/1pondo-q99tdljv"><span class="caret-sub"></span> 1Pondo</a>'
        self.assertEqual(
            site._extract_taxonomy_links(studio_html, "studio"),
            [("1Pondo", "https://sextb.net/studio/1pondo-q99tdljv", "")],
        )

    def test_hls_detection_recognizes_master_txt_and_hls_paths(self):
        self.assertTrue(Sextb._is_hls_url("https://cdn.example/hls3/01/abc/master.txt"))
        self.assertTrue(Sextb._is_hls_url("https://cdn.example/stream/cf-master.bin?t=1"))
        self.assertTrue(Sextb._is_hls_url("https://cdn.example/video/index.m3u8"))
        self.assertFalse(Sextb._is_hls_url("https://cdn.example/video/1080p.mp4"))

    def test_player_basic_auth_uses_meta_tokens_and_collects_ad_scripts(self):
        site = Sextb(1, addon=addon)
        html_doc = """
        <meta name="_token" value="tok123">
        <meta content="sock456" name="_socket">
        <script data-spot="1" src="/ads/local.js"></script>
        <script src="https://ad.example/x.js" data-ad="2"></script>
        <script data-src="ignored.js"></script>
        """
        self.assertEqual(
            site._extract_player_auth_tokens(html_doc),
            {"_token": "tok123", "_socket": "sock456"},
        )
        self.assertEqual(
            site._extract_ad_script_urls(html_doc, "https://sextb.net/sgki-122"),
            ["https://sextb.net/ads/local.js", "https://ad.example/x.js"],
        )
        headers = site._build_player_ajax_headers("https://sextb.net/sgki-122", html_doc)
        expected = base64.b64encode(b"tok123:sock456").decode("ascii")
        self.assertEqual(headers["Authorization"], "Basic " + expected)
        self.assertEqual(headers["Origin"], "https://sextb.net")
        self.assertEqual(headers["Referer"], "https://sextb.net/sgki-122")


class ArchivebateSearchThumbTests(unittest.TestCase):
    def test_search_profiles_downloads_default_thumbnails(self):
        site = ArchivebateWebsite(1, addon=addon)
        site._make_request = MagicMock(return_value='<meta name="csrf-token" content="tok123">')
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "data": [
                {
                    "username": "mia_live",
                    "platform": "Chaturbate",
                    "gender": "Female",
                    "default_thumbnail": "https://cdn.freefile.io/thumbnails/mia.jpg",
                }
            ],
            "meta": {"current_page": 1, "last_page": 1},
        }
        site.session.get = MagicMock(return_value=resp)
        site._batch_download_thumbs = MagicMock(return_value={"https://cdn.freefile.io/thumbnails/mia.jpg": "/tmp/mia.jpg"})
        added = []
        site.add_dir = lambda title, url, mode, icon, **kw: added.append((title, url, icon))
        site.end_directory = MagicMock()

        site._search_profiles("mia")
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0][0], "mia_live | Chaturbate | Female")
        self.assertEqual(added[0][2], "/tmp/mia.jpg")


class VaultCamFavoritesTests(unittest.TestCase):
    def test_vault_cams_combines_chaturbate_and_stripchat(self):
        fav_path = os.path.join(_TMP_PROFILE, "cam_favorites.json")
        payload = {
            "version": 1,
            "favorites": {
                "chaturbate:alice": {"site": "chaturbate", "username": "alice", "label": "alice", "url": "https://chaturbate.com/alice/", "thumb": "a.jpg", "online": False},
                "stripchat:bella": {"site": "stripchat", "username": "bella", "label": "bella", "url": "https://stripchat.com/bella", "thumb": "b.jpg", "online": False},
            },
        }
        with open(fav_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)

        self.assertEqual(cam_favorites.count_all(), 2)

        cb_mock = MagicMock()
        cb_mock.name = "chaturbate"
        cb_mock.icon = "cb.png"
        cb_mock.fanart = "fanart.jpg"
        cb_mock.get_cam_favorite_status.return_value = {"alice": {"username": "alice"}}

        sc_mock = MagicMock()
        sc_mock.name = "stripchat"
        sc_mock.icon = "sc.png"
        sc_mock.fanart = "fanart.jpg"
        sc_mock.get_cam_favorite_status.return_value = {}

        def fake_loader(site_name, handle, addon_obj):
            return cb_mock if site_name == "chaturbate" else sc_mock

        sys.modules["xbmcplugin"].addDirectoryItem.reset_mock()
        with patch.object(cam_favorites, "_load_cam_site_instance", side_effect=fake_loader):
            cam_favorites.show_vault_cams(7, "plugin://plugin.video.adulthideout/", group="all", addon=addon)

        cb_mock.add_cam_favorite_model.assert_called_once_with({"username": "alice"})
        # bella is offline and rendered with [Stripchat] site tag
        offline_calls = [c.args[2].label for c in sys.modules["xbmcplugin"].addDirectoryItem.call_args_list]
        self.assertTrue(any("bella [Stripchat]" in lbl for lbl in offline_calls))


class NewSitesTests(unittest.TestCase):
    def test_xxdbx_listing_paging_and_sources(self):
        site = Xxdbx(1, addon=addon)
        html_doc = (
            '<div class="v"><a href="/view/12345"><img class="v_pic" src="/12345.jpg">'
            '<div class="v_dur">12:30</div><div class="v_title">Demo Clip</div></a>'
            '<div class="v_tags">2026-12-20</div></div>'
        )
        vids = site._extract_videos(html_doc)
        self.assertEqual(len(vids), 1)
        self.assertEqual(vids[0]["url"], "https://xxdbx.com/view/12345")
        self.assertEqual(vids[0]["thumb"], "https://xxdbx.com/12345.jpg")
        self.assertEqual(vids[0]["info"]["duration"], 750)
        self.assertEqual(site._next_page_url("https://xxdbx.com/", 36), "https://xxdbx.com/?p=2")
        self.assertEqual(site._next_page_url("https://xxdbx.com/search/blonde", 36), "")

        video_html = (
            '<source src="//b.v1d30.com/a/360.mp4" title="360p" type="video/mp4">'
            '<source src="//b.v1d30.com/b/1080.mp4" title="1080p" type="video/mp4">'
        )
        srcs = site._extract_sources(video_html)
        self.assertEqual(len(srcs), 2)
        self.assertTrue(srcs[1][1].startswith("https://b.v1d30.com/"))

    def test_absoluporn_listing_paging_and_stream(self):
        site = Absoluporn(1, addon=addon)
        html_doc = (
            '<a href="../en/wall-date-2.html">2</a>'
            '<div class="thumb-main"><div class="thumb-main-titre">'
            '<a href="../en/video7-161828.html" class="link7" title="Clip One">Clip One</a></div>'
            '<div class="thumb-video-img"><img src="https://img.example/1.jpg">'
            '<div class="fullhd">Full HD</div><div class="time">8:47</div></div></div>'
        )
        vids = site._extract_videos(html_doc)
        self.assertEqual(len(vids), 1)
        self.assertEqual(vids[0]["url"], "https://www.absoluporn.com/en/video7-161828.html")
        self.assertEqual(vids[0]["info"]["duration"], 527)
        self.assertEqual(site._extract_next_page(html_doc, "https://www.absoluporn.com/en/wall-date-1.html"),
                         "https://www.absoluporn.com/en/wall-date-2.html")

        video_html = (
            '<source type="video/mp4" src="https://cdn.example/video.mp4" />'
            '<div onclick="window.open(\'https://cdn.example/download.php?file=video.mp4\')"></div>'
        )
        self.assertEqual(site._extract_stream_url(video_html), "https://cdn.example/video.mp4")

    def test_xvideotube_listing_and_kvs_flashvars_skip_decoy(self):
        site = Xvideotube(1, addon=addon)
        html_doc = (
            '<div class="thumbs__list"><div class="item thumb thumb--videos">'
            '<a href="https://x-video.tube/video/99/demo-clip/" title="Demo Clip">'
            '<img src="data:image/gif;base64,R0lGOD" data-src="https://x-video.tube/t/99.jpg">'
            '</a></div></div><div class="pagination"><a href="/free/2/">2</a></div>'
        )
        vids = site._extract_videos(html_doc)
        self.assertEqual(len(vids), 1)
        self.assertEqual(vids[0]["thumb"], "https://x-video.tube/t/99.jpg")
        self.assertEqual(site._extract_next_page(html_doc, "https://x-video.tube/free/"), "https://x-video.tube/free/2/")

        video_html = (
            "var decoy = 'https://x-video.tube/get_file/1/decoy/99.mp4';"
            "video_url: 'https://x-video.tube/get_file/1/real/99_hd.mp4/?v-acctoken=abc',"
            "video_url_text: '1080p',"
            "license_code: '$123'"
        )
        srcs = site._extract_sources(video_html)
        self.assertEqual(srcs, [("1080p", "https://x-video.tube/get_file/1/real/99_hd.mp4/?v-acctoken=abc")])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
