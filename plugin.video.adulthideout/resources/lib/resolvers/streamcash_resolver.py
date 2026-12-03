# -*- coding: utf-8 -*-
import base64
import html
import json
import re
import urllib.parse

import requests

from resources.lib.resolvers import resolver_utils


def resolve(embed_url, referer="", headers=None):
    headers = dict(headers) if headers else {}
    ua = headers.get("User-Agent") or resolver_utils.get_ua()
    req_headers = {
        "User-Agent": ua,
        "Referer": referer or embed_url,
    }

    page_html = ""
    try:
        resp = requests.get(embed_url, headers=req_headers, timeout=15)
        if resp.status_code == 200:
            page_html = resp.text
    except Exception:
        page_html = ""

    if not page_html:
        page_html = resolver_utils.http_get(embed_url, headers=req_headers)
    if not page_html:
        return "", {}

    parsed = urllib.parse.urlparse(embed_url)
    origin = "{}://{}".format(parsed.scheme or "https", parsed.netloc)
    out_headers = {
        "User-Agent": ua,
        "Referer": origin + "/",
        "Origin": origin,
        "Accept": "*/*",
    }

    match = re.search(r"window\.__PCr\s*=\s*(['\"])([^'\"]+)\1", page_html)
    if match:
        encoded = match.group(2).strip()
        padding = (-len(encoded)) % 4
        if padding:
            encoded += "=" * padding
        try:
            decoded = base64.b64decode(encoded).decode("utf-8", errors="replace")
            cfg = json.loads(decoded)
            src = (cfg.get("src") or "").strip()
            if src.startswith(("http://", "https://", "//")):
                if src.startswith("//"):
                    src = "https:" + src
                return html.unescape(src), out_headers
            m = re.search(r'(https?://[^\s"\'<>]+\.(?:m3u8|mp4)[^\s"\'<>]*)', decoded, re.IGNORECASE)
            if m:
                return html.unescape(m.group(1).strip()), out_headers
        except Exception:
            pass

    m = re.search(r'(https?://[^\s"\'<>]+\.(?:m3u8|mp4)[^\s"\'<>]*)', page_html, re.IGNORECASE)
    if m:
        return html.unescape(m.group(1).strip()), out_headers

    return "", {}
