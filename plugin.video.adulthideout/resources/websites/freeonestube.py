#!/usr/bin/env python
# -*- coding: utf-8 -*-

import html
import json
import re
import urllib.parse

import requests
import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.base_website import BaseWebsite
from resources.lib.proxy_utils import PlaybackGuard, ProxyController


class Freeonestube(BaseWebsite):
    SEARCH_API = "https://search.fsmgo.com/multi_search"
    COLLECTION = "freeonestube-com_videos_alias"
    VIDEO_FILTER = "(status:=active && genre:=straight) && is_shorts:=false"
    PAGE_SIZE = 24

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="freeonestube",
            base_url="https://freeonestube.com",
            search_url="https://freeonestube.com/?s={}",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.categories_url = self.base_url + "/categories/"
        self._api_key = None
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": self.base_url + "/",
        })

    def make_request(self, url):
        try:
            response = self.session.get(url, timeout=20)
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            self.logger.warning("FreeOnesTube page request failed: %s", exc)
            return ""

    def _public_search_key(self):
        page = self.make_request(self.base_url + "/")
        match = re.search(r"\bvar\s+typesenseSettings\s*=\s*", page)
        if match:
            try:
                settings, _ = json.JSONDecoder().raw_decode(page, match.end())
                if settings.get("host") == "search.fsmgo.com" and settings.get("protocol") == "https":
                    key = settings.get("apiKey")
                    if isinstance(key, str) and key:
                        return key
            except (ValueError, AttributeError):
                pass
        self.logger.warning("FreeOnesTube public search settings are unavailable")
        return None

    def _query_catalog(self, **filters):
        if self._api_key is None:
            self._api_key = self._public_search_key()
        if not self._api_key:
            return {}

        query = {
            "collection": self.COLLECTION,
            "q": "*",
            "query_by": "title,performers,tags",
            "filter_by": self.VIDEO_FILTER,
        }
        query.update(filters)
        try:
            response = self.session.post(
                self.SEARCH_API,
                json={"searches": [query]},
                headers={"X-Typesense-Api-Key": self._api_key, "Origin": self.base_url},
                allow_redirects=False,
                timeout=20,
            )
            if response.status_code != 200:
                self.logger.warning("FreeOnesTube search HTTP %s", response.status_code)
                return {}
            result = response.json()["results"][0]
            if not isinstance(result, dict) or result.get("code"):
                self.logger.warning("FreeOnesTube search returned an invalid result")
                return {}
            return result
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            self.logger.warning("FreeOnesTube search failed (%s)", type(exc).__name__)
            return {}

    def _categories(self):
        result = self._query_catalog(per_page=0, facet_by="categories", max_facet_values=500)
        facets = result.get("facet_counts") or []
        counts = facets[0]["counts"] if facets else []
        return sorted((count["value"] for count in counts), key=str.casefold)

    def process_categories(self, url):
        for name in self._categories():
            params = urllib.parse.urlencode({"ah_category": name})
            category_url = self.base_url + "/?" + params
            self.add_dir(name, category_url, 2, self.icons["categories"])
        self.end_directory(content_type="files")

    def search(self, query):
        if query and query.strip():
            self.process_content(self.search_url.format(urllib.parse.quote_plus(query.strip())))

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP":
            url = self.base_url
        parsed = urllib.parse.urlsplit(url)
        params = urllib.parse.parse_qs(parsed.query)
        query = params.get("s", [""])[0].strip()
        category = params.get("ah_category", [""])[0]
        path = parsed.path.rstrip("/")

        # Saved listings used WordPress page paths and category slugs.
        old_page = re.search(r"/page/([1-9][0-9]*)$", path)
        if old_page:
            if page == 1:
                page = int(old_page[1])
            path = path[:old_page.start()]
        if not category and path.startswith("/category/"):
            slug = urllib.parse.unquote(path.split("/")[-1])
            category = next(
                (name for name in self._categories() if re.sub(r"[^\w]+", "-", name.casefold()).strip("-") == slug),
                slug,
            )

        if not query:
            self.add_dir("[COLOR blue]Search[/COLOR]", "", 5, self.icons["search"])
            self.add_dir("[COLOR yellow]Categories[/COLOR]", self.categories_url, 8, self.icons["categories"])

        video_filter = self.VIDEO_FILTER
        if category:
            if "`" in category:
                self.notify_error("Invalid FreeOnesTube category")
                self.end_directory("videos")
                return
            video_filter += " && categories:=`{}`".format(category)
        sort_by = "release_date_timestamp:desc"
        if query:
            sort_by = "_text_match:desc," + sort_by
        result = self._query_catalog(
            q=query or "*",
            filter_by=video_filter,
            page=page,
            per_page=self.PAGE_SIZE,
            sort_by=sort_by,
            include_fields="slug,title,length,teaser_mini,teaser",
        )
        if not result:
            self.notify_error("FreeOnesTube listing is unavailable")
        self._render_video_list(result.get("hits", []))

        if page * self.PAGE_SIZE < result.get("found", 0):
            self.add_dir("[COLOR blue]Next Page >>[/COLOR]", url, 2, self.icons["default"], page=page + 1)
        self.end_directory("videos")

    def _render_video_list(self, hits):
        seen = set()
        for hit in hits:
            doc = hit.get("document") or {}
            slug = doc.get("slug")
            title = html.unescape(doc.get("title") or "").strip()
            if not title or not slug or slug in seen:
                continue
            seen.add(slug)

            video_url = self.base_url + "/video/" + urllib.parse.quote(slug, safe="") + "/"
            thumb = doc.get("teaser_mini") or doc.get("teaser") or self.icon
            info = {"title": title, "mediatype": "video"}
            seconds = doc.get("length")
            if isinstance(seconds, int) and seconds > 0:
                info["duration"] = seconds
                minutes, remainder = divmod(seconds, 60)
                label = "{} [COLOR lime]({}:{:02d})[/COLOR]".format(title, minutes, remainder)
            else:
                label = title
            self.add_link(label, video_url, 4, thumb, self.fanart, info_labels=info)

    def resolve_recording_stream(self, url):
        content = self.make_request(url).replace("\\/", "/")
        # VideoObject metadata points at a short trailer. The player lists the full MP4s.
        sources = re.findall(r"""\bsrc["']?\s*[:=]\s*["'](https://media\.freeones\.com/[^"'<>\s]+)""", content, re.I)
        sources += re.findall(r"""https://media\.freeones\.com/[^"'<>\s]+""", content, re.I)
        for source in sources:
            stream_url = html.unescape(source)
            parts = urllib.parse.urlsplit(stream_url)
            filename = parts.path.rstrip("/").rsplit("/", 1)[-1].lower()
            if filename.endswith(".mp4") and filename != "trailer.mp4":
                return {
                    "url": stream_url,
                    "headers": {"User-Agent": self.session.headers["User-Agent"], "Referer": self.base_url + "/"},
                    "extension": "mp4",
                }
        return None

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("Could not find a playable FreeOnesTube stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return

        # Kodi's own HTTP client has had trouble reading this CDN directly.
        controller = ProxyController(
            resolved["url"],
            upstream_headers=resolved["headers"],
            session=self.session,
            skip_resolve=True,
        )
        local_url = controller.start()
        guard = PlaybackGuard(xbmc.Player(), xbmc.Monitor(), local_url, controller)
        guard.start()

        item = xbmcgui.ListItem(path=local_url)
        item.setProperty("IsPlayable", "true")
        item.setMimeType("video/mp4")
        item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
        guard.join()
