"""Tests for PornHoarder HLS proxy activity/bypass and persistent CAPTCHA cookies."""

import http.client
import json
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools" / "headless" / "kodi_stubs"), str(ROOT / "plugin.video.adulthideout")]

from resources.lib import core_transport
from resources.websites.pornhoarder import PornhoarderWebsite, _PornHoarderHlsProxy


def test_hls_proxy_activity_and_core_bypass():
    observed_bypass = []

    class FakeSession:
        def get(self, url, headers=None, timeout=30, allow_redirects=True):
            observed_bypass.append(
                (url, getattr(threading.current_thread(), core_transport._BYPASS_ATTR, False))
            )
            if url.endswith("master.m3u8"):
                return SimpleNamespace(
                    status_code=200,
                    url=url,
                    headers={"Content-Type": "application/vnd.apple.mpegurl"},
                    content=b"#EXTM3U\n#EXTINF:6.0,\nhttps://cdn.example/seg/chunk01\n",
                )
            time.sleep(0.25)
            return SimpleNamespace(
                status_code=200,
                url=url,
                headers={"Content-Type": "video/mp2t", "Content-Length": "4"},
                content=b"TSOK",
            )

    proxy = _PornHoarderHlsProxy(
        FakeSession(),
        "https://cdn.example/hls/master.m3u8",
        {"User-Agent": "TestUA"},
    )
    local_url = proxy.start()
    try:
        assert proxy.is_active(0.5) is True

        parsed = urllib.parse.urlparse(local_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=3)
        try:
            conn.request("GET", "{}?{}".format(parsed.path, parsed.query))
            with conn.getresponse() as resp:
                assert resp.status == 200
                playlist = resp.read().decode("utf-8")
        finally:
            conn.close()

        proxied_seg_lines = [line for line in playlist.splitlines() if line.startswith("http://127.0.0.1:")]
        assert len(proxied_seg_lines) == 1
        seg_parsed = urllib.parse.urlparse(proxied_seg_lines[0])

        result = {}

        def fetch_segment():
            c = http.client.HTTPConnection(seg_parsed.hostname, seg_parsed.port, timeout=3)
            try:
                c.request("GET", "{}?{}".format(seg_parsed.path, seg_parsed.query))
                with c.getresponse() as resp:
                    result["status"] = resp.status
                    result["body"] = resp.read()
            finally:
                c.close()

        t = threading.Thread(target=fetch_segment, daemon=True)
        t.start()
        time.sleep(0.10)
        assert proxy.is_active(0.05) is True
        t.join(timeout=3)
        assert result == {"status": 200, "body": b"TSOK"}

        assert observed_bypass == [
            ("https://cdn.example/hls/master.m3u8", True),
            ("https://cdn.example/seg/chunk01", True),
        ]

        time.sleep(0.08)
        assert proxy.is_active(0.05) is False
    finally:
        proxy.stop()

    assert proxy.is_active(15.0) is False


def test_pornhoarder_cookie_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        now = time.time()

        class TestWebsite(PornhoarderWebsite):
            def _profile_path(self):
                return tmpdir

        fake_addon = SimpleNamespace(
            getSetting=lambda *a: "0",
            getAddonInfo=lambda key: tmpdir if key == "profile" else str(ROOT / "plugin.video.adulthideout"),
        )
        site = TestWebsite(addon_handle=1, addon=fake_addon)
        site.session.cookies.set("ph_sess", "abc123", domain="pornhoarder.net", path="/")
        site.session.cookies.set("ph_tv", "xyz789", domain=".pornhoarder.tv", path="/", expires=now + 3600)
        site.session.cookies.set("ph_old", "expired", domain="pornhoarder.net", path="/", expires=now - 10)
        site.session.cookies.set("other", "skipme", domain="lplaygo.com", path="/")
        site._save_cookies()

        site2 = TestWebsite(addon_handle=1, addon=fake_addon)
        loaded = {(c.name, c.domain): c.value for c in site2.session.cookies}
        assert loaded == {
            ("ph_sess", "pornhoarder.net"): "abc123",
            ("ph_tv", ".pornhoarder.tv"): "xyz789",
        }

        # Stale session cookies (> COOKIE_MAX_AGE) must be ignored while valid persistent cookies remain.
        cookie_path = Path(tmpdir) / "pornhoarder_cookies.json"
        payload = json.loads(cookie_path.read_text(encoding="utf-8"))
        payload["saved_at"] = now - (PornhoarderWebsite.COOKIE_MAX_AGE + 60)
        cookie_path.write_text(json.dumps(payload), encoding="utf-8")

        site3 = TestWebsite(addon_handle=1, addon=fake_addon)
        loaded_stale = {(c.name, c.domain): c.value for c in site3.session.cookies}
        assert loaded_stale == {
            ("ph_tv", ".pornhoarder.tv"): "xyz789",
        }


if __name__ == "__main__":
    test_hls_proxy_activity_and_core_bypass()
    test_pornhoarder_cookie_persistence()
    print("PornHoarder HLS proxy and cookie persistence tests passed")
