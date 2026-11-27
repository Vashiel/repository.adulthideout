#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from resources.lib.cyrillic_utils import translate_cyrillic
from resources.lib.kvs_tube import KVSTubeWebsite


class Terebon(KVSTubeWebsite):
    label = "Terebon"
    sort_options = ["Latest", "Popular", "Top Rated"]
    sort_paths = {
        "Latest": "/latest-updates/",
        "Popular": "/most-popular/",
        "Top Rated": "/top-rated/",
    }
    categories_path = "/categories/"
    models_path = "/models/"
    next_page_full_count = 24
    use_playback_proxy = True

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="terebon",
            base_url="https://c.terebon.net/",
            search_url="https://c.terebon.net/search/{}/",
            addon_handle=addon_handle,
            addon=addon,
        )

    def _clean(self, value):
        return translate_cyrillic(super()._clean(value))

    def _extract_videos(self, html_content):
        videos = []
        seen = set()
        blocks = re.split(r'(?=<div\b[^>]+class=["\'][^"\']*\bitem\b[^"\']*["\'])', html_content or "", flags=re.IGNORECASE)
        for block in blocks:
            if "/videos/" not in block:
                continue
            link_match = re.search(r'<a\b[^>]+href=["\']([^"\']*/videos/\d+/[^"\']*)["\'][^>]*>', block, re.IGNORECASE)
            if not link_match:
                continue
            video_url = self._absolute(link_match.group(1))
            if video_url in seen:
                continue
            seen.add(video_url)
            anchor = link_match.group(0)
            title_match = re.search(r'\stitle=["\']([^"\']+)["\']', anchor, re.IGNORECASE)
            img_match = re.search(r'<img\b[^>]*>', block, re.IGNORECASE)
            img_tag = img_match.group(0) if img_match else ""
            if not title_match:
                title_match = re.search(r'\salt=["\']([^"\']+)["\']', img_tag, re.IGNORECASE)
            title = self._clean(title_match.group(1) if title_match else "")
            if not title:
                continue
            thumb = self._pick_thumb(img_tag)
            if not thumb or thumb == self.icon:
                span_match = re.search(r'data-original=["\']([^"\']+)["\']', block, re.IGNORECASE)
                if span_match:
                    thumb = self._absolute(span_match.group(1))
            dur_match = re.search(r'(\d{1,2}:\d{2}(?::\d{2})?)', block)
            duration = dur_match.group(1) if dur_match else ""
            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            info = {"title": title, "plot": title}
            sec = self.convert_duration(duration)
            if sec:
                info["duration"] = sec
            videos.append({"label": label, "url": video_url, "thumb": thumb or self.icon, "info": info})
        return videos
