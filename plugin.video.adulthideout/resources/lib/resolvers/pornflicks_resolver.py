# -*- coding: utf-8 -*-
import re
import urllib.parse

import requests

from resources.lib.resolvers import local_hls_proxy, resolver_utils


def _extract_filecode(embed_url):
    parsed = urllib.parse.urlsplit(embed_url or "")
    match = re.search(r"/e/([^/?#]+)", parsed.path or "", re.I)
    if match:
        return match.group(1)
    query = urllib.parse.parse_qs(parsed.query)
    return (query.get("filecode") or [""])[0]


def resolve(embed_url, referer="", headers=None):
    headers = dict(headers) if headers else {}
    ua = headers.get("User-Agent") or resolver_utils.get_ua()
    parsed = urllib.parse.urlsplit(embed_url or "")
    origin = "{}://{}".format(parsed.scheme or "https", parsed.netloc)
    filecode = _extract_filecode(embed_url)
    if not parsed.netloc or not filecode:
        return "", {}

    query_params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    query_params.pop("filecode", None)
    qs = urllib.parse.urlencode(query_params, doseq=True)
    api_url = "{}/api/stream{}".format(origin, ("?" + qs) if qs else "")

    try:
        with local_hls_proxy.core_bypass():
            resp = requests.post(
                api_url,
                headers={
                    "User-Agent": ua,
                    "Referer": embed_url,
                    "Origin": origin,
                    "Content-Type": "application/json",
                },
                json={
                    "filecode": filecode,
                    "device": "desktop",
                    "codecs": ["h264", "aac"],
                },
                timeout=15,
                verify=True,
            )
            if resp.status_code != 200:
                return "", {}
            data = resp.json() or {}
    except Exception:
        return "", {}

    streaming_url = str(data.get("streaming_url") or "").strip()
    if not streaming_url:
        return "", {}

    out_headers = {
        "User-Agent": ua,
        "Referer": origin + "/",
        "Origin": origin,
    }
    if ".m3u8" in streaming_url.lower():
        server = local_hls_proxy.LocalHlsProxyServer(
            master_url=streaming_url,
            headers=out_headers,
        )
        return server.start(), {}

    return streaming_url, out_headers
