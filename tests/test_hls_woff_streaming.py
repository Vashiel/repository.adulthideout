"""Tests for HlsProxyController .woff2 TS streaming and lulustream_resolver /e/ fallback."""

import http.client
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools" / "headless" / "kodi_stubs"), str(ROOT / "plugin.video.adulthideout")]

from resources.lib import thumb_proxy
from resources.lib.proxy_utils import HlsProxyController
from resources.lib.resolvers import lulustream_resolver


def _ts_chunk(size=377):
    buf = bytearray(b"\x00" * size)
    buf[0] = 0x47
    buf[188] = 0x47
    buf[376] = 0x47
    return bytes(buf)


def test_hls_woff2_ts_streaming_and_206_normalization():
    orig_healthy = thumb_proxy.is_core_healthy
    thumb_proxy.is_core_healthy = lambda: True

    chunk1 = _ts_chunk(512)
    chunk2 = b"\x47" * 256

    class FakeResponse:
        def __init__(self, status_code, headers, content=b"", chunks=None):
            self.status_code = status_code
            self.headers = headers
            self.content = content
            self._chunks = chunks or []

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError("HTTP {}".format(self.status_code))

        def iter_content(self, chunk_size=32768):
            for idx, item in enumerate(self._chunks):
                if idx > 0:
                    time.sleep(0.4)
                yield item

        def close(self):
            pass

    class FakeSession:
        def get(self, url, headers=None, timeout=10, stream=False):
            if "master.m3u8" in url:
                body = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1920x1080\nindex_1920x1080.m3u8\n"
                return FakeResponse(200, {"Content-Type": "application/vnd.apple.mpegurl"}, content=body)
            if "index_1920x1080.m3u8" in url:
                body = b"#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:10.0,\nseg_000.woff2\n#EXT-X-ENDLIST\n"
                return FakeResponse(200, {"Content-Type": "application/vnd.apple.mpegurl"}, content=body)
            if "seg_000.woff2" in url:
                return FakeResponse(
                    206,
                    {"Content-Type": "font/woff2", "Content-Length": str(len(chunk1) + len(chunk2))},
                    chunks=[chunk1, chunk2],
                )
            raise AssertionError("Unexpected URL: {}".format(url))

    ctrl = HlsProxyController(
        "https://cdn.example/hls/master.m3u8?token=abc",
        headers={"User-Agent": "TestUA", "Referer": "https://vidara.so/"},
        session=FakeSession(),
    )
    try:
        local_url = ctrl.start()
        assert ctrl.httpd is not None, "Must not delegate .woff2 variant to Core"
        assert ctrl.woff_is_ts is True

        parsed = urllib.parse.urlparse(local_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=3)
        try:
            conn.request("GET", parsed.path)
            with conn.getresponse() as resp:
                assert resp.status == 200
                playlist = resp.read().decode("utf-8")
        finally:
            conn.close()

        seg_lines = [l for l in playlist.splitlines() if l.startswith("http://127.0.0.1:")]
        assert len(seg_lines) == 1
        assert "/resource.ts?" in seg_lines[0] and "&ext=.ts" in seg_lines[0]

        seg_parsed = urllib.parse.urlparse(seg_lines[0])
        t0 = time.time()
        conn = http.client.HTTPConnection(seg_parsed.hostname, seg_parsed.port, timeout=3)
        try:
            conn.request("GET", "{}?{}".format(seg_parsed.path, seg_parsed.query))
            with conn.getresponse() as resp:
                assert resp.status == 200, "Unsolicited upstream 206 must be normalized to 200"
                assert resp.getheader("Content-Type") == "video/mp2t"
                first = resp.read(len(chunk1))
                first_elapsed = time.time() - t0
                assert first == chunk1
                assert first_elapsed < 0.25, "First chunk took {}s (buffered?)".format(first_elapsed)
                assert ctrl.is_active(0.05) is True
                rest = resp.read()
                assert rest == chunk2
        finally:
            conn.close()
    finally:
        ctrl.stop()
        thumb_proxy.is_core_healthy = orig_healthy

    assert ctrl.is_active(15.0) is False


def test_hls_woff2_fmp4_with_ext_x_map():
    orig_healthy = thumb_proxy.is_core_healthy
    thumb_proxy.is_core_healthy = lambda: True

    class FakeResponse:
        def __init__(self, content):
            self.status_code = 200
            self.headers = {"Content-Type": "application/vnd.apple.mpegurl"}
            self.content = content

        def raise_for_status(self):
            pass

    class FakeSession:
        def get(self, url, headers=None, timeout=10, stream=False):
            return FakeResponse(
                b'#EXTM3U\n#EXT-X-MAP:URI="init.woff2"\n#EXTINF:6.0,\nseg_000.woff2\n#EXT-X-ENDLIST\n'
            )

    ctrl = HlsProxyController(
        "https://cdn.example/hls/fmp4.m3u8",
        headers={"User-Agent": "TestUA"},
        session=FakeSession(),
    )
    try:
        local_url = ctrl.start()
        assert ctrl.httpd is not None
        assert ctrl.woff_is_ts is False
        parsed = urllib.parse.urlparse(local_url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=3)
        try:
            conn.request("GET", parsed.path)
            with conn.getresponse() as resp:
                playlist = resp.read().decode("utf-8")
        finally:
            conn.close()
        assert "/resource.m4s?" in playlist
    finally:
        ctrl.stop()
        thumb_proxy.is_core_healthy = orig_healthy


def test_lulustream_embed_fallback():
    calls = []

    class FakeResp:
        def __init__(self, status_code, text):
            self.status_code = status_code
            self.text = text

    class FakeSession:
        def get(self, url, headers=None, timeout=15):
            calls.append(url)
            if "/e/" in url:
                return FakeResp(200, '<script>var x="https://cdn.tnmr.org/hls2/abc/master.m3u8";</script>')
            return FakeResp(200, "<html><title>Watch page without stream</title></html>")

    orig_session = lulustream_resolver.requests.Session
    lulustream_resolver.requests.Session = FakeSession
    try:
        stream_url, out_headers = lulustream_resolver.resolve(
            "https://lulustream.com/abc123",
            "https://sxyprn.net/post/123",
            {"User-Agent": "TestUA"},
        )
        assert stream_url == "https://cdn.tnmr.org/hls2/abc/master.m3u8"
        assert calls == ["https://lulustream.com/abc123", "https://lulustream.com/e/abc123"]
        assert out_headers["Origin"] == "https://lulustream.com"
    finally:
        lulustream_resolver.requests.Session = orig_session


if __name__ == "__main__":
    test_hls_woff2_ts_streaming_and_206_normalization()
    test_hls_woff2_fmp4_with_ext_x_map()
    test_lulustream_embed_fallback()
    print("HLS .woff2 TS streaming and lulustream /e/ fallback tests passed")
