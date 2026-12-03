# -*- coding: utf-8 -*-
import base64
import html
import json
import re
import urllib.parse

from resources.lib.resolvers.resolver_utils import http_get


def _decode_source(value):
    value = (value or "").strip()
    if value.startswith(("http://", "https://")):
        return value
    if value and re.fullmatch(r"[0-9a-fA-F|]+", value):
        try:
            decoded = bytes.fromhex(value.replace("|", "")).decode("utf-8")[::-1]
            if decoded.startswith(("http://", "https://")):
                return decoded
        except (ValueError, UnicodeDecodeError):
            return ""
    return ""


def resolve(embed_url, referer, headers):
    request_headers = dict(headers or {})
    request_headers["Referer"] = referer or embed_url
    request_headers["Accept-Encoding"] = "identity"
    page = http_get(embed_url, headers=request_headers)
    decoded = ""

    match = re.search(r"const\s+_0x1\s*=\s*['\"]([0-9a-fA-F|]+)", page or "")
    if match:
        decoded = _decode_source(match.group(1))

    if not decoded:
        cfg_match = re.search(
            r'id=["\']streamsonic-player-root["\'][^>]*data-config=["\']([^"\']+)["\']',
            page or "",
            re.IGNORECASE,
        )
        if not cfg_match:
            cfg_match = re.search(
                r'data-config=["\']([^"\']+)["\'][^>]*id=["\']streamsonic-player-root["\']',
                page or "",
                re.IGNORECASE,
            )
        if cfg_match:
            try:
                raw_cfg = html.unescape(cfg_match.group(1))
                payload = json.loads(base64.b64decode(raw_cfg).decode("utf-8"))
                decoded = _decode_source(payload.get("source", ""))
            except Exception:
                decoded = ""

    if not decoded:
        return "", request_headers

    parsed = urllib.parse.urlsplit(embed_url)
    request_headers["Referer"] = embed_url
    request_headers["Origin"] = (
        "{}://{}".format(parsed.scheme or "https", parsed.netloc)
        if parsed.netloc else "https://vsonic.click"
    )
    return decoded, request_headers
