#!/usr/bin/env python
# -*- coding: utf-8 -*-

import base64
import hashlib
import html
import os
import re
import urllib.parse

from resources.lib.cyrillic_utils import translate_cyrillic
from resources.lib.kvs_tube import KVSTubeWebsite
from resources.lib.thumb_proxy import build_thumb_url


class Ebalka26(KVSTubeWebsite):
    label = "26Ebalka"
    sort_options = ["Newest", "Top Rated", "Most Popular"]
    sort_paths = {
        "Newest": "/latest-videos/",
        "Top Rated": "/top-rated/",
        "Most Popular": "/most-popular/",
    }
    categories_path = "/cats/"
    video_path_markers = ("/videos/",)
    category_path_markers = ("/categories/", "/cats/")
    use_playback_proxy = True
    use_urllib_proxy = True

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="ebalka26",
            base_url="https://1ebalka.ru.actor/",
            search_url="https://1ebalka.ru.actor/search/{}/",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.icon = os.path.join(self.addon.getAddonInfo("path"), "resources", "logos", "ebalka26.png")
        self.icons["default"] = self.icon

    def _get(self, url, referer=None, max_retries=None):
        self._pass_cookie_check()
        return super()._get(url, referer=referer, max_retries=max_retries)

    def _pass_cookie_check(self):
        """Sets the vh_h/vh_e cookies the site's 403 page computes in JavaScript (2026-11).

        vh_h = base64url(md5(expiry|ip_prefix|secret)), vh_e = expiry; all three come with the page.
        """
        if getattr(self, "_vh_checked", False):
            return
        self._vh_checked = True
        try:
            from resources.lib.core_transport import bypass
            with bypass():  # the page must come from this client's own IP
                page = self.session.get(self.base_url, headers=self._headers(), timeout=15)
            if page.status_code != 403 or "vh_h=" not in page.text:
                return
            values = {key: re.search(r'\b{}="([^"]*)"'.format(key), page.text) for key in ("D", "P", "S")}
            now = re.search(r'N=Math\.floor\(([\d.]+)\)', page.text)
            ttl = re.search(r'\bT=(\d+)', page.text)
            if not (all(values.values()) and now and ttl):
                return
            expiry = int(float(now.group(1))) + int(ttl.group(1))
            secret = "{}|{}|{}".format(expiry, values["P"].group(1), values["S"].group(1))
            digest = hashlib.md5(secret.encode("latin-1")).digest()
            domain = values["D"].group(1)
            self.session.cookies.set("vh_h", base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="), domain=domain, path="/")
            self.session.cookies.set("vh_e", str(expiry), domain=domain, path="/")
        except Exception as exc:
            self.logger.warning("[ebalka26] cookie check failed: %s", exc)

    def _is_video_href(self, href):
        return bool(href and re.search(r'/videos/\d+/', href))

    def _pick_thumb(self, img_tag):
        match = re.search(r'\s(?:data-webp|data-original|data-src|src)=["\']([^"\']+)', img_tag or "", re.IGNORECASE)
        thumb = self._absolute(match.group(1)) if match else ""
        if thumb.startswith("data:"):
            return ""
        return build_thumb_url(thumb, referer=self.base_url) if thumb else thumb

    def get_page_url(self, url, page):
        if page <= 1:
            return url
        parsed = urllib.parse.urlparse(url)
        path = parsed.path.rstrip("/")
        if re.search(r"/\d+$", path):
            path = re.sub(r"/\d+$", f"/{page}/", path)
        else:
            path = f"{path}/{page}/"
        return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, parsed.fragment))

    def _extract_next_page(self, html_content, current_url, page):
        next_page = page + 1
        if f"/{next_page}/" in (html_content or "") or f"from:{next_page}" in (html_content or ""):
            return self.get_page_url(current_url, next_page)
        return None

    def _extract_videos(self, html_content):
        videos = []
        blocks = re.findall(r'<li\b[^>]*class=["\'][^"\']*\bcard_video\b[^"\']*["\'][^>]*>([\s\S]*?)</li>', html_content or "", re.I)
        if not blocks:
            # Fallback to generic item block
            blocks = re.findall(r'<div\b[^>]*class=["\'][^"\']*\bitem\b[^"\']*["\'][^>]*>([\s\S]*?)</div>', html_content or "", re.I)

        for b in blocks:
            link_m = re.search(r'<a\b[^>]*href=["\']([^"\']*/videos/\d+/[^"\']*)["\']', b, re.I)
            if not link_m:
                continue
            video_url = self._absolute(link_m.group(1))

            title_m = re.search(r'title=["\']([^"\']+)["\']', b, re.I)
            if not title_m:
                title_m = re.search(r'<strong\b[^>]*class=["\'][^"\']*title[^"\']*["\'][^>]*>([^<]+)<', b, re.I)
            raw_title = self._clean(title_m.group(1) if title_m else "")
            if not raw_title:
                continue

            img_m = re.search(r'<img\b[^>]*>', b, re.I)
            thumb = self._pick_thumb(img_m.group(0)) if img_m else ""

            dur_m = re.search(r'<span>(\d{1,2}:\d{2}(?::\d{2})?)</span>', b, re.I)
            if not dur_m:
                dur_m = re.search(r'\b(\d{1,2}:\d{2}(?::\d{2})?)\b', b)
            duration = dur_m.group(1).strip() if dur_m else ""

            title = translate_cyrillic(raw_title)
            seconds = self.convert_duration(duration)
            label = f"{title} [COLOR lime]({duration})[/COLOR]" if duration else title
            info = {"title": title, "plot": title}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb or self.icon, "info": info})
        return videos

    def process_categories(self, url):
        target_url = self._absolute(self.categories_path)
        html_content = self._get(target_url)
        if not html_content:
            self.notify_error("Could not load categories")
            self.end_directory("categories")
            return

        context_menu = self._context_menu(self.base_url)
        matches = re.findall(
            r'<a\b[^>]*href=["\'](https://[a-z0-9]*ebalka\.ru\.actor/categories/[^"\']+)["\'][^>]*title=["\']([^"\']+)["\'][\s\S]*?<img\b[^>]*src=["\']([^"\']+)["\']',
            html_content,
            re.I,
        )
        if not matches:
            matches = re.findall(
                r'<a\b[^>]*href=["\']([^"\']*/categories/[^"/]+/?)[^>]*title=["\']([^"\']+)["\']',
                html_content,
                re.I,
            )

        seen = set()
        for item in matches:
            if len(item) == 3:
                cat_url, raw_title, thumb = item
            else:
                cat_url, raw_title = item
                thumb = self.icon

            cat_url = self._absolute(cat_url)
            if cat_url in seen:
                continue
            seen.add(cat_url)

            title = translate_cyrillic(self._clean(raw_title))
            category_thumb = build_thumb_url(thumb, referer=self.base_url) if thumb else self.icon
            self.add_dir(title, cat_url, 2, category_thumb, context_menu=context_menu)

        self.end_directory("categories")
