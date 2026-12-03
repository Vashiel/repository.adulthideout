# -*- coding: utf-8 -*-
import json
import re
import urllib.parse

import requests
import xbmc

from resources.lib.resolvers import local_hls_proxy, resolver_utils


def _field(page, name):
    match = re.search(r"\b{}\s*:\s*'([^']*)'".format(re.escape(name)), page or "", re.I)
    return match.group(1) if match else ""


def resolve(url, referer=None, headers=None):
    session = requests.Session()
    request_headers = dict(headers or {})
    request_headers.update({
        "User-Agent": request_headers.get("User-Agent") or resolver_utils.get_ua(),
        "Referer": referer or url,
        "Accept-Encoding": "identity",
    })
    try:
        with local_hls_proxy.core_bypass():
            response = session.get(url, headers=request_headers, timeout=20)
            response.raise_for_status()
            csrf = re.search(r'name=["\']csrf-token["\']\s+content=["\']([^"\']+)', response.text, re.I)
            video_hash = _field(response.text, "videoHash")
            video_token = _field(response.text, "videoToken")
            if not csrf or not video_hash or not video_token:
                return None, {}

            parsed = urllib.parse.urlparse(url)
            origin = "{}://{}".format(parsed.scheme, parsed.netloc)
            api_headers = {
                "User-Agent": request_headers["User-Agent"],
                "Referer": url,
                "Origin": origin,
                "Content-Type": "application/json",
                "X-CSRF-TOKEN": csrf.group(1),
                "Accept": "application/vnd.apple.mpegurl,*/*",
                "Accept-Encoding": "identity",
            }
            playlist = session.post(
                origin + "/videos/resolve-token",
                headers=api_headers,
                data=json.dumps({"token": video_token, "hash": video_hash}),
                timeout=20,
            )
            playlist.raise_for_status()
        if "#EXTM3U" not in playlist.text[:1024]:
            return None, {}

        server = local_hls_proxy.LocalHlsProxyServer(
            static_playlist=playlist.text,
            base_url=origin + "/",
            headers={
                "User-Agent": request_headers["User-Agent"],
                "Referer": origin + "/",
                "Origin": origin,
            },
        )
        local_url = server.start()
        xbmc.log("[AdultHideout][loadvid] HLS playlist resolved", xbmc.LOGINFO)
        return local_url, {}
    except Exception as exc:
        xbmc.log("[AdultHideout][loadvid] Resolve failed: {}".format(exc), xbmc.LOGERROR)
        return None, {}
