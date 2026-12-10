# -*- coding: utf-8 -*-
import contextlib
import hashlib
import json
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

_ACTIVE_SERVERS = []
_ACTIVE_LOCK = threading.Lock()
_MAX_ACTIVE_SERVERS = 4


@contextlib.contextmanager
def _core_bypass():
    try:
        from resources.lib.core_transport import bypass
    except Exception:
        yield
        return
    with bypass():
        yield


class _XtremestreamHlsServer:
    def __init__(self, video_id, host, vt, iframe_url, user_agent, manifest, aes_key, idle_timeout=180):
        self.video_id = video_id
        self.host = host.rstrip("/")
        self.vt = vt
        self.iframe_url = iframe_url
        self.user_agent = user_agent or resolver_utils.get_ua()
        self.manifest = manifest or {}
        self.aes_key = aes_key
        self.idle_timeout = idle_timeout
        self.cdn_hosts = [str(c).strip() for c in (self.manifest.get("cdn") or []) if c]
        self.qualities = self._parse_qualities()
        self._thread_local = threading.local()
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

    def _parse_qualities(self):
        items = []
        for q_key, info in self.manifest.items():
            if q_key == "cdn" or not isinstance(info, dict):
                continue
            durs = info.get("durs") or []
            if not durs:
                continue
            try:
                score = int(re.sub(r"\D+", "", str(q_key)) or "0")
            except ValueError:
                score = 0
            items.append((score, str(q_key), info))
        items.sort(key=lambda x: x[0], reverse=True)
        return [(q_key, info) for _, q_key, info in items]

    def start(self):
        controller = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "AHXtremestreamHLS/1.0"

            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                controller._handle(self, head_only=False)

            def do_HEAD(self):
                controller._handle(self, head_only=True)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_port
        self.local_url = "http://127.0.0.1:{}/master.m3u8".format(self.port)
        threading.Thread(target=self.httpd.serve_forever, name="XtremestreamHLS", daemon=True).start()
        threading.Thread(target=self._watchdog, name="XtremestreamWatchdog", daemon=True).start()

        with _ACTIVE_LOCK:
            _ACTIVE_SERVERS.append(self)
            while len(_ACTIVE_SERVERS) > _MAX_ACTIVE_SERVERS:
                old = _ACTIVE_SERVERS.pop(0)
                if old is not self:
                    old.stop()

        try:
            from resources.lib.resolvers import local_hls_proxy
            local_hls_proxy.register_local_proxy(self.local_url, self)
        except Exception:
            pass

        return self.local_url

    def is_active(self, idle_seconds=15.0):
        return (not self._stopped) and (time.monotonic() - self.last_access) < idle_seconds

    def to_download_spec(self):
        import base64
        return {
            "url": self.iframe_url or self.host,
            "headers": {},
            "extension": "m3u8",
            "local_hls_spec": {
                "kind": "xtremestream",
                "video_id": self.video_id,
                "host": self.host,
                "vt": self.vt,
                "iframe_url": self.iframe_url,
                "user_agent": self.user_agent,
                "manifest": self.manifest,
                "aes_key_b64": base64.b64encode(self.aes_key).decode("ascii"),
            },
        }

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

    def _api_headers(self):
        return {
            "User-Agent": self.user_agent,
            "Referer": self.iframe_url,
            "Origin": self.host,
            "X-XS-P": "1",
        }

    def _fetch_segment(self, q_key, seg_idx):
        with _core_bypass():
            sess = self._session()
            for offset in range(len(self.cdn_hosts)):
                cdn_host = self.cdn_hosts[(seg_idx + offset) % len(self.cdn_hosts)]
                seg_url = "https://{}/cdn/down/{}/{}_enc/{}{}.html".format(
                    cdn_host, self.video_id, q_key, q_key, seg_idx
                )
                try:
                    resp = sess.get(
                        seg_url,
                        headers={"User-Agent": self.user_agent, "Referer": self.host + "/"},
                        timeout=15,
                    )
                    if resp.status_code == 200 and resp.content:
                        return resp.content
                except Exception:
                    continue

            # Fallback to proto_api op=sign + op=seg
            try:
                sign_url = "{}/player/proto_api.php?data={}&op=sign&vt={}&q={}&i={}".format(
                    self.host,
                    urllib.parse.quote(self.video_id),
                    urllib.parse.quote(self.vt),
                    urllib.parse.quote(q_key),
                    seg_idx,
                )
                sr = sess.get(sign_url, headers=self._api_headers(), timeout=15, verify=True)
                if sr.status_code == 200 and sr.text.strip():
                    seg_url = "{}/player/proto_api.php?data={}&op=seg&vt={}&q={}&i={}&n={}".format(
                        self.host,
                        urllib.parse.quote(self.video_id),
                        urllib.parse.quote(self.vt),
                        urllib.parse.quote(q_key),
                        seg_idx,
                        urllib.parse.quote(sr.text.strip()),
                    )
                    dr = sess.get(seg_url, headers=self._api_headers(), timeout=15, verify=True)
                    if dr.status_code == 200 and dr.content:
                        return dr.content
            except Exception:
                pass
            return b""

    def _handle(self, handler, head_only=False):
        with _core_bypass():
            self.last_access = time.monotonic()
            path = urllib.parse.urlparse(handler.path).path

            if path == "/master.m3u8":
                lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
                for q_key, info in self.qualities:
                    bw = int(info.get("bw") or 2000000)
                    res = info.get("res") or ""
                    attrs = "BANDWIDTH={}".format(bw)
                    if res:
                        attrs += ",RESOLUTION={}".format(res)
                    lines.append("#EXT-X-STREAM-INF:{}".format(attrs))
                    lines.append("http://127.0.0.1:{}/playlist/{}.m3u8".format(self.port, q_key))
                body = ("\n".join(lines) + "\n").encode("utf-8")
                handler.send_response(200)
                handler.send_header("Content-Type", "application/vnd.apple.mpegurl")
                handler.send_header("Content-Length", str(len(body)))
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
                if not head_only:
                    handler.wfile.write(body)
                return

            m_pl = re.match(r"^/playlist/([^/]+)\.m3u8$", path)
            if m_pl:
                q_key = m_pl.group(1)
                info = next((i for k, i in self.qualities if k == q_key), None)
                if not info:
                    handler.send_error(404, "Playlist not found")
                    return
                durs = info.get("durs") or []
                td = int(float(info.get("td") or 10))
                lines = [
                    "#EXTM3U",
                    "#EXT-X-VERSION:3",
                    "#EXT-X-TARGETDURATION:{}".format(max(1, td)),
                    "#EXT-X-MEDIA-SEQUENCE:0",
                    "#EXT-X-PLAYLIST-TYPE:VOD",
                    '#EXT-X-KEY:METHOD=AES-128,URI="http://127.0.0.1:{}/key"'.format(self.port),
                ]
                for idx, dur in enumerate(durs):
                    lines.append("#EXTINF:{},".format(dur))
                    lines.append("http://127.0.0.1:{}/seg/{}/{}.ts".format(self.port, q_key, idx))
                lines.append("#EXT-X-ENDLIST")
                body = ("\n".join(lines) + "\n").encode("utf-8")
                handler.send_response(200)
                handler.send_header("Content-Type", "application/vnd.apple.mpegurl")
                handler.send_header("Content-Length", str(len(body)))
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
                if not head_only:
                    handler.wfile.write(body)
                return

            if path == "/key":
                handler.send_response(200)
                handler.send_header("Content-Type", "application/octet-stream")
                handler.send_header("Content-Length", str(len(self.aes_key)))
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
                if not head_only:
                    handler.wfile.write(self.aes_key)
                return

            m_seg = re.match(r"^/seg/([^/]+)/(\d+)\.ts$", path)
            if m_seg:
                if head_only:
                    handler.send_response(200)
                    handler.send_header("Content-Type", "video/mp2t")
                    handler.send_header("Cache-Control", "no-store")
                    handler.end_headers()
                    return
                q_key, seg_idx = m_seg.group(1), int(m_seg.group(2))
                data = self._fetch_segment(q_key, seg_idx)
                if not data:
                    handler.send_error(502, "Segment fetch failed")
                    return
                handler.send_response(200)
                handler.send_header("Content-Type", "video/mp2t")
                handler.send_header("Content-Length", str(len(data)))
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
                handler.wfile.write(data)
                return

            handler.send_error(404, "Not found")


def _pick_best_variant(master_text, master_url):
    best_url = None
    best_score = -1
    lines = [line.strip() for line in (master_text or "").splitlines() if line.strip()]
    for idx, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF:") or idx + 1 >= len(lines):
            continue
        candidate = urllib.parse.urljoin(master_url, lines[idx + 1])
        q_match = re.search(r"[?&]q=(\d+)", candidate)
        score = int(q_match.group(1)) if q_match else 0
        bw_match = re.search(r"BANDWIDTH=(\d+)", line)
        if bw_match:
            score = max(score, int(bw_match.group(1)) // 1000)
        if score > best_score:
            best_score = score
            best_url = candidate
    return best_url or master_url


def resolve(iframe_url, referer="", headers=None, fetch_fn=None):
    headers = dict(headers) if headers else {}
    ua = headers.get("User-Agent") or resolver_utils.get_ua()

    iframe_html = ""
    if fetch_fn:
        try:
            iframe_html = fetch_fn(iframe_url, referer=referer) or ""
        except requests.exceptions.SSLError:
            return "", {}
        except Exception:
            iframe_html = ""
    if not iframe_html:
        try:
            resp = requests.get(
                iframe_url,
                headers={"User-Agent": ua, "Referer": referer or iframe_url},
                timeout=20,
                verify=True,
            )
            if resp.status_code == 200:
                iframe_html = resp.text
        except requests.exceptions.SSLError:
            return "", {}
        except Exception:
            iframe_html = ""
    if not iframe_html:
        iframe_html = resolver_utils.http_get(iframe_url, headers={"User-Agent": ua, "Referer": referer or iframe_url})
    if not iframe_html:
        return "", {}

    parsed = urllib.parse.urlsplit(iframe_url)
    host = "{}://{}".format(parsed.scheme or "https", parsed.netloc)

    # Path A: Modern XSFTK player
    boot_match = re.search(r'XSFTK\.boot\(\s*["\']([^"\']+)["\']\s*,\s*["\']([^"\']+)["\']', iframe_html)
    if boot_match:
        video_id = boot_match.group(1)
        vt = boot_match.group(2)
        api_headers = {
            "User-Agent": ua,
            "Referer": iframe_url,
            "Origin": host,
            "X-XS-P": "1",
        }
        try:
            with _core_bypass():
                m_url = "{}/player/proto_api.php?data={}&op=manifest&vt={}".format(
                    host, urllib.parse.quote(video_id), urllib.parse.quote(vt)
                )
                mr = requests.get(m_url, headers=api_headers, timeout=15, verify=True)
                if mr.status_code == 200 and mr.content:
                    xor_key = hashlib.sha256("M|{}|{}".format(video_id, vt).encode("utf-8")).digest()
                    raw = mr.content
                    decoded = bytes(b ^ xor_key[i % len(xor_key)] for i, b in enumerate(raw))
                    manifest = json.loads(decoded.decode("utf-8"))

                    k_url = "{}/player/proto_api.php?data={}&op=key&vt={}".format(
                        host, urllib.parse.quote(video_id), urllib.parse.quote(vt)
                    )
                    kr = requests.get(k_url, headers=api_headers, timeout=15, verify=True)
                    if kr.status_code == 200 and len(kr.content) == 16:
                        server = _XtremestreamHlsServer(
                            video_id=video_id,
                            host=host,
                            vt=vt,
                            iframe_url=iframe_url,
                            user_agent=ua,
                            manifest=manifest,
                            aes_key=kr.content,
                        )
                        if server.qualities:
                            return server.start(), {}
        except Exception:
            pass
        return "", {}

    # Path B: Legacy m3u8_loader_url player
    loader_match = re.search(r"var\s+m3u8_loader_url\s*=\s*`([^`]+)`;", iframe_html)
    video_match = re.search(r"var\s+video_id\s*=\s*`([^`]+)`;", iframe_html)
    if loader_match and video_match:
        master_url = "{}{}".format(loader_match.group(1), video_match.group(1))
        master_text = ""
        if fetch_fn:
            try:
                master_text = fetch_fn(master_url, referer=iframe_url) or ""
            except requests.exceptions.SSLError:
                return "", {}
            except Exception:
                master_text = ""
        if not master_text:
            try:
                mr = requests.get(master_url, headers={"User-Agent": ua, "Referer": iframe_url}, timeout=15, verify=True)
                if mr.status_code == 200:
                    master_text = mr.text
            except requests.exceptions.SSLError:
                return "", {}
            except Exception:
                master_text = ""
        variant_url = _pick_best_variant(master_text, master_url) if master_text else master_url
        return variant_url, {
            "User-Agent": ua,
            "Referer": iframe_url,
            "Origin": host,
        }

    return "", {}


def attach_playback_guard(stream_url):
    try:
        from resources.lib.resolvers import local_hls_proxy
        if local_hls_proxy.attach_playback_guard(stream_url):
            return True
    except Exception:
        pass
    base_url = (stream_url or "").split("|", 1)[0].strip()
    if not base_url:
        return False
    with _ACTIVE_LOCK:
        target = next((srv for srv in _ACTIVE_SERVERS if srv.local_url == base_url and not srv._stopped), None)
    if target is None:
        return False
    try:
        import xbmc
        from resources.lib.proxy_utils import PlaybackGuard
        target.idle_timeout = 3600
        PlaybackGuard(xbmc.Player(), xbmc.Monitor(), target.local_url, target, idle_timeout=60 * 60).start()
        return True
    except Exception:
        return False
