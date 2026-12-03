# -*- coding: utf-8 -*-
import html
import re
import urllib.parse

from resources.lib.resolvers import resolver
from resources.websites.xopenload import XopenloadWebsite


class SiskaWebsite(XopenloadWebsite):
    SORT_OPTIONS = ["Latest", "Most Viewed"]
    SORT_PATHS = {"Latest": "/", "Most Viewed": "/top.php"}

    def __init__(self, addon_handle, addon=None):
        super().__init__(addon_handle, addon)
        self.name = "siska"
        self.base_url = "https://siska.tv"
        self.search_url = self.base_url + "/search.php?s={}"
        self.directory_source_url = self.base_url + "/category.php"

    def _get_sort_index(self):
        try:
            value = int(self.addon.getSetting("siska_sort_by") or "0")
            return value if value in range(len(self.SORT_OPTIONS)) else 0
        except (TypeError, ValueError):
            return 0

    def _extract_videos(self, page_html):
        items = []
        pattern = r'<a[^>]+title=["\']([^"\']*)["\'][^>]+href=["\']([^"\']*video\.php\?videoID=\d+)["\'][^>]*>([\s\S]*?)</a>'
        for title, target, body in re.findall(pattern, page_html, re.IGNORECASE):
            thumb = re.search(r'data-src=["\'](https?://[^"\']+)["\']', body, re.IGNORECASE)
            if not thumb:
                thumb = re.search(r'src=["\'](https?://[^"\']+)["\']', body, re.IGNORECASE)
            duration = re.search(r'class=["\']th_video_duration["\'][^>]*>([^<]+)', body, re.IGNORECASE)
            clean_title = self._clean(title)
            if clean_title and thumb:
                items.append({"title": clean_title, "url": urllib.parse.urljoin(self.base_url, target), "thumb": html.unescape(thumb.group(1)), "info": {"title": clean_title, "duration": self._clean(duration.group(1)) if duration else ""}})
        return items

    def _extract_next_page(self, page_html, current_url):
        match = re.search(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>\s*(?:Next|&gt;|»)', page_html, re.IGNORECASE)
        return urllib.parse.urljoin(current_url, html.unescape(match.group(1))) if match else None

    def _extract_genres(self, page_html):
        return self._directory(page_html, "category.php?c=")

    def _extract_studios(self, page_html):
        return self._directory(page_html, "chanells.php")

    def _directory(self, page_html, marker):
        found, seen = [], set()
        for target, label in re.findall(r'<a[^>]+href=["\']([^"\']*{}[^"\']*)["\'][^>]*>([\s\S]*?)</a>'.format(re.escape(marker)), page_html, re.IGNORECASE):
            name = self._clean(re.sub(r'<[^>]+>', ' ', label))
            url = urllib.parse.urljoin(self.base_url, html.unescape(target))
            if name and url not in seen:
                seen.add(url); found.append((name, url))
        return found

    def _extract_host_links(self, page_html):
        links = []
        for target in re.findall(r'<iframe[^>]+src=["\']([^"\']+)', page_html or "", re.IGNORECASE):
            target = html.unescape(target)
            if target.startswith("//"):
                target = "https:" + target
            if resolver.resolver_entry_for_embed(target) and target not in links:
                links.append(target)
        return resolver.sort_urls_by_resolver_preference(links, self.addon)

    def _extract_ajax_player_links(self, page_html, page_url):
        api_match = re.search(r"api\s*:\s*['\"]([^'\"]+)['\"]", page_html or "")
        nonce_match = re.search(r"nonce\s*:\s*['\"]([^'\"]+)['\"]", page_html or "")
        post_match = re.search(r'data-post-id=["\'](\d+)["\']', page_html or "")
        if not api_match or not nonce_match or not post_match:
            return []

        players = []
        for p in re.findall(r'data-player=["\']([^"\']+)["\']', page_html or "", re.I):
            if p not in players:
                players.append(p)
        if not players:
            players = ["player1", "player2"]

        api_url = urllib.parse.urljoin(page_url, api_match.group(1))
        nonce = nonce_match.group(1)
        post_id = int(post_match.group(1))
        links = []
        for player in players:
            try:
                resp = self.session.post(
                    api_url,
                    headers={
                        "User-Agent": self.ua,
                        "Referer": page_url,
                        "Origin": self.base_url,
                        "Content-Type": "application/json",
                        "X-Stream-Nonce": nonce,
                    },
                    json={"postId": post_id, "player": player},
                    timeout=15,
                )
                if resp.status_code != 200:
                    continue
                data = resp.json() or {}
            except Exception:
                continue
            if data.get("nextNonce"):
                nonce = data["nextNonce"]
            embed_url = html.unescape(str(data.get("url") or "").strip())
            if embed_url.startswith("//"):
                embed_url = "https:" + embed_url
            if embed_url.startswith("http") and resolver.resolver_entry_for_embed(embed_url) and embed_url not in links:
                links.append(embed_url)
        return links

    def resolve_recording_stream(self, url):
        from resources.lib.resolvers import local_hls_proxy

        with local_hls_proxy.core_bypass():
            page_html = self._make_request(url)
            if not page_html:
                return None
            host_links = self._extract_ajax_player_links(page_html, url)
            for link in self._extract_host_links(page_html):
                if link not in host_links:
                    host_links.append(link)

        if not host_links:
            return None

        host_links = resolver.sort_urls_by_resolver_preference(
            host_links, addon=self.addon, site_priority=self.HOST_PRIORITY
        )
        for i, link in enumerate(host_links):
            link = re.sub(r"(doodstream\.\w+)/d/", r"\1/e/", link)
            link = re.sub(r"(streamtape\.\w+)/v/", r"\1/e/", link)
            link = re.sub(r"(mixdrop\.\w+)/f/", r"\1/e/", link)
            host_links[i] = link

        stream_url, headers, _ = resolver.resolve_first_working(
            host_links,
            referer=url,
            headers={"User-Agent": self.ua, "Referer": url},
            addon=self.addon,
            site_priority=self.HOST_PRIORITY,
        )
        if stream_url:
            ext = "m3u8" if ".m3u8" in stream_url.lower() else "mp4"
            return {"url": stream_url, "headers": headers or {}, "extension": ext}
        return None

    def search(self, query):
        if query:
            self.process_content(self.search_url.format(urllib.parse.quote_plus(query.strip())))
