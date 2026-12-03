# -*- coding: utf-8 -*-
import os
import sys
import types
import unittest
from unittest.mock import patch


def _install_kodi_stubs():
    addon_root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "plugin.video.adulthideout")
    )
    if addon_root not in sys.path:
        sys.path.insert(0, addon_root)
    vendor = os.path.join(addon_root, "resources", "lib", "vendor")
    if vendor not in sys.path:
        sys.path.insert(0, vendor)

    for mod_name in ("xbmc", "xbmcgui", "xbmcaddon", "xbmcplugin", "xbmcvfs"):
        if mod_name in sys.modules:
            continue
        mod = types.ModuleType(mod_name)
        if mod_name == "xbmc":
            mod.LOGDEBUG = 0
            mod.LOGINFO = 1
            mod.LOGWARNING = 2
            mod.LOGERROR = 3
            mod.LOGFATAL = 4
            mod.LOGNONE = 5
            mod.log = lambda *a, **kw: None
            mod.sleep = lambda *a: None
            mod.executebuiltin = lambda *a: None
        elif mod_name == "xbmcgui":
            mod.NOTIFICATION_INFO = "info"
            mod.NOTIFICATION_WARNING = "warn"
            mod.NOTIFICATION_ERROR = "err"

            class ListItem:
                def __init__(self, label="", path="", **kw):
                    self.label = label
                    self.path = path
                    self.props = {}

                def setArt(self, *a, **kw):
                    pass

                def setInfo(self, *a, **kw):
                    pass

                def addContextMenuItems(self, *a, **kw):
                    pass

                def setProperty(self, k, v):
                    self.props[k] = v

                def setMimeType(self, *a):
                    pass

                def setContentLookup(self, *a):
                    pass

            class Window:
                def __init__(self, *a):
                    pass

                def getProperty(self, k):
                    return ""

                def setProperty(self, k, v):
                    pass

            class Dialog:
                def notification(self, *a, **kw):
                    pass

            mod.ListItem = ListItem
            mod.Window = Window
            mod.Dialog = Dialog
        elif mod_name == "xbmcaddon":
            class Addon:
                def __init__(self, *a, **kw):
                    pass

                def getAddonInfo(self, k):
                    if k == "profile":
                        return os.path.join(os.environ.get("TEMP", "."), "ah_unit_prof")
                    return addon_root

                def getSetting(self, k):
                    return ""

            mod.Addon = Addon
        elif mod_name == "xbmcplugin":
            mod.addDirectoryItem = lambda *a, **kw: True
            mod.endOfDirectory = lambda *a, **kw: None
            mod.setResolvedUrl = lambda *a, **kw: None
            mod.setContent = lambda *a, **kw: None
        elif mod_name == "xbmcvfs":
            mod.translatePath = lambda p: p
            mod.exists = os.path.exists
            mod.mkdirs = lambda p: os.makedirs(p, exist_ok=True)
        sys.modules[mod_name] = mod


_install_kodi_stubs()


class FakeResp:
    def __init__(self, status_code=200, text="", content=b"", headers=None, json_data=None):
        self.status_code = status_code
        self.text = text
        self.content = content or text.encode("utf-8")
        self.headers = headers or {}
        self._json_data = json_data

    def json(self):
        if self._json_data is not None:
            return self._json_data
        import json
        return json.loads(self.text)


class Block2AndBlock3Tests(unittest.TestCase):
    def test_latestleaks_challenge_403_and_503_no_retry_and_normal_200(self):
        from resources.websites.latestleaks import LatestLeaks

        for status in (403, 503):
            site = LatestLeaks(1)
            calls = []
            notified = []
            added = []
            site.notify_error = lambda msg: notified.append(site.__dict__.pop("_catalog_error", None) or msg)
            site.add_dir = lambda *a, **kw: added.append(a[0])
            site.add_link = lambda *a, **kw: added.append(a[0])
            site.end_directory = lambda *a, **kw: None

            def fake_get(url, headers=None, timeout=20):
                calls.append(url)
                return FakeResp(status_code=status, text="Just a moment", headers={"cf-mitigated": "challenge"})

            with patch.object(site.session, "get", side_effect=fake_get), \
                 patch("resources.websites.latestleaks.fetch_text", side_effect=AssertionError("should not retry")):
                site.process_content("BOOTSTRAP")

            self.assertEqual(len(calls), 1)
            self.assertEqual(added, [])
            self.assertTrue(notified and f"HTTP {status}" in notified[0])

        # Normal 200 response
        site2 = LatestLeaks(1)
        added2 = []
        site2.notify_error = lambda msg: self.fail(f"unexpected notify_error: {msg}")
        site2.add_dir = lambda *a, **kw: added2.append(("dir", a[0]))
        site2.add_link = lambda *a, **kw: added2.append(("link", a[0]))
        site2.end_directory = lambda *a, **kw: None
        html_ok = '<a href="https://latestleaks.co/sample-video/"><img src="https://latestleaks.co/t.jpg" alt="Sample Video"></a>'
        with patch.object(site2.session, "get", return_value=FakeResp(status_code=200, text=html_ok)):
            site2.process_content("BOOTSTRAP")
        self.assertEqual(added2, [("dir", "[COLOR blue]Search[/COLOR]"), ("link", "Sample Video")])

    def test_retro_stream_network_confirmed_challenge_aborts_before_cache_and_core(self):
        import base64
        import tempfile
        import xbmcgui
        from resources.lib import resilient_http
        from resources.websites.myclassicp import MyClassicP
        from resources.websites.retropornarchives import RetroPornArchives
        from resources.websites.vintageworldp import VintageWorldP

        class TempProfileAddon:
            def __init__(self, profile_dir):
                self._profile_dir = profile_dir

            def getAddonInfo(self, key):
                if key == "profile":
                    return self._profile_dir
                return os.path.abspath(
                    os.path.join(os.path.dirname(__file__), "..", "plugin.video.adulthideout")
                )

            def getSetting(self, key):
                return ""

            def getLocalizedString(self, _id):
                return ""

        challenge_html = "<html><script>window._cf_chl_opt = {};</script></html>"
        challenge_cases = (
            (403, "Just a moment", {"cf-mitigated": "challenge"}),
            (200, "<html><body>Challenge page without marker</body></html>", {"CF-Mitigated": "challenge"}),
            (403, challenge_html, {}),
            (200, challenge_html, {}),
        )

        for cls in (MyClassicP, RetroPornArchives, VintageWorldP):
            for status_code, body_text, resp_headers in challenge_cases:
                with tempfile.TemporaryDirectory() as tmpdir:
                    site = cls(1, addon=TempProfileAddon(tmpdir))
                    get_calls = []
                    core_calls = []
                    page_cache_writes = []
                    cookie_cache_writes = []
                    kodi_notifications = []
                    added = []

                    orig_save_page = site._save_cached_page
                    orig_save_cookies = site._save_cached_cookies

                    def spy_save_page(url, content):
                        page_cache_writes.append((url, content))
                        return orig_save_page(url, content)

                    def spy_save_cookies(*args, **kwargs):
                        cookie_cache_writes.append((args, kwargs))
                        return orig_save_cookies(*args, **kwargs)

                    site._save_cached_page = spy_save_page
                    site._save_cached_cookies = spy_save_cookies
                    site.add_dir = lambda *a, **kw: added.append(("dir", a[0]))
                    site.add_link = lambda *a, **kw: added.append(("link", a[0]))
                    site.end_directory = lambda *a, **kw: None

                    def fake_get(url, headers=None, timeout=5, allow_redirects=True):
                        get_calls.append(url)
                        return FakeResp(status_code=status_code, text=body_text, headers=resp_headers)

                    def fake_core(*args, **kwargs):
                        core_calls.append((args, kwargs))
                        raise AssertionError("the solver is asked once and fails here")

                    with patch.object(site.session, "get", side_effect=fake_get), \
                         patch.object(resilient_http, "fetch_text_with_solution", side_effect=fake_core), \
                         patch.object(resilient_http.requests, "post", side_effect=fake_core), \
                         patch.object(resilient_http, "fetch_text", side_effect=fake_core), \
                         patch.object(xbmcgui.Dialog, "notification", side_effect=lambda *a, **kw: kodi_notifications.append(a)):
                        site.process_content("BOOTSTRAP")

                    self.assertEqual(len(get_calls), 1)
                    # Since the wowxxx transfer a confirmed challenge no longer stops the
                    # request: the solver is asked once and its failure ends the page.
                    self.assertEqual(len(core_calls), 1)
                    self.assertEqual(len(page_cache_writes), 0)
                    self.assertEqual(len(cookie_cache_writes), 0)
                    self.assertEqual(added, [])
                    self.assertEqual(len(kodi_notifications), 1)
                    self.assertIn(site.name, kodi_notifications[0][1])
                    self.assertIn(f"Cloudflare blocked this request (HTTP {status_code}).", kodi_notifications[0][1])

        # A regular response replaces a challenge page cached by an older build.
        with tempfile.TemporaryDirectory() as tmpdir:
            ok_site = MyClassicP(1, addon=TempProfileAddon(tmpdir))
            cache_path = ok_site._get_page_cache_file(ok_site.base_url)
            with open(cache_path, "w", encoding="utf-8") as cache_file:
                cache_file.write(challenge_html)
            ok_get_calls = []
            ok_core_calls = []
            ok_page_cache_writes = []
            ok_cookie_cache_writes = []
            ok_notifications = []
            ok_added = []

            orig_ok_save_page = ok_site._save_cached_page

            def spy_ok_save_page(url, content):
                ok_page_cache_writes.append((url, content))
                return orig_ok_save_page(url, content)

            ok_site._save_cached_page = spy_ok_save_page
            ok_site._save_cached_cookies = lambda *a, **kw: ok_cookie_cache_writes.append((a, kw))
            ok_site.add_dir = lambda *a, **kw: ok_added.append(("dir", a[0]))
            ok_site.add_link = lambda *a, **kw: ok_added.append(("link", a[0]))
            ok_site.end_directory = lambda *a, **kw: None

            ok_g = base64.b64encode(b"/vintage/123").decode("ascii")[::-1]
            ok_html = f'<a href="/c/?g={ok_g}"><img src="/t.jpg" alt="Classic Clip"></a><div class="ebs">Classic Clip</div>'

            with patch.object(ok_site.session, "get", side_effect=lambda *a, **kw: ok_get_calls.append(a[0]) or FakeResp(status_code=200, text=ok_html, headers={})), \
                 patch.object(resilient_http, "fetch_text_with_solution", side_effect=lambda *a, **kw: ok_core_calls.append(a)), \
                 patch.object(xbmcgui.Dialog, "notification", side_effect=lambda *a, **kw: ok_notifications.append(a)):
                ok_site.process_content("BOOTSTRAP")

            self.assertEqual(len(ok_get_calls), 1)
            self.assertEqual(len(ok_core_calls), 0)
            self.assertEqual(len(ok_page_cache_writes), 1)
            self.assertEqual(len(ok_cookie_cache_writes), 0)
            self.assertEqual(ok_notifications, [])
            self.assertTrue(any(k == "link" and "Classic Clip" in lbl for k, lbl in ok_added))

    def test_camwhoresbay_skips_private_inner_divs_and_keeps_unique_thumbs(self):
        from resources.websites.camwhoresbay import CamWhoresBay

        sample_html = """
        <div class="video-item  private ">
            <a href="https://www.camwhoresbay.com/videos/100/priv-1/" title="Priv1" class="thumb">
                <img class="cover" data-original="//cwb.cdntrex.com/100/1.jpg" alt="Priv1" />
            </a>
            <div class="viewsthumb">0 views</div>
            <p class="inf"><a href="https://www.camwhoresbay.com/videos/100/priv-1/" title="Priv1">Priv1</a></p>
        </div>
        <div class="video-item   ">
            <a href="https://www.camwhoresbay.com/videos/101/pub-1/" title="Pub1" class="thumb">
                <img class="cover" data-original="//cwb.cdntrex.com/101/1.jpg" alt="Pub1" />
            </a>
            <div class="viewsthumb">12 views</div>
        </div>
        <div class="video-item   ">
            <a href="https://www.camwhoresbay.com/videos/102/pub-2/" title="Pub2" class="thumb">
                <img class="cover" data-original="//cwb.cdntrex.com/102/1.jpg" alt="Pub2" />
            </a>
            <div class="viewsthumb">34 views</div>
        </div>
        """
        cwb = CamWhoresBay(1)
        videos = cwb._extract_videos(sample_html)
        self.assertEqual(len(videos), 2)
        self.assertEqual([v["url"] for v in videos], [
            "https://www.camwhoresbay.com/videos/101/pub-1/",
            "https://www.camwhoresbay.com/videos/102/pub-2/",
        ])
        self.assertEqual([v["thumb"] for v in videos], [
            "https://cwb.cdntrex.com/101/1.jpg",
            "https://cwb.cdntrex.com/102/1.jpg",
        ])

    def test_retroporngallery_keywords_search_and_watch_cards(self):
        from resources.websites.retroporngallery import RetroPornGallery

        rpg = RetroPornGallery(1)
        self.assertEqual(rpg.search_param, "keywords")
        self.assertEqual(rpg.search_url, "https://retroporngallery.com/?keywords={}")
        html_search = (
            "<div class=nwa><a href='/?watch=Vcenooww2LF&c=amateur'>"
            "<div class=wdt><img src='//pub.retroporngallery.com/t2/_r/111.jpg'></div></a>"
            "<div class=hvv><div class=dio>Man&039;s Vintage Clip</div></div>"
            "<span class=fnx><div>02:22</div></span></div>"
        )
        videos = rpg._extract_videos(html_search)
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]["info"]["title"], "Man's Vintage Clip")
        self.assertEqual(videos[0]["url"], "https://retroporngallery.com/?watch=Vcenooww2LF&c=amateur")

    def test_yespornvip_sitemap_search_fallback(self):
        from resources.websites import yespornvip

        yespornvip._SITEMAP_CACHE["locs"] = []
        yespornvip._SITEMAP_CACHE["pages"].clear()
        site = yespornvip.YesPornVIP(1)
        added = []
        site.add_link = lambda *a, **kw: added.append((a[0], a[1], a[3]))
        site.add_dir = lambda *a, **kw: None
        site.end_directory = lambda *a, **kw: None

        sm_index = '<sitemapindex><sitemap><loc>https://yesporn.vip/sitemap/?type=videos&amp;from_links_videos=1</loc></sitemap></sitemapindex>'
        sm_page = (
            '<urlset xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">'
            '<url><loc>https://yesporn.vip/video/76610/pc-problems-2sh62f/</loc>'
            '<video:video><video:thumbnail_loc>https://yesporn.vip/t/76610.jpg</video:thumbnail_loc>'
            '<video:title>PC Problems</video:title><video:duration>1200</video:duration></video:video></url>'
            '</urlset>'
        )

        def fake_xml_get(url, headers=None, timeout=None):
            if "type=videos" in url:
                return FakeResp(status_code=200, content=sm_page.encode("utf-8"))
            return FakeResp(status_code=200, content=sm_index.encode("utf-8"))

        with patch.object(site, "_get", return_value="<html><body>empty</body></html>"), \
             patch.object(site.session, "get", side_effect=fake_xml_get):
            site.process_content("https://yesporn.vip/search/Problems/")

        self.assertEqual(len(added), 1)
        self.assertEqual(added[0][0], "PC Problems")
        self.assertEqual(added[0][1], "https://yesporn.vip/video/76610/pc-problems-2sh62f/")

    def test_yourdailypornvideos_search_uses_sitemap_catalog(self):
        from resources.websites import yourdailypornvideos

        yourdailypornvideos._SEARCH_SITEMAP_CACHE["sitemaps"] = []
        yourdailypornvideos._SEARCH_SITEMAP_CACHE["items"].clear()
        site = yourdailypornvideos.YourDailyPornVideos(1)
        added = []
        site.add_link = lambda *a, **kw: added.append((a[0], a[1]))
        site.add_dir = lambda *a, **kw: None
        site.end_directory = lambda *a, **kw: None

        with patch.object(site, "_post_sitemaps", return_value=["https://yourdailypornvideos.ws/post-sitemap102.xml"]), \
             patch.object(site, "_load_sitemap", return_value=object()), \
             patch.object(site, "_sitemap_items", return_value=[
                 ("2026-12-02", "Step Mom Kitchen Fun", "https://yourdailypornvideos.ws/step-mom-kitchen-fun/", "https://img/1.jpg"),
                 ("2026-12-01", "Other Clip", "https://yourdailypornvideos.ws/other-clip/", "https://img/2.jpg"),
             ]):
            site.process_content("https://yourdailypornvideos.ws/?s=step+mom")

        self.assertEqual(added, [("Step Mom Kitchen Fun", "https://yourdailypornvideos.ws/step-mom-kitchen-fun/")])

    def test_porndoe_complete_api_fallback_and_challenge_notification(self):
        from resources.websites.porndoe import PornDoe

        site = PornDoe(1)
        added = []
        notified = []
        site.add_dir = lambda *a, **kw: None
        site.add_link = lambda *a, **kw: added.append((kw.get("name"), kw.get("url")))
        site.end_directory = lambda *a, **kw: None
        site.notify_error = lambda msg: notified.append(site.__dict__.pop("_catalog_error", None) or msg)

        cat_html = '<div class="video-item"><a href="/watch/abc" aria-label="Watch Anal Demo"></a></div>'

        def fake_make_request(url, headers=None, return_headers=False):
            if "/search?q=" in url:
                site._catalog_error = "Cloudflare blocked this request (HTTP 403)."
                return (None, None) if return_headers else None
            if "/service/complete.json" in url:
                return '{"success":true,"results":{"category":{"items":[{"text":"Anal","href":"/category/3/anal-1"}]}}}'
            if "/category/3/anal-1" in url:
                return (cat_html, {}) if return_headers else cat_html
            return (None, None) if return_headers else None

        with patch.object(site, "make_request", side_effect=fake_make_request):
            site.process_content("https://porndoe.com/search?q=anal")
        self.assertEqual(added, [("Anal Demo", "https://porndoe.com/watch/abc")])
        self.assertEqual(notified, [])

        # When complete.json also finds nothing, notify_error reports Cloudflare block
        with patch.object(site, "make_request", side_effect=lambda u, headers=None, return_headers=False: (
            (setattr(site, "_catalog_error", "Cloudflare blocked this request (HTTP 403).") or (None, None))
            if "/search?q=" in u else ('{"success":true,"results":{}}' if "complete.json" in u else None)
        )):
            site.process_content("https://porndoe.com/search?q=zzzznonexistent")
        self.assertTrue(notified and "Cloudflare blocked this request" in notified[0])

    def test_porntry_pornez_fapnfuck_vixeo_balbums_123av_fixes(self):
        import base64
        import json
        import xbmcplugin
        from resources.lib.resolvers import resolver, vsonic_resolver
        from resources.websites.balbums import BalbumsWebsite
        from resources.websites.fapnfuck import FapNFuck
        from resources.websites.pornez import PornEZ
        from resources.websites.porntry import Porntry
        from resources.websites.w1mp import W1mp
        from resources.websites import __init__ as _winit  # noqa: F401
        import importlib
        av123 = importlib.import_module("resources.websites.123av")

        # 1. Porntry preserves ?v-acctoken=... on get_file URLs
        pt = Porntry(1)
        resolved_items = []
        pt_html = '<video><source src="https://www.porntry.com/get_file/0/abc.mp4/?v-acctoken=TOK123" type="video/mp4"></video>'
        with patch.object(pt, "make_request", return_value=pt_html), \
             patch.object(xbmcplugin, "setResolvedUrl", side_effect=lambda h, ok, item: resolved_items.append((ok, item.path))):
            pt.play_video("https://www.porntry.com/videos/1/slug/")
        self.assertEqual(len(resolved_items), 1)
        self.assertTrue(resolved_items[0][0])
        self.assertIn("get_file/0/abc.mp4/?v-acctoken=TOK123", resolved_items[0][1])

        # 2. PornEZ extracts .m3u8 + Origin from cdn.vidodown.site, and vidply.com maps to doodstream
        self.assertEqual(resolver.resolver_key_for_embed("https://vidply.com/e/29k6ceop0z2k"), "doodstream")
        pez = PornEZ(1)
        with patch.object(pez, "_get", side_effect=[
            '<iframe src="https://cdn.vidodown.site/embed.php?id=209"></iframe>',
            '<script>var src = "https://cdn.vidodown.site/videos/2026/video.m3u8";</script>',
        ]):
            res_pez = pez.resolve_recording_stream("https://pornez.cam/sample/")
        self.assertEqual(res_pez["url"], "https://cdn.vidodown.site/videos/2026/video.m3u8")
        self.assertEqual(res_pez["headers"].get("Origin"), "https://cdn.vidodown.site")

        # 3. FapNFuck / W1mp <article class="card"> + \u0026 in contentUrl
        card_html = (
            '<div class="grid"><article class="card"><a class="card-a" href="/video/740989/sample/">'
            '<img src="https://cdnstatic.fapnfuck.com/t1.webp" alt="Sample Card 1">'
            '<span class="card-dur">5:40</span></a></article>'
            '<article class="card"><a class="card-a" href="/video/740990/sample-2/">'
            '<img src="https://cdnstatic.fapnfuck.com/t2.webp" alt="Sample Card 2">'
            '<span class="card-dur">8:10</span></a></article></div>'
        )
        for cls, dom in ((FapNFuck, "fapnfuck.com"), (W1mp, "w1mp.com")):
            site = cls(1)
            vids = site._extract_videos(card_html)
            self.assertEqual(len(vids), 2)
            self.assertEqual(vids[0]["info"]["title"], "Sample Card 1")
            self.assertEqual(vids[0]["info"]["duration"], 340)
            ld_html = f'{{"contentUrl":"https://cdn4.{dom}/abc/720.mp4?secure=SIG==,1796\\u0026rs=729\\u0026ri=1536"}}'
            self.assertEqual(
                site._signed_content_url(ld_html),
                f"https://cdn4.{dom}/abc/720.mp4?secure=SIG==,1796&rs=729&ri=1536",
            )

        # 4. vixeo.io via vsonic_resolver + resolver registry
        self.assertEqual(resolver.resolver_key_for_embed("https://vixeo.io/e/XFnVmouoZiC0"), "vsonic")
        target_m3u8 = "https://fr-cdn-0-vs.zfs-bucket.online/secure/132/XFn/video.m3u8?expires=123"
        hex_src = "|".join(f"{ord(c):02x}" for c in target_m3u8[::-1])
        cfg_b64 = base64.b64encode(json.dumps({"source": hex_src}).encode("utf-8")).decode("ascii")
        vix_html = f'<div id="streamsonic-player-root" data-config="{cfg_b64}"></div>'
        with patch("resources.lib.resolvers.vsonic_resolver.http_get", return_value=vix_html):
            v_url, v_hdrs = vsonic_resolver.resolve("https://vixeo.io/e/XFnVmouoZiC0", "https://xxxfree.watch/", {})
        self.assertEqual(v_url, target_m3u8)
        self.assertEqual(v_hdrs.get("Origin"), "https://vixeo.io")

        # 5. Balbums filters non-Bunkr providers and keeps Bunkr /a/ albums
        b = BalbumsWebsite(1)
        self.assertIn("provider=bunkr", b.search_url)
        self.assertIn("provider=bunkr", b.sort_paths["Latest"])
        b_added = []
        b.add_dir = lambda *a, **kw: b_added.append((a[0], a[1]))
        payload = json.dumps({"albums": [
            {"name": "Mega Album", "original_url": "https://mega.nz/folder/123", "provider": "mega", "file_count": 5},
            {"name": "Bunkr Album", "original_url": "https://bunkr.cr/a/5dH5Uvqm", "provider": "bunkr", "file_count": 10},
        ]})
        fake_next = f'<script>self.__next_f.push([1,"\\"albumResult\\":{payload.replace(chr(34), chr(92)+chr(34))}"])</script>'
        b.process_album_list(fake_next, "https://findr.to/search?q=video&view=albums&provider=bunkr&albumPage=1")
        self.assertEqual(b_added, [("Bunkr Album (10 files)", "https://bunkr.cr/a/5dH5Uvqm")])

        # 6. 123av forwards poster query param + id to /stream
        av = av123.OneTwoThreeAV(1)
        seen_api = []
        av_page = '<div x-data=\'player(JSON.parse("[{\\"url\\":\\"https://sadie-shop.site/e/JL8GD6?poster=https%3A%2F%2Ficdn.123av.me%2Fc.jpg\\"}]"))\'></div>'
        with patch.object(av, "_get", return_value=av_page), \
             patch.object(av.session, "get", side_effect=lambda u, **kw: seen_api.append(u) or FakeResp(status_code=200, json_data={"media": {"stream": "https://cdn.example/v.m3u8"}})):
            res_av = av.resolve_recording_stream("https://123av.com/en/v/nkkd-369")
        self.assertTrue(seen_api and "poster=" in seen_api[0] and "id=JL8GD6" in seen_api[0])
        self.assertEqual(res_av["url"], "https://cdn.example/v.m3u8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
