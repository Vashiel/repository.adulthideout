#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re
import urllib.parse
import xbmcgui
import xbmcplugin
import xbmcaddon
import sys
import os
import html
import requests
from resources.lib.base_website import BaseWebsite
from resources.lib.catalog_search import (
    CATALOG_SEARCH_MORE, add_catalog_continuation, resume_catalog_search, search_catalog,
)
from resources.lib.core_transport import bypass

try:
    addon_path = xbmcaddon.Addon().getAddonInfo('path')
    vendor_path = os.path.join(addon_path, 'resources', 'lib', 'vendor')
    if vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)
except Exception:
    pass

import cloudscraper


class CumLouder(BaseWebsite):
    
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="cumlouder",
            base_url="https://www.cumlouder.com",
            search_url="https://www.cumlouder.com/porn-videos/{}/",
            addon_handle=addon_handle,
            addon=addon
        )
        self.scraper = cloudscraper.create_scraper(browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True})
        self.scraper.cookies.set('disclaimer-confirmed', '1', domain='www.cumlouder.com')
        
        self.logo = os.path.join(self.addon.getAddonInfo('path'), 'resources', 'logos', 'cumlouder.png')
        self.icons['default'] = self.logo
        self.icons['search'] = os.path.join(self.addon.getAddonInfo('path'), 'resources', 'logos', 'search.png')
        self.icons['categories'] = os.path.join(self.addon.getAddonInfo('path'), 'resources', 'logos', 'categories.png')

        # Sorting Options
        self.sort_options = ["Newest", "Most Viewed"]
        self.sort_paths = {
            "Newest": "/series/newest/",
            "Most Viewed": "/series/popular/"
        }

    def make_request(self, url):
        try:
            self.logger.info(f"Requesting: {url}")
            response = self.scraper.get(url, timeout=10)
            if response.status_code == 200:
                return response.text
            else:
                self.logger.error(f"Request failed: {response.status_code}")
                return None
        except Exception as e:
            self.logger.error(f"Request error: {e}")
            return None

    def get_listing(self, url, html_content=None):
        if url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()

        if html_content is None:
            html_content = self.make_request(url)
        if not html_content:
            return []

        videos = []
        pattern = re.compile(
            r'(<a\b[^>]*class=["\'][^"\']*\bmuestra-escena\b[^"\']*["\'][^>]*>)([\s\S]*?)</a>',
            re.IGNORECASE,
        )
        seen = set()
        for match in pattern.finditer(html_content):
            opening, block = match.groups()
            href_match = re.search(r'href=["\']([^"\']+)', opening, re.IGNORECASE)
            if not href_match or "/porn-video/" not in href_match.group(1):
                continue
            video_url = urllib.parse.urljoin(
                self.base_url, html.unescape(href_match.group(1))
            )
            if video_url in seen:
                continue
            seen.add(video_url)

            img_match = re.search(
                r'<img\b[^>]*data-src=["\']([^"\']+)["\']', block, re.IGNORECASE
            ) or re.search(
                r'<img\b[^>]*src=["\']([^"\']+)["\']', block, re.IGNORECASE
            )
            thumb = img_match.group(1) if img_match else self.icons['default']

            title_match = re.search(
                r'<img\b[^>]*alt=["\']([^"\']+)["\']', block, re.IGNORECASE
            ) or re.search(
                r'<h[1-6][^>]*>(.*?)</h[1-6]>', block, re.IGNORECASE | re.DOTALL
            )
            title = html.unescape(
                re.sub(r'<[^>]+>', '', title_match.group(1))
            ).strip() if title_match else "CumLouder Video"

            duration_match = re.search(
                r'class=["\']minutos["\'][^>]*>[\s\S]*?(\d{1,2}:\d{2})(?:\s*[mh])?\s*</span>',
                block,
                re.IGNORECASE,
            )
            duration = duration_match.group(1) if duration_match else ""

            label = f"{title} [COLOR lime]({duration})[/COLOR]" if duration else title
            videos.append({"label": label, "url": video_url, "thumb": thumb, "info": {"title": title, "plot": title}})
        return videos

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()

        if url == "SEARCH_MENU":
            self.end_directory()
            return

        html_content = self.make_request(url)
        if not html_content:
            self.notify_error("Failed to load page")
            self.end_directory()
            return

        videos = self.get_listing(url, html_content=html_content)
        self._add_videos(videos)
        next_url = self._next_url(html_content, url)
        if next_url:
            self.add_dir("Next Page >>", next_url, 2, self.icons['default'])

        self.end_directory()

    def _add_videos(self, videos):
        for v in videos:
            self.add_link(v['label'], v['url'], 4, v['thumb'], self.fanart, info_labels=v['info'])

    def _next_url(self, html_content, url):
        parsed_path = urllib.parse.urlparse(url).path.rstrip("/")
        page_match = re.search(r"/(\d+)$", parsed_path)
        current_page = int(page_match.group(1)) if page_match else 1
        listing_path = parsed_path[:page_match.start()] if page_match else parsed_path
        next_path = "{}/{}".format(listing_path, current_page + 1)
        for anchor in re.findall(
            r'<a\b[^>]*class=["\'][^"\']*\bbtn-pagination\b[^"\']*["\'][^>]*>',
            html_content,
            re.IGNORECASE,
        ):
            href = re.search(r'\shref=["\']([^"\']+)["\']', anchor, re.IGNORECASE)
            if href:
                candidate = urllib.parse.urljoin(self.base_url, html.unescape(href.group(1)))
                parts = urllib.parse.urlsplit(candidate)
                if parts.netloc == urllib.parse.urlsplit(self.base_url).netloc and parts.path.rstrip("/") == next_path:
                    return candidate
        return None

    def handle_search_entry(self, url, mode, name, action=None):
        if action == CATALOG_SEARCH_MORE:
            return resume_catalog_search(self, url)
        return super().handle_search_entry(url, mode, name, action)

    def search(self, query, catalog_url=None):
        if not query or not query.strip():
            return

        with requests.Session() as session:
            session.headers.update({
                "User-Agent": self.scraper.headers.get("User-Agent", "Mozilla/5.0"),
                "Referer": self.base_url + "/",
                "Accept-Language": "en-US,en;q=0.9",
            })

            def read_page(url):
                try:
                    with bypass():
                        response = session.get(url, timeout=(4, 6))
                except requests.RequestException:
                    return [], None
                if response.status_code != 200 or response.headers.get("cf-mitigated") == "challenge":
                    return [], None
                if urllib.parse.urlsplit(response.url).path.rstrip("/") == "/404":
                    return [], None
                content = response.text
                return self.get_listing(url, html_content=content), self._next_url(content, url)

            if not catalog_url:
                slug = urllib.parse.quote("-".join(query.lower().split()), safe="")
                tag_url = self.search_url.format(slug)
                videos, next_url = read_page(tag_url)
                if videos:
                    self._add_videos(videos)
                    if next_url:
                        self.add_dir("Next Page >>", next_url, 2, self.icons['default'])
                    return self.end_directory()
                catalog_url, _ = self.get_start_url_and_label()

            videos, pages, next_url = search_catalog(
                query, catalog_url, read_page, lambda item: item['info']['title'], base_url=self.base_url,
            )

        self._add_videos(videos)
        if pages:
            self.notify_info("{} matches in {} catalog pages".format(len(videos), pages))
            add_catalog_continuation(self, query, next_url)
        else:
            self.notify_error("Could not load the CumLouder catalog for search")

        self.end_directory()

    def play_video(self, url):
        html_content = self.make_request(url)
        if not html_content:
            self.notify_error("Failed to load video page")
            return

        video_match = re.search(r'<source\s+[^>]*src=["\']([^"\']+)["\']', html_content, re.IGNORECASE)
        if not video_match:
            video_match = re.search(r'file:\s*["\']([^"\']+)["\']', html_content, re.IGNORECASE)

        if video_match:
            stream_url = html.unescape(video_match.group(1))
            item = xbmcgui.ListItem(path=stream_url)
            item.setProperty('IsPlayable', 'true')
            item.setMimeType('video/mp4')
            xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
        else:
            self.notify_error("Video stream not found")
