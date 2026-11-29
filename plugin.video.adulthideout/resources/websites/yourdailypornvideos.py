#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re
import urllib.parse
import xml.etree.ElementTree as ET

import requests
import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.core_transport import bypass
from resources.lib.kvs_tube import KVSTubeWebsite
from resources.lib.proxy_utils import PlaybackGuard, ProxyController
from resources.lib.resolvers import resolver
from resources.lib.thumb_proxy import build_thumb_url


class YourDailyPornVideos(KVSTubeWebsite):
    label = "YourDailyPornVideos"
    use_playback_proxy = True
    sort_options = ["Latest"]
    sort_paths = {"Latest": "/"}
    categories_path = None
    models_path = None
    video_path_markers = ("/",)
    sitemap_page_size = 24
    sitemap_path = re.compile(r"/post-sitemap(\d*)\.xml")

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="yourdailypornvideos",
            base_url="https://yourdailypornvideos.ws/",
            search_url="https://yourdailypornvideos.ws/?s={}",
            addon_handle=addon_handle,
            addon=addon,
        )

    def get_page_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        parsed = urllib.parse.urlparse(base_url)
        path = re.sub(r"/page/\d+/?$", "/", parsed.path)
        path = path.rstrip("/") + "/page/{}/".format(page_num)
        return urllib.parse.urlunparse(
            (parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, parsed.fragment)
        )

    def _is_top_listing(self, url):
        parsed = urllib.parse.urlparse(url or self.base_url)
        return parsed.path in ("", "/") and not parsed.query

    def _post_sitemap_number(self, url):
        parsed = urllib.parse.urlsplit(url)
        host = urllib.parse.urlsplit(self.base_url).netloc
        if parsed.scheme != "https" or parsed.netloc != host or parsed.query or parsed.fragment:
            return None
        match = self.sitemap_path.fullmatch(parsed.path)
        return int(match.group(1) or 1) if match else None

    def _load_sitemap(self, url):
        limit = 4 * 1024 * 1024
        headers = self._headers(accept="application/xml,text/xml")
        try:
            with bypass(), self.session.get(
                url, headers=headers, timeout=(4, 8), stream=True, allow_redirects=False,
            ) as response:
                if response.status_code != 200 or response.headers.get("cf-mitigated") == "challenge":
                    return None
                data = bytearray()
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    data.extend(chunk)
                    if len(data) > limit:
                        return None
            return ET.fromstring(data.lstrip())
        except (requests.RequestException, OSError, ET.ParseError) as exc:
            self.logger.warning("YourDailyPornVideos sitemap unavailable: %s", type(exc).__name__)
        return None

    def _post_sitemaps(self):
        index = self._load_sitemap(self._absolute("/sitemap_index.xml"))
        if index is None:
            return []
        maps = {}
        for entry in index.findall("{*}sitemap"):
            url = (entry.findtext("{*}loc") or "").strip()
            number = self._post_sitemap_number(url)
            if number is not None:
                maps[url] = number
        # WordPress publishes the oldest posts in the unnumbered first sitemap.
        return sorted(maps, key=maps.get, reverse=True)

    def _sitemap_items(self, sitemap):
        host = urllib.parse.urlsplit(self.base_url).netloc
        items = {}
        for entry in sitemap.findall("{*}url"):
            url = (entry.findtext("{*}loc") or "").strip()
            parts = urllib.parse.urlsplit(url)
            slug = parts.path.rstrip("/").rsplit("/", 1)[-1]
            if parts.scheme != "https" or parts.netloc != host or not slug or url in items:
                continue
            title = urllib.parse.unquote(slug).replace("-", " ").strip()
            image = (entry.findtext("{*}image/{*}loc") or "").strip()
            items[url] = (entry.findtext("{*}lastmod") or "", title, url, image)
        return sorted(items.values(), key=lambda item: item[0], reverse=True)

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP":
            url = self.base_url
        home = self._is_top_listing(url)
        if not home and self._post_sitemap_number(url) is None:
            return super().process_content(url, page=page)

        sitemaps = self._post_sitemaps() if home else []
        sitemap_url = (sitemaps[0] if sitemaps else None) if home else url
        sitemap = self._load_sitemap(sitemap_url) if sitemap_url else None
        items = self._sitemap_items(sitemap) if sitemap is not None else []
        start = (page - 1) * self.sitemap_page_size
        end = start + self.sitemap_page_size
        if not items[start:end]:
            if home:
                return super().process_content(url, page=page)
            self.notify_error("Could not load YourDailyPornVideos catalog page")
            return self.end_directory("videos")

        context_menu = self._context_menu(self.base_url)
        if home:
            self.add_dir("Search", "", 5, self.icons.get("search", self.icon), context_menu=context_menu)
        for _, title, video_url, image in items[start:end]:
            thumb = build_thumb_url(image, referer=self.base_url) if image.startswith("https://") else self.icon
            self.add_link(title, video_url, 4, thumb, self.fanart, context_menu=context_menu,
                          info_labels={"title": title, "plot": title})

        next_url, next_page = sitemap_url, page + 1
        if end >= len(items):
            sitemaps = sitemaps or self._post_sitemaps()
            next_url = None
            if sitemap_url in sitemaps:
                next_index = sitemaps.index(sitemap_url) + 1
                if next_index < len(sitemaps):
                    next_url = sitemaps[next_index]
            next_page = 1
        if next_url:
            self.add_dir("Next Page", next_url, 2, self.icons.get("default", self.icon),
                         context_menu=context_menu, page=next_page)
        return self.end_directory("videos")

    def _extract_videos(self, html_content):
        videos = []
        seen = set()
        pattern = re.compile(
            r'class=["\'][^"\']*\bentry-title\b[^"\']*["\'][^>]*>[\s\S]{0,500}?'
            r'<a\b[^>]+href=["\']([^"\']+)["\'][^>]+title=["\']([^"\']+)["\']',
            re.IGNORECASE,
        )
        for title_match in pattern.finditer(html_content or ""):
            video_url = self._absolute(title_match.group(1))
            if urllib.parse.urlparse(video_url).netloc != urllib.parse.urlparse(self.base_url).netloc or video_url in seen:
                continue
            title = self._clean(title_match.group(2))
            context = (html_content or "")[max(0, title_match.start() - 2200):title_match.start()]
            images = list(re.finditer(r"<img\b[^>]*>", context, re.IGNORECASE))
            img = images[-1] if images else None
            thumb = self._pick_thumb(img.group(0) if img else "")
            if thumb:
                thumb = build_thumb_url(thumb.strip(), referer=self.base_url)
            seen.add(video_url)
            videos.append({
                "label": title,
                "url": video_url,
                "thumb": thumb or self.icon,
                "info": {"title": title, "plot": title},
            })
        return videos

    def _extract_next_page(self, html_content, current_url, page):
        expected = self.get_page_url(current_url, page + 1)
        return expected if "/page/{}/".format(page + 1) in (html_content or "") else None

    def _mirror_urls(self, content):
        mirrors = []
        values = re.findall(
            r'''(?:src|data-src|data-lazy-src|href)\s*=\s*["']([^"']+)["']''',
            content or "",
            re.IGNORECASE,
        )
        values.extend(re.findall(r'''https?://[^"'< >\s]+''', content or "", re.IGNORECASE))
        for value in values:
            clean = urllib.parse.urljoin(self.base_url, value.replace("&amp;", "&").strip())
            if resolver.resolver_entry_for_url(clean) and clean not in mirrors:
                mirrors.append(clean)
        return mirrors

    def resolve_recording_stream(self, url):
        content = self._get(url, referer=self.base_url)
        stream, headers, _ = resolver.resolve_first_working(
            self._mirror_urls(content),
            referer=url,
            headers=self._headers(url, accept="*/*"),
            addon=self.addon,
        )
        return {"url": stream, "headers": headers, "extension": "mp4"} if stream else None

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("Could not resolve YourDailyPornVideos stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return
        headers = resolved.get("headers") or {}
        controller = ProxyController(
            resolved["url"],
            upstream_headers=headers,
            use_urllib=True,
            probe_size=True,
        )
        play_url = controller.start()
        PlaybackGuard(xbmc.Player(), xbmc.Monitor(), play_url, controller).start()
        item = xbmcgui.ListItem(path=play_url)
        item.setProperty("IsPlayable", "true")
        item.setMimeType("video/mp4")
        item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
