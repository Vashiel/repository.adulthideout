"""Run: python tests/test_direct_relay.py

Plain video addresses must reach Kodi through the local relay; everything else stays as the site gave it.
"""
import os, sys, tempfile, threading, types, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch

PLUGIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin.video.adulthideout")
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = sys.modules["xbmc"].LOGERROR = sys.modules["xbmc"].LOGDEBUG = 0
addon = MagicMock()
addon.getAddonInfo.side_effect = lambda key: PLUGIN if key == "path" else tempfile.gettempdir()
sys.modules["xbmcaddon"].Addon = lambda *a, **k: addon
sys.path.insert(0, PLUGIN)
from resources.lib import direct_relay

VIDEO = bytes(range(256)) * 8192  # 2 MB
seen = []


class Site(BaseHTTPRequestHandler):
    """Like heavyfetish: /get_file redirects to the file; HEAD is refused."""
    def do_HEAD(self): self.send_error(405)
    def do_GET(self):
        seen.append((self.path, self.headers.get("Referer"), self.headers.get("User-Agent"), self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site")))
        if self.path.startswith("/get_file"):
            self.send_response(302); self.send_header("Location", "/file.mp4"); self.send_header("Content-Length", "0"); self.end_headers(); return
        body = VIDEO[:500] if self.path == "/small.mp4" else VIDEO
        if self.path == "/noranges.mp4":
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        elif self.path == "/gone.mp4":
            return self.send_error(403)
        else:
            first, _, last = self.headers["Range"][6:].partition("-"); first, last = int(first), int(last or len(body) - 1)
            self.send_response(206); self.send_header("Content-Range", "bytes %d-%d/%d" % (first, last, len(body))); body = body[first:last + 1]
            self.send_header("Content-Length", str(len(body))); self.end_headers()
        try: self.wfile.write(body)
        except OSError: pass
    def log_message(self, *args): pass


class Item:
    def __init__(self, path, **props): self.path, self.props = path, props
    def getPath(self): return self.path
    def setPath(self, path): self.path = path
    def getProperty(self, key): return self.props.get(key, "")


server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % server.server_port
handed, guards = [], []


def play(address, succeeded=True, **props):
    """What a site module does, inside the block default.py puts around play_video."""
    item = Item(address, **props)
    with direct_relay.relay_direct_videos():
        sys.modules["xbmcplugin"].setResolvedUrl(1, succeeded, listitem=item)
    return handed.pop()


original = lambda handle, succeeded, item: handed.append(item.getPath())
sys.modules["xbmcplugin"].setResolvedUrl = original
guard = lambda player, monitor, target, controller: guards.append((target, controller)) or MagicMock()
# The test site is local itself, so "is it local" only looks for the relay's own address here.
with patch.object(direct_relay, "PlaybackGuard", guard), patch.object(direct_relay, "_is_localhost_url", lambda url: "/stream" in url):
    local = play(base + "/get_file/1/a.mp4/|User-Agent=Agent%20X&Referer=https%3A%2F%2Fsite.test%2Fv%2F")
    target, controller = guards.pop()
    assert local == target and local.startswith("http://127.0.0.1:") and local.endswith("/stream"), local
    del seen[:]
    for first in (0, 1500000, 700000):  # start, forward, back
        with urllib.request.urlopen(urllib.request.Request(local, headers={"Range": "bytes=%d-" % first}), timeout=10) as answer:
            assert answer.status == 206 and answer.headers["Content-Range"] == "bytes %d-%d/%d" % (first, len(VIDEO) - 1, len(VIDEO)), answer.headers
            assert answer.read(1000) == VIDEO[first:first + 1000], first
    assert {s[1:] for s in seen} == {("https://site.test/v/", "Agent X", None, "same-origin")}, seen  # nothing that looks like a foreign site
    controller.stop()
    for address, props in ((base + "/live.m3u8|Referer=x", {}), (base + "/file.mp4", {"inputstream": "inputstream.adaptive"}), ("http://127.0.0.1:1/stream", {}),
                           ("plugin://other/", {}), (base + "/small.mp4", {}), (base + "/noranges.mp4", {}), (base + "/gone.mp4|Referer=x", {}), ("", {})):
        assert play(address, **props) == address and not guards, address
    assert play(base + "/file.mp4", succeeded=False) == base + "/file.mp4" and not guards
    with patch.object(direct_relay, "ProxyController", side_effect=OSError("no port")):
        assert play(base + "/file.mp4|Referer=x") == base + "/file.mp4|Referer=x"  # a broken relay must not stop the video
assert sys.modules["xbmcplugin"].setResolvedUrl is original
print("direct relay ok")
