# -*- coding: utf-8 -*-
import contextlib
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

try:
    from http.server import ThreadingHTTPServer
except ImportError:
    import socketserver

    class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
        daemon_threads = True

import requests

from resources.lib.resolvers import resolver_utils

_ACTIVE_PROXIES = []
_ACTIVE_LOCK = threading.Lock()
_MAX_ACTIVE_PROXIES = 6


@contextlib.contextmanager
def core_bypass():
    try:
        from resources.lib.core_transport import bypass
    except Exception:
        yield
        return
    with bypass():
        yield


def register_local_proxy(local_url, controller):
    if not local_url or controller is None:
        return
    with _ACTIVE_LOCK:
        _ACTIVE_PROXIES[:] = [
            (u, c) for (u, c) in _ACTIVE_PROXIES
            if c is not controller and not getattr(c, "_stopped", False)
        ]
        _ACTIVE_PROXIES.append((local_url, controller))
        while len(_ACTIVE_PROXIES) > _MAX_ACTIVE_PROXIES:
            _, old = _ACTIVE_PROXIES.pop(0)
            if old is not controller:
                try:
                    old.stop()
                except Exception:
                    pass


def attach_playback_guard(stream_url):
    base_url = (stream_url or "").split("|", 1)[0].strip()
    if not base_url:
        return False
    with _ACTIVE_LOCK:
        target = next(
            (c for (u, c) in _ACTIVE_PROXIES if u == base_url and not getattr(c, "_stopped", False)),
            None,
        )
    if target is None:
        return False
    try:
        import xbmc
        from resources.lib.proxy_utils import PlaybackGuard
        if hasattr(target, "idle_timeout"):
            target.idle_timeout = 3600
        PlaybackGuard(xbmc.Player(), xbmc.Monitor(), base_url, target, idle_timeout=60 * 60).start()
        return True
    except Exception:
        return False


def stop_all_local_proxies():
    with _ACTIVE_LOCK:
        items = list(_ACTIVE_PROXIES)
        _ACTIVE_PROXIES.clear()
    for _, ctrl in items:
        try:
            ctrl.stop()
        except Exception:
            pass


def unwrap_local_proxy(local_url, stop=True):
    """Resolve a registered local proxy URL to a worker-safe download spec."""
    base_url = (local_url or "").split("|", 1)[0].strip()
    if not base_url:
        return None
    ctrl = None
    with _ACTIVE_LOCK:
        for idx, (u, candidate) in enumerate(_ACTIVE_PROXIES):
            if u == base_url:
                ctrl = candidate
                if stop:
                    _ACTIVE_PROXIES.pop(idx)
                break
    if ctrl is None:
        return None
    spec = None
    if hasattr(ctrl, "to_download_spec"):
        try:
            spec = ctrl.to_download_spec()
        except Exception:
            spec = None
    if stop:
        try:
            ctrl.stop()
        except Exception:
            pass
    return spec


def start_proxy_from_spec(spec):
    """Start a fresh local HLS proxy in the download worker from a saved spec."""
    kind = (spec or {}).get("kind")
    if kind == "local_hls":
        server = LocalHlsProxyServer(
            master_url=spec.get("master_url", ""),
            static_playlist=spec.get("static_playlist", ""),
            base_url=spec.get("base_url", ""),
            headers=spec.get("headers") or {},
            idle_timeout=3600,
        )
        return server, server.start()
    if kind == "xtremestream":
        import base64
        from resources.lib.resolvers.xtremestream_resolver import _XtremestreamHlsServer

        server = _XtremestreamHlsServer(
            video_id=spec["video_id"],
            host=spec["host"],
            vt=spec["vt"],
            iframe_url=spec.get("iframe_url", ""),
            user_agent=spec.get("user_agent", ""),
            manifest=spec.get("manifest") or {},
            aes_key=base64.b64decode(spec["aes_key_b64"]),
            idle_timeout=3600,
        )
        return server, server.start()
    raise ValueError("Unsupported local_hls_spec kind: {}".format(kind))


def strip_png_prefix(data):
    if not data or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data
    pos = 8
    trimmed = data
    while pos + 12 <= len(data):
        chunk_size = int.from_bytes(data[pos:pos + 4], "big")
        chunk_type = data[pos + 4:pos + 8]
        pos += chunk_size + 12
        if chunk_type == b"IEND":
            trimmed = data[pos:]
            break
    limit = min(4096, max(0, len(trimmed) - 189))
    for offset in range(limit + 1):
        if trimmed[offset] == 0x47 and trimmed[offset + 188] == 0x47:
            return trimmed[offset:]
    return trimmed


class LocalHlsProxyServer:
    def __init__(self, master_url="", static_playlist="", base_url="", headers=None, idle_timeout=180):
        self.master_url = master_url or ""
        self.static_playlist = static_playlist or ""
        self.base_url = base_url or master_url or ""
        self.headers = dict(headers or {})
        self.headers.setdefault("User-Agent", resolver_utils.get_ua())
        self.idle_timeout = idle_timeout
        self._thread_local = threading.local()
        self._lock = threading.Lock()
        self._url_to_id = {}
        self._id_to_url = {}
        self._next_id = 1
        self.last_access = time.monotonic()
        self._stopped = False
        self._stop_event = threading.Event()
        self.httpd = None
        self.port = 0
        self.local_url = ""

    def _session(self):
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            self._thread_local.session = sess
        return sess

    def is_active(self, idle_seconds=15.0):
        return (not self._stopped) and (time.monotonic() - self.last_access) < idle_seconds

    def to_download_spec(self):
        if self.master_url and not self.static_playlist:
            return {
                "url": self.master_url,
                "headers": dict(self.headers),
                "extension": "m3u8",
                "hls_proxy": True,
            }
        return {
            "url": self.base_url or "https://local-hls.invalid/master.m3u8",
            "headers": dict(self.headers),
            "extension": "m3u8",
            "local_hls_spec": {
                "kind": "local_hls",
                "master_url": self.master_url,
                "static_playlist": self.static_playlist,
                "base_url": self.base_url,
                "headers": dict(self.headers),
            },
        }

    def _register_url(self, upstream_url):
        with self._lock:
            existing = self._url_to_id.get(upstream_url)
            if existing is not None:
                return existing
            uid = self._next_id
            self._next_id += 1
            self._url_to_id[upstream_url] = uid
            self._id_to_url[uid] = upstream_url
            return uid

    def _lookup_url(self, uid):
        with self._lock:
            return self._id_to_url.get(uid)

    def _rewrite_playlist(self, playlist_text, base_url):
        lines = []
        previous_tag = ""
        for raw_line in (playlist_text or "").splitlines():
            sline = raw_line.strip()
            if not sline:
                lines.append(raw_line)
                continue
            if sline.startswith("#"):
                if sline.startswith(("#EXT-X-MEDIA", "#EXT-X-MAP", "#EXT-X-KEY", "#EXT-X-I-FRAME-STREAM-INF")):
                    is_pl = sline.startswith(("#EXT-X-MEDIA", "#EXT-X-I-FRAME-STREAM-INF"))
                    is_key = sline.startswith("#EXT-X-KEY")
                    is_map = sline.startswith("#EXT-X-MAP")

                    def _replace_uri(match):
                        abs_uri = urllib.parse.urljoin(base_url, match.group(1))
                        uid = self._register_url(abs_uri)
                        if is_pl:
                            target = "http://127.0.0.1:{}/pl/{}.m3u8".format(self.port, uid)
                        elif is_key:
                            target = "http://127.0.0.1:{}/key/{}".format(self.port, uid)
                        elif is_map:
                            target = "http://127.0.0.1:{}/seg/{}.m4s".format(self.port, uid)
                        else:
                            target = "http://127.0.0.1:{}/seg/{}.ts".format(self.port, uid)
                        return 'URI="{}"'.format(target)

                    sline = re.sub(r'URI="([^"]+)"', _replace_uri, sline)
                lines.append(sline)
                previous_tag = sline
                continue

            abs_url = urllib.parse.urljoin(base_url, sline)
            uid = self._register_url(abs_url)
            is_variant = previous_tag.startswith("#EXT-X-STREAM-INF")
            url_path = urllib.parse.urlparse(abs_url).path.lower()
            if is_variant or url_path.endswith(".m3u8"):
                lines.append("http://127.0.0.1:{}/pl/{}.m3u8".format(self.port, uid))
            else:
                lines.append("http://127.0.0.1:{}/seg/{}.ts".format(self.port, uid))
            previous_tag = sline
        return ("\n".join(lines) + "\n").encode("utf-8")

    def start(self):
        controller = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "AHLocalHLS/1.0"

            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                controller._handle(self, head_only=False)

            def do_HEAD(self):
                controller._handle(self, head_only=True)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_port
        self.local_url = "http://127.0.0.1:{}/master.m3u8".format(self.port)
        threading.Thread(target=self.httpd.serve_forever, name="AHLocalHLS", daemon=True).start()
        threading.Thread(target=self._watchdog, name="AHLocalHLSWatchdog", daemon=True).start()
        register_local_proxy(self.local_url, self)
        return self.local_url

    def _watchdog(self):
        while not self._stopped:
            if self._stop_event.wait(10):
                break
            if time.monotonic() - self.last_access > self.idle_timeout:
                self.stop()
                break

    def stop(self):
        if self._stopped:
            return
        self._stopped = True
        self._stop_event.set()
        try:
            if self.httpd:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:
            pass

    def _fetch(self, url):
        with core_bypass():
            return self._session().get(url, headers=self.headers, timeout=20, verify=True)

    def _send_bytes(self, handler, content_type, body, head_only=False):
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        if not head_only:
            handler.wfile.write(body)

    def _handle(self, handler, head_only=False):
        with core_bypass():
            self.last_access = time.monotonic()
            path = urllib.parse.urlparse(handler.path).path

            if path == "/master.m3u8":
                if self.static_playlist:
                    body = self._rewrite_playlist(self.static_playlist, self.base_url)
                    self._send_bytes(handler, "application/vnd.apple.mpegurl", body, head_only=head_only)
                    return
                try:
                    resp = self._fetch(self.master_url)
                    if resp.status_code != 200:
                        handler.send_error(502, "Master fetch failed")
                        return
                    body = self._rewrite_playlist(resp.text, getattr(resp, "url", None) or self.master_url)
                    self._send_bytes(handler, "application/vnd.apple.mpegurl", body, head_only=head_only)
                except Exception:
                    handler.send_error(502, "Master fetch failed")
                return

            m_pl = re.match(r"^/pl/(\d+)\.m3u8$", path)
            if m_pl:
                upstream = self._lookup_url(int(m_pl.group(1)))
                if not upstream:
                    handler.send_error(404, "Playlist not found")
                    return
                try:
                    resp = self._fetch(upstream)
                    if resp.status_code != 200:
                        handler.send_error(502, "Playlist fetch failed")
                        return
                    body = self._rewrite_playlist(resp.text, getattr(resp, "url", None) or upstream)
                    self._send_bytes(handler, "application/vnd.apple.mpegurl", body, head_only=head_only)
                except Exception:
                    handler.send_error(502, "Playlist fetch failed")
                return

            m_key = re.match(r"^/key/(\d+)$", path)
            if m_key:
                upstream = self._lookup_url(int(m_key.group(1)))
                if not upstream:
                    handler.send_error(404, "Key not found")
                    return
                try:
                    resp = self._fetch(upstream)
                    if resp.status_code != 200:
                        handler.send_error(502, "Key fetch failed")
                        return
                    self._send_bytes(handler, "application/octet-stream", resp.content, head_only=head_only)
                except Exception:
                    handler.send_error(502, "Key fetch failed")
                return

            m_seg = re.match(r"^/seg/(\d+)\.(ts|m4s)$", path)
            if m_seg:
                ext = m_seg.group(2)
                ctype = "video/mp2t" if ext == "ts" else "video/mp4"
                if head_only:
                    handler.send_response(200)
                    handler.send_header("Content-Type", ctype)
                    handler.send_header("Cache-Control", "no-store")
                    handler.end_headers()
                    return
                upstream = self._lookup_url(int(m_seg.group(1)))
                if not upstream:
                    handler.send_error(404, "Segment not found")
                    return
                try:
                    resp = self._fetch(upstream)
                    if resp.status_code != 200 or not resp.content:
                        handler.send_error(502, "Segment fetch failed")
                        return
                    data = strip_png_prefix(resp.content) if ext == "ts" else resp.content
                    self._send_bytes(handler, ctype, data, head_only=False)
                except Exception:
                    handler.send_error(502, "Segment fetch failed")
                return

            handler.send_error(404, "Not found")
