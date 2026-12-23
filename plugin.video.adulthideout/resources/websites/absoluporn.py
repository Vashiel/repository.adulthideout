# -*- coding: utf-8 -*-
import html
import re
import sys
import urllib.parse

import requests
import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.base_website import BaseWebsite


class Absoluporn(BaseWebsite):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="absoluporn",
            base_url="https://www.absoluporn.com",
            search_url="https://www.absoluporn.com/en/search-{}-1.html",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.session = requests.Session()
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )
        self.sort_options = ["Newest", "Top Rated", "Most Viewed", "Longest"]
        self.sort_paths = {
            "Newest": "/en/wall-date-1.html",
            "Top Rated": "/en/wall-note-1.html",
            "Most Viewed": "/en/wall-main-1.html",
            "Longest": "/en/wall-time-1.html",
        }

    def _headers(self, referer=None):
        return {
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": referer or (self.base_url + "/en/wall-date-1.html"),
        }

    def make_request(self, url, referer=None):
        try:
            response = self.session.get(url, headers=self._headers(referer), timeout=20)
            if response.status_code == 200:
                return response.text
            self.logger.warning("[AbsoluPorn] HTTP %s for %s", response.status_code, url)
        except Exception as exc:
            self.logger.warning("[AbsoluPorn] Request failed for %s: %s", url, exc)
        return ""

    def _get_sort_key(self):
        try:
            idx = int(self.addon.getSetting("absoluporn_sort_by") or "0")
        except Exception:
            idx = 0
        if not 0 <= idx < len(self.sort_options):
            idx = 0
        return self.sort_options[idx]

    def get_start_url_and_label(self):
        sort_key = self._get_sort_key()
        return urllib.parse.urljoin(self.base_url, self.sort_paths.get(sort_key, "/en/wall-date-1.html")), (
            "AbsoluPorn [COLOR yellow]{}[/COLOR]".format(sort_key)
        )

    def _context_menu(self, original_url=None):
        suffix = ""
        if original_url:
            suffix = "&original_url={}".format(urllib.parse.quote_plus(original_url))
        return [
            (
                "Sort by...",
                "RunPlugin({}?mode=7&action=select_sort_order&website={}{})".format(
                    sys.argv[0], self.name, suffix
                ),
            )
        ]

    def select_sort_order(self, original_url=None):
        try:
            preselect_idx = self.sort_options.index(self._get_sort_key())
        except ValueError:
            preselect_idx = 0
        idx = xbmcgui.Dialog().select("Sort by...", self.sort_options, preselect=preselect_idx)
        if idx == -1:
            return
        self.addon.setSetting("absoluporn_sort_by", str(idx))
        new_url, _ = self.get_start_url_and_label()
        xbmc.executebuiltin(
            "Container.Update({}?mode=2&website={}&url={})".format(
                sys.argv[0], self.name, urllib.parse.quote_plus(new_url)
            )
        )

    def _absolute(self, url):
        if not url:
            return ""
        cleaned = html.unescape(url.strip())
        if cleaned.startswith("//"):
            return "https:" + cleaned
        return urllib.parse.urljoin(self.base_url + "/en/", cleaned)

    def _extract_videos(self, page_html):
        videos = []
        seen = set()
        blocks = re.split(r'(?=<div\b[^>]+class=["\']thumb-main["\'])', page_html or "", flags=re.IGNORECASE)
        for block in blocks:
            title_link = re.search(
                r'<a\b[^>]+href=["\']([^"\']*video\d*-\d+\.html)["\'][^>]*title=["\']([^"\']+)["\']',
                block,
                re.IGNORECASE,
            )
            if not title_link:
                continue
            video_url = self._absolute(title_link.group(1))
            title = html.unescape(title_link.group(2)).strip()
            if not title or video_url in seen:
                continue
            seen.add(video_url)

            img_match = re.search(r'<img\b[^>]+src=["\']([^"\']+)["\']', block, re.IGNORECASE)
            thumb = self._absolute(img_match.group(1)) if img_match else self.icon

            time_match = re.search(r'<div\b[^>]+class=["\']time["\'][^>]*>([^<]+)</div>', block, re.IGNORECASE)
            duration = time_match.group(1).strip() if time_match else ""
            seconds = self.convert_duration(duration)

            hd_match = re.search(r'<div\b[^>]+class=["\'](?:fullhd|hd)["\'][^>]*>([^<]+)</div>', block, re.IGNORECASE)
            quality = hd_match.group(1).strip() if hd_match else ""

            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            plot = "{} ({})".format(title, quality) if quality else title
            info = {"title": title, "plot": plot}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb, "info": info})
        return videos

    def _extract_next_page(self, page_html, current_url):
        match = re.search(r"^(.*-)(\d+)(\.html)$", current_url, re.IGNORECASE)
        if not match:
            return ""
        prefix, page_str, suffix = match.groups()
        next_num = int(page_str) + 1
        next_url = "{}{}{}".format(prefix, next_num, suffix)
        next_slug = next_url.rsplit("/", 1)[-1]
        if re.search(r'href=["\'][^"\']*' + re.escape(next_slug) + r'["\']', page_html or "", re.IGNORECASE):
            return next_url
        return ""

    def process_content(self, url):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()

        context_menu = self._context_menu(url)
        self.add_dir("Search", "", 5, self.icons.get("search", self.icon), context_menu=context_menu)
        self.add_dir(
            "Categories",
            self.base_url + "/en/lettre-tag.html",
            8,
            self.icons.get("categories", self.icon),
            context_menu=context_menu,
        )

        page_html = self.make_request(url)
        if not page_html:
            self.end_directory("videos")
            return

        videos = self._extract_videos(page_html)
        for video in videos:
            self.add_link(
                video["label"],
                video["url"],
                4,
                video["thumb"],
                self.fanart,
                context_menu=context_menu,
                info_labels=video["info"],
            )

        next_url = self._extract_next_page(page_html, url)
        if next_url:
            self.add_dir("Next Page", next_url, 2, self.icons.get("default", self.icon), context_menu=context_menu)

        self.end_directory("videos")

    def process_categories(self, url):
        page_html = self.make_request(url or (self.base_url + "/en/lettre-tag.html"))
        if not page_html:
            self.end_directory("videos")
            return

        seen = set()
        for href, raw_name in re.findall(
            r'<a\b[^>]+href=["\']([^"\']*tag-[^"\']+-1\.html)["\'][^>]*>(.*?)</a>',
            page_html,
            re.IGNORECASE | re.DOTALL,
        ):
            cat_url = self._absolute(href)
            if cat_url in seen:
                continue
            name = html.unescape(re.sub(r"<[^>]+>", "", raw_name)).strip()
            if not name:
                continue
            seen.add(cat_url)
            self.add_dir(name, cat_url, 2, self.icons.get("categories", self.icon))

        self.end_directory("videos")

    def search(self, query):
        if not query:
            return
        slug = re.sub(r"\s+", "-", query.strip())
        self.process_content(self.search_url.format(urllib.parse.quote(slug, safe="-")))

    def _extract_stream_url(self, page_html):
        source_match = re.search(
            r'<source\b[^>]+src=["\'](https?://[^"\']+\.mp4[^"\']*)["\']',
            page_html or "",
            re.IGNORECASE,
        )
        if source_match:
            return html.unescape(source_match.group(1).strip())
        for candidate in re.findall(r'https?://[^\s"\'<>]+\.mp4[^\s"\'<>]*', page_html or "", re.IGNORECASE):
            if "download.php" not in candidate.lower():
                return html.unescape(candidate.strip())
        return ""

    def resolve_recording_stream(self, url):
        page_html = self.make_request(url)
        if not page_html:
            return None
        stream_url = self._extract_stream_url(page_html)
        if not stream_url:
            return None
        return {
            "url": stream_url,
            "headers": {"User-Agent": self.ua, "Referer": url},
            "extension": "mp4",
        }

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("Could not resolve AbsoluPorn video stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return

        headers = urllib.parse.urlencode(resolved["headers"])
        list_item = xbmcgui.ListItem(path="{}|{}".format(resolved["url"], headers))
        list_item.setProperty("IsPlayable", "true")
        list_item.setMimeType("video/mp4")
        list_item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, list_item)
