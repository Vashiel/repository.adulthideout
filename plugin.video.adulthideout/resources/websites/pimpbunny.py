#!/usr/bin/env python
# -*- coding: utf-8 -*-

import html
import re
import urllib.parse

from resources.lib.kvs_tube import KVSTubeWebsite


class PimpBunny(KVSTubeWebsite):
    label = "PimpBunny"
    sort_options = ["Latest", "Most Viewed", "Best Rated"]
    sort_paths = {
        "Latest": "/videos/",
        "Most Viewed": "/videos/?sort_by=video_viewed",
        "Best Rated": "/videos/?sort_by=rating",
    }
    search_path = "/search/{}/"
    categories_path = "/categories/"
    models_path = "/onlyfans-creators/"
    video_path_markers = ("/videos/",)
    category_path_markers = ("/categories/", "/channels/", "/tags/")
    next_page_full_count = 30
    use_playback_proxy = True

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="pimpbunny",
            base_url="https://pimpbunny.com/",
            search_url="https://pimpbunny.com/search/{}/",
            addon_handle=addon_handle,
            addon=addon,
        )

    def get_page_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        parsed = urllib.parse.urlparse(base_url)
        path = parsed.path
        if re.search(r"/\d+/$", path):
            path = re.sub(r"/\d+/$", "/{}/".format(page_num), path)
        else:
            path = path.rstrip("/") + "/{}/".format(page_num)
        return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, parsed.fragment))

    def _is_top_listing(self, url):
        parsed = urllib.parse.urlparse(url or self.base_url)
        return parsed.path.rstrip("/") in ("", "/videos")

    def _extract_videos(self, html_content):
        videos = []
        seen = set()
        # Card classes are generated per build (ui-card-link, then _link_f5do2_7): match any
        # video link that wraps an image instead.
        blocks = re.findall(r'<a\b[^>]*href=["\'][^"\']*/videos/[^"\'?#]+/["\'][^>]*>[\s\S]{0,24000}?</a>', html_content or "", flags=re.IGNORECASE)
        for block in blocks:
            if "<img" not in block.lower():
                continue
            href_match = re.search(r'<a\b[^>]+href=["\']([^"\']*/videos/[^"\']+/)["\']', block, re.IGNORECASE)
            if not href_match:
                continue
            video_url = self._absolute(href_match.group(1))
            if not video_url or video_url in seen:
                continue
            seen.add(video_url)

            img_match = re.search(r"<img\b[^>]*>", block, re.IGNORECASE)
            img_tag = img_match.group(0) if img_match else ""
            title_match = re.search(r'\s(?:alt|title)=(["\'])([^"\']*(?:(?!\1)["\'][^"\']*)*)\1', img_tag, re.IGNORECASE)
            title = title_match.group(2) if title_match else ""
            if not title:
                title_match = re.search(r'class=["\'][^"\']*\bui-card-title\b[^"\']*["\'][^>]*>([\s\S]*?)</div>', block, re.IGNORECASE)
                title = title_match.group(1) if title_match else ""
            title = self._clean(title)
            if not title:
                continue

            thumb = ""
            for attr in ("data-original", "data-webp", "data-src", "src"):
                thumb_match = re.search(r'\s{}=["\']([^"\']+)["\']'.format(attr), img_tag, re.IGNORECASE)
                if thumb_match:
                    thumb = self._absolute(thumb_match.group(1))
                    break
            if thumb.startswith("data:image/"):
                thumb = self.icon
            # The site asks for ?format=avif, which Kodi does not decode; the plain URL is JPEG.
            thumb = re.sub(r"\?format=avif\b[^\s\"']*$", "", thumb)

            duration_match = re.search(r'class=["\'][^"\']*(?:ui-card-duration|_duration_)[^"\']*["\'][^>]*>([^<]*)', block, re.IGNORECASE)
            duration = self._clean(duration_match.group(1)) if duration_match else ""
            seconds = self.convert_duration(duration)
            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            info = {"title": title, "plot": title}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb or self.icon, "info": info})
        return videos

    def _extract_stream_url(self, html_content, referer=None):
        # Since 12/2026 the player is an Astro island: its props carry the signed get_video
        # links (initialSource = the site's default quality) instead of KVS flashvars. The
        # link needs the session's bunny_shield cookie, which resolve_recording_stream passes on.
        props = html.unescape(html_content or "")
        match = (re.search(r'"initialSource"\s*:\s*\[\s*0\s*,\s*"(https?://[^"]+/get_video/[^"]+)"', props)
                 or re.search(r'"src"\s*:\s*\[\s*0\s*,\s*"(https?://[^"]+/get_video/[^"]+\.mp4[^"]*)"', props))
        if match:
            return match.group(1)
        return super()._extract_stream_url(html_content, referer)

    def resolve_recording_stream(self, url):
        # The get_video token belongs to the session that loaded the page (bunny_shield cookie,
        # User-Agent). _get asks the Core first, and the stream refused the Core's token with
        # 403 in Kodi, so this page is loaded with the module's own session.
        from resources.lib.core_transport import bypass
        try:
            with bypass():
                response = self.session.get(url, headers=self._headers(self.base_url), timeout=15)
        except Exception as exc:
            self.logger.warning("PimpBunny page request failed for %s: %s", url, exc)
            return None
        stream_url = self._extract_stream_url(response.text, referer=url) if response.status_code == 200 else None
        if not stream_url:
            return None
        headers = self._headers(url, accept="*/*")
        cookies = self.session.cookies.get_dict()
        if cookies:
            headers["Cookie"] = "; ".join("{}={}".format(key, value) for key, value in cookies.items())
        return {"url": stream_url, "headers": headers, "extension": "mp4"}
