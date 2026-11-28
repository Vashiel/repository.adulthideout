#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from resources.lib.kvs_tube import KVSTubeWebsite


class HcBDSM(KVSTubeWebsite):
    label = "hcBDSM"
    sort_options = ["Latest", "Most Viewed", "Top Rated"]
    sort_paths = {
        "Latest": "/latest-updates/",
        "Most Viewed": "/most-popular/",
        "Top Rated": "/top-rated/",
    }
    categories_path = "/categories/"
    models_path = "/models/"
    video_path_markers = ("/video/",)
    category_path_markers = ("/categories/",)
    use_playback_proxy = True
    next_page_full_count = 24

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="hcbdsm",
            base_url="https://hcbdsm.com/",
            search_url="https://hcbdsm.com/search/{}/",
            addon_handle=addon_handle,
            addon=addon,
        )

    def _extract_videos(self, html_content):
        legacy = super()._extract_videos(html_content)
        if len(legacy) > 1:
            return legacy
        # Redesign 2026-11: each card is one <a href="/video/ID/slug/"> holding the img, a duration badge and an <h3> title.
        videos, seen = [], set()
        for href, card in re.findall(r'<a\b[^>]*\bhref="(/video/\d+/[^"]+)"[^>]*>([\s\S]*?)</a>', html_content or ""):
            title_match = re.search(r"<h3\b[^>]*>([\s\S]*?)</h3>", card)
            video_url = self._absolute(href)
            if not title_match or video_url in seen:
                continue
            seen.add(video_url)
            title = self._clean(title_match.group(1))
            img_match = re.search(r"<img\b[^>]*>", card)
            thumb = self._pick_thumb(img_match.group(0) if img_match else "")
            duration_match = re.search(r">(\d{1,2}:\d{2}(?::\d{2})?)</span>", card)
            duration = duration_match.group(1) if duration_match else ""
            info = {"title": title, "plot": title}
            if self.convert_duration(duration):
                info["duration"] = self.convert_duration(duration)
            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            videos.append({"label": label, "url": video_url, "thumb": thumb or self.icon, "info": info})
        return videos or legacy

    def _extract_stream_url(self, html_content, referer=None):
        # Redesign 2026-11: the full video is the JSON-LD contentUrl (cdn1.mespeaks.com/<id>.mp4); the page also holds *-preview.mp4 clips of other videos.
        content_url = re.search(r'"contentUrl"\s*:\s*"(https?://[^"]+\.mp4[^"]*)"', html_content or "")
        if content_url:
            return content_url.group(1).replace("\\/", "/")
        return super()._extract_stream_url(html_content, referer)
