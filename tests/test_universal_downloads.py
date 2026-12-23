"""Tests for universal VOD download support across all websites and stream_capture."""

import glob
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
ADDON_ROOT = ROOT / "plugin.video.adulthideout"
sys.path[:0] = [str(ROOT / "tools" / "headless" / "kodi_stubs"), str(ADDON_ROOT)]

import xbmcgui
import xbmcplugin
from resources.lib import download_manager, proxy_utils
from resources.lib.base_website import BaseWebsite


def _fake_addon():
    return SimpleNamespace(
        getSetting=lambda *a: "0",
        getAddonInfo=lambda k: str(ADDON_ROOT),
        getLocalizedString=lambda i: "",
    )


def test_catalog_download_support():
    download_manager._DOWNLOAD_SUPPORT.clear()
    site_files = sorted(glob.glob(str(ADDON_ROOT / "resources" / "websites" / "*.py")))
    site_names = [Path(p).stem for p in site_files if Path(p).name != "__init__.py"]
    assert len(site_names) >= 316, "Expected >=316 website modules, got {}".format(len(site_names))

    excluded = {"chaturbate", "stripchat"}
    failed = []
    for name in site_names:
        supported = download_manager.site_supports_download(name)
        if name in excluded:
            assert supported is False, "{} should not support downloads".format(name)
        elif not supported:
            failed.append(name)
    assert not failed, "Sites missing download support: {}".format(failed)


def test_stream_capture_direct_pipe_and_isa_and_dash():
    class PipeSite(BaseWebsite):
        def __init__(self):
            super().__init__("pipe", "https://pipe.example", "https://pipe.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            li = xbmcgui.ListItem(path="https://cdn.example/video.mp4|User-Agent=MyUA&Referer=https%3A%2F%2Fpipe.example%2F")
            li.setProperty("IsPlayable", "true")
            li.setMimeType("video/mp4")
            xbmcplugin.setResolvedUrl(self.addon_handle, True, li)

    res = PipeSite().resolve_recording_stream("https://pipe.example/v/1")
    assert res == {
        "url": "https://cdn.example/video.mp4",
        "headers": {"User-Agent": "MyUA", "Referer": "https://pipe.example/"},
        "extension": "mp4",
    }

    class IsaDashSite(BaseWebsite):
        def __init__(self):
            super().__init__("dash", "https://dash.example", "https://dash.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            try:
                li = xbmcgui.ListItem(path="https://cdn.example/manifest.mpd")
                li.setProperty("inputstream.adaptive.manifest_type", "mpd")
                li.setProperty("inputstream.adaptive.stream_headers", "Referer=https%3A%2F%2Fdash.example%2F")
                li.setMimeType("application/dash+xml")
                xbmcplugin.setResolvedUrl(self.addon_handle, True, li)
            except Exception as exc:
                raise AssertionError("except Exception must not swallow _StreamCaptured: {}".format(exc))

    res_dash = IsaDashSite().resolve_recording_stream("https://dash.example/v/2")
    assert res_dash["extension"] == "mpd"
    assert res_dash["headers"]["Referer"] == "https://dash.example/"
    assert download_manager._extension(res_dash["url"], res_dash["extension"]) == "mp4"
    assert download_manager._looks_hls(res_dash["url"]) is True


def test_stream_capture_proxies_and_core_relay_and_errors():
    class ProxySite(BaseWebsite):
        def __init__(self):
            super().__init__("px", "https://px.example", "https://px.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            import requests
            sess = requests.Session()
            sess.headers.update({"User-Agent": "SessUA"})
            sess.cookies.set("tok", "secret", domain="cdn.example", path="/")
            ctrl = proxy_utils.ProxyController("https://cdn.example/clip.mp4", session=sess, skip_resolve=True)
            local = ctrl.start()
            raise AssertionError("ProxyController.start should have aborted play_video, got {}".format(local))

    res_px = ProxySite().resolve_recording_stream("https://px.example/v/1")
    assert res_px["url"] == "https://cdn.example/clip.mp4"
    assert res_px["headers"]["User-Agent"] == "SessUA"
    assert "tok=secret" in res_px["headers"]["Cookie"]
    assert res_px["extension"] == "mp4"

    class HlsProxySite(BaseWebsite):
        def __init__(self):
            super().__init__("hpx", "https://hpx.example", "https://hpx.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            ctrl = proxy_utils.HlsProxyController(
                "https://cdn.example/master.m3u8",
                headers={"Referer": "https://hpx.example/"},
                preserve_query=True,
            )
            ctrl.start()

    res_hpx = HlsProxySite().resolve_recording_stream("https://hpx.example/v/1")
    assert res_hpx == {
        "url": "https://cdn.example/master.m3u8",
        "headers": {"Referer": "https://hpx.example/"},
        "extension": "m3u8",
        "hls_proxy": True,
        "preserve_query": True,
    }

    class CoreRelaySite(BaseWebsite):
        def __init__(self):
            super().__init__("cr", "https://cr.example", "https://cr.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            li = xbmcgui.ListItem(path="http://127.0.0.1:8191/stream/playlist.m3u8?url=https%3A%2F%2Fcdn.example%2Fa.m3u8&r=https%3A%2F%2Fcr.example%2F")
            xbmcplugin.setResolvedUrl(self.addon_handle, True, li)

    res_cr = CoreRelaySite().resolve_recording_stream("https://cr.example/v/1")
    assert res_cr == {
        "url": "https://cdn.example/a.m3u8",
        "headers": {"Referer": "https://cr.example/"},
        "extension": "m3u8",
        "hls_proxy": True,
    }

    class DeadLocalSite(BaseWebsite):
        def __init__(self):
            super().__init__("dl", "https://dl.example", "https://dl.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            li = xbmcgui.ListItem(path="http://127.0.0.1:55555/stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, True, li)

    assert DeadLocalSite().resolve_recording_stream("https://dl.example/v/1") is None

    class ErrorSite(BaseWebsite):
        def __init__(self):
            super().__init__("err", "https://err.example", "https://err.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            self.notify_error("Geo blocked")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())

    err_site = ErrorSite()
    assert err_site.resolve_recording_stream("https://err.example/v/1") is None
    assert err_site.download_error == "Geo blocked"


def test_thread_isolation():
    other_thread_calls = []

    class SlowSite(BaseWebsite):
        def __init__(self):
            super().__init__("slow", "https://slow.example", "https://slow.example/s/{}", 1, _fake_addon())

        def play_video(self, url):
            def bg():
                li = xbmcgui.ListItem(path="https://bg.example/video.mp4")
                xbmcplugin.setResolvedUrl(99, True, li)
                other_thread_calls.append(li.getPath())

            t = threading.Thread(target=bg)
            t.start()
            t.join(timeout=3)
            li2 = xbmcgui.ListItem(path="https://fg.example/video.mp4")
            xbmcplugin.setResolvedUrl(self.addon_handle, True, li2)

    res = SlowSite().resolve_recording_stream("https://slow.example/v/1")
    assert res["url"] == "https://fg.example/video.mp4"
    assert other_thread_calls == ["https://bg.example/video.mp4"]


def test_explicit_overrides():
    addon = _fake_addon()

    from resources.websites.camcaps import CamcapsWebsite
    cc = CamcapsWebsite(1, addon)
    with patch.object(cc, "_resolve_stream_and_headers", return_value=("https://cdn.example/cam.m3u8", {"Referer": "https://camcaps.tv/"}, None)):
        r = cc.resolve_recording_stream("https://camcaps.tv/v/1")
        assert r == {"url": "https://cdn.example/cam.m3u8", "headers": {"Referer": "https://camcaps.tv/"}, "extension": "m3u8", "hls_proxy": True}

    from resources.websites.freeomovie import freeomovie
    fm_addon = SimpleNamespace(getSetting=lambda k: "false" if k == "freeomovie_autoplay_hoster" else "0", getAddonInfo=lambda k: str(ADDON_ROOT))
    fm = freeomovie(1)
    fm.addon = fm_addon
    with patch.object(fm, "_http_get", return_value="<html></html>"), \
         patch.object(fm, "_extract_iframes", return_value=["https://host.example/e/1"]), \
         patch("resources.lib.resolvers.resolver.resolve_first_working", return_value=("https://cdn.example/fm.m3u8", {"Referer": "https://host.example/", "inputstream.adaptive.manifest_type": "hls"}, "https://host.example/e/1")):
        r = fm.resolve_recording_stream("https://freeomovie.to/v/1")
        assert r == {"url": "https://cdn.example/fm.m3u8", "headers": {"Referer": "https://host.example/"}, "extension": "m3u8", "hls_proxy": True}

    from resources.websites.hanime import Hanime
    hn = Hanime(1)
    hn.addon = addon
    with patch.object(hn, "_get_html", return_value="<html></html>"), \
         patch.object(hn, "_resolve_stream_url", return_value=("https://cdn.example/h.m3u8", "https://nhplayer.com/")):
        r = hn.resolve_recording_stream("https://hanime.tv/videos/hentai/x")
        assert r["url"] == "https://cdn.example/h.m3u8" and r["extension"] == "m3u8" and r["hls_proxy"] is True

    from resources.websites.javhdporn import JavhdpornWebsite
    jh = JavhdpornWebsite(1)
    jh.addon = addon
    with patch("resources.lib.resolvers.javhdporn_resolver.resolve", return_value=("https://cdn.example/j.m3u8", {"Referer": "https://javhdporn.com/"})):
        r = download_manager.normalize_resolved(jh.resolve_recording_stream("https://javhdporn.com/v/1"))
        assert r[:3] == ("https://cdn.example/j.m3u8", {"Referer": "https://javhdporn.com/"}, "m3u8") and r[3]["hls_proxy"] is True, r

    from resources.websites.missav import MissavWebsite
    ma = MissavWebsite(1)
    ma.addon = addon
    with patch.object(ma, "_extract_stream_url", return_value="https://cdn.example/m.m3u8"), \
         patch.object(ma, "get_headers", return_value={"Referer": "https://missav.ws/v/1"}):
        r = ma.resolve_recording_stream("https://missav.ws/v/1")
        assert r == {"url": "https://cdn.example/m.m3u8", "headers": {"Referer": "https://missav.ws/v/1"}, "extension": "m3u8", "hls_proxy": True}

    from resources.websites.rule34video import Rule34video
    r34 = Rule34video(1, addon)
    with patch.object(r34, "_extract_stream_and_headers", return_value=("https://cdn.example/r34.mp4", None, {"User-Agent": "UA", "Connection": "close"}, None)):
        r = r34.resolve_recording_stream("https://rule34video.com/video/1/")
        assert r == {"url": "https://cdn.example/r34.mp4", "headers": {"User-Agent": "UA"}, "extension": "mp4"}

    from resources.websites.x24video import X24Video
    x24 = X24Video(1, addon)
    with patch.object(x24, "_extract_stream_url", return_value=("https://cdn.example/x24.mp4", None)):
        r = x24.resolve_recording_stream("https://x24video.com/v/1")
        assert r["url"] == "https://cdn.example/x24.mp4" and r["extension"] == "mp4"


def test_immutable_cpp_dialog_and_cookie_redirect():
    class _ImmutableMeta(type):
        def __setattr__(cls, name, value):
            raise TypeError("can't set attributes of built-in/extension type '{}'".format(cls.__name__))

    class ImmutableDialog(metaclass=_ImmutableMeta):
        def notification(self, heading, message, *a, **kw):
            raise AssertionError("Real Dialog.notification should not be called during capture")

    orig_dialog = xbmcgui.Dialog
    xbmcgui.Dialog = ImmutableDialog
    try:
        class DialogSite(BaseWebsite):
            def __init__(self):
                super().__init__("dlg", "https://dlg.example", "https://dlg.example/s/{}", 1, _fake_addon())

            def play_video(self, url):
                xbmcgui.Dialog().notification("Dlg", "Blocked by test")
                xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())

        s = DialogSite()
        assert s.resolve_recording_stream("https://dlg.example/v/1") is None
        assert s.download_error == "Blocked by test"
    finally:
        xbmcgui.Dialog = orig_dialog

    import requests
    from resources.lib import download_worker
    sess, req_headers = download_worker._session_for_download(
        requests,
        "https://neporn.com/get_file/9/abc/45816.mp4/",
        {"User-Agent": "UA", "Cookie": "PHPSESSID=xyz; kt_acctoken=tok123"},
    )
    assert "Cookie" not in req_headers and "cookie" not in req_headers
    assert sess.cookies.get("PHPSESSID", domain=".neporn.com") == "xyz"
    assert sess.cookies.get("kt_acctoken", domain=".neporn.com") == "tok123"
    sess.close()


def test_hardening_fixes():
    from resources.lib import download_worker
    from resources.lib.resolvers import local_hls_proxy, xtremestream_resolver
    import base64

    # 1. Pipe header splitting in normalize_resolved
    u, h, ext, opts = download_manager.normalize_resolved({
        "url": "https://cdn.example/clip.mp4|User-Agent=MyUA&Referer=https%3A%2F%2Fheavy-r.com%2F",
        "headers": {},
    })
    assert u == "https://cdn.example/clip.mp4"
    assert h == {"User-Agent": "MyUA", "Referer": "https://heavy-r.com/"}

    # 2. LocalHlsProxyServer & _XtremestreamHlsServer serialization + unwrap
    srv = local_hls_proxy.LocalHlsProxyServer(
        static_playlist="#EXTM3U\n#EXTINF:5,\nseg0.ts\n#EXT-X-ENDLIST\n",
        base_url="https://cdn.example/",
        headers={"Referer": "https://cdn.example/"},
    )
    local_url = srv.start()
    try:
        spec_url, spec_hdrs, spec_ext, spec_opts = download_manager.normalize_resolved(local_url)
        assert spec_url == "https://cdn.example/"
        assert spec_ext == "m3u8"
        assert spec_opts.get("local_hls_spec", {}).get("kind") == "local_hls"
        assert srv._stopped is True
        srv2, local2 = local_hls_proxy.start_proxy_from_spec(spec_opts["local_hls_spec"])
        try:
            assert local2.startswith("http://127.0.0.1:")
        finally:
            srv2.stop()
    finally:
        srv.stop()

    xs = xtremestream_resolver._XtremestreamHlsServer(
        video_id="vid1",
        host="https://xs.example",
        vt="tok1",
        iframe_url="https://xs.example/e/vid1",
        user_agent="UA",
        manifest={"720": {"durs": [5], "bw": 1000000}, "cdn": ["cdn.xs.example"]},
        aes_key=b"0123456789abcdef",
    )
    xs_spec = xs.to_download_spec()
    assert xs_spec["local_hls_spec"]["kind"] == "xtremestream"
    assert base64.b64decode(xs_spec["local_hls_spec"]["aes_key_b64"]) == b"0123456789abcdef"

    # 3. _HlsProxyHandler rewrites #EXT-X-MAP image-extension segments to /resource.m4s
    handler = object.__new__(proxy_utils._HlsProxyHandler)
    handler.controller = SimpleNamespace(host="127.0.0.1", port=9999, preserve_query=False, woff_is_ts=False)
    handler.server = SimpleNamespace(server_address=("127.0.0.1", 9999))
    rewritten = handler._rewrite_playlist(
        '#EXTM3U\n#EXT-X-MAP:URI="init.jpg"\n#EXTINF:4,\nseg1.jpg\n#EXT-X-ENDLIST\n',
        "https://cdn.example/hls/",
    ).decode("utf-8")
    assert "/resource.m4s?url=" in rewritten
    assert "/resource.ts?" not in rewritten

    # 4. _needs_hls_proxy detects disguised segment extensions
    class _FakeResp:
        def __init__(self, text, url="https://cdn.example/master.m3u8"):
            self.status_code = 200
            self.text = text
            self.url = url

    class _FakeSess:
        def __init__(self, text):
            self._text = text
        def get(self, *a, **kw):
            return _FakeResp(self._text)
        def close(self):
            pass

    fake_req_disguised = SimpleNamespace(Session=lambda: _FakeSess("#EXTM3U\n#EXTINF:4,\nseg1.webp\n"))
    assert download_worker._needs_hls_proxy(fake_req_disguised, "https://cdn.example/master.m3u8", {}) is True
    fake_req_normal = SimpleNamespace(Session=lambda: _FakeSess("#EXTM3U\n#EXTINF:4,\nseg1.ts\n"))
    assert download_worker._needs_hls_proxy(fake_req_normal, "https://cdn.example/master.m3u8", {}) is False

    # 5. _run_internal promotes disguised HLS response to _run_ffmpeg
    class _FakeInternalResp:
        status_code = 200
        url = "https://cdn.example/video.mp4"
        headers = {"Content-Type": "application/vnd.apple.mpegurl"}
        def raise_for_status(self):
            pass
        def iter_content(self, chunk_size=256 * 1024):
            yield b"#EXTM3U\n#EXTINF:4,\nseg0.ts\n"
        def close(self):
            pass

    class _FakeInternalSess:
        def __init__(self):
            self.cookies = SimpleNamespace(set=lambda *a, **kw: None)
        def get(self, *a, **kw):
            return _FakeInternalResp()
        def close(self):
            pass

    fake_req_int = SimpleNamespace(Session=lambda: _FakeInternalSess())
    promoted = []
    with patch.object(download_worker.download_manager, "staging_path", return_value="C:\\nonexistent\\tmp.part.mp4"), \
         patch.object(download_worker.download_manager, "ffmpeg_path", return_value="ffmpeg"), \
         patch.object(download_worker.download_manager, "update_job_for_run"), \
         patch.object(download_worker, "_run_ffmpeg", side_effect=lambda j, rt, p=None: promoted.append(j) or "OK"):
        with patch.dict(sys.modules, {"requests": fake_req_int}):
            res = download_worker._run_internal(
                {"id": "j1", "stream_url": "https://cdn.example/video.mp4", "headers": {}, "extension": "mp4"},
                "rt1",
            )
    assert res == "OK" and promoted and promoted[0]["backend"] == "ffmpeg"


def test_pre_download_size_probe_and_confirmation():
    import tempfile

    # 1. Direct MP4 via HEAD Content-Length
    class _HeadMp4Sess:
        def __init__(self):
            self.cookies = SimpleNamespace(set=lambda *a, **kw: None)
        def head(self, url, **kw):
            return SimpleNamespace(status_code=200, url=url, headers={"Content-Length": "104857600", "Content-Type": "video/mp4"})
        def close(self):
            pass

    with patch.dict(sys.modules, {"requests": SimpleNamespace(Session=lambda: _HeadMp4Sess())}):
        info = download_manager._probe_download_size("https://cdn.example/video.mp4", is_hls=False)
    assert info["size_bytes"] == 104857600
    assert info["estimated"] is False
    assert info["detected_hls"] is False

    # 2. Direct MP4 where HEAD returns 405 -> fallback GET Range Content-Range
    class _RangeMp4Sess:
        def __init__(self):
            self.cookies = SimpleNamespace(set=lambda *a, **kw: None)
        def head(self, url, **kw):
            return SimpleNamespace(status_code=405, url=url, headers={})
        def get(self, url, **kw):
            return SimpleNamespace(
                status_code=206,
                url=url,
                headers={"Content-Range": "bytes 0-1023/52428800", "Content-Type": "video/mp4"},
                iter_content=lambda chunk_size=1024: iter([b"\x00\x00\x00\x18ftypisom"]),
                close=lambda: None,
            )
        def close(self):
            pass

    with patch.dict(sys.modules, {"requests": SimpleNamespace(Session=lambda: _RangeMp4Sess())}):
        info_range = download_manager._probe_download_size("https://cdn.example/clip.mp4", is_hls=False)
    assert info_range["size_bytes"] == 52428800
    assert info_range["estimated"] is False

    # 3. Disguised HLS behind .mp4 -> detected_hls=True + estimated size
    master_m3u8 = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\n720p.m3u8\n"
    media_m3u8 = "#EXTM3U\n#EXTINF:10.0,\nseg0.ts\n#EXTINF:10.0,\nseg1.ts\n#EXT-X-ENDLIST\n"

    class _DisguisedHlsSess:
        def __init__(self):
            self.cookies = SimpleNamespace(set=lambda *a, **kw: None)
        def head(self, url, **kw):
            return SimpleNamespace(status_code=200, url=url, headers={"Content-Type": "application/vnd.apple.mpegurl"})
        def get(self, url, **kw):
            if "720p.m3u8" in url:
                return SimpleNamespace(status_code=200, url=url, text=media_m3u8, headers={})
            return SimpleNamespace(status_code=200, url=url, text=master_m3u8, headers={})
        def close(self):
            pass

    with patch.dict(sys.modules, {"requests": SimpleNamespace(Session=lambda: _DisguisedHlsSess())}):
        info_hls = download_manager._probe_download_size("https://cdn.example/video.mp4", is_hls=False)
    assert info_hls["detected_hls"] is True
    assert info_hls["estimated"] is True
    assert info_hls["size_bytes"] == int(20.0 * 2000000 / 8.0)

    # 4. xtremestream local_hls_spec estimation
    xs_info = download_manager._probe_download_size(
        "https://xs.example/e/1",
        is_hls=True,
        local_hls_spec={"kind": "xtremestream", "manifest": {"720": {"durs": [10, 10, 10], "bw": 1600000}}},
    )
    assert xs_info["estimated"] is True
    assert xs_info["size_bytes"] == int(30.0 * 1600000 / 8.0)

    # 5. enqueue_download confirmation dialog (cancel, confirm, and disabled)
    with tempfile.TemporaryDirectory() as tmp_dir:
        site = SimpleNamespace(name="testsite", resolve_recording_stream=lambda u: {"url": "https://cdn.example/v.mp4", "headers": {}, "extension": "mp4"})
        saved_jobs = []
        yesno_calls = []

        class _FakeDialog:
            def __init__(self, answer):
                self._answer = answer
            def yesno(self, heading, message, **kw):
                yesno_calls.append((heading, message))
                return self._answer
            def notification(self, *a, **kw):
                pass

        with patch.object(download_manager, "ensure_download_folder", return_value=tmp_dir), \
             patch.object(download_manager, "_probe_download_size", return_value={"size_bytes": 10485760, "estimated": False, "detected_hls": False, "final_url": None}) as probe_mock, \
             patch.object(download_manager, "save_job", side_effect=lambda j: saved_jobs.append(j)), \
             patch.object(download_manager, "start_next_download"):
            with patch.object(download_manager, "_setting", side_effect=lambda k, d="": "true" if k == "download_confirm_before_start" else d), \
                 patch.object(download_manager.xbmcgui, "Dialog", return_value=_FakeDialog(False)):
                assert download_manager.enqueue_download(site, "https://test.example/v/1", title="Test") is False
                assert len(saved_jobs) == 0
                assert len(yesno_calls) == 1 and "10.0 MB" in yesno_calls[0][1]

            with patch.object(download_manager, "_setting", side_effect=lambda k, d="": "true" if k == "download_confirm_before_start" else d), \
                 patch.object(download_manager.xbmcgui, "Dialog", return_value=_FakeDialog(True)):
                assert download_manager.enqueue_download(site, "https://test.example/v/1", title="Test") is True
                assert len(saved_jobs) == 1 and saved_jobs[0]["total"] == 10485760

            probe_mock.reset_mock()
            yesno_calls.clear()
            with patch.object(download_manager, "_setting", side_effect=lambda k, d="": "false" if k == "download_confirm_before_start" else d), \
                 patch.object(download_manager.xbmcgui, "Dialog", return_value=_FakeDialog(False)):
                assert download_manager.enqueue_download(site, "https://test.example/v/1", title="Test2") is True
                assert probe_mock.call_count == 0
                assert len(yesno_calls) == 0
                assert len(saved_jobs) == 2 and saved_jobs[1]["total"] == 0


if __name__ == "__main__":
    test_catalog_download_support()
    test_stream_capture_direct_pipe_and_isa_and_dash()
    test_stream_capture_proxies_and_core_relay_and_errors()
    test_thread_isolation()
    test_explicit_overrides()
    test_immutable_cpp_dialog_and_cookie_redirect()
    test_hardening_fixes()
    test_pre_download_size_probe_and_confirmation()
    print("Universal download support & stream_capture tests passed")
