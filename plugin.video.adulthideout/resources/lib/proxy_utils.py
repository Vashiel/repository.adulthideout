#!/usr/bin/env python
# -*- coding: utf-8 -*-

import sys
import os
import urllib.parse
import urllib.request
import urllib.error
import xbmc
import xbmcaddon
import threading
import socket
import re
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
try:
    from http.server import ThreadingHTTPServer
except ImportError:
    from http.server import HTTPServer
    import socketserver
    class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
        pass

try:
    addon_path = xbmcaddon.Addon('plugin.video.adulthideout').getAddonInfo('path')
    vendor_path = os.path.join(addon_path, 'resources', 'lib', 'vendor')
    if vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)
except Exception as e:
    vendor_path = os.path.join(os.path.dirname(__file__), 'vendor')
    if vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)
    xbmc.log(f"[AdultHideout] Using local vendor path in proxy_utils.py: {e}", xbmc.LOGDEBUG)

try:
    import cloudscraper
    _HAS_CF = True
except Exception as e:
    xbmc.log(f"[AHProxy] cloudscraper import failed: {e}", xbmc.LOGERROR)
    _HAS_CF = False

import requests
from urllib.parse import urlparse
try:
    from resources.lib.playback_preferences import preferred_quality, select_quality_variant, quality_from_value
except ImportError:
    from playback_preferences import preferred_quality, select_quality_variant, quality_from_value

# Kleinere Chunks (32 KB) damit read() schneller zurückkehrt — kritisch für Seeks!
# 512 KB blockiert zu lange wenn mehrere Streams parallel laufen.
PROXY_CHUNK = 32 * 1024
DEFAULT_CHUNK = 512 * 1024  # Für requests-Backend (bleibt wie gehabt)

# Read-Timeout für laufende urllib-Streams: Kodis curl gibt nach 20s ohne
# Bytes auf ("Timeout was reached(28)"). Wir brechen VORHER ab, damit Kodi
# sauber neu verbindet statt einzufrieren.
STREAM_READ_TIMEOUT = 18

# Kodi nutzt für MP4 legitim 2-3 Verbindungen (Daten + moov-Probe + Audio).
MAX_PARALLEL_UPSTREAMS = 4

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


# =============================================================================
# urllib-basierter Upstream (für CDNs die requests/urllib3 blocken)
# Nutzt Pythons stdlib http.client + ssl direkt → anderer TLS-Fingerprint
# =============================================================================

class _UrllibUpstream:
    """
    Upstream-Fetcher der Pythons stdlib urllib.request nutzt.
    
    Features:
    - Anderer TLS-Fingerprint als requests/urllib3 → umgeht CDN-Blocking
    - Verbindungs-Management: alte Streams werden bei Seek geschlossen
    - HEAD-Request beim Init für Content-Length (nötig für Kodi-Seeking)
    """
    
    def __init__(self, url, headers=None, cookies=None, probe_size=True):
        self.original_url = url
        self.resolved_url = None
        self.headers = {
            'User-Agent': _DEFAULT_UA,
            'Accept-Encoding': 'identity',
            'Accept-Language': 'en-US,en;q=0.9',
            'Connection': 'keep-alive',
        }
        if headers:
            self.headers.update(headers)
        
        self.cookie_str = ""
        if cookies:
            if isinstance(cookies, dict):
                self.cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
            elif isinstance(cookies, str):
                self.cookie_str = cookies
        
        self._ssl_ctx = ssl.create_default_context()
        self._ssl_ctx.check_hostname = False
        self._ssl_ctx.verify_mode = ssl.CERT_NONE
        
        # Registry aller aktiven Upstream-Streams: Liste von
        # (cancel_event, response, raw_socket). Vorher gab es nur EINEN
        # _active_resp-Slot — bei Kodis parallelen Range-Requests haben
        # sich die Handler-Threads den gegenseitig überschrieben.
        self._active_streams = []
        self._active_lock = threading.Lock()
        
        # Gesamtgröße der Datei (per HEAD ermittelt)
        self.total_size = None
        self._head_failed = False

        # DNS pre-resolve: Löse den Hostnamen EINMAL auf und cache die IP.
        # Nach einem Seek macht urllib erneut getaddrinfo() — aber Windows-DNS-
        # Cache kann dabei intermittierend versagen ([Errno 11002]). Mit der
        # gecachten IP bauen wir die URL um (Host-Header bleibt korrekt).
        self._host_ip_map = {}  # hostname -> ip
        self._pre_resolve(url)
        
        xbmc.log(f"[AHProxy-urllib] Upstream URL: {url[:200]}", xbmc.LOGDEBUG)
        
        # HEAD-Request um Dateigröße zu ermitteln (Kodi braucht das für Seeks)
        if probe_size:
            self._probe_size()
        else:
            xbmc.log("[AHProxy-urllib] Skipping startup size probe", xbmc.LOGDEBUG)
        self._startup_prefix = None
        host = (urllib.parse.urlparse(url).hostname or '').lower()
        if (host.endswith('.veevcdn.co') or host == 'amateur8.com' or host.endswith('.amateur8.com')) and self.total_size:
            self._prefetch_startup_index()

    def _prefetch_startup_index(self):
        try:
            req = self._build_request(self.url, {'Range': 'bytes=0-63'})
            with urllib.request.urlopen(req, timeout=5, context=self._ssl_ctx) as resp:
                if resp.status != 206:
                    return
                header = resp.read(64)
            if len(header) < 40 or header[4:8] != b'ftyp':
                return
            moov_offset = int.from_bytes(header[:4], 'big')
            if header[moov_offset + 4:moov_offset + 8] != b'moov':
                return
            prefix_size = moov_offset + int.from_bytes(header[moov_offset:moov_offset + 4], 'big')
            if not 1024 * 1024 < prefix_size <= 16 * 1024 * 1024 or prefix_size >= self.total_size:
                return

            def fetch_range(start, end):
                request = self._build_request(self.url, {'Range': f'bytes={start}-{end}'})
                deadline = time.monotonic() + 12
                with urllib.request.urlopen(request, timeout=5, context=self._ssl_ctx) as response:
                    if response.status != 206:
                        return None
                    expected = end - start + 1
                    chunks, received = [], 0
                    read_fn = getattr(response, 'read1', response.read)
                    while received < expected and time.monotonic() < deadline:
                        chunk = read_fn(min(256 * 1024, expected - received))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        received += len(chunk)
                    return b''.join(chunks) if received == expected else None

            midpoint = prefix_size // 2
            started = time.monotonic()
            with ThreadPoolExecutor(max_workers=2) as pool:
                left = pool.submit(fetch_range, 0, midpoint - 1)
                right = pool.submit(fetch_range, midpoint, prefix_size - 1)
                first, second = left.result(), right.result()
            if first is not None and second is not None:
                self._startup_prefix = first + second
                xbmc.log(f'[AHProxy-urllib] Veev startup index ready: {prefix_size} bytes in {time.monotonic() - started:.1f}s', xbmc.LOGINFO)
        except Exception as exc:
            xbmc.log(f'[AHProxy-urllib] Veev startup index fallback: {type(exc).__name__}', xbmc.LOGDEBUG)

    def _pre_resolve(self, url):
        """Löst den Hostnamen aus der URL einmalig auf und speichert die IP."""
        try:
            parsed = urllib.parse.urlparse(url)
            host = parsed.hostname
            if host and not re.match(r'^\d+\.\d+\.\d+\.\d+$', host):
                ip = socket.gethostbyname(host)
                self._host_ip_map[host] = ip
                xbmc.log(f"[AHProxy-urllib] Pre-resolved {host} -> {ip}", xbmc.LOGDEBUG)
        except Exception as e:
            xbmc.log(f"[AHProxy-urllib] Pre-resolve failed: {e}", xbmc.LOGWARNING)

    def _ip_url(self, url):
        """Ersetzt den Hostnamen in der URL durch die gecachte IP.
        
        Gibt (ip_url, original_host) zurück, oder (url, None) falls keine IP
        gecacht ist."""
        try:
            parsed = urllib.parse.urlparse(url)
            host = parsed.hostname
            ip = self._host_ip_map.get(host)
            if ip and ip != host:
                # Ersetze Host durch IP, behalte Port falls vorhanden
                port = parsed.port
                if port:
                    netloc = f"{ip}:{port}"
                else:
                    netloc = ip
                ip_url = parsed._replace(netloc=netloc).geturl()
                return ip_url, host
        except Exception:
            pass
        return url, None

    def _probe_size(self):
        """HEAD-Request um Content-Length zu ermitteln."""
        try:
            req = self._build_request(self.url)
            req.get_method = lambda: 'HEAD'
            resp = urllib.request.urlopen(req, timeout=3, context=self._ssl_ctx)
            cl = resp.headers.get('Content-Length')
            if cl:
                self.total_size = int(cl)
                xbmc.log(f"[AHProxy-urllib] Total file size: {self.total_size} bytes", xbmc.LOGDEBUG)
            resp.close()
        except Exception as e:
            self._head_failed = True
            xbmc.log(f"[AHProxy-urllib] HEAD probe failed ({e}). Trying GET Range probe...", xbmc.LOGDEBUG)
            try:
                req = self._build_request(self.url, {'Range': 'bytes=0-1'})
                resp = urllib.request.urlopen(req, timeout=10, context=self._ssl_ctx)
                cr = resp.headers.get('Content-Range')
                if cr and '/' in cr:
                    self.total_size = int(cr.split('/')[-1].strip())
                    xbmc.log(f"[AHProxy-urllib] Total file size (via GET probe): {self.total_size} bytes", xbmc.LOGDEBUG)
                resp.close()
            except Exception as e2:
                xbmc.log(f"[AHProxy-urllib] GET Range probe failed: {e2}", xbmc.LOGWARNING)

    @property
    def url(self):
        return self.resolved_url or self.original_url
    
    def _build_request(self, url, extra_headers=None):
        h = {
            'User-Agent': self.headers.get('User-Agent', _DEFAULT_UA),
            'Accept': '*/*',
            'Accept-Encoding': 'identity',
            'Accept-Language': 'en-US,en;q=0.9',
            'Connection': 'keep-alive',
            'Sec-Fetch-Dest': 'video',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'cross-site'
        }
        h.update(self.headers)
        if extra_headers:
            h.update(extra_headers)
        if self.cookie_str and 'Cookie' not in h:
            h['Cookie'] = self.cookie_str
        
        req = urllib.request.Request(url, headers=h)
        return req
    
    @staticmethod
    def _raw_sock(resp):
        """Holt das echte socket-Objekt aus einer http.client.HTTPResponse.

        Kette: resp.fp (BufferedReader) -> .raw (SocketIO) -> ._sock (socket).
        Wird beim Öffnen gespeichert, nicht erst beim Schließen gefischt.
        """
        try:
            fp = getattr(resp, 'fp', None)
            raw = getattr(fp, 'raw', fp)
            return getattr(raw, '_sock', None)
        except Exception:
            return None

    @staticmethod
    def _kill_stream(entry):
        """Beendet einen Stream ZUVERLÄSSIG.

        Wichtig: socket.shutdown() statt nur close()! close() auf dem
        BufferedReader unterbricht ein blockierendes recv() NICHT (und kann
        sich mit einem laufenden read() eines anderen Threads verklemmen).
        shutdown() reißt das recv() sofort auf — das war der Grund, warum
        der alte Code Verbindungen "geschlossen" hat, die munter weiterliefen.
        """
        cancel, resp, sock = entry
        try:
            cancel.set()
        except Exception:
            pass
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        try:
            resp.close()
        except Exception:
            pass

    def _close_active(self, only_if_cancel=None):
        """Schließt aktive Upstream-Verbindungen (z.B. bei Seek/Stop)."""
        with self._active_lock:
            if only_if_cancel is not None:
                victims = [e for e in self._active_streams if e[0] is only_if_cancel]
                self._active_streams = [e for e in self._active_streams if e[0] is not only_if_cancel]
            else:
                victims = list(self._active_streams)
                self._active_streams = []
        for entry in victims:
            self._kill_stream(entry)

    def _trim_streams(self, keep_slots):
        """Killt die ältesten Streams, bis nur noch keep_slots aktiv sind."""
        with self._active_lock:
            victims = []
            while len(self._active_streams) > keep_slots:
                victims.append(self._active_streams.pop(0))
        for entry in victims:
            xbmc.log("[AHProxy-urllib] Closing oldest upstream stream to free a CDN slot", xbmc.LOGDEBUG)
            self._kill_stream(entry)
    
    def make_head(self, extra=None, timeout=15):
        if self._head_failed:
            xbmc.log("[AHProxy-urllib] Skipping HEAD request due to previous failure. Using GET Range 0-1.", xbmc.LOGDEBUG)
            return self._make_head_via_get(extra, timeout)

        req = self._build_request(self.url, extra)
        req.get_method = lambda: 'HEAD'
        xbmc.log(f"[AHProxy-urllib] HEAD {self.url[:120]}", xbmc.LOGDEBUG)
        try:
            # We enforce a short timeout (3s) for the HEAD request since a valid CDN should answer instantly
            head_timeout = min(timeout, 3)
            resp = urllib.request.urlopen(req, timeout=head_timeout, context=self._ssl_ctx)
            wrapped = _UrllibResponse(resp, total_size=self.total_size)
            xbmc.log(f"[AHProxy-urllib] HEAD Response: {resp.status}", xbmc.LOGDEBUG)
            return wrapped
        except Exception as e:
            self._head_failed = True
            xbmc.log(f"[AHProxy-urllib] HEAD failed ({e}). Falling back to GET Range 0-1.", xbmc.LOGWARNING)
            return self._make_head_via_get(extra, timeout)
            
    def _make_head_via_get(self, extra=None, timeout=15):
        try:
            fallback_extra = dict(extra) if extra else {}
            if 'Range' not in fallback_extra:
                fallback_extra['Range'] = 'bytes=0-1'
            req = self._build_request(self.url, fallback_extra)
            resp = urllib.request.urlopen(req, timeout=timeout, context=self._ssl_ctx)
            wrapped = _UrllibResponse(resp, total_size=self.total_size)
            
            # Fakes a classic HEAD response out of the partial GET
            if 'Content-Range' in wrapped.headers and '/' in wrapped.headers['Content-Range']:
                total = wrapped.headers['Content-Range'].split('/')[-1].strip()
                wrapped.headers['Content-Length'] = total
                if not extra or 'Range' not in extra:
                    wrapped.status_code = 200
                    del wrapped.headers['Content-Range']
            
            xbmc.log(f"[AHProxy-urllib] HEAD Fallback GET Response: {wrapped.status_code}", xbmc.LOGDEBUG)
            return wrapped
        except urllib.error.HTTPError as e2:
            xbmc.log(f"[AHProxy-urllib] HEAD Fallback GET HTTP Error: {e2.code}", xbmc.LOGWARNING)
            return _UrllibResponse(e2, total_size=self.total_size)
        except Exception as e2:
            xbmc.log(f"[AHProxy-urllib] HEAD Fallback GET Error: {e2}", xbmc.LOGWARNING)
            raise
    
    def make_get(self, extra=None, stream=True, timeout=STREAM_READ_TIMEOUT):
        # Nicht mehr ALLE alten Verbindungen killen (Kodi nutzt legitim 2
        # parallel: Daten-Stream + moov-Probe), sondern nur Platz für den
        # neuen Request schaffen, damit das CDN-Limit nicht überschritten
        # wird. Sonst stallt der Server den Body der überzähligen Verbindung
        # → Kodi wartet auf 0 Bytes → Hänger.
        range_hdr = (extra or {}).get('Range', 'none')
        veev_timing = (urllib.parse.urlparse(self.url).hostname or '').lower().endswith('.veevcdn.co')
        request_started = time.monotonic()
        if veev_timing:
            xbmc.log(f"[AHProxy-urllib] Veev GET Range={range_hdr} started", xbmc.LOGDEBUG)
        range_start = None
        match = re.match(r'bytes=(\d+)-', range_hdr or '')
        if match:
            try:
                range_start = int(match.group(1))
            except Exception:
                range_start = None

        if range_start and range_start > 0:
            xbmc.log(
                f"[AHProxy-urllib] Range={range_hdr}; preserving one parallel stream",
                xbmc.LOGDEBUG,
            )
        # Kodi opens a second range request while probing MP4 metadata. Keep
        # one active upstream until the KVS two-connection limit is reached.
        self._trim_streams(MAX_PARALLEL_UPSTREAMS - 1)
        # Dedicated cancel flag for this request.
        cancel_event = threading.Event()
        
        use_prefix = bool(self._startup_prefix and range_hdr == 'bytes=0-')
        upstream_extra = dict(extra or {})
        if use_prefix:
            upstream_extra['Range'] = f'bytes={len(self._startup_prefix)}-'
        req = self._build_request(self.url, upstream_extra)
        xbmc.log(f"[AHProxy-urllib] GET {self.url[:100]} Range={range_hdr}", xbmc.LOGDEBUG)
        try:
            # timeout wirkt als Socket-Timeout für connect UND jedes recv():
            # ein Stream, der >15s lang NULL Bytes liefert, bricht ab und
            # Kodi verbindet neu — statt ewig zu blocken.
            resp = urllib.request.urlopen(req, timeout=timeout, context=self._ssl_ctx)
            if veev_timing:
                xbmc.log(f"[AHProxy-urllib] Veev GET Range={range_hdr} status={resp.status} headers_after={time.monotonic() - request_started:.2f}s", xbmc.LOGDEBUG)
            
            sock = self._raw_sock(resp)
            with self._active_lock:
                self._active_streams.append((cancel_event, resp, sock))
            
            xbmc.log(
                f"[AHProxy-urllib] Response: {resp.status}, "
                f"Content-Length: {resp.headers.get('Content-Length', '?')}, "
                f"Content-Range: {resp.headers.get('Content-Range', 'none')}",
                xbmc.LOGDEBUG
            )
            wrapped = _UrllibResponse(resp, total_size=self.total_size, cancel_event=cancel_event)
            if use_prefix and resp.status == 206:
                return _PrefixedResponse(self._startup_prefix, wrapped, self.total_size)
            return wrapped
        except urllib.error.HTTPError as e:
            xbmc.log(f"[AHProxy-urllib] HTTP Error: {e.code} {e.reason}", xbmc.LOGERROR)
            return _UrllibResponse(e, total_size=self.total_size)
        except Exception as e:
            # DNS-Fallback: Falls getaddrinfo fehlschlägt aber wir eine gecachte IP haben,
            # versuchen wir den Request über die IP mit gesetztem Host-Header neu.
            err_str = str(e).lower()
            if ('getaddrinfo' in err_str or 'nameresolution' in err_str or '11002' in err_str):
                parsed = urllib.parse.urlparse(self.url)
                host = parsed.hostname
                cached_ip = self._host_ip_map.get(host)
                if cached_ip:
                    xbmc.log(f"[AHProxy-urllib] DNS failed, retrying via cached IP {cached_ip}", xbmc.LOGWARNING)
                    try:
                        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
                        path = parsed.path
                        if parsed.query:
                            path += '?' + parsed.query
                        import http.client
                        conn = http.client.HTTPSConnection(cached_ip, port, context=self._ssl_ctx, timeout=timeout)
                        req_headers = dict(req.headers)
                        req_headers['Host'] = host
                        range_val = (extra or {}).get('Range')
                        if range_val:
                            req_headers['Range'] = range_val
                        conn.request('GET', path, headers=req_headers)
                        raw_resp = conn.getresponse()
                        xbmc.log(f"[AHProxy-urllib] DNS-fallback response: {raw_resp.status}", xbmc.LOGDEBUG)
                        # Wrap in a urllib-compatible object
                        from urllib.response import addinfourl
                        import email.message
                        msg = email.message.Message()
                        for k, v in raw_resp.getheaders():
                            msg[k] = v
                        wrapped_resp = addinfourl(raw_resp, msg, self.url, raw_resp.status)
                        wrapped_resp.msg = raw_resp.reason
                        sock2 = getattr(conn, 'sock', None)
                        with self._active_lock:
                            self._active_streams.append((cancel_event, wrapped_resp, sock2))
                        return _UrllibResponse(wrapped_resp, total_size=self.total_size, cancel_event=cancel_event)
                    except Exception as e2:
                        xbmc.log(f"[AHProxy-urllib] DNS-fallback also failed: {e2}", xbmc.LOGERROR)
            xbmc.log(f"[AHProxy-urllib] Request failed: {e}", xbmc.LOGERROR)
            raise


class _UrllibResponse:
    """Wrapper um urllib-Response der das gleiche Interface wie requests.Response hat."""
    
    def __init__(self, resp, total_size=None, cancel_event=None):
        self._resp = resp
        self.total_size = total_size
        self._cancel = cancel_event
        if isinstance(resp, urllib.error.HTTPError):
            self.status_code = resp.code
            self.headers = dict(resp.headers)
        else:
            self.status_code = resp.status
            self.headers = dict(resp.headers)
    
    def iter_content(self, chunk_size=PROXY_CHUNK):
        """Yield chunks — checks cancel event between reads so seeks don't block."""
        read_fn = getattr(self._resp, "read1", self._resp.read)
        while True:
            if self._cancel and self._cancel.is_set():
                return
            try:
                chunk = read_fn(chunk_size)
            except socket.timeout:
                # Stream hat >STREAM_READ_TIMEOUT s nichts geliefert.
                # Abbrechen → Verbindung zu Kodi schließt → Kodi reconnected.
                xbmc.log("[AHProxy-urllib] Upstream read timeout, aborting stream so Kodi can reconnect", xbmc.LOGWARNING)
                return
            except Exception as e:
                if not (self._cancel and self._cancel.is_set()):
                    xbmc.log(f"[AHProxy-urllib] Upstream read aborted: {e}", xbmc.LOGDEBUG)
                return
            if not chunk:
                return
            yield chunk
    
    def probe_first_chunk(self, probe_timeout=5.0, chunk_size=PROXY_CHUNK):
        """Liest den ersten Body-Chunk mit kurzem Timeout.

        Rückgabe:
          bytes  -> erster Chunk (Stream fließt)
          None   -> Timeout, Body wird vom CDN gestallt (Slot belegt)
          b""    -> EOF/Fehler
        """
        sock = _UrllibUpstream._raw_sock(self._resp)
        old_timeout = None
        if sock is not None:
            try:
                old_timeout = sock.gettimeout()
                sock.settimeout(probe_timeout)
            except Exception:
                sock = None
        try:
            read_fn = getattr(self._resp, "read1", self._resp.read)
            chunk = read_fn(chunk_size)
            return chunk if chunk else b""
        except socket.timeout:
            # SocketIO setzt nach einem Timeout intern _timeout_occurred und
            # verweigert danach JEDES Lesen ("cannot read from timed out
            # object") — obwohl die Verbindung noch lebt. Flag zurücksetzen,
            # damit wir auf derselben Verbindung weiter warten können.
            try:
                raw = getattr(getattr(self._resp, 'fp', None), 'raw', None)
                if raw is not None and getattr(raw, '_timeout_occurred', False):
                    raw._timeout_occurred = False
            except Exception:
                pass
            return None
        except Exception:
            return b""
        finally:
            if sock is not None:
                try:
                    sock.settimeout(old_timeout if old_timeout else STREAM_READ_TIMEOUT)
                except Exception:
                    pass

    def close(self):
        try:
            self._resp.close()
        except Exception:
            pass


class _PrefixedResponse:
    def __init__(self, prefix, tail, total_size):
        self._prefix = prefix
        self._offset = 0
        self._tail = tail
        self._cancel = getattr(tail, "_cancel", None)
        self.total_size = total_size
        self.status_code = 206
        self.headers = dict(tail.headers)
        self.headers['Content-Range'] = f'bytes 0-{total_size - 1}/{total_size}'
        self.headers['Content-Length'] = str(total_size)

    def probe_first_chunk(self, probe_timeout=5.0, chunk_size=PROXY_CHUNK):
        chunk = self._prefix[:chunk_size]
        self._offset = len(chunk)
        return chunk

    def iter_content(self, chunk_size=PROXY_CHUNK):
        while self._offset < len(self._prefix):
            if self._cancel and self._cancel.is_set():
                return
            end = min(self._offset + chunk_size, len(self._prefix))
            chunk = self._prefix[self._offset:end]
            self._offset = end
            yield chunk
        yield from self._tail.iter_content(chunk_size=chunk_size)

    def close(self):
        self._tail.close()


# =============================================================================
# requests-basierter Upstream (Original, für andere Websites)
# =============================================================================

class _Upstream:
    def __init__(
        self,
        url,
        headers=None,
        cookies=None,
        session=None,
        skip_resolve=False,
    ):
        self.original_url = url
        self.resolved_url = None
        self.skip_resolve = skip_resolve
        self.total_size = None
        xbmc.log(f"[AHProxy] Upstream URL: {url[:200]}", xbmc.LOGDEBUG)

        if session is not None:
            self.session = session
        else:
            if _HAS_CF:
                self.session = cloudscraper.create_scraper(browser={'custom': _DEFAULT_UA})
            else:
                self.session = requests.Session()

        try:
            if hasattr(self.session, "headers") and isinstance(self.session.headers, dict):
                self.session.headers.setdefault("User-Agent", _DEFAULT_UA)
                self.session.headers.setdefault("Connection", "keep-alive")
                self.session.headers.setdefault("Accept-Encoding", "identity")
                self.session.headers.setdefault("Accept-Language", "en-US,en;q=0.9")

            if headers:
                self.session.headers.update(headers)

            if cookies and hasattr(self.session, "cookies"):
                try:
                    self.session.cookies.update(cookies)
                except Exception:
                    pass
            
        except Exception:
            pass

        if not skip_resolve:
            self._resolve_url()
        else:
            xbmc.log("[AHProxy] Skipping URL resolution (skip_resolve=True)", xbmc.LOGDEBUG)

    def _resolve_url(self):
        try:
            xbmc.log("[AHProxy] Checking if URL needs resolution...", xbmc.LOGDEBUG)
            try:
                head_resp = self.session.head(self.original_url, timeout=5, allow_redirects=True)
                content_type = head_resp.headers.get('Content-Type', '').lower()
                if 'video/' in content_type or 'octet-stream' in content_type:
                    xbmc.log("[AHProxy] HEAD shows video content, no resolution needed", xbmc.LOGDEBUG)
                    cl = head_resp.headers.get('Content-Length')
                    if cl:
                        self.total_size = int(cl)
                    return
            except Exception:
                pass
            
            resp = self.session.get(self.original_url, timeout=10, stream=False)
            
            content_type = resp.headers.get('Content-Type', '').lower()
            xbmc.log(f"[AHProxy] Initial response: status={resp.status_code}, content-type={content_type}", xbmc.LOGDEBUG)
            
            if 'application/json' in content_type:
                xbmc.log("[AHProxy] URL returns JSON, parsing...", xbmc.LOGDEBUG)
                try:
                    data = resp.json()
                    xbmc.log(f"[AHProxy] JSON type: {type(data)}, length: {len(data) if isinstance(data, (list, dict)) else 'N/A'}", xbmc.LOGDEBUG)
                    xbmc.log(f"[AHProxy] JSON data: {str(data)[:500]}", xbmc.LOGDEBUG)
                    
                    video_url = None
                    
                    if isinstance(data, str) and data.startswith('http'):
                        video_url = data
                    elif isinstance(data, list) and len(data) > 0:
                        best = None
                        default_found = False
                        preferred = preferred_quality()

                        if preferred:
                            variants = []
                            for item in data:
                                if not isinstance(item, dict) or not item.get('videoUrl'):
                                    continue
                                try:
                                    quality = int(str(item.get('quality', '0')))
                                except (ValueError, TypeError):
                                    quality = 0
                                variants.append((quality, item))
                            selected = select_quality_variant(variants)
                            if selected:
                                best = selected
                        
                        for item in data:
                            if not isinstance(item, dict):
                                continue
                            
                            if best is not None:
                                break
                            if item.get('defaultQuality') is True:
                                best = item
                                default_found = True
                                xbmc.log(f"[AHProxy] Found default quality: {item.get('quality')}", xbmc.LOGDEBUG)
                                break
                            
                            if not default_found:
                                try:
                                    current_q = int(str(item.get('quality', '0')))
                                    best_q = int(str(best.get('quality', '0'))) if best else 0
                                    if current_q > best_q:
                                        best = item
                                except (ValueError, TypeError):
                                    if not best:
                                        best = item
                        
                        if best and 'videoUrl' in best:
                            video_url = best['videoUrl']
                            xbmc.log(f"[AHProxy] Selected quality: {best.get('quality')}", xbmc.LOGDEBUG)
                    elif isinstance(data, dict) and 'url' in data:
                        video_url = data['url']
                    elif isinstance(data, dict) and 'videoUrl' in data:
                        video_url = data['videoUrl']
                    elif isinstance(data, dict):
                        for key in ['video', 'media', 'file', 'source']:
                            if key in data:
                                val = data[key]
                                if isinstance(val, str) and val.startswith('http'):
                                    video_url = val
                                    break
                                elif isinstance(val, dict) and 'url' in val:
                                    video_url = val['url']
                                    break
                    
                    if video_url:
                        xbmc.log(f"[AHProxy] Resolved video URL: {video_url[:200]}", xbmc.LOGDEBUG)
                        self.resolved_url = video_url
                        return
                    else:
                        xbmc.log(f"[AHProxy] Could not find video URL in JSON. Data type: {type(data)}", xbmc.LOGWARNING)
                        if isinstance(data, list) and len(data) > 0:
                            xbmc.log(f"[AHProxy] First item keys: {list(data[0].keys()) if isinstance(data[0], dict) else 'not a dict'}", xbmc.LOGWARNING)
                except Exception as e:
                    xbmc.log(f"[AHProxy] JSON parsing error: {e}", xbmc.LOGERROR)
            else:
                xbmc.log("[AHProxy] URL returns video directly", xbmc.LOGDEBUG)
        except Exception as e:
            xbmc.log(f"[AHProxy] URL resolution error: {e}", xbmc.LOGWARNING)

    @property
    def url(self):
        return self.resolved_url or self.original_url

    def make_head(self, extra=None, timeout=15):
        h = dict(getattr(self.session, "headers", {}) or {})
        if extra:
            h.update(extra)
        resp = self.session.head(self.url, headers=h, allow_redirects=True, timeout=timeout)
        if not self.skip_resolve and resp.url != self.url:
            self.resolved_url = resp.url
            xbmc.log(f"[AHProxy] Dynamically resolved redirected URL via HEAD: {self.resolved_url}", xbmc.LOGDEBUG)
        return resp

    def make_get(self, extra=None, stream=True, timeout=60):
        h = dict(getattr(self.session, "headers", {}) or {})
        if extra:
            h.update(extra)
        xbmc.log(f"[AHProxy] GET request to {self.url[:100]} (stream={stream})", xbmc.LOGDEBUG)
        last_error = None
        for attempt in range(1, 4):
            try:
                resp = self.session.get(self.url, headers=h, allow_redirects=True, stream=stream, timeout=timeout)
                xbmc.log(f"[AHProxy] Response status: {resp.status_code}, Content-Type: {resp.headers.get('Content-Type')}", xbmc.LOGDEBUG)
                if not self.skip_resolve and resp.url != self.url:
                    self.resolved_url = resp.url
                    xbmc.log(f"[AHProxy] Dynamically resolved redirected URL via GET: {self.resolved_url}", xbmc.LOGDEBUG)
                return resp
            except Exception as e:
                last_error = e
                xbmc.log(f"[AHProxy] GET request failed attempt {attempt}/3: {e}", xbmc.LOGWARNING if attempt < 3 else xbmc.LOGERROR)
                if attempt < 3:
                    xbmc.sleep(500 * attempt)
        raise last_error


# =============================================================================
# Proxy Handler (unterstützt beide Upstream-Typen)
# =============================================================================

class _ProxyHandler(BaseHTTPRequestHandler):
    server_version = "AHProxy/2.0"
    upstream = None 
    controller = None

    def log_message(self, fmt, *args):
        return 

    def _extract_range(self):
        rng = self.headers.get("Range")
        return rng if rng else None

    def _infer_origin(self):
        if isinstance(self.upstream, _UrllibUpstream):
            ref = self.upstream.headers.get("Referer", "")
        else:
            try:
                ref = getattr(self.upstream.session, "headers", {}).get("Referer")
            except Exception:
                ref = None
        if not ref:
            return None
        try:
            pu = urllib.parse.urlparse(ref)
            if pu.scheme and pu.netloc:
                return f"{pu.scheme}://{pu.netloc}"
        except Exception:
            return None
        return None

    def _extra_browser_headers(self):
        if isinstance(self.upstream, _UrllibUpstream):
            src = self.upstream.headers
        else:
            src = getattr(self.upstream.session, "headers", {}) or {}
        
        extra = {
            "Accept-Encoding": "identity",
            "Sec-Fetch-Site": src.get("Sec-Fetch-Site", "cross-site"),
            "Sec-Fetch-Mode": src.get("Sec-Fetch-Mode", "cors"),
            "Sec-Fetch-Dest": src.get("Sec-Fetch-Dest", "video"),
        }
        origin = self._infer_origin()
        if origin and getattr(self.upstream, "include_origin", True):
            extra["Origin"] = origin
        return extra

    def _write_head_from_upstream(self, rsp, force_accept_ranges=True):
        status = getattr(rsp, "status_code", 502)
        self.send_response(status)
        
        hop_by_hop = {
            "transfer-encoding", "connection", "proxy-authenticate", "proxy-authorization",
            "te", "trailer", "upgrade", "keep-alive",
        }
        
        has_accept_ranges = False
        has_content_length = False
        
        for k, v in getattr(rsp, "headers", {}).items():
            lk = k.lower()
            if lk in hop_by_hop:
                continue
            if lk in ("content-length", "content-type", "accept-ranges", "content-range", "etag", "last-modified"):
                self.send_header(k, v)
                if lk == "accept-ranges":
                    has_accept_ranges = True
                if lk == "content-length":
                    has_content_length = True
        
        # KRITISCH: Accept-Ranges immer setzen damit Kodi weiß dass Seeks möglich sind
        if force_accept_ranges and not has_accept_ranges:
            self.send_header("Accept-Ranges", "bytes")
        
        # Falls Content-Length fehlt aber wir die Gesamtgröße kennen (200er Response)
        total = getattr(rsp, 'total_size', None) or getattr(self.upstream, 'total_size', None)
        if not has_content_length and total and status == 200:
            self.send_header("Content-Length", str(total))
        
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")

    def handle(self):
        # Wenn der Server herunterfährt, lehne jede Anfrage sofort ab
        if getattr(self.server, '_shutting_down', False):
            try:
                self.send_response(503)
                self.end_headers()
            except Exception:
                pass
            return
        # Video and HLS proxy threads stream media; never route their fetches through the Core page path.
        try:
            from resources.lib.core_transport import bypass
        except ImportError:
            from core_transport import bypass
        with bypass():
            super().handle()

    def do_HEAD(self):
        if getattr(self.server, '_shutting_down', False):
            self.send_error(503, "Service shutting down")
            return
        extra = self._extra_browser_headers()
        rng = self._extract_range()
        if rng:
            extra["Range"] = rng
        try:
            rsp = self.upstream.make_head(extra=extra)
            self._write_head_from_upstream(rsp)
            self.end_headers()
        except Exception as e:
            xbmc.log(f"[AHProxy] HEAD error: {e}", xbmc.LOGERROR)
            self.send_error(502, f"Upstream error: {e}")

    def _upstream_get_async(self, extra, result_holder):
        """
        Ruft make_get() in einem Background-Thread auf und legt das Ergebnis
        in result_holder ab. So können wir parallel dazu Keep-Alive-Chunks
        an Kodi schicken während das CDN trödelt.
        """
        try:
            result_holder["response"] = self.upstream.make_get(extra=extra, stream=True)
        except Exception as e:
            result_holder["error"] = e

    def _write_chunked(self, data):
        """Schreibt einen HTTP/1.1 chunked-transfer Chunk."""
        if not data:
            return
        # ACHTUNG: hier müssen ECHTE CRLF-Bytes raus (\r\n) — vorher standen
        # hier doppelt escapte Literale (Backslash-r-Backslash-n), was
        # ungültiges chunked-Framing erzeugt hat.
        self.wfile.write(f"{len(data):X}\r\n".encode("ascii"))
        self.wfile.write(data)
        self.wfile.write(b"\r\n")
        self.wfile.flush()

    def _write_chunked_terminator(self):
        """Schreibt das Ende eines chunked-transfer Streams."""
        try:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except Exception:
            pass

    def do_GET(self):
        """
        GET-Handler der libcurl's 20-Sekunden Low-Speed-Timeout umgeht.
        """
        if getattr(self.server, '_shutting_down', False):
            self.send_error(503, "Service shutting down")
            return
            
        extra = self._extra_browser_headers()
        rng = self._extract_range()
        upstream_host = (urllib.parse.urlparse(self.upstream.url).hostname or "").lower()
        is_amateur8 = upstream_host.endswith("amateur8.com")
        request_started = time.monotonic()
        startup_prefix = getattr(self.upstream, "startup_prefix", None)
        startup_total_size = getattr(self.upstream, "startup_total_size", None)
        use_startup_prefix = bool(startup_prefix and rng and re.match(r"^bytes=0-\s*$", rng))

        if rng:
            extra["Range"] = (
                "bytes={}-".format(len(startup_prefix))
                if use_startup_prefix else rng
            )
            xbmc.log(f"[AHProxy] Kodi requested Range: {rng}", xbmc.LOGDEBUG)
        if is_amateur8:
            xbmc.log("[AHProxy] Amateur8 request Range={}".format(rng or "full"), xbmc.LOGINFO)

        rsp = None
        first_chunk = b""
        client_disconnected = False
        headers_committed = False
        use_chunked = False

        try:
            # --- Schritt 1: Upstream-GET asynchron starten ---
            result_holder = {}
            upstream_thread = threading.Thread(
                target=self._upstream_get_async,
                args=(extra, result_holder),
                name="AHProxyUpstreamGET",
                daemon=True,
            )
            upstream_thread.start()

            # --- Schritt 2: Kurze Wartezeit für "schnelles" CDN ---
            # Die meisten CDNs antworten in < 5s. Nur wenn das CDN langsamer ist,
            # kommen wir in den Keep-Alive-Modus mit Chunked-Encoding.
            FAST_WAIT = getattr(self.upstream, "fast_wait", 8.0)
            upstream_thread.join(timeout=FAST_WAIT)

            if not upstream_thread.is_alive():
                # CDN hat schnell genug geantwortet — normaler Pfad ohne Chunked
                if "error" in result_holder:
                    raise result_holder["error"]
                rsp = result_holder.get("response")
                if rsp is None:
                    raise RuntimeError("Upstream thread returned no response")

                # Some CDNs advertise ranges but return the complete file.
                # Opt-in callers can still expose a correct local 206 response.
                first_chunk = b""
                if (rng and getattr(rsp, "status_code", 0) == 200
                        and getattr(self.upstream, "emulate_ignored_ranges", False)):
                    match = re.match(r"bytes=(\d+)-(\d*)", rng)
                    total = getattr(rsp, "total_size", None) or getattr(self.upstream, "total_size", None)
                    if match and total:
                        start = int(match.group(1))
                        end = int(match.group(2)) if match.group(2) else total - 1
                        remaining = start
                        for chunk in rsp.iter_content(chunk_size=PROXY_CHUNK):
                            if not chunk:
                                continue
                            if remaining >= len(chunk):
                                remaining -= len(chunk)
                                continue
                            first_chunk = chunk[remaining:]
                            remaining = 0
                            break
                        if remaining:
                            raise RuntimeError("Upstream ended before emulated range start")
                        rsp.status_code = 206
                        rsp.headers["Content-Range"] = "bytes {}-{}/{}".format(start, end, total)
                        rsp.headers["Content-Length"] = str(end - start + 1)
                        xbmc.log("[AHProxy] Emulating ignored upstream Range: {}".format(rng), xbmc.LOGINFO)

                # First-Byte-Check (nur urllib-Upstream)
                if (isinstance(self.upstream, _UrllibUpstream)
                        and getattr(rsp, "status_code", 0) in (200, 206)
                        and hasattr(rsp, "probe_first_chunk") and not first_chunk):
                    probed = None
                    for probe_timeout in (5.0, 6.0):
                        if getattr(self.server, '_shutting_down', False):
                            return
                        probed = rsp.probe_first_chunk(probe_timeout=probe_timeout)
                        if probed or probed == b"":
                            break
                        xbmc.log(
                            f"[AHProxy] Body still stalled after {probe_timeout:.0f}s "
                            f"(Range={rng}), waiting on same connection",
                            xbmc.LOGWARNING,
                        )
                    if probed is None:
                        xbmc.log(
                            f"[AHProxy] Body stalled (CDN slot race) for Range={rng}, "
                            f"reconnecting upstream once",
                            xbmc.LOGWARNING,
                        )
                        try:
                            cancel_ev = getattr(rsp, "_cancel", None)
                            if cancel_ev is not None:
                                self.upstream._close_active(only_if_cancel=cancel_ev)
                            rsp.close()
                        except Exception:
                            pass
                        if getattr(self.server, '_shutting_down', False):
                            return
                        rsp = self.upstream.make_get(extra=extra, stream=True)
                        if getattr(rsp, "status_code", 0) in (200, 206):
                            probed = rsp.probe_first_chunk(probe_timeout=5.0)
                    if probed:
                        first_chunk = probed

                if getattr(self.server, '_shutting_down', False):
                    return

                self._write_head_from_upstream(rsp)
                self.end_headers()
                headers_committed = True
                use_chunked = False
                xbmc.log(f"[AHProxy] Fast CDN response ({FAST_WAIT}s), normal streaming", xbmc.LOGDEBUG)
            else:
                status = 206 if rng else 200
                total = getattr(self.upstream, "total_size", None)
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", rng or "")
                range_start = int(match.group(1)) if match else 0
                range_end = int(match.group(2)) if match and match.group(2) else None
                # The probed size can belong to a different redirect response. Wait for
                # the current request if that size cannot describe the requested range.
                wait_for_headers = match and total and (
                    range_start >= total or (range_end is not None and range_end >= total)
                )
                if not wait_for_headers:
                    self.send_response(status)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    if match:
                        end = range_end if range_end is not None else (total - 1 if total else range_start + 10 * 1024 * 1024)
                        self.send_header("Content-Range", f"bytes {range_start}-{end}/{total or '*'}")
                    self.end_headers()
                    headers_committed = True
                    use_chunked = True

                    xbmc.log(
                        f"[AHProxy] Slow CDN detected (>{FAST_WAIT}s), committed to chunked streaming with status {status}",
                        xbmc.LOGINFO,
                    )

                # --- Schritt 3: Keep-Alive-Chunks schicken bis CDN antwortet ---
                PING_INTERVAL = 2.0
                MAX_WAIT = 45.0
                waited = FAST_WAIT
                pings_sent = 0

                allow_padding = use_chunked and range_start != 0
                if use_chunked and not allow_padding:
                    xbmc.log("[AHProxy] Initial request (byte 0), keep-alive padding disabled to protect codec probing", xbmc.LOGDEBUG)

                while waited < MAX_WAIT:
                    if getattr(self.server, '_shutting_down', False):
                        return
                    upstream_thread.join(timeout=PING_INTERVAL)
                    if not upstream_thread.is_alive():
                        break
                    waited += PING_INTERVAL
                    if not allow_padding:
                        continue
                    try:
                        self._write_chunked(b"\x00")
                        pings_sent += 1
                        xbmc.log(
                            f"[AHProxy] Keep-alive chunk #{pings_sent} sent (waited {waited:.0f}s for CDN)",
                            xbmc.LOGDEBUG,
                        )
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.error) as e:
                        client_disconnected = True
                        xbmc.log(
                            f"[AHProxy] Kodi disconnected during CDN wait (after {waited:.0f}s, {pings_sent} chunks): {e}",
                            xbmc.LOGDEBUG,
                        )
                        if hasattr(self.upstream, "_close_active"):
                            try:
                                self.upstream._close_active()
                            except Exception:
                                pass
                        return

                if upstream_thread.is_alive():
                    xbmc.log(
                        f"[AHProxy] Upstream timeout after {MAX_WAIT}s",
                        xbmc.LOGERROR,
                    )
                    if use_chunked:
                        self._write_chunked_terminator()
                    else:
                        self.send_error(504, "Upstream byte-range request timed out")
                    if hasattr(self.upstream, "_close_active"):
                        try:
                            self.upstream._close_active()
                        except Exception:
                            pass
                    return

                if "error" in result_holder:
                    raise result_holder["error"]
                rsp = result_holder.get("response")
                if rsp is None:
                    raise RuntimeError("Upstream thread returned no response after wait")
                if not headers_committed:
                    self._write_head_from_upstream(rsp)
                    self.end_headers()
                    headers_committed = True

                xbmc.log(
                    f"[AHProxy] CDN responded after {waited:.0f}s and {pings_sent} keep-alive chunks",
                    xbmc.LOGINFO,
                )

            status = getattr(rsp, "status_code", 0)
            if use_startup_prefix and status == 206:
                rsp = _PrefixedResponse(startup_prefix, rsp, startup_total_size)
                status = rsp.status_code
                xbmc.log(
                    "[AHProxy] Replayed {}-byte MP4 startup index before stream body".format(len(startup_prefix)),
                    xbmc.LOGINFO,
                )
            if is_amateur8:
                xbmc.log(
                    "[AHProxy] Amateur8 upstream status={} in {:.2f}s; type={}, range={}".format(
                        status,
                        time.monotonic() - request_started,
                        getattr(rsp, "headers", {}).get("Content-Type", "?"),
                        getattr(rsp, "headers", {}).get("Content-Range", "?"),
                    ),
                    xbmc.LOGINFO,
                )

            # Chunk-Size: klein für urllib (Seek-Performance), normal für requests
            if isinstance(self.upstream, _UrllibUpstream):
                chunk_size = PROXY_CHUNK  # 32 KB
            else:
                chunk_size = DEFAULT_CHUNK  # 512 KB

            if status in (200, 206):
                bytes_sent = 0
                chunk_count = 0

                def _all_chunks():
                    if first_chunk:
                        yield first_chunk
                    for c in rsp.iter_content(chunk_size=chunk_size):
                        if getattr(self.server, '_shutting_down', False):
                            break
                        yield c

                try:
                    for chunk in _all_chunks():
                        if not chunk:
                            continue
                        try:
                            if use_chunked:
                                self._write_chunked(chunk)
                            else:
                                self.wfile.write(chunk)
                                if chunk_count <= 4 or chunk_count % 4 == 0:
                                    self.wfile.flush()
                            bytes_sent += len(chunk)
                            chunk_count += 1

                            # Aktivität tracken
                            if self.controller:
                                self.controller.last_activity = time.time()

                            if chunk_count == 1:
                                xbmc.log(
                                    f"[AHProxy] First chunk sent: {bytes_sent} bytes "
                                    f"(Range={rng}, chunked={use_chunked})",
                                    xbmc.LOGINFO if is_amateur8 or (urllib.parse.urlparse(self.upstream.url).hostname or '').lower().endswith('.veevcdn.co') else xbmc.LOGDEBUG,
                                )
                        except (
                            BrokenPipeError,
                            ConnectionResetError,
                            ConnectionAbortedError,
                            socket.error,
                        ) as e:
                            client_disconnected = True
                            xbmc.log(
                                f"[AHProxy] Client disconnected after {bytes_sent} bytes "
                                f"(Range={rng}): {e}. Expected for MP4 seeks.",
                                xbmc.LOGDEBUG,
                            )
                            break
                    if not client_disconnected:
                        if bytes_sent == 0:
                            xbmc.log(
                                f"[AHProxy] Upstream delivered 0 bytes for Range={rng} "
                                f"(CDN slot stalled or connection killed) — closing so Kodi retries",
                                xbmc.LOGERROR,
                            )
                            self.close_connection = True
                        else:
                            xbmc.log(f"[AHProxy] Stream complete: {bytes_sent} bytes", xbmc.LOGDEBUG)
                except Exception as e:
                    xbmc.log(f"[AHProxy] Stream iteration error after {bytes_sent} bytes: {e}", xbmc.LOGERROR)
            else:
                xbmc.log(f"[AHProxy] Unexpected status code: {status}", xbmc.LOGWARNING)
                try:
                    body = b""
                    for chunk in rsp.iter_content(chunk_size=4096):
                        body += chunk
                        if len(body) > 2048:
                            break
                    xbmc.log(f"[AHProxy] Error body: {body[:500].decode('utf-8', errors='replace')}", xbmc.LOGWARNING)
                except Exception:
                    pass

            if use_chunked and not client_disconnected:
                try:
                    self._write_chunked_terminator()
                except Exception:
                    pass

        except Exception as e:
            xbmc.log(f"[AHProxy] GET error: {e}", xbmc.LOGERROR)
            if not headers_committed:
                try:
                    self.send_error(502, f"Upstream error: {e}")
                except Exception:
                    pass
            elif use_chunked:
                try:
                    self._write_chunked_terminator()
                except Exception:
                    pass
        finally:
            if rsp is not None:
                try:
                    rsp.close()
                except Exception:
                    pass

            if hasattr(self.upstream, "_close_active"):
                try:
                    cancel_ev = getattr(rsp, "_cancel", None)
                    if cancel_ev is not None:
                        self.upstream._close_active(only_if_cancel=cancel_ev)
                except Exception:
                    pass

            if client_disconnected:
                self.close_connection = True


class _HTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._client_socks = set()
        self._client_lock = threading.Lock()
        self._shutting_down = False

    def process_request(self, request, client_address):
        with self._client_lock:
            self._client_socks.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self._client_lock:
            self._client_socks.discard(request)
        super().shutdown_request(request)

    def close_all_clients(self):
        """Kappt alle offenen Client-Verbindungen sofort (für stop())."""
        with self._client_lock:
            socks = list(self._client_socks)
            self._client_socks.clear()
            
        for sock in socks:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass


class ProxyController:
    def __init__(
        self,
        upstream_url,
        upstream_headers=None,
        cookies=None,
        session=None,
        host="127.0.0.1",
        port=0,
        skip_resolve=False,
        use_urllib=False,
        probe_size=True,
        fast_wait=None,
        include_origin=True,
        emulate_ignored_ranges=False,
        startup_prefix=None,
        startup_total_size=None,
    ):
        if use_urllib:
            self.up = _UrllibUpstream(
                upstream_url,
                headers=upstream_headers,
                cookies=cookies,
                probe_size=probe_size,
            )
        else:
            self.up = _Upstream(
                upstream_url,
                headers=upstream_headers,
                cookies=cookies,
                session=session,
                skip_resolve=skip_resolve,
            )
        self.up.include_origin = bool(include_origin)
        self.up.emulate_ignored_ranges = bool(emulate_ignored_ranges)
        self.up.startup_prefix = startup_prefix
        self.up.startup_total_size = startup_total_size
        self.host = host
        self.port = port
        if fast_wait is not None:
            self.up.fast_wait = max(0.1, float(fast_wait))
        self.httpd = None
        self.thread = None
        self.local_url = None
        self.last_activity = time.time()

    def is_active(self, idle_seconds=15.0):
        """Liefert True, wenn der Proxy in den letzten idle_seconds Daten gesendet hat."""
        return (time.time() - self.last_activity) < idle_seconds

    def start(self):
        def _handler_factory(upstream_obj, controller_obj):
            class _H(_ProxyHandler):
                upstream = upstream_obj
                controller = controller_obj
            return _H

        self.httpd = _HTTPServer((self.host, self.port), _handler_factory(self.up, self))
        if self.port == 0:
            self.port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="AHProxyThread", daemon=True)
        self.thread.start()
        self.local_url = f"http://{self.host}:{self.port}/stream"
        xbmc.log(f"[AHProxy] Started on {self.local_url}", xbmc.LOGINFO)
        return self.local_url

    def stop(self, timeout=1.0):
        self._stopped = True
        try:
            if self.httpd:
                # 1. Zuerst das shutting_down Flag setzen
                self.httpd._shutting_down = True
                
                # 2. Dann die accept()-Schleife beenden
                try:
                    self.httpd.shutdown()
                except:
                    pass
                
                # 3. Jetzt alle offenen Clients kappen
                try:
                    if hasattr(self.httpd, 'close_all_clients'):
                        self.httpd.close_all_clients()
                except Exception as e:
                    xbmc.log(f"[AHProxy] Error closing clients: {e}", xbmc.LOGDEBUG)
                
                # 4. Den Server schließen
                try:
                    self.httpd.server_close()
                except:
                    pass
                xbmc.log("[AHProxy] Stopped", xbmc.LOGINFO)
        except Exception as e:
            xbmc.log(f"[AHProxy] Error during stop: {e}", xbmc.LOGDEBUG)
        
        if hasattr(self.up, '_close_active'):
            self.up._close_active()
            
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=timeout)


class PlaybackGuard(threading.Thread):
    def __init__(self, kodi_player, monitor, target_path, controller, idle_timeout=60 * 60):
        super(PlaybackGuard, self).__init__(name="AHProxyGuard", daemon=True)
        self.player = kodi_player
        self.monitor = monitor
        self.target = target_path
        self.ctrl = controller
        self.idle_timeout = idle_timeout

    def run(self):
        start_ts = time.time()
        target_started = False
        
        # Maximal 180 Sekunden auf den Start warten (für sehr langsame CDNs)
        MAX_STARTUP_WAIT = 180

        while not self.monitor.abortRequested():
            elapsed = time.time() - start_ts
            proxy_active = self.ctrl.is_active(8.0) if hasattr(self.ctrl, 'is_active') else False

            if elapsed > MAX_STARTUP_WAIT:
                xbmc.log(f"[AHProxy] Timed out waiting for target: {self.target} (elapsed {elapsed:.0f}s)", xbmc.LOGWARNING)
                break

            # Wenn wir nach 12 Sekunden noch keine Wiedergabe haben UND der Proxy
            # seit 8 Sekunden keine Daten mehr geliefert hat, brechen wir ab.
            if elapsed > 12 and not proxy_active:
                xbmc.log(f"[AHProxy] Proxy inactive for 8s during startup wait, giving up (elapsed {elapsed:.0f}s)", xbmc.LOGWARNING)
                break

            if hasattr(self.player, 'isPlayingVideo') and self.player.isPlayingVideo():
                try:
                    current_file = self.player.getPlayingFile() if hasattr(self.player, 'getPlayingFile') else ""
                except Exception:
                    current_file = ""
                
                if current_file:
                    if int(time.time() - start_ts) % 5 == 0:
                        xbmc.log(f"[AHProxy-Guard] Current: {current_file[:120]}, Target: {self.target[:120]}", xbmc.LOGDEBUG)

                if (self.target == current_file) or (self.target and current_file and (self.target in current_file or current_file in self.target)):
                    target_started = True
                    xbmc.log(f"[AHProxy] Playback detected for {self.target} after {elapsed:.1f}s", xbmc.LOGINFO)
                    break
            
            self.monitor.waitForAbort(0.5)

        if not target_started:
            try:
                xbmc.log(f"[AHProxy] Guard stopping proxy for {self.target} (target not started)", xbmc.LOGWARNING)
                self.ctrl.stop()
            except Exception:
                pass
            return

        while not self.monitor.abortRequested():
            playing = hasattr(self.player, 'isPlayingVideo') and self.player.isPlayingVideo()

            if not playing:
                # Player stopped — give Kodi up to 3 seconds to start the next
                # playlist item before killing the proxy. During 24/7 Smart Stream
                # transitions, Kodi closes the old player and opens the new one
                # in rapid succession; the proxy for the *new* video may already
                # be running. Killing it prematurely causes Kodi's curl to hang
                # on the dead localhost for 30-60 seconds.
                grace_end = time.time() + 3.0
                while time.time() < grace_end and not self.monitor.abortRequested():
                    if hasattr(self.player, 'isPlayingVideo') and self.player.isPlayingVideo():
                        break
                    self.monitor.waitForAbort(0.3)
                # Re-check after grace
                if hasattr(self.player, 'isPlayingVideo') and self.player.isPlayingVideo():
                    try:
                        current_file = self.player.getPlayingFile() if hasattr(self.player, 'getPlayingFile') else ""
                    except Exception:
                        current_file = ""
                    if (self.target == current_file) or (self.target and current_file and (self.target in current_file or current_file in self.target)):
                        continue  # Still our target, keep guarding
                break
            
            try:
                current_file = self.player.getPlayingFile() if hasattr(self.player, 'getPlayingFile') else ""
            except Exception:
                current_file = ""
            
            if current_file and current_file != self.target:
                if not (self.target and current_file and (self.target in current_file or current_file in self.target)):
                    xbmc.log(f"[AHProxy] Player switched to {current_file}, stopping proxy for {self.target}", xbmc.LOGINFO)
                    break
                
            if time.time() - start_ts > self.idle_timeout:
                break
                
            self.monitor.waitForAbort(1.0)

        try:
            self.ctrl.stop()
        except Exception:
            pass


class _HlsProxyHandler(BaseHTTPRequestHandler):
    server_version = "AHHlsProxy/1.0"
    controller = None

    def log_message(self, fmt, *args):
        return

    def handle(self):
        if getattr(self.server, '_shutting_down', False):
            try:
                self.send_response(503)
                self.end_headers()
            except Exception:
                pass
            return
        # Video and HLS proxy threads stream media; never route their fetches through the Core page path.
        try:
            from resources.lib.core_transport import bypass
        except ImportError:
            from core_transport import bypass
        with bypass():
            super().handle()

    def _proxy_url(self, resource_url, parent_url="", is_variant=False, is_media_playlist=False, is_map=False, is_fmp4=False):
        if self.controller.preserve_query and parent_url:
            parent_query = urllib.parse.urlparse(parent_url).query
            parsed_resource = urllib.parse.urlparse(resource_url)
            if parent_query and not parsed_resource.query:
                resource_url = urllib.parse.urlunparse(
                    parsed_resource._replace(query=parent_query)
                )
        resource_file = urllib.parse.urlparse(resource_url).path.lower()
        if is_variant or is_media_playlist or resource_file.endswith(".m3u8"):
            resource_path = "/playlist.m3u8"
            ext_param = ""
        elif is_map or is_fmp4 or resource_file.endswith((".m4s", ".mp4", ".m4f")) or (
            resource_file.endswith((".woff", ".woff2"))
            and not getattr(self.controller, "woff_is_ts", False)
        ):
            resource_path = "/resource.m4s"
            ext_param = "&ext=.m4s"
        else:
            resource_path = "/resource.ts"
            ext_param = "&ext=.ts"
        return "http://{}:{}{}?url={}{}".format(
            self.controller.host,
            self.server.server_address[1],
            resource_path,
            urllib.parse.quote_plus(resource_url),
            ext_param,
        )

    def _rewrite_playlist(self, playlist, base_url):
        lines = []
        previous_tag = ""
        has_map = "#EXT-X-MAP" in (playlist or "")
        for raw_line in playlist.splitlines():
            sline = raw_line.strip()
            if not sline:
                lines.append(raw_line)
                continue
            if sline.startswith("#"):
                if sline.startswith(("#EXT-X-MEDIA", "#EXT-X-MAP", "#EXT-X-KEY", "#EXT-X-I-FRAME-STREAM-INF")):
                    is_media_pl = sline.startswith(("#EXT-X-MEDIA", "#EXT-X-I-FRAME-STREAM-INF"))
                    is_map = sline.startswith("#EXT-X-MAP")

                    def _replace_uri(match):
                        abs_uri = urllib.parse.urljoin(base_url, match.group(1))
                        return 'URI="{}"'.format(
                            self._proxy_url(
                                abs_uri,
                                parent_url=base_url,
                                is_media_playlist=is_media_pl,
                                is_map=is_map,
                            )
                        )

                    sline = re.sub(r'URI="([^"]+)"', _replace_uri, sline)
                lines.append(sline)
                previous_tag = sline
                continue

            resource_url = urllib.parse.urljoin(base_url, sline)
            is_variant = previous_tag.startswith("#EXT-X-STREAM-INF")
            lines.append(
                self._proxy_url(
                    resource_url,
                    parent_url=base_url,
                    is_variant=is_variant,
                    is_fmp4=(has_map and not is_variant),
                )
            )
            previous_tag = sline
        return "\n".join(lines).encode("utf-8")

    def do_GET(self):
        if getattr(self.server, '_shutting_down', False):
            self.send_error(503, "Service shutting down")
            return

        ctrl = self.controller
        if ctrl:
            lock = getattr(ctrl, "_activity_lock", None)
            if lock:
                with lock:
                    ctrl._active_requests = getattr(ctrl, "_active_requests", 0) + 1
                    ctrl.last_activity = time.time()
            else:
                ctrl.last_activity = time.time()

        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        headers = dict(getattr(ctrl, "headers", {}) or {})
        headers.setdefault("User-Agent", _DEFAULT_UA)
        headers.setdefault("Accept", "*/*")

        try:
            if parsed.path in ("/playlist.m3u8", "/resource", "/resource.ts", "/resource.m4s"):
                url = query.get("url", [""])[0]
                if parsed.path == "/playlist.m3u8" and not url:
                    custom_master = getattr(ctrl, "custom_master_playlist", None)
                    if custom_master:
                        content = self._rewrite_playlist(custom_master, getattr(ctrl, "master_url", ""))
                        self.send_response(200)
                        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                        self.send_header("Content-Length", str(len(content)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(content)
                        return
                    url = getattr(ctrl, "master_url", "")
                if not url:
                    self.send_error(400, "Missing URL")
                    return
                if urllib.parse.urlparse(url).netloc.lower().endswith("googleusercontent.com"):
                    headers["Referer"] = "https://turboviplay.com/"
                    headers.pop("Origin", None)
                client_range = self.headers.get("Range")
                if client_range:
                    headers["Range"] = client_range
                session = getattr(ctrl, "session", None) or requests

                if parsed.path == "/playlist.m3u8":
                    with ctrl.request_lock:
                        res = session.get(url, headers=headers, timeout=20)
                    res.raise_for_status()
                    if res.content.lstrip().startswith(b"#EXTM3U"):
                        playlist = res.content.decode("utf-8", "replace")
                        content = self._rewrite_playlist(playlist, url)
                        self.send_response(200)
                        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                        self.send_header("Content-Length", str(len(content)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(content)
                        return
                    content = res.content
                    self.send_response(200)
                    self.send_header("Content-Type", res.headers.get("Content-Type", "application/octet-stream"))
                    self.send_header("Content-Length", str(len(content)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(content)
                    return

                res = session.get(url, headers=headers, timeout=(10, 30), stream=True)
                try:
                    res.raise_for_status()
                    chunk_iter = res.iter_content(chunk_size=32768)
                    first_chunk = b""
                    for part in chunk_iter:
                        if part:
                            first_chunk = part
                            break

                    if first_chunk.lstrip().startswith(b"#EXTM3U"):
                        rest = b"".join(part for part in chunk_iter if part)
                        playlist = (first_chunk + rest).decode("utf-8", "replace")
                        content = self._rewrite_playlist(playlist, url)
                        self.send_response(200)
                        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                        self.send_header("Content-Length", str(len(content)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(content)
                        return

                    png_stripped = False
                    if first_chunk.startswith(b"\x89PNG\r\n\x1a\n"):
                        buf = bytearray(first_chunk)
                        while b"IEND" not in buf and len(buf) < 262144:
                            nxt = next(chunk_iter, None)
                            if nxt is None:
                                break
                            if nxt:
                                buf.extend(nxt)
                        pos = 8
                        stripped = bytes(buf)
                        while pos + 12 <= len(stripped):
                            chunk_size = int.from_bytes(stripped[pos:pos + 4], "big")
                            chunk_type = stripped[pos + 4:pos + 8]
                            pos += chunk_size + 12
                            if chunk_type == b"IEND":
                                stripped = stripped[pos:]
                                break
                        for offset in range(min(4096, max(0, len(stripped) - 376))):
                            if (
                                stripped[offset] == 0x47
                                and stripped[offset + 188] == 0x47
                                and stripped[offset + 376] == 0x47
                            ):
                                stripped = stripped[offset:]
                                break
                        first_chunk = stripped
                        png_stripped = True

                    content_type = res.headers.get("Content-Type", "video/mp2t")
                    ct_lower = content_type.lower()
                    is_ts_sync = (
                        len(first_chunk) >= 377
                        and first_chunk[0] == 0x47
                        and first_chunk[188] == 0x47
                        and first_chunk[376] == 0x47
                    )
                    is_fmp4_box = len(first_chunk) >= 8 and first_chunk[4:8] in (b"ftyp", b"styp", b"moof", b"sidx")
                    if is_ts_sync or (parsed.path == "/resource.ts" and not is_fmp4_box):
                        if not content_type or not ct_lower.startswith("video/") or "image" in ct_lower or "font" in ct_lower:
                            content_type = "video/mp2t"
                    elif parsed.path == "/resource.m4s" or is_fmp4_box:
                        if not content_type or not ct_lower.startswith(("video/", "audio/")):
                            content_type = "video/mp4"

                    out_status = 206 if (client_range and res.status_code == 206) else 200
                    self.send_response(out_status)
                    self.send_header("Content-Type", content_type)
                    if out_status == 206:
                        crange = res.headers.get("Content-Range")
                        if crange:
                            self.send_header("Content-Range", crange)
                    ce = (res.headers.get("Content-Encoding") or "").strip().lower()
                    clen = res.headers.get("Content-Length")
                    if not png_stripped and ce in ("", "identity") and clen and clen.isdigit() and int(clen) > 0:
                        self.send_header("Content-Length", clen)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()

                    if first_chunk:
                        self.wfile.write(first_chunk)
                    if ctrl:
                        ctrl.last_activity = time.time()
                    for part in chunk_iter:
                        if getattr(self.server, '_shutting_down', False):
                            break
                        if part:
                            self.wfile.write(part)
                            if ctrl:
                                ctrl.last_activity = time.time()
                finally:
                    try:
                        res.close()
                    except Exception:
                        pass
            else:
                self.send_error(404, "Not Found")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            xbmc.log(f"[AHHlsProxy] Handler error for {self.path}: {e}", xbmc.LOGERROR)
            try:
                self.send_error(502, f"Proxy error: {e}")
            except Exception:
                pass
        finally:
            if ctrl:
                lock = getattr(ctrl, "_activity_lock", None)
                if lock:
                    with lock:
                        ctrl._active_requests = max(0, getattr(ctrl, "_active_requests", 1) - 1)
                        ctrl.last_activity = time.time()
                else:
                    ctrl.last_activity = time.time()


class HlsProxyController:
    def __init__(
        self,
        master_playlist_url,
        headers=None,
        session=None,
        host="127.0.0.1",
        port=0,
        preserve_query=False,
        force_local=False,
    ):
        self.master_url = master_playlist_url
        self.headers = headers or {}
        self.session = session or requests.Session()
        self.request_lock = threading.Lock()
        self.host = host
        self.port = port
        self.preserve_query = bool(preserve_query)
        self.force_local = bool(force_local)
        self.custom_master_playlist = None
        self.httpd = None
        self.thread = None
        self.local_url = None
        self.last_activity = time.time()
        self.woff_is_ts = False
        self._active_requests = 0
        self._activity_lock = threading.Lock()
        self._stopped = False

    def is_active(self, idle_seconds=15.0):
        if self._stopped:
            return False
        if self.httpd is None:
            return True
        with self._activity_lock:
            if self._active_requests > 0:
                return True
            return (time.time() - self.last_activity) < idle_seconds

    def start(self):
        use_local = self.force_local
        lower_master = (self.master_url or "").lower().split("?", 1)[0]
        if lower_master.endswith(".txt") or "/play-tt/" in lower_master:
            use_local = True
        if (self.headers or {}).get("Origin"):
            use_local = True

        try:
            from resources.lib.core_transport import bypass
        except ImportError:
            try:
                from core_transport import bypass
            except ImportError:
                import contextlib
                bypass = contextlib.nullcontext

        disguised_markers = (
            ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".webp",
            ".gif", ".ico", ".html", ".css", ".js", ".txt",
        )

        try:
            with bypass():
                response = self.session.get(self.master_url, headers=self.headers, timeout=10)
            response.raise_for_status()
            text = response.content.decode("utf-8", "replace")
            lower_text = text.lower()
            if "#EXT-X-MAP" in text or any(marker in lower_text for marker in disguised_markers):
                use_local = True
            if ".woff" in lower_text and "#EXT-X-MAP" not in text:
                self.woff_is_ts = True
            if "#EXT-X-STREAM-INF" in text:
                has_media_group = "#EXT-X-MEDIA:" in text
                quality_variants = []
                variant_lines = {}
                header_lines = []
                current_inf = None
                for line in text.splitlines():
                    sline = line.strip()
                    if not sline:
                        continue
                    if sline.startswith("#EXT-X-STREAM-INF:"):
                        current_inf = sline
                    elif not sline.startswith("#"):
                        if current_inf is None:
                            continue
                        variant_url = urllib.parse.urljoin(self.master_url, sline)
                        if self.preserve_query:
                            parent_query = urllib.parse.urlparse(self.master_url).query
                            parsed_variant = urllib.parse.urlparse(variant_url)
                            if parent_query and not parsed_variant.query:
                                variant_url = urllib.parse.urlunparse(
                                    parsed_variant._replace(query=parent_query)
                                )
                        q = 0
                        res_m = re.search(r'RESOLUTION=\d+x(\d+)', current_inf, re.IGNORECASE)
                        if res_m:
                            q = int(res_m.group(1))
                        if not q:
                            name_m = re.search(r'NAME="?(\d+)p?"?', current_inf, re.IGNORECASE)
                            if name_m:
                                q = int(name_m.group(1))
                        if not q:
                            q = quality_from_value(variant_url)
                        quality_variants.append((q, variant_url))
                        variant_lines[variant_url] = current_inf
                        current_inf = None
                    elif sline.startswith("#EXT-X-MEDIA:") or (not quality_variants and current_inf is None):
                        header_lines.append(sline)

                if quality_variants:
                    selected = select_quality_variant(quality_variants) or quality_variants[0][1]
                    if has_media_group:
                        # Keep separate audio/rendition tags so demuxed HLS keeps sound.
                        selected_inf = variant_lines.get(selected)
                        filtered = list(header_lines)
                        if selected_inf:
                            filtered.append(selected_inf)
                        filtered.append(selected)
                        self.custom_master_playlist = "\n".join(filtered)
                        use_local = True
                        xbmc.log(f"[AHHlsProxy] Master filtered (preserving media groups): {selected}", xbmc.LOGINFO)
                    else:
                        self.master_url = selected
                        xbmc.log(f"[AHHlsProxy] Master flattened to preferred quality variant: {selected}", xbmc.LOGINFO)
                        try:
                            with bypass():
                                var_resp = self.session.get(selected, headers=self.headers, timeout=10)
                            if var_resp.status_code == 200 and var_resp.content.lstrip().startswith(b"#EXTM3U"):
                                var_text = var_resp.content.decode("utf-8", "replace")
                                lower_var = var_text.lower()
                                if "#EXT-X-MAP" in var_text or any(marker in lower_var for marker in disguised_markers):
                                    use_local = True
                                if ".woff" in lower_var and "#EXT-X-MAP" not in var_text:
                                    self.woff_is_ts = True
                                if "#EXT-X-ENDLIST" in var_text or "#EXT-X-PLAYLIST-TYPE:VOD" in var_text:
                                    self.custom_master_playlist = var_text
                        except Exception as var_exc:
                            xbmc.log(f"[AHHlsProxy] Variant inspect skipped: {var_exc}", xbmc.LOGDEBUG)
        except Exception as exc:
            xbmc.log(f"[AHHlsProxy] Master flatten skipped: {exc}", xbmc.LOGDEBUG)

        if not use_local:
            try:
                from resources.lib.thumb_proxy import is_core_healthy, build_stream_url
                if is_core_healthy():
                    referer = (self.headers or {}).get("Referer")
                    self.local_url = build_stream_url(self.master_url, referer=referer)
                    xbmc.log(f"[AHHlsProxy] Delegated to service.adulthideout.core: {self.local_url}", xbmc.LOGINFO)
                    return self.local_url
            except Exception as exc:
                xbmc.log(f"[AHHlsProxy] Core delegation check skipped: {exc}", xbmc.LOGDEBUG)

        def _handler_factory(controller_obj):
            class _H(_HlsProxyHandler):
                controller = controller_obj
            return _H

        self.httpd = _HTTPServer((self.host, self.port), _handler_factory(self))
        if self.port == 0:
            self.port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="AHHlsProxyThread", daemon=True)
        self.thread.start()
        self.local_url = "http://{}:{}/playlist.m3u8".format(self.host, self.port)
        xbmc.log(f"[AHHlsProxy] Started on {self.local_url}", xbmc.LOGINFO)
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            probe = opener.open(self.local_url, timeout=5)
            prefix = probe.read(7)
            probe.close()
            if prefix != b"#EXTM3U":
                raise ValueError("invalid playlist response")
        except Exception as exc:
            self.stop()
            raise RuntimeError("HLS proxy self-test failed: {}".format(exc))
        return self.local_url

    def stop(self, timeout=1.0):
        self._stopped = True
        try:
            if self.httpd:
                self.httpd._shutting_down = True
                try:
                    self.httpd.shutdown()
                except:
                    pass
                try:
                    if hasattr(self.httpd, 'close_all_clients'):
                        self.httpd.close_all_clients()
                except Exception as e:
                    xbmc.log(f"[AHHlsProxy] Error closing clients: {e}", xbmc.LOGDEBUG)
                try:
                    self.httpd.server_close()
                except:
                    pass
                xbmc.log("[AHHlsProxy] Stopped", xbmc.LOGINFO)
        except Exception as e:
            xbmc.log(f"[AHHlsProxy] Error during stop: {e}", xbmc.LOGDEBUG)
        
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=timeout)
