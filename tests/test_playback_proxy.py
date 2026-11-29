"""A delayed seek must use the current response's byte range."""

import http.client
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools" / "headless" / "kodi_stubs"), str(ROOT / "plugin.video.adulthideout")]

from resources.lib.proxy_utils import _HTTPServer, _ProxyHandler


def seek(fail):
    def upstream_get(**kwargs):
        time.sleep(0.05)
        if fail:
            raise TimeoutError("test CDN timeout")
        return Mock(status_code=206, headers={"Content-Length": "2", "Content-Range": "bytes 24-25/128"},
                    iter_content=Mock(return_value=iter((b"AB",))))

    class Handler(_ProxyHandler):
        upstream = SimpleNamespace(
            url="https://publisher.example/video.mp4", total_size=12, fast_wait=0.001,
            make_get=upstream_get, session=SimpleNamespace(headers={}),
        )

    with _HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        try:
            connection.request("GET", "/video", headers={"Range": "bytes=24-25"})
            with connection.getresponse() as response:
                return response.status, response.getheader("Content-Range"), response.read()
        finally:
            connection.close()
            server.shutdown()
            worker.join(timeout=3)


def test_delayed_seek():
    assert seek(False) == (206, "bytes 24-25/128", b"AB")
    status, content_range, _ = seek(True)
    assert status == 502 and content_range is None


if __name__ == "__main__":
    test_delayed_seek()
    print("Delayed seek uses the upstream byte range and reports failures")
