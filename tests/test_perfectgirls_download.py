"""Tests for PerfectGirls download support (HLS master redirect vs direct MP4)."""

import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools" / "headless" / "kodi_stubs"), str(ROOT / "plugin.video.adulthideout")]

from resources.lib import download_manager
from resources.websites import perfectgirls as pg_mod
from resources.websites.perfectgirls import PerfectGirls


def test_site_supports_download():
    assert download_manager.site_supports_download("perfectgirls") is True


def test_resolve_recording_stream_hls_master():
    page_html = (
        '<video>'
        '<source src="https://www.perfectgirls.xxx/get_file/13/abc/816000/816754/816754_360p.mp4/" title="360p">'
        '<source src="https://www.perfectgirls.xxx/get_file/13/def/816000/816754/816754_720p.mp4/" title="720p">'
        '</video>'
    )
    master_m3u8 = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=458021,RESOLUTION=640x360\n"
        "https://cdn.example/816754_360p.mp4/index-v1-a1.m3u8?sign=360\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=1244681,RESOLUTION=1280x720\n"
        "https://cdn.example/816754_720p.mp4/index-v1-a1.m3u8?sign=720\n"
    ).encode("utf-8")

    class FakeResp:
        def __init__(self, url, text="", headers=None, chunks=None):
            self.url = url
            self.text = text
            self.headers = headers or {}
            self._chunks = chunks or []

        def iter_content(self, chunk_size=65536):
            for c in self._chunks:
                yield c

        def close(self):
            pass

    class FakeScraper:
        headers = {"User-Agent": "TestChromeUA"}

        def get(self, url, headers=None, timeout=10, stream=False, allow_redirects=True):
            if "/video/816754/" in url:
                return FakeResp(url, text=page_html)
            return FakeResp(
                "https://cdn.example/hls/master.m3u8",
                headers={"Content-Type": "application/vnd.apple.mpegurl"},
                chunks=[master_m3u8[:40], master_m3u8[40:]],
            )

    orig_create = pg_mod.cloudscraper.create_scraper
    pg_mod.cloudscraper.create_scraper = lambda **kw: FakeScraper()
    try:
        addon = SimpleNamespace(
            getSetting=lambda *a: "0",
            getAddonInfo=lambda k: str(ROOT / "plugin.video.adulthideout"),
        )
        site = PerfectGirls(1, addon=addon)
        res = site.resolve_recording_stream("https://www.perfectgirls.xxx/video/816754/")
        assert res == {
            "url": "https://cdn.example/816754_720p.mp4/index-v1-a1.m3u8?sign=720",
            "headers": {"User-Agent": "TestChromeUA", "Referer": "https://www.perfectgirls.xxx/video/816754/"},
            "extension": "m3u8",
        }
    finally:
        pg_mod.cloudscraper.create_scraper = orig_create


def test_resolve_recording_stream_direct_mp4():
    page_html = '<source src="//www.perfectgirls.xxx/get_file/13/xyz/video_720p.mp4/" title="720p">'

    class FakeResp:
        def __init__(self, url, text="", headers=None, chunks=None):
            self.url = url
            self.text = text
            self.headers = headers or {}
            self._chunks = chunks or []

        def iter_content(self, chunk_size=65536):
            for c in self._chunks:
                yield c

        def close(self):
            pass

    class FakeScraper:
        headers = {"User-Agent": "TestChromeUA"}

        def get(self, url, headers=None, timeout=10, stream=False, allow_redirects=True):
            if "/video/999/" in url:
                return FakeResp(url, text=page_html)
            return FakeResp(
                "https://cdn.example/media/video_720p.mp4",
                headers={"Content-Type": "video/mp4"},
                chunks=[b"\x00\x00\x00\x20ftypmp42"],
            )

    orig_create = pg_mod.cloudscraper.create_scraper
    pg_mod.cloudscraper.create_scraper = lambda **kw: FakeScraper()
    try:
        addon = SimpleNamespace(
            getSetting=lambda *a: "0",
            getAddonInfo=lambda k: str(ROOT / "plugin.video.adulthideout"),
        )
        site = PerfectGirls(1, addon=addon)
        res = site.resolve_recording_stream("https://www.perfectgirls.xxx/video/999/")
        assert res == {
            "url": "https://cdn.example/media/video_720p.mp4",
            "headers": {"User-Agent": "TestChromeUA", "Referer": "https://www.perfectgirls.xxx/video/999/"},
            "extension": "mp4",
        }
    finally:
        pg_mod.cloudscraper.create_scraper = orig_create


if __name__ == "__main__":
    test_site_supports_download()
    test_resolve_recording_stream_hls_master()
    test_resolve_recording_stream_direct_mp4()
    print("PerfectGirls download tests passed")
