# -*- coding: utf-8 -*-
"""Plays plain video files through the local relay.

Kodi's own libcurl can loop forever when it seeks on some hosts (seen on heavyfetish);
Kodi can neither cancel nor time out that call, so all of Kodi freezes.
"""

import contextlib
import urllib.parse
import urllib.request

import xbmc
import xbmcplugin

from resources.lib.proxy_utils import PlaybackGuard, ProxyController
from resources.lib.stream_capture import _is_localhost_url, _split_pipe_url

MIN_VIDEO_BYTES = 1024 * 1024  # smaller answers are playlists, decoys or clips Kodi loads whole


def start_relay(item):
    """Point the list item at a local relay; None keeps the site's own address."""
    try:
        url, headers = _split_pipe_url(item.getPath())
        path = urllib.parse.urlsplit(url).path.lower().rstrip("/")
        if (not url.startswith(("http://", "https://")) or _is_localhost_url(url)
                or path.endswith((".m3u8", ".mpd")) or item.getProperty("inputstream")):
            return None
        headers.setdefault("Sec-Fetch-Site", "same-origin")  # the relay's default "cross-site" gets a decoy video on hentaisea
        controller = ProxyController(url, upstream_headers=headers, use_urllib=True, probe_size=False, include_origin=False)
        upstream = controller.up
        probe = upstream._build_request(url, {"Range": "bytes=0-1"})
        with urllib.request.urlopen(probe, timeout=10, context=upstream._ssl_ctx) as response:
            total = int(response.headers.get("Content-Range", "").rpartition("/")[2])
        if total < MIN_VIDEO_BYTES:
            return None
        upstream.total_size = total
        upstream._head_failed = True  # some hosts never answer HEAD
        item.setPath(controller.start())
        return controller
    except Exception as exc:
        xbmc.log("[AdultHideout] Relay not possible, playing direct: {}".format(type(exc).__name__), xbmc.LOGINFO)
        return None


@contextlib.contextmanager
def relay_direct_videos():
    """While active, a plain video address given to setResolvedUrl is played through the relay."""
    original = xbmcplugin.setResolvedUrl

    def resolved(handle, succeeded, listitem):
        controller = start_relay(listitem) if succeeded else None
        original(handle, succeeded, listitem)
        if controller:
            PlaybackGuard(xbmc.Player(), xbmc.Monitor(), listitem.getPath(), controller).start()

    xbmcplugin.setResolvedUrl = resolved
    try:
        yield
    finally:
        xbmcplugin.setResolvedUrl = original
