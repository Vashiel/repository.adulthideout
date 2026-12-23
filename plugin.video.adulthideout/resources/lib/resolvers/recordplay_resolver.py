# -*- coding: utf-8 -*-
import json
import re
import urllib.parse
import uuid

import requests

from resources.lib.core_transport import bypass as direct_session
from resources.lib.resolvers import resolver_utils


def _unpack(page):
    match = re.search(
        r"eval\(function\(p,a,c,k,e,d\).*?\}\('((?:\\.|[^'])*)',"
        r"(\d+),(\d+),'((?:\\.|[^'])*)'\.split\('\|'\)",
        page or "",
        re.DOTALL,
    )
    if not match:
        return page or ""
    return resolver_utils.unpack_js(
        match.group(1), int(match.group(2)), int(match.group(3)), match.group(4).split("|")
    )


def _player_data(page):
    match = re.search(r'<script id="so-play"[^>]*>(.*?)</script>', page or "", re.DOTALL)
    data = json.loads(match.group(1)).get("data") if match else None
    return data if isinstance(data, dict) else {}


def _resolve_player_app(url, referer, user_agent):
    """The newer player (video.playerrecord.cfd) names the stream only after a check-in and a second request."""
    parts = urllib.parse.urlsplit(url)
    origin = "{}://{}".format(parts.scheme, parts.netloc)
    site = urllib.parse.urljoin(referer or url, "/")
    session = requests.Session()
    session.headers.update({"User-Agent": user_agent, "Referer": site})
    try:
        # The Core only takes over GETs, so without this the check-in would come from another client.
        with direct_session():
            data = _player_data(session.get(url, timeout=(5, 15)).text)
            if data.get("ad") and not data.get("hls"):
                session.headers["Referer"] = url
                session.post(
                    "{}/app/v1/play/{}/beat".format(origin, data["file_code"]),
                    json={"session": uuid.uuid4().hex, "watched_sec": 0, "adblock": True, "ref": site,
                          "pos": 0, "len": 0, "view": data["view"]},
                    timeout=(5, 15),
                )
                data = _player_data(session.get(
                    "{}/e/{}".format(origin, data["file_code"]), params={"ref": site, "ad": data["ad"]}, timeout=(5, 15)
                ).text)
    except (requests.RequestException, ValueError, KeyError, AttributeError):
        return None, {}
    if not data.get("hls"):
        return None, {}
    # No Referer: the player sends none, and with one the segment host soon answers HTTP 429.
    return data["hls"], {"User-Agent": user_agent}


def resolve(url, referer=None, headers=None):
    request_headers = dict(headers or {})
    request_headers.setdefault("User-Agent", resolver_utils.get_ua())
    if "playerrecord" in (url or ""):
        return _resolve_player_app(url, referer, request_headers["User-Agent"])
    request_headers["Referer"] = referer or url
    page = resolver_utils.http_get(url, headers=request_headers, retries=1, timeout=20)
    unpacked = _unpack(page)
    links = {}
    links_match = re.search(r"var\s+links\s*=\s*\{([^}]+)\}", unpacked, re.I)
    if links_match:
        for key, value in re.findall(r'["\']?(hls\d+)["\']?\s*:\s*["\']([^"\']+)', links_match.group(1), re.I):
            links[key.lower()] = value.replace("\\/", "/")
    for key in ("hls2", "hls3", "hls4"):
        stream = links.get(key)
        if not stream:
            continue
        stream = urllib.parse.urljoin(url, stream)
        return stream, {"User-Agent": request_headers["User-Agent"], "Referer": "https://recordplay.biz/"}
    direct = re.search(r'https?://[^\s"\']+\.m3u8[^\s"\']*', unpacked)
    if direct:
        return direct.group(0), {"User-Agent": request_headers["User-Agent"], "Referer": "https://recordplay.biz/"}
    return None, {}

