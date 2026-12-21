#!/usr/bin/env python
# -*- coding: utf-8 -*-

import html
import re
import sys
import urllib.parse

import requests
import xbmcgui
import xbmcplugin

from resources.lib.base_website import BaseWebsite
from resources.lib.resilient_http import fetch_text


class Hentaisea(BaseWebsite):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="hentaisea",
            base_url="https://hentaisea.com/",
            search_url="https://hentaisea.com/search?q={}",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.label = "Hentaisea"
        self.session = requests.Session()
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        )
        self.sort_options = ["Latest Episodes", "Series"]
        # Since 12/2026 the site is no longer WordPress: /videos and /online-stream list
        # /video/<slug> pages, paged with ?page=N.
        self.sort_paths = {
            "Latest Episodes": "/videos",
            "Series": "/online-stream",
        }
        self.blocked_terms = ("shota", "loli", "yaoi")

    def _headers(self, referer=None, accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"):
        return {
            "User-Agent": self.ua,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "identity",
            "Referer": referer or self.base_url,
        }

    def _get(self, url, referer=None):
        try:
            response = self.session.get(url, headers=self._headers(referer), timeout=20, allow_redirects=True)
            if response.status_code == 200:
                return response.text
            self.logger.warning("Hentaisea HTTP %s for %s", response.status_code, url)
        except Exception as exc:
            self.logger.warning("Hentaisea request failed for %s: %s", url, exc)
            self.session = requests.Session()

        return fetch_text(
            url,
            headers=self._headers(referer),
            scraper=None,
            logger=self.logger,
            timeout=20,
            use_windows_curl_fallback=True,
        ) or ""

    def _absolute(self, value, base=None):
        if not value:
            return ""
        value = html.unescape(value).strip()
        if value.startswith("//"):
            value = "https:" + value
        return urllib.parse.urljoin(base or self.base_url, value)

    def _clean(self, value):
        value = re.sub(r"<[^>]+>", " ", value or "")
        return re.sub(r"\s+", " ", html.unescape(value)).strip()

    def _context_menu(self):
        return [
            (
                "Sort by...",
                "RunPlugin({}?mode=7&action=select_sort&website={})".format(sys.argv[0], self.name),
            )
        ]

    def _get_sort_key(self):
        try:
            idx = int(self.addon.getSetting("hentaisea_sort_by") or "0")
        except Exception:
            idx = 0
        if idx < 0 or idx >= len(self.sort_options):
            idx = 0
        return self.sort_options[idx]

    def get_start_url_and_label(self):
        sort_key = self._get_sort_key()
        return self._absolute(self.sort_paths.get(sort_key, "/videos")), "{} [COLOR yellow]{}[/COLOR]".format(self.label, sort_key)

    def get_page_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        parsed = urllib.parse.urlparse(base_url)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        query["page"] = [str(page_num)]
        return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(query, doseq=True)))

    def _is_top_listing(self, url):
        parsed = urllib.parse.urlparse(url or self.base_url)
        return parsed.path.rstrip("/") in ("", "/videos", "/online-stream")

    def _is_allowed(self, text):
        text = (text or "").lower()
        return not any(term in text for term in self.blocked_terms)

    def _extract_videos(self, html_content):
        videos = []
        seen = set()
        blocks = re.findall(r"<article\b[^>]*>[\s\S]{0,16000}?</article>", html_content or "", re.IGNORECASE)
        for block in blocks:
            href_match = re.search(r'<a\b[^>]+href=["\']([^"\']*/video/[^"\']+)["\']', block, re.IGNORECASE)
            if not href_match:
                continue
            video_url = self._absolute(href_match.group(1))
            if not video_url or video_url in seen:
                continue

            img_match = re.search(r"<img\b[^>]*>", block, re.IGNORECASE)
            img_tag = img_match.group(0) if img_match else ""
            title_match = re.search(r'<h3\b[^>]*>\s*<a\b[^>]*>([\s\S]*?)</a>\s*</h3>', block, re.IGNORECASE)
            if not title_match:
                title_match = re.search(r'\s(?:alt|title)=["\']([^"\']+)["\']', img_tag, re.IGNORECASE)
            title = self._clean(title_match.group(1) if title_match else "")
            if not title or not self._is_allowed(title + " " + video_url):
                continue

            seen.add(video_url)
            thumb = ""
            for attr in ("data-src", "data-lazy-src", "src"):
                thumb_match = re.search(r'\s{}=["\']([^"\']+)["\']'.format(attr), img_tag, re.IGNORECASE)
                if thumb_match:
                    thumb = self._absolute(thumb_match.group(1), video_url)
                    break
            if thumb.startswith("data:image/"):
                thumb = self.icon

            duration_match = re.search(r'<span\b[^>]+class=["\'][^"\']*\b(?:runtime|duration|badge--dur)\b[^"\']*["\'][^>]*>([\s\S]*?)</span>', block, re.IGNORECASE)
            duration = self._clean(duration_match.group(1)) if duration_match else ""
            seconds = self.convert_duration(duration)
            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            info = {"title": title, "plot": title}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb or self.icon, "info": info})
        return videos

    def _extract_next_page(self, html_content, current_url, page):
        if re.search(r'\brel=["\']next["\']|[?&]page={}\b'.format(page + 1), html_content or "", re.IGNORECASE):
            return self.get_page_url(current_url, page + 1)
        return None

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()
        target_url = self.get_page_url(url, page)
        html_content = self._get(target_url)
        if not html_content:
            self.notify_error("Could not load Hentaisea listing")
            return self.end_directory("videos")

        context_menu = self._context_menu()
        if page == 1 and self._is_top_listing(url):
            self.add_dir("Search", "", 5, self.icons.get("search", self.icon), context_menu=context_menu)
            self.add_dir("Categories", self.base_url + "tags", 8, self.icons.get("categories", self.icon), context_menu=context_menu)

        videos = self._extract_videos(html_content)
        if not videos:
            self.notify_error("No Hentaisea videos found")
            return self.end_directory("videos")

        for item in videos:
            self.add_link(item["label"], item["url"], 4, item["thumb"], self.fanart, context_menu=context_menu, info_labels=item["info"])

        if self._extract_next_page(html_content, target_url, page):
            self.add_dir("Next Page", url, 2, self.icons.get("default", self.icon), context_menu=context_menu, page=page + 1)
        self.end_directory("videos")

    def process_categories(self, url):
        html_content = self._get(self.base_url + "tags")
        if not html_content:
            self.notify_error("Could not load Hentaisea categories")
            return self.end_directory("videos")

        seen = set()
        for href, title_html in re.findall(r'<a\b[^>]+href=["\']([^"\']*/tag/[^"\']+)["\'][^>]*>([\s\S]*?)</a>', html_content, re.IGNORECASE):
            category_url = self._absolute(href)
            title = self._clean(title_html)
            marker = "{} {}".format(title, category_url)
            if not title or category_url in seen or not self._is_allowed(marker):
                continue
            seen.add(category_url)
            self.add_dir(title, category_url, 2, self.icons.get("categories", self.icon), self.fanart)
        self.end_directory("videos")

    def search(self, query):
        if query:
            self.process_content(self.search_url.format(urllib.parse.quote_plus(query.strip())))

    def resolve_recording_stream(self, url):
        # Each /video/<slug> page names its file (JSON-LD contentUrl, /stream/<id>.mp4).
        if "/video/" not in (url or ""):
            return None
        page_html = self._get(url, referer=self.base_url)
        match = (re.search(r'"contentUrl"\s*:\s*"([^"]+)"', page_html or "")
                 or re.search(r'["\']((?:https?://[^"\']+)?/stream/\d+\.mp4)["\']', page_html or ""))
        if not match:
            return None
        return {
            "url": self._absolute(match.group(1).replace("\\/", "/"), url),
            "headers": self._headers(url, accept="*/*"),
            "extension": "mp4",
        }

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("Could not resolve Hentaisea stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return
        play_url = resolved["url"]
        headers = resolved.get("headers") or {}
        if headers:
            play_url = "{}|{}".format(play_url, urllib.parse.urlencode(headers))
        item = xbmcgui.ListItem(path=play_url)
        item.setProperty("IsPlayable", "true")
        item.setMimeType("video/mp4")
        item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
