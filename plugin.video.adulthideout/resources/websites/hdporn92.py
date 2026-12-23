# -*- coding: utf-8 -*-
import html
import re

from resources.lib.resolvers import resolver
from resources.lib.wordpress_api_tube import WordPressApiTube


class HDPorn92(WordPressApiTube):
    def __init__(self, addon_handle, addon=None):
        super().__init__("hdporn92", "HDPorn92", "https://hdporn92.com/", addon_handle, addon)

    def resolve_recording_stream(self, url):
        page_html = self._get(url, referer=self.base_url)
        embeds = [
            html.unescape(src).strip()
            for src in re.findall(r'<iframe\b[^>]+src=["\']([^"\']+)', page_html or "", re.IGNORECASE)
            if resolver.resolver_key_for_embed(html.unescape(src).strip())
        ]
        embed_url = next(
            (e for e in embeds if resolver.resolver_key_for_embed(e) == "vidhide"),
            embeds[0] if embeds else "",
        )
        if not embed_url:
            return None
        preflight = resolver.resolver_preflight_enabled(self.addon)
        for attempt in range(2):
            stream_url, headers = resolver.resolve(embed_url, referer=url, headers={"User-Agent": self.ua}, addon=self.addon)
            if not stream_url:
                return None
            if not preflight or resolver.probe_resolved_stream(stream_url, headers):
                return {"url": stream_url, "headers": headers or {}, "extension": "m3u8"}
            if attempt == 0:
                self.logger.debug("HDPorn92 stream preflight failed. Requesting a fresh VidHide URL.")
        return None
