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
from resources.lib.playback_preferences import order_quality_variants


class Xxdbx(BaseWebsite):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="xxdbx",
            base_url="https://xxdbx.com",
            search_url="https://xxdbx.com/search/{}",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.session = requests.Session()
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )
        self.sort_options = ["Newest", "Most Popular"]
        self.sort_paths = {
            "Newest": "/",
            "Most Popular": "/most-popular",
        }

    def _headers(self, referer=None):
        return {
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": referer or (self.base_url + "/"),
        }

    def make_request(self, url, referer=None):
        try:
            response = self.session.get(url, headers=self._headers(referer), timeout=20)
            if response.status_code == 200:
                return response.text
            self.logger.warning("[XXDBX] HTTP %s for %s", response.status_code, url)
        except Exception as exc:
            self.logger.warning("[XXDBX] Request failed for %s: %s", url, exc)
        return ""

    def _get_sort_key(self):
        try:
            idx = int(self.addon.getSetting("xxdbx_sort_by") or "0")
        except Exception:
            idx = 0
        if not 0 <= idx < len(self.sort_options):
            idx = 0
        return self.sort_options[idx]

    def get_start_url_and_label(self):
        sort_key = self._get_sort_key()
        return urllib.parse.urljoin(self.base_url, self.sort_paths.get(sort_key, "/")), (
            "XXDBX [COLOR yellow]{}[/COLOR]".format(sort_key)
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
        self.addon.setSetting("xxdbx_sort_by", str(idx))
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
        return urllib.parse.urljoin(self.base_url + "/", cleaned)

    def _extract_videos(self, page_html):
        videos = []
        seen = set()
        blocks = re.split(r'(?=<div\b[^>]+class=["\']v["\'])', page_html or "", flags=re.IGNORECASE)
        for block in blocks:
            link_match = re.search(r'<a\b[^>]+href=["\'](/view/\d+[^"\']*)["\']', block, re.IGNORECASE)
            if not link_match:
                continue
            video_url = self._absolute(link_match.group(1))
            if video_url in seen:
                continue
            seen.add(video_url)

            title_match = re.search(r'<div\b[^>]+class=["\']v_title["\'][^>]*>([\s\S]*?)</div>', block, re.IGNORECASE)
            title = html.unescape(re.sub(r"<[^>]+>", " ", title_match.group(1))).strip() if title_match else ""
            title = re.sub(r"\s+", " ", title)
            if not title:
                continue

            thumb_match = re.search(r'<img\b[^>]+class=["\'][^"\']*v_pic[^"\']*["\'][^>]+src=["\']([^"\']+)["\']', block, re.IGNORECASE)
            if not thumb_match:
                thumb_match = re.search(r'<img\b[^>]+src=["\']([^"\']+)["\']', block, re.IGNORECASE)
            thumb = self._absolute(thumb_match.group(1)) if thumb_match else self.icon

            dur_match = re.search(r'<div\b[^>]+class=["\']v_dur["\'][^>]*>([^<]+)</div>', block, re.IGNORECASE)
            duration = dur_match.group(1).strip() if dur_match else ""
            seconds = self.convert_duration(duration)

            tags_match = re.search(r'<div\b[^>]+class=["\']v_tags["\'][^>]*>([\s\S]*?)</div>', block, re.IGNORECASE)
            meta_text = ""
            if tags_match:
                meta_text = html.unescape(re.sub(r"<[^>]+>", " ", tags_match.group(1)))
                meta_text = re.sub(r"\s+", " ", meta_text).strip()

            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            info = {"title": title, "plot": meta_text or title}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb, "info": info})
        return videos

    def _next_page_url(self, current_url, item_count):
        if item_count < 24:
            return ""
        parsed = urllib.parse.urlparse(current_url)
        # Site search returns a single page regardless of ?p=N.
        if parsed.path.startswith("/search/"):
            return ""
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        try:
            current_page = int((query.get("p") or ["1"])[0])
        except ValueError:
            current_page = 1
        query["p"] = [str(current_page + 1)]
        return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(query, doseq=True)))

    def process_content(self, url):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()

        context_menu = self._context_menu(url)
        self.add_dir("Search", "", 5, self.icons.get("search", self.icon), context_menu=context_menu)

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

        next_url = self._next_page_url(url, len(videos))
        if next_url:
            self.add_dir("Next Page", next_url, 2, self.icons.get("default", self.icon), context_menu=context_menu)

        self.end_directory("videos")

    def search(self, query):
        if not query:
            return
        encoded = urllib.parse.quote(query.strip())
        self.process_content(self.search_url.format(encoded))

    def _extract_sources(self, page_html):
        candidates = []
        seen = set()
        for tag in re.findall(r"<source\b[^>]*>", page_html or "", re.IGNORECASE):
            src_match = re.search(r'\bsrc=["\']([^"\']+\.mp4[^"\']*)["\']', tag, re.IGNORECASE)
            if not src_match:
                continue
            stream_url = self._absolute(src_match.group(1))
            if stream_url in seen:
                continue
            seen.add(stream_url)
            title_match = re.search(r'\btitle=["\']([^"\']+)["\']', tag, re.IGNORECASE)
            label = title_match.group(1).strip() if title_match else ""
            if not label:
                q_match = re.search(r"/(\d{3,4})\.mp4", stream_url, re.IGNORECASE)
                label = (q_match.group(1) + "p") if q_match else "mp4"
            candidates.append((label, stream_url))
        return candidates

    def resolve_recording_stream(self, url):
        page_html = self.make_request(url)
        if not page_html:
            return None
        candidates = self._extract_sources(page_html)
        if not candidates:
            return None
        ordered = order_quality_variants(candidates, self.addon)
        stream_url = ordered[0][1]
        return {
            "url": stream_url,
            "headers": {"User-Agent": self.ua, "Referer": url},
            "extension": "mp4",
        }

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("Could not resolve XXDBX video stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return

        headers = urllib.parse.urlencode(resolved["headers"])
        list_item = xbmcgui.ListItem(path="{}|{}".format(resolved["url"], headers))
        list_item.setProperty("IsPlayable", "true")
        list_item.setMimeType("video/mp4")
        list_item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, list_item)
