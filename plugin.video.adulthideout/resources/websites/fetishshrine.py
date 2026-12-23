#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from resources.lib.kvs_tube import KVSTubeWebsite
from resources.lib.thumb_proxy import build_thumb_url


class FetishShrine(KVSTubeWebsite):
    label = "Fetish Shrine"
    sort_options = ["Latest", "Most Popular", "Top Rated", "Longest"]
    sort_paths = {
        "Latest": "/latest-updates/",
        "Most Popular": "/most-popular/",
        "Top Rated": "/top-rated/",
        "Longest": "/longest/",
    }
    categories_path = "/categories/"
    models_path = "/pornstars/"
    video_path_markers = ("/videos/",)
    category_path_markers = ("/categories/",)
    use_playback_proxy = True

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="fetishshrine",
            base_url="https://www.fetishshrine.com/",
            search_url="https://www.fetishshrine.com/search/?q={}",
            addon_handle=addon_handle,
            addon=addon,
        )

    def get_page_url(self, base_url, page_num):
        if page_num > 1 and "/search/?" in base_url:
            return base_url.replace("/search/?", "/search/{}/?".format(page_num))
        return super().get_page_url(base_url, page_num)

    def _extract_next_page(self, html_content, current_url, page):
        next_url = super()._extract_next_page(html_content, current_url, page)
        if not next_url and 'href="/search/{}/?'.format(page + 1) in (html_content or ""):
            next_url = self.get_page_url(current_url, page + 1)
        return next_url

    def _pick_thumb(self, img_tag):
        thumb = super()._pick_thumb(img_tag)
        if thumb:
            path = re.sub(r"/\d+x\d+/\d+\.jpg$", "/preview.jpg", thumb.split("?", 1)[0])
            path = re.sub(r"^https?://[^/]+", self.base_url.rstrip("/"), path)
            thumb = path
        return build_thumb_url(thumb, referer=self.base_url) if thumb else thumb
