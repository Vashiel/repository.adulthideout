# -*- coding: utf-8 -*-
import base64
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request

import requests
import threading
import tempfile
import socketserver
from http.server import BaseHTTPRequestHandler, HTTPServer

class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True


try:
    import xbmc
except Exception:
    xbmc = None

try:
    addon_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    vendor_path = os.path.join(addon_root, "resources", "lib", "vendor")
    if os.path.isdir(vendor_path) and vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)
except Exception:
    pass

import cloudscraper


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/123.0.0.0 Safari/537.36"
)


def _log(message, level=None):
    if xbmc:
        xbmc.log("[AdultHideout][JavHDPorn] {}".format(message), level or xbmc.LOGINFO)


def _b64decode(value):
    if isinstance(value, str):
        value = value.encode("latin-1")
    value += b"=" * ((4 - len(value) % 4) % 4)
    return base64.b64decode(value)


def _b64encode(value):
    if isinstance(value, str):
        value = value.encode("latin-1")
    return base64.b64encode(value).decode("latin-1")


def _rc4_b64(payload, key):
    state = list(range(256))
    j = 0
    key_bytes = [ord(ch) for ch in key]
    for i in range(256):
        j = (j + state[i] + key_bytes[i % len(key_bytes)]) % 256
        state[i], state[j] = state[j], state[i]

    i = 0
    j = 0
    output = []
    for byte in _b64decode(payload):
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        output.append(byte ^ state[(state[i] + state[j]) % 256])

    return _b64decode(bytes(output).decode("latin-1")).decode("latin-1")


def _cast_dex(video_id, payload, flag=False, data_ver="2"):
    salt = "_0x58fe15"
    if flag and data_ver == "1":
        salt = "QxLUF1bgIAdeQX"
    elif flag and data_ver == "2":
        salt = "SyntaxError"
    key = _b64encode(video_id + salt)[::-1]
    return _rc4_b64(payload, key)


def _player_decode_config(config_token, player_url):
    parsed = urllib.parse.urlparse(player_url)
    key_seed = parsed.path
    if parsed.query:
        key_seed += "?" + parsed.query
    encoded_seed = _b64encode(key_seed)
    last_error = None
    for start, end in ((6, 22), (4, 20)):
        key = _b64encode(encoded_seed[start:end] + "_0x59a0e4")[::-1]
        try:
            decoded = _rc4_b64(config_token, key)
            return json.loads(decoded)
        except Exception as exc:
            last_error = exc
    raise last_error


def _make_scraper():
    return cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True},
        interpreter="native",
        enable_stealth=False,
        rotate_tls_ciphers=True,
        min_request_interval=0.0,
        auto_refresh_on_403=False,
    )


def _headers(referer=None, accept=None):
    headers = {
        "User-Agent": UA,
        "Accept": accept or "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def _extract(pattern, text, label):
    match = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
    if not match:
        raise ValueError("Missing {}".format(label))
    return html.unescape(match.group(1))


def resolve(url, referer=None, headers=None):
    scraper = _make_scraper()
    page = scraper.get(url, headers=_headers(referer or "https://www.javhdporn.net/"), timeout=30)
    page.raise_for_status()
    page_html = page.text

    video_id = _extract(r'data-video-id="([^"]+)"', page_html, "video id")
    data_mpu = _extract(r'data-mpu="([^"]+)"', page_html, "data mpu")
    data_ver = _extract(r'data-ver="([^"]+)"', page_html, "data ver")
    sources = _cast_dex(video_id, data_mpu, flag=True, data_ver=data_ver)

    # Cloudflare refuses this POST from requests/cloudscraper on some systems; urllib gets through.
    api = urllib.request.Request(
        "https://www.javhdporn.net/api/play/",
        data=urllib.parse.urlencode({"sources": sources, "ver": "2"}).encode(),
        headers={
            "User-Agent": UA,
            "Referer": url,
            "Origin": "https://www.javhdporn.net",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        },
    )
    with urllib.request.urlopen(api, timeout=30) as response:
        api_data = json.loads(response.read().decode("utf-8"))
    if not api_data.get("status") or not api_data.get("data"):
        raise ValueError("API returned no playable data")

    player_path = _cast_dex(video_id, api_data["data"], flag=False, data_ver=data_ver)
    player_url = urllib.parse.urljoin("https://www.javhdporn.net/", player_path)
    player_page = scraper.get(player_url, headers=_headers(url), timeout=30)
    player_page.raise_for_status()

    config_token = _extract(r'id="jwplayer"[^>]+data-config="([^"]+)"', player_page.text, "player config")
    config = _player_decode_config(config_token, player_url)
    sources = config.get("sources") or []
    if not sources and config.get("src"):
        sources = json.loads(_b64decode(config["src"]).decode("utf-8"))
    if not sources:
        raise ValueError("Player config contains no sources")

    selected = sources[0]
    for candidate in sources:
        if candidate.get("file") and candidate.get("type") in ("hls", "mp4"):
            selected = candidate
            break

    stream_url = html.unescape(selected.get("file") or "")
    if not stream_url:
        raise ValueError("Selected source has no file")

    stream_headers = {
        "User-Agent": UA,
        "Referer": player_url,
        "Accept": "*/*",
    }
    _log("Resolved {} via {}".format(url, urllib.parse.urlparse(stream_url).netloc))
    return stream_url, stream_headers

def _find_ts_sync_offset(chunk, min_packets=3, scan_limit=4096):
    """Return byte offset of an embedded MPEG-TS stream after an image header, or -1."""
    limit = min(len(chunk) - (min_packets - 1) * 188, scan_limit)
    for idx in range(max(0, limit)):
        if all(chunk[idx + step * 188] == 0x47 for step in range(min_packets)):
            return idx
    return -1


class ImageStripHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if 'url' not in qs:
            self.send_response(400)
            self.end_headers()
            return

        target_url = base64.b64decode(qs['url'][0]).decode('utf-8')
        headers = {
            'User-Agent': UA,
            'Referer': 'https://video.javhdporn.net/',
            'Accept-Encoding': 'identity',
        }

        try:
            scraper = _make_scraper()
            with scraper.get(target_url, headers=headers, stream=True, timeout=15) as resp:
                chunks = resp.iter_content(chunk_size=32768)
                buf = bytearray()
                for chunk in chunks:
                    if not chunk:
                        continue
                    buf.extend(chunk)
                    if len(buf) >= 2048:
                        break

                first_data = bytes(buf)
                ts_start = 0
                looks_obfuscated = (
                    ".image" in target_url.lower()
                    or "tiktokcdn" in target_url.lower()
                    or "streamhls.click" in target_url.lower()
                    or first_data.startswith((b"\x89PNG", b"GIF8", b"\xff\xd8\xff"))
                )
                if looks_obfuscated and not first_data.startswith(b"\x47"):
                    found = _find_ts_sync_offset(first_data)
                    if found > 0:
                        ts_start = found
                        first_data = first_data[ts_start:]

                has_encoding = bool(resp.headers.get('Content-Encoding'))
                self.send_response(resp.status_code)
                for k, v in resp.headers.items():
                    kl = k.lower()
                    if kl == 'content-type':
                        self.send_header('Content-Type', 'video/mp2t' if ts_start > 0 else v)
                    elif kl == 'content-length' and not has_encoding:
                        if ts_start == 0:
                            self.send_header('Content-Length', v)
                        else:
                            try:
                                adjusted = int(v) - ts_start
                                if adjusted >= 0:
                                    self.send_header('Content-Length', str(adjusted))
                            except (TypeError, ValueError):
                                pass
                if ts_start > 0 and 'content-type' not in {k.lower() for k in resp.headers}:
                    self.send_header('Content-Type', 'video/mp2t')
                self.send_header('Connection', 'close')
                self.end_headers()

                if first_data:
                    self.wfile.write(first_data)
                for chunk in chunks:
                    if chunk:
                        self.wfile.write(chunk)
        except Exception as e:
            _log("Proxy error: {}".format(e))

class TiktokImageProxy:
    def __init__(self, port=0):
        self.host = '127.0.0.1'
        self.port = port
        self.httpd = None
        self.thread = None

    def start(self):
        self.httpd = ThreadingHTTPServer((self.host, self.port), ImageStripHandler)
        self.port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return "http://{}:{}".format(self.host, self.port)
        
    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except:
                pass

def rewrite_playlist(master_url, headers, proxy_base_url):
    scraper = _make_scraper()
    resp = scraper.get(master_url, headers=headers, timeout=15)
    resp.raise_for_status()
    
    lines = resp.text.splitlines()
    best_index_url = None
    best_bw = -1
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            m = re.search(r'BANDWIDTH=(\d+)', line)
            bw = int(m.group(1)) if m else 0
            if bw > best_bw and i + 1 < len(lines):
                best_bw = bw
                idx = lines[i+1].strip()
                if not idx.startswith("http"):
                    idx = urllib.parse.urljoin(master_url, idx)
                best_index_url = idx
                
    if not best_index_url:
        best_index_url = master_url
        
    resp_idx = scraper.get(best_index_url, headers=headers, timeout=15)
    resp_idx.raise_for_status()
    
    new_lines = []
    for line in resp_idx.text.splitlines():
        if line.startswith("#EXT-X-KEY"):
            def rep_uri(match):
                k_url = match.group(1)
                if not k_url.startswith("http"):
                    k_url = urllib.parse.urljoin(best_index_url, k_url)
                b64 = urllib.parse.quote(base64.b64encode(k_url.encode('utf-8')).decode('utf-8'), safe="")
                return f'URI="{proxy_base_url}/seg.key?url={b64}"'
            rewritten_key = re.sub(r'URI="([^"]+)"', rep_uri, line)
            new_lines.append(rewritten_key)
        elif line.startswith("#") or not line.strip():
            new_lines.append(line)
        else:
            seg_url = line.strip()
            if not seg_url.startswith("http"):
                seg_url = urllib.parse.urljoin(best_index_url, seg_url)
            
            b64_url = urllib.parse.quote(base64.b64encode(seg_url.encode('utf-8')).decode('utf-8'), safe="")
            new_lines.append("{}/seg.ts?url={}".format(proxy_base_url, b64_url))
            
    temp_dir = None
    try:
        import xbmcvfs
        temp_dir = xbmcvfs.translatePath('special://temp')
    except Exception:
        try:
            temp_dir = xbmc.translatePath('special://temp')
        except Exception:
            pass
    if not temp_dir or not os.path.isdir(str(temp_dir)):
        temp_dir = tempfile.gettempdir()
        
    local_m3u8 = os.path.join(temp_dir, "javhdporn_rewritten.m3u8")
    with open(local_m3u8, "w", encoding="utf-8") as f:
        f.write("\n".join(new_lines))
        
    return local_m3u8

