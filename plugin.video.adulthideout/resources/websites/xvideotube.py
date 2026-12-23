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


class Xvideotube(BaseWebsite):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="xvideotube",
            base_url="https://x-video.tube",
            search_url="https://x-video.tube/search/{}/1/",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.session = requests.Session()
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        )
        self.sort_options = ["Free Videos", "All Videos"]
        self.sort_paths = {
            "Free Videos": "/free/",
            "All Videos": "/videos/",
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
            self.logger.warning("[X-Video.tube] HTTP %s for %s", response.status_code, url)
        except Exception as exc:
            self.logger.warning("[X-Video.tube] Request failed for %s: %s", url, exc)
        return ""

    def _get_sort_key(self):
        try:
            idx = int(self.addon.getSetting("xvideotube_sort_by") or "0")
        except Exception:
            idx = 0
        if not 0 <= idx < len(self.sort_options):
            idx = 0
        return self.sort_options[idx]

    def get_start_url_and_label(self):
        sort_key = self._get_sort_key()
        return urllib.parse.urljoin(self.base_url, self.sort_paths.get(sort_key, "/free/")), (
            "X-Video.tube [COLOR yellow]{}[/COLOR]".format(sort_key)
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
        self.addon.setSetting("xvideotube_sort_by", str(idx))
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

    def _main_listing_scope(self, page_html):
        """Restrict parsing to the main thumbs__list so sidebar widgets don't repeat across pages."""
        if not page_html:
            return ""
        start = re.search(r'<div\b[^>]+class=["\'][^"\']*thumbs__list[^"\']*["\']', page_html, re.IGNORECASE)
        if not start:
            return page_html
        tail = page_html[start.start():]
        end = re.search(r'<div\b[^>]+class=["\'][^"\']*pagination[^"\']*["\']', tail, re.IGNORECASE)
        return tail[:end.start()] if end else tail

    def _extract_videos(self, page_html):
        scope = self._main_listing_scope(page_html)
        videos = []
        seen = set()
        blocks = re.split(r'(?=<div\b[^>]+class=["\'][^"\']*\bitem\b[^"\']*thumb[^"\']*["\'])', scope, flags=re.IGNORECASE)
        for block in blocks:
            link_match = re.search(
                r'<a\b[^>]+href=["\'](https?://x-video\.tube/video/\d+/[^"\']+|/video/\d+/[^"\']+)["\'][^>]*title=["\']([^"\']+)["\']',
                block,
                re.IGNORECASE,
            )
            if not link_match:
                continue
            video_url = self._absolute(link_match.group(1))
            title = html.unescape(link_match.group(2)).strip()
            if not title or video_url in seen:
                continue
            seen.add(video_url)

            thumb = self.icon
            for attr in ("data-src", "data-webp", "data-original", "src"):
                img_match = re.search(r'<img\b[^>]+{}="([^"]+)"'.format(attr), block, re.IGNORECASE)
                if img_match:
                    candidate = img_match.group(1).strip()
                    if candidate and not candidate.startswith("data:image/gif"):
                        thumb = self._absolute(candidate)
                        break

            dur_match = re.search(
                r'class=["\'][^"\']*(?:duration|time)[^"\']*["\'][^>]*>\s*([0-9:]+)\s*<',
                block,
                re.IGNORECASE,
            )
            duration = dur_match.group(1).strip() if dur_match else ""
            seconds = self.convert_duration(duration)
            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            info = {"title": title, "plot": title}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb, "info": info})
        return videos

    def _extract_next_page(self, page_html, current_url):
        parsed = urllib.parse.urlparse(current_url)
        path = parsed.path or "/free/"
        page_match = re.search(r"^(.*?)/(\d+)/?$", path)
        if page_match:
            base_path = page_match.group(1)
            next_num = int(page_match.group(2)) + 1
        else:
            base_path = path.rstrip("/")
            next_num = 2
        next_path = "{}/{}/".format(base_path, next_num)
        if re.search(r'href=["\'](?:https?://x-video\.tube)?' + re.escape(next_path) + r'["\']', page_html or "", re.IGNORECASE):
            return self._absolute(next_path)
        return ""

    def process_content(self, url):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()

        context_menu = self._context_menu(url)
        self.add_dir("Search", "", 5, self.icons.get("search", self.icon), context_menu=context_menu)
        self.add_dir(
            "Categories",
            self.base_url + "/categories/",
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
        page_html = self.make_request(url or (self.base_url + "/categories/"))
        if not page_html:
            self.end_directory("videos")
            return

        seen = set()
        for href, raw_name in re.findall(
            r'<a\b[^>]+href=["\']((?:https?://x-video\.tube)?/categories/[^/"\']+/)["\'][^>]*title=["\']([^"\']+)["\']',
            page_html,
            re.IGNORECASE,
        ):
            cat_url = self._absolute(href)
            if cat_url in seen:
                continue
            name = html.unescape(raw_name).strip()
            if not name:
                continue
            seen.add(cat_url)
            self.add_dir(name, cat_url, 2, self.icons.get("categories", self.icon))

        self.end_directory("videos")

    def search(self, query):
        if not query:
            return
        slug = urllib.parse.quote(query.strip().replace(" ", "-"))
        self.process_content(self.search_url.format(slug))

    def _decode_kvs_url(self, raw_url, license_code):
        if not raw_url:
            return ""
        if raw_url.startswith("function/0/") and license_code:
            try:
                from resources.lib.decoders.kvs_decoder import kvs_decode_url
                return kvs_decode_url(raw_url, license_code)
            except Exception:
                pass
        return raw_url

    def _extract_sources(self, page_html):
        license_match = re.search(r"license_code\s*:\s*'([^']+)'", page_html or "")
        license_code = license_match.group(1) if license_match else ""
        candidates = []
        seen = set()
        for key in ("video_alt_url3", "video_alt_url2", "video_alt_url", "video_url"):
            m = re.search(r"\b{}\s*:\s*'([^']+)'".format(key), page_html or "")
            if not m:
                continue
            raw_url = html.unescape(m.group(1).strip())
            decoded = self._decode_kvs_url(raw_url, license_code)
            if not decoded or not decoded.startswith(("http://", "https://")):
                continue
            if "preview" in decoded.lower() or decoded in seen:
                continue
            seen.add(decoded)
            txt_match = re.search(r"\b{}_text\s*:\s*'([^']+)'".format(key), page_html or "")
            label = txt_match.group(1).strip() if txt_match else ("1080p" if "_hd" in decoded.lower() else "720p")
            candidates.append((label, decoded))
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
            self.notify_error("Could not resolve X-Video.tube video stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return

        headers = urllib.parse.urlencode(resolved["headers"])
        list_item = xbmcgui.ListItem(path="{}|{}".format(resolved["url"], headers))
        list_item.setProperty("IsPlayable", "true")
        list_item.setMimeType("video/mp4")
        list_item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, list_item)
