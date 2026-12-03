#!/usr/bin/env python
# -*- coding: utf-8 -*-

from resources.lib.core_transport import bypass
from resources.lib.kvs_tube import KVSTubeWebsite
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET


_SITEMAP_CACHE = {"ts": 0.0, "locs": [], "pages": {}}
_CACHE_TTL = 600.0


class YesPornVIP(KVSTubeWebsite):
    label = "YesPornVIP"
    request_retries = 4
    next_page_full_count = 19
    sort_options = ["Latest", "Most Viewed", "Top Rated", "Longest"]
    sort_paths = {
        "Latest": "/",
        "Most Viewed": "/most-popular/",
        "Top Rated": "/top-rated/",
        "Longest": "/longest/",
    }
    search_path = "/search/{}/"
    categories_path = None
    models_path = "/models/"
    video_path_markers = ("/video/",)
    category_path_markers = ("/categories/", "/tags/")

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="yespornvip",
            base_url="https://yesporn.vip/",
            search_url="https://yesporn.vip/search/{}/",
            addon_handle=addon_handle,
            addon=addon,
        )

    def _absolute(self, value):
        url = super(YesPornVIP, self)._absolute(value)
        parsed = urllib.parse.urlparse(url)
        if parsed.netloc.lower() == "yesnn.b-cdn.net":
            return urllib.parse.urlunparse(("https", "yesporn.vip", parsed.path, parsed.params, parsed.query, parsed.fragment))
        return url

    def get_page_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        parsed = urllib.parse.urlparse(base_url)
        path = parsed.path.rstrip("/")
        if path in ("", "/"):
            path = "/latest-updates"
        if path.endswith("/latest-updates") or path.endswith("/most-popular") or path.endswith("/top-rated") or path.endswith("/longest") or path.endswith("/models"):
            path = "{}/{}/".format(path, page_num)
            return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, parsed.fragment))
        return super(YesPornVIP, self).get_page_url(base_url, page_num)

    def _load_xml(self, url):
        try:
            with bypass():
                resp = self.session.get(
                    url,
                    headers=self._headers(accept="application/xml,text/xml"),
                    timeout=(5, 12),
                )
            if resp.status_code != 200 or not resp.content:
                return None
            return ET.fromstring(resp.content.lstrip())
        except Exception:
            return None

    def _video_sitemap_urls(self):
        now = time.monotonic()
        if _SITEMAP_CACHE["locs"] and (now - _SITEMAP_CACHE["ts"]) < _CACHE_TTL:
            return list(_SITEMAP_CACHE["locs"])
        root = self._load_xml(self._absolute("/sitemap.xml"))
        if root is None:
            return []
        locs = []
        for entry in root.findall("{*}sitemap"):
            loc = (entry.findtext("{*}loc") or "").strip()
            if "type=videos" in loc.lower():
                locs.append(loc)

        def _sort_key(u):
            m = re.search(r"from_links_videos=(\d+)", u)
            return int(m.group(1)) if m else 0

        locs.sort(key=_sort_key, reverse=True)
        _SITEMAP_CACHE["locs"] = locs
        _SITEMAP_CACHE["ts"] = now
        return list(locs)

    def _sitemap_entries(self, sitemap_url):
        now = time.monotonic()
        cached = _SITEMAP_CACHE["pages"].get(sitemap_url)
        if cached and (now - cached[0]) < _CACHE_TTL:
            return cached[1]
        root = self._load_xml(sitemap_url)
        if root is None:
            return []
        entries = []
        for url_el in root.findall("{*}url"):
            loc = (url_el.findtext("{*}loc") or "").strip()
            if not loc:
                continue
            title = (
                url_el.findtext("{*}video/{*}title")
                or url_el.findtext("{*}image/{*}caption")
                or ""
            ).strip()
            if not title:
                slug = urllib.parse.urlsplit(loc).path.rstrip("/").rsplit("/", 1)[-1]
                title = urllib.parse.unquote(slug).replace("-", " ").strip()
            thumb = (
                url_el.findtext("{*}video/{*}thumbnail_loc")
                or url_el.findtext("{*}image/{*}loc")
                or ""
            ).strip()
            dur_raw = (url_el.findtext("{*}video/{*}duration") or "").strip()
            try:
                dur_sec = int(dur_raw) if dur_raw else 0
            except ValueError:
                dur_sec = 0
            entries.append((title, loc, thumb, dur_sec))
        _SITEMAP_CACHE["pages"][sitemap_url] = (now, entries)
        return entries

    def _search_via_sitemap(self, query, page=1, per_page=24):
        tokens = re.findall(r"\w+", (query or "").lower())
        if not tokens:
            return [], False
        matches = []
        seen = set()
        limit = page * per_page + 1
        for sm_url in self._video_sitemap_urls():
            for title, loc, thumb, dur_sec in self._sitemap_entries(sm_url):
                if loc in seen:
                    continue
                haystack = (title + " " + loc).lower()
                if all(tok in haystack for tok in tokens):
                    seen.add(loc)
                    matches.append((title, loc, thumb, dur_sec))
                    if len(matches) >= limit:
                        start = (page - 1) * per_page
                        return matches[start:start + per_page], True
        start = (page - 1) * per_page
        return matches[start:start + per_page], len(matches) > start + per_page

    def process_content(self, url, page=1):
        if "/search/" not in (url or "").lower():
            return super(YesPornVIP, self).process_content(url, page=page)

        context_menu = self._context_menu(url)
        target_url = self.get_page_url(url, page)
        html_content = self._get(target_url)
        videos = self._extract_videos(html_content) if html_content else []
        if videos:
            for item in videos:
                self.add_link(
                    item["label"], item["url"], 4, item["thumb"], self.fanart,
                    context_menu=context_menu, info_labels=item["info"],
                )
            next_url = self._extract_next_page(html_content, target_url, page)
            if not next_url and self.next_page_full_count and len(videos) >= self.next_page_full_count:
                next_url = self.get_page_url(target_url, page + 1)
            if next_url:
                self.add_dir("Next Page", url, 2, self.icons.get("default", self.icon), context_menu=context_menu, page=page + 1)
            return self.end_directory("videos")

        m_q = re.search(r"/search/([^/?#]+)", url or "", re.IGNORECASE)
        query = urllib.parse.unquote_plus(m_q.group(1)).strip() if m_q else ""
        matches, has_next = self._search_via_sitemap(query, page=page)
        if not matches:
            self.notify_error("No {} videos found".format(self.label or self.name))
            return self.end_directory("videos")

        for title, loc, thumb, dur_sec in matches:
            info = {"title": title, "plot": title}
            if dur_sec:
                info["duration"] = dur_sec
            self.add_link(
                title, loc, 4, self._absolute(thumb) or self.icon, self.fanart,
                context_menu=context_menu, info_labels=info,
            )
        if has_next:
            self.add_dir("Next Page", url, 2, self.icons.get("default", self.icon), context_menu=context_menu, page=page + 1)
        return self.end_directory("videos")
