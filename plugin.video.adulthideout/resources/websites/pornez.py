# -*- coding: utf-8 -*-
import html
import re
import urllib.parse

from resources.lib.resolvers import resolver
from resources.lib.wordpress_api_tube import WordPressApiTube


class PornEZ(WordPressApiTube):
    show_pornstars = True

    def __init__(self, addon_handle, addon=None):
        super().__init__("pornez", "PornEZ", "https://pornez.cam/", addon_handle, addon)

    def _thumbnail(self, post):
        thumbnail = super()._thumbnail(post)
        if not thumbnail or thumbnail == self.icon:
            return thumbnail
        return thumbnail + "|" + urllib.parse.urlencode({"User-Agent": self.ua, "Referer": self.base_url})

    def resolve_recording_stream(self, url):
        page_html = self._get(url, referer=self.base_url)

        for value in re.findall(
            r'<iframe\b[^>]+src=["\']([^"\']*(?:cdnlivestream\.xyz|cdn\.vidodown\.site|vidodown\.site)/[^"\']+)',
            page_html or "",
            re.IGNORECASE,
        ):
            player_url = self._absolute(value, url)
            player_html = self._get(player_url, referer=url)
            parsed_player = urllib.parse.urlsplit(player_url)
            player_origin = "{}://{}".format(parsed_player.scheme or "https", parsed_player.netloc) if parsed_player.netloc else ""
            playlist_matches = re.findall(
                r'https?:\\?/\\?/[^"\'<>\s]+?\.m3u8(?:\?[^"\'<>\s]*)?',
                player_html or "",
                re.IGNORECASE,
            )
            for candidate in playlist_matches:
                candidate = (
                    candidate.replace("\\/", "/")
                    .replace("\\u0026", "&")
                    .replace("\\x26", "&")
                )
                candidate = self._absolute(candidate, player_url)
                if ".m3u8" in urllib.parse.urlsplit(candidate).path.lower():
                    hdrs = self._headers(player_url)
                    if player_origin:
                        hdrs["Origin"] = player_origin
                    return {
                        "url": candidate,
                        "headers": hdrs,
                        "extension": "m3u8",
                    }

        iframe = re.search(
            r'<iframe\b[^>]+src=["\'](https?://player\.mediadelivery\.net/embed/[^"\']+)',
            page_html or "",
            re.IGNORECASE,
        )
        if iframe:
            iframe_url = iframe.group(1).replace("&amp;", "&")
            player_html = self._get(iframe_url, referer=url)
            stream = re.search(r'(?:content-src|cast-src)=["\'](https?://[^"\']+/playlist\.m3u8[^"\']*)', player_html or "", re.IGNORECASE)
            if stream:
                return {
                    "url": stream.group(1).replace("&amp;", "&"),
                    "headers": self._headers(iframe_url),
                    "extension": "m3u8",
                }

        # Some posts put a plain video tag into the iframe's srcdoc.
        for doc in re.findall(r'<iframe\b[^>]*\bsrcdoc="([^"]+)"', page_html or "", re.IGNORECASE):
            source = re.search(r'<source\b[^>]*\bsrc="(https?://[^"]+\.mp4[^"]*)"', html.unescape(doc), re.IGNORECASE)
            if source and "/shorts/" not in source.group(1):  # previews below the video
                return {"url": html.unescape(source.group(1)), "headers": self._headers(url), "extension": "mp4"}

        mirrors = []
        for value in re.findall(r'<iframe\b[^>]+src=["\']([^"\']+)', page_html or "", re.IGNORECASE):
            candidate = self._absolute(value, url)
            if resolver.resolver_entry_for_url(candidate):
                mirrors.append(candidate)
        stream_url, headers, _ = resolver.resolve_first_working(
            mirrors, referer=url, headers=self._headers(url), addon=self.addon
        )
        if not stream_url:
            return None
        return {
            "url": stream_url,
            "headers": headers or {},
            "extension": "m3u8" if ".m3u8" in stream_url.lower() else "mp4",
        }
