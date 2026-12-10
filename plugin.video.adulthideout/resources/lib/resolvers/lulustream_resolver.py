# -*- coding: utf-8 -*-

import re
import urllib.parse
import requests
from resources.lib.resolvers.resolver_utils import http_get


def _base_to_int(value, base):
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    total = 0
    for char in value.lower():
        if char not in chars[:base]:
            raise ValueError("invalid base token")
        total = total * base + chars.index(char)
    return total


def _unpack_packed_js(page_html):
    match = re.search(
        r"eval\(function\(p,a,c,k,e,d\).*?\}\('(?P<p>[\s\S]*?)',(?P<a>\d+),(?P<c>\d+),'(?P<k>[\s\S]*?)'\.split\('\|'\)\)\)",
        page_html or "",
        re.DOTALL,
    )
    if not match:
        return ""

    payload = match.group("p")
    base = int(match.group("a"))
    keywords = match.group("k").split("|")

    def replace_token(token_match):
        token = token_match.group(0)
        try:
            idx = _base_to_int(token, base)
        except ValueError:
            return token
        if 0 <= idx < len(keywords) and keywords[idx]:
            return keywords[idx]
        return token

    try:
        return re.sub(r"\b\w+\b", replace_token, payload)
    except Exception:
        return ""


# Mirror domains sites still embed although they no longer exist; the same ids live on lulustream.com.
_DEAD_MIRRORS = ("luluvid.com",)


def resolve(embed_url, referer, headers):
    host = urllib.parse.urlsplit(embed_url).netloc.lower()
    if host.replace("www.", "") in _DEAD_MIRRORS:
        embed_url = embed_url.replace(host, "lulustream.com", 1)
    headers = dict(headers) if headers else {}
    ua = headers.get("User-Agent") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    req_headers = {
        "User-Agent": ua,
        "Referer": referer or embed_url,
    }
    
    html = ""
    # Lulu/TNMR flags cloudscraper TLS fingerprints and generates 403 tokens;
    # use a clean requests.Session first for legitimate stream token generation.
    # Past the Core too: the token must belong to the client that later fetches the stream.
    try:
        from resources.lib.core_transport import bypass
    except ImportError:
        import contextlib
        bypass = contextlib.nullcontext
    try:
        with bypass():
            session = requests.Session()
            resp = session.get(embed_url, headers=req_headers, timeout=15)
        if resp.status_code == 200:
            html = resp.text
    except Exception:
        html = ""

    if not html:
        headers["Referer"] = embed_url
        html = http_get(embed_url, headers=headers)
    if not html:
        return "", headers

    parsed = urllib.parse.urlparse(embed_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    out_headers = dict(headers)
    out_headers["User-Agent"] = ua
    out_headers["Referer"] = origin + "/"
    out_headers["Origin"] = origin
    out_headers["Accept"] = "*/*"
    out_headers.pop("Accept-Encoding", None)
    out_headers.pop("Accept-Language", None)

    def _extract_stream(page_html):
        if not page_html:
            return ""
        m = re.search(r'(https?://[^\s"\']+\.(?:mp4|m3u8)[^\s"\']*)', page_html, re.IGNORECASE)
        if m:
            return m.group(1).strip()
        unpacked = _unpack_packed_js(page_html)
        if unpacked:
            m = re.search(r'(https?://[^\s"\']+\.(?:mp4|m3u8)[^\s"\']*)', unpacked, re.IGNORECASE)
            if m:
                return m.group(1).strip()
        return ""

    stream_url = _extract_stream(html)
    if stream_url:
        return stream_url, out_headers

    path = parsed.path or ""
    if path and not path.startswith(("/e/", "/embed/")):
        embed_fallback = f"{origin}/e/{path.lstrip('/')}"
        fallback_html = ""
        try:
            with bypass():
                session = requests.Session()
                resp = session.get(embed_fallback, headers=req_headers, timeout=15)
            if resp.status_code == 200:
                fallback_html = resp.text
        except Exception:
            fallback_html = ""
        if not fallback_html:
            headers["Referer"] = embed_fallback
            fallback_html = http_get(embed_fallback, headers=headers)
        stream_url = _extract_stream(fallback_html)
        if stream_url:
            return stream_url, out_headers

    try:
        import xbmc
        xbmc.log(
            "[AdultHideout][lulustream] No stream found for {} (html_len={})".format(embed_url, len(html or "")),
            xbmc.LOGWARNING,
        )
    except Exception:
        pass
    return "", headers
