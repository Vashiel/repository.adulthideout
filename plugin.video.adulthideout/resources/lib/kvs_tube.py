#!/usr/bin/env python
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
from resources.lib.decoders.kvs_decoder import kvs_decode_url
from resources.lib.proxy_utils import PlaybackGuard, ProxyController

class KVSTubeWebsite(BaseWebsite):
    label = ""
    video_path_markers = ("/video/", "/videos/")
    category_path_markers = ("/categories/", "/category/")
    sort_options = ["Latest", "Most Viewed", "Top Rated", "Longest"]
    sort_paths = {}
    search_path = "/search/{}/"
    categories_path = "/categories/"
    models_path = None
    use_playback_proxy = True
    use_urllib_proxy = True
    prefer_default_stream = False
    verify_player_variants = False
    request_retries = 2
    next_page_full_count = 0
    directory_host_only = False
    directory_path_prefixes = ()

    def __init__(self, name, base_url, search_url, addon_handle, addon=None):
        super().__init__(
            name=name,
            base_url=base_url,
            search_url=search_url,
            addon_handle=addon_handle,
            addon=addon,
        )
        self.ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        )
        self.session = self._new_session()

    @staticmethod
    def _new_session():
        session = requests.Session()
        # KVS picks the page language by visitor IP unless kt_lang is set (de.justporn.com for Germany).
        session.cookies.set("kt_lang", "en")
        return session

    def _headers(self, referer=None, accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"):
        return {
            "User-Agent": self.ua,
            "Referer": referer or self.base_url,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        }

    def _get(self, url, referer=None, max_retries=None):
        is_bg = getattr(self, "adult_hideout_background_harvest", False)
        try:
            from resources.lib.resilient_http import fetch_text
            text = fetch_text(
                url,
                headers=self._headers(referer),
                scraper=self.session,
                logger=self.logger,
                timeout=5 if is_bg else 15,
            )
            if text:
                return text
        except Exception:
            pass
        if is_bg:
            return ""
        if max_retries is None:
            max_retries = self.request_retries
        last_error = None
        for attempt in range(1, max_retries + 1):
            try:
                response = self.session.get(url, headers=self._headers(referer), timeout=15)
                if self.name == "yourdailypornvideos" and self.catalog_forbidden(response):
                    return ""
                if response.status_code == 200:
                    return response.text
                last_error = "HTTP {}".format(response.status_code)
                self.logger.warning("%s HTTP %s for %s", self.label or self.name, response.status_code, url)
            except Exception as exc:
                last_error = exc
                self.logger.warning("%s request error for %s: %s", self.label or self.name, url, exc)
                self.session = self._new_session()
            if attempt < max_retries:
                xbmc.sleep(650 * attempt)
        self.logger.error("%s failed to fetch %s: %s", self.label or self.name, url, last_error)
        return ""

    def _absolute(self, value):
        if not value:
            return ""
        return urllib.parse.urljoin(self.base_url, html.unescape(value).strip())

    def _clean(self, value):
        value = re.sub(r"<[^>]+>", " ", value or "")
        return re.sub(r"\s+", " ", html.unescape(value)).strip()

    def _format_category_title(self, title):
        return title

    def _get_sort_key(self):
        try:
            idx = int(self.addon.getSetting("{}_sort_by".format(self.name)) or "0")
        except Exception:
            idx = 0
        if not 0 <= idx < len(self.sort_options):
            idx = 0
        return self.sort_options[idx]

    def get_start_url_and_label(self):
        sort_key = self._get_sort_key()
        path = self.sort_paths.get(sort_key) or self.sort_paths.get(self.sort_options[0]) or "/"
        return self._absolute(path), "{} [COLOR yellow]{}[/COLOR]".format(self.label or self.name, sort_key)

    def _context_menu(self, original_url=None):
        suffix = ""
        if original_url:
            suffix = "&original_url={}".format(urllib.parse.quote_plus(original_url))
        return [
            (
                "Sort by...",
                "RunPlugin({}?mode=7&action=select_sort&website={}{} )".format(
                    sys.argv[0], self.name, suffix
                ).replace(" )", ")"),
            )
        ]

    def _is_top_listing(self, url):
        return self.is_primary_listing_url(url)

    def get_page_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        parsed = urllib.parse.urlparse(base_url)
        query = urllib.parse.parse_qs(parsed.query)
        if "q" in query or "/search/" in parsed.path:
            query["from_videos"] = [str(page_num)]
            return urllib.parse.urlunparse(
                (parsed.scheme, parsed.netloc, parsed.path, parsed.params, urllib.parse.urlencode(query, doseq=True), parsed.fragment)
            )
        path = parsed.path
        if not path.endswith("/"):
            path += "/"
        if re.search(r"/\d+/$", path):
            path = re.sub(r"/\d+/$", "/{}/".format(page_num), path)
        else:
            path += "{}/".format(page_num)
        return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, parsed.fragment))

    def _is_video_href(self, href):
        if not href:
            return False
        return any(marker in href for marker in self.video_path_markers)

    def _pick_thumb(self, img_tag):
        """Return the listing thumbnail URL from an <img> tag.

        Subclasses can override this when a site serves a webp disguised as
        .jpg in src/data-webp (which Kodi's texture loader cannot decode) and
        exposes a real JPEG in another attribute.
        """
        thumb = ""
        for attr in ("data-original", "data-webp", "data-src", "src"):
            thumb_match = re.search(r'\s{}=["\']([^"\']+)["\']'.format(attr), img_tag, re.IGNORECASE)
            if thumb_match:
                thumb = self._absolute(thumb_match.group(1))
                break
        if thumb.startswith("data:image/"):
            thumb = self.icon
        return thumb

    def _include_video_block(self, block):
        # KVS marks members-only videos with class "private" on the card; they never play for guests.
        opening_tag = (block or "").split(">", 1)[0]
        classes = re.search(r'class=["\']([^"\']+)', opening_tag, re.IGNORECASE)
        return not classes or "private" not in classes.group(1).lower().split()

    def _video_blocks(self, html_content):
        content = html_content or ""
        if re.search(r'<article\b[^>]+class=["\'][^"\']*\bcard\b[^"\']*["\']', content, re.IGNORECASE):
            return re.split(
                r'(?=<article\b[^>]+class=["\'][^"\']*\bcard\b[^"\']*["\'])',
                content,
                flags=re.IGNORECASE,
            )[1:]
        return re.split(
            r'(?=<div\b[^>]+class=["\'][^"\']*(?:item|thumb|video)[^"\']*["\'])',
            content,
            flags=re.IGNORECASE,
        )

    def _extract_videos(self, html_content):
        videos = []
        seen = set()
        blocks = self._video_blocks(html_content)
        for block in blocks:
            if not any(marker in block for marker in self.video_path_markers):
                continue
            if not self._include_video_block(block):
                continue
            href_match = None
            for match in re.finditer(r'<a\b[^>]+href=["\']([^"\']+)["\'][^>]*>', block, re.IGNORECASE):
                href = match.group(1)
                if self._is_video_href(href):
                    href_match = match
                    break
            if not href_match:
                continue
            video_url = self._absolute(href_match.group(1))
            if not video_url or video_url in seen:
                continue
            seen.add(video_url)

            anchor = href_match.group(0)
            img_match = re.search(r"<img\b[^>]*>", block, re.IGNORECASE)
            img_tag = img_match.group(0) if img_match else ""
            title_match = re.search(r'\stitle=["\']([^"\']+)["\']', anchor, re.IGNORECASE)
            if not title_match:
                title_match = re.search(r'\s(?:alt|title)=["\']([^"\']+)["\']', img_tag, re.IGNORECASE)
            if not title_match:
                title_match = re.search(r"<a\b[^>]+href=[\"'][^\"']+[\"'][^>]*>([\s\S]{0,200}?)</a>", block, re.IGNORECASE)

            title = self._clean(title_match.group(1) if title_match else "")
            if not title or title.lower() in ("videos", "rss"):
                continue

            thumb = self._pick_thumb(img_tag)

            duration_match = re.search(
                r'<(?:div|span)\b[^>]*class=["\'][^"\']*(?:duration|time|card-dur)[^"\']*["\'][^>]*>([\s\S]*?)</(?:div|span)>',
                block,
                re.IGNORECASE,
            )
            duration = self._clean(duration_match.group(1)) if duration_match else ""
            if not self.convert_duration(duration):
                badge_match = re.search(r'\b(\d{1,2}:\d{2}(?::\d{2})?)\b', block)
                duration = badge_match.group(1) if badge_match else ""
            seconds = self.convert_duration(duration)
            label = "{} [COLOR lime]({})[/COLOR]".format(title, duration) if duration else title
            info = {"title": title, "plot": title}
            if seconds:
                info["duration"] = seconds
            videos.append({"label": label, "url": video_url, "thumb": thumb or self.icon, "info": info})
        return videos

    def _extract_next_page(self, html_content, current_url, page):
        next_page = page + 1
        if "from_videos:{}\"".format(next_page) in html_content or "from_videos:{}".format(next_page) in html_content:
            return self.get_page_url(current_url, next_page)
        if re.search(r'data-parameters=["\'][^"\']*from:0?{}(?:["\';]|$)'.format(next_page), html_content or "", re.IGNORECASE):
            return self.get_page_url(current_url, next_page)
        next_url = self.get_page_url(current_url, next_page)
        parsed_next = urllib.parse.urlparse(next_url)
        if re.search(r'href=["\'][^"\']*{}["\']'.format(re.escape(parsed_next.path)), html_content or "", re.IGNORECASE):
            return next_url
        return None

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()
        context_menu = self._context_menu(url)
        if self._is_top_listing(url):
            self.add_dir("Search", "", 5, self.icons.get("search", self.icon), context_menu=context_menu)
            if self.categories_path:
                self.add_dir("Categories", self._absolute(self.categories_path), 8, self.icons.get("categories", self.icon), context_menu=context_menu)
            if self.models_path:
                self.add_dir("Models", self._absolute(self.models_path), 8, self.icons.get("pornstars", self.icon), context_menu=context_menu)

        target_url = self.get_page_url(url, page)
        html_content = self._get(target_url)
        if not html_content:
            self.notify_error("Could not load {} listing".format(self.label or self.name))
            self.end_directory("videos")
            return
        videos = self._extract_videos(html_content)
        if not videos:
            self.notify_error("No {} videos found".format(self.label or self.name))
            return self.end_directory("videos")
        for item in videos:
            self.add_link(item["label"], item["url"], 4, item["thumb"], self.fanart, context_menu=context_menu, info_labels=item["info"])
        next_url = self._extract_next_page(html_content, target_url, page)
        if not next_url and self.next_page_full_count and len(videos) >= self.next_page_full_count:
            next_url = self.get_page_url(target_url, page + 1)
        if next_url:
            self.add_dir("Next Page", url, 2, self.icons.get("default", self.icon), context_menu=context_menu, page=page + 1)
        self.end_directory("videos")

    def process_categories(self, url):
        current_url = url or self._absolute(self.categories_path or "/categories/")
        html_content = self._get(current_url)
        if not html_content:
            self.notify_error("Could not load {} categories".format(self.label or self.name))
            self.end_directory("videos")
            return
        seen = set()
        next_url = ""
        current_path = urllib.parse.urlparse(current_url).path.rstrip("/")
        models_path = urllib.parse.urlparse(self._absolute(self.models_path or "/models/")).path.rstrip("/")
        models_only = bool(models_path and current_path.startswith(models_path))
        model_marker = models_path + "/" if models_path else "/models/"
        for anchor_match in re.finditer(r'<a\b([^>]*)href=["\']([^"\']+)["\']([^>]*)>([\s\S]{0,1800}?)</a>', html_content, re.IGNORECASE):
            attrs = "{} {}".format(anchor_match.group(1), anchor_match.group(3))
            href = anchor_match.group(2)
            body = anchor_match.group(4)
            clean_body = self._clean(body)
            from_match = re.search(r"from:(\d+)", attrs, re.IGNORECASE)
            if clean_body.lower() == "next" or from_match:
                if href and not href.startswith("#"):
                    next_url = self._absolute(href)
                elif from_match:
                    next_url = self.get_page_url(current_url, int(from_match.group(1)))
                continue
            target = urllib.parse.urlparse(self._absolute(href))
            if target.path.startswith(getattr(self, "skip_category_path_prefixes", ())):
                continue
            if models_only:
                if model_marker not in target.path or not re.search(r"<img\b", body, re.IGNORECASE):
                    continue
            elif not any(marker in href for marker in self.category_path_markers) and "/models/" not in href and "/tags/" not in href:
                continue
            if self.directory_host_only and target.netloc.lower() != urllib.parse.urlparse(self.base_url).netloc.lower():
                continue
            if not models_only and self.directory_path_prefixes and not target.path.startswith(self.directory_path_prefixes):
                continue
            cat_url = self._absolute(href)
            if (not cat_url or cat_url in seen or target.path.rstrip("/") in
                    ("/categories", "/models", "/pornstars", "/tags")):
                continue
            seen.add(cat_url)
            title_match = re.search(r"<img\b[^>]*\s(?:alt|title)=['\"]([^'\"]+)['\"]", body, re.IGNORECASE)
            if not title_match:
                title_match = re.search(r'class=["\'][^"\']*\btitle\b[^"\']*["\'][^>]*>([\s\S]{0,120}?)</', body, re.IGNORECASE)
            title = self._clean(title_match.group(1) if title_match else clean_body)
            if not title:
                continue
            if title.isdigit():
                continue
            if title.lower() in ("next", "last"):
                continue
            if title.lower() in getattr(self, "skip_category_titles", set()):
                continue
            img_match = re.search(r"<img\b[^>]*>", body, re.IGNORECASE)
            thumb = self._pick_thumb(img_match.group(0)) if img_match else ""
            icon = thumb or self.icons.get("pornstars" if models_only else "categories", self.icon)
            title = self._format_category_title(title)
            self.add_dir(title, cat_url, 2, icon, self.fanart)
        if next_url:
            self.add_dir("Next Page", next_url, 8, self.icons.get("default", self.icon), self.fanart)
        self.end_directory("videos")

    def process_pornstars(self, url):
        self.process_categories(url or self._absolute(self.models_path or "/models/"))

    def search(self, query):
        if query:
            self.process_content(self.search_url.format(urllib.parse.quote_plus(query.strip())))

    def _is_stream_candidate(self, value):
        if not value:
            return False
        value = value.lower()
        # "preview.mp4.jpg" style screenshots are images, not streams.
        if value.split("?", 1)[0].rstrip("/").endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
            return False
        return ".mp4" in value and ("get_file/" in value or value.startswith("http"))

    def _normalize_stream(self, value, license_code=None):
        value = html.unescape(value or "").replace("\\/", "/").strip()
        if value.startswith("function/0/") and license_code:
            try:
                value = kvs_decode_url(value, license_code)
            except Exception as exc:
                self.logger.warning("%s KVS URL decode failed: %s", self.label or self.name, exc)
                value = value[len("function/0/"):]
        elif value.startswith("function/0/"):
            value = value[len("function/0/"):]
        return self._absolute(value)

    def _probe_stream(self, stream_url, referer):
        try:
            headers = self._headers(referer, accept="*/*")
            headers["Range"] = "bytes=0-0"
            response = self.session.get(stream_url, headers=headers, timeout=15, stream=True, allow_redirects=True)
            response.close()
            ctype = response.headers.get("Content-Type", "").lower()
            return response.status_code in (200, 206) and ("video" in ctype or "octet-stream" in ctype or ".mp4" in stream_url)
        except Exception as exc:
            self.logger.warning("%s stream probe failed for %s: %s", self.label or self.name, stream_url, exc)
            return False

    def _player_variant_status(self, url, referer):
        headers = self._headers(referer, accept="video/*,application/octet-stream")
        headers["Range"] = "bytes=0-0"
        try:
            with self.session.get(url, headers=headers, timeout=(2.0, 2.0), stream=True) as response:
                if response.headers.get("cf-mitigated", "").lower() == "challenge":
                    return "blocked"
                status = response.status_code
                if status in (401, 403, 429):
                    return "blocked"
                if status in (404, 410):
                    return "missing"
                if status >= 500:
                    return "retry"
                content_type = response.headers.get("Content-Type", "").partition(";")[0].lower().strip()
                if status in (200, 206) and (
                    content_type.startswith("video/") or content_type == "application/octet-stream"
                ):
                    if next(response.iter_content(chunk_size=1), b""):
                        return "ready"
                    return "retry"
        except requests.exceptions.SSLError:
            return "unverified"
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            return "retry"
        except requests.exceptions.RequestException:
            pass
        return "unverified"

    def _select_player_variant(self, primary, alternate, referer):
        status = self._player_variant_status(primary, referer)
        if status == "blocked":
            return None
        if status in ("missing", "retry"):
            if self._player_variant_status(alternate, referer) == "ready":
                self.logger.info("%s using another player variant", self.label or self.name)
                return alternate
            if status == "missing":
                return None
        # A quick probe may time out on a valid but slow origin. Let Kodi try the original.
        return primary

    def _signed_content_url(self, html_content):
        """The video's own signed CDN link from JSON-LD contentUrl, or None.

        Sites of this family that left the KVS player (fapnfuck, w1mp, 2026-11) name it there;
        the KVS embed they still link answers its get_file with 404.
        """
        site = urllib.parse.urlparse(self.base_url).netloc.split(".")[-2:]
        for candidate in re.findall(r'"contentUrl"\s*:\s*"(https://cdn\d*\.[a-z0-9.-]+/[^"]+\.mp4\?secure=[^"]+)"', html_content or "", re.IGNORECASE):
            if urllib.parse.urlparse(candidate).netloc.split(".")[-2:] == site:
                return (
                    html.unescape(candidate)
                    .replace("\\u0026", "&")
                    .replace("\\u003d", "=")
                    .replace("\\/", "/")
                )
        return None

    def _extract_stream_url(self, html_content, referer=None):
        urls = {}
        license_match = re.search(r'license_code\s*:\s*[\'"]([^\'"]+)[\'"]', html_content or "", re.IGNORECASE)
        license_code = html.unescape(license_match.group(1)).strip() if license_match else ""
        for key, value in re.findall(r'(video_?url|video_?alt_?url\d*|event_reporting2):\s*[\'"]([^\'"]+)[\"\']', html_content or "", re.IGNORECASE):
            norm_key = key.lower().replace("_", "")
            if norm_key == "videourl":
                norm_key = "video_url"
            elif norm_key.startswith("videoalturl"):
                suffix = norm_key[len("videoalturl"):]
                norm_key = f"video_alt_url{suffix}" if suffix else "video_alt_url"
            else:
                norm_key = key
            stream_url = self._normalize_stream(value, license_code)
            if self._is_stream_candidate(stream_url):
                urls[norm_key] = stream_url
        for href in re.findall(r'href=["\']([^"\']+\.mp4/?[^"\']*)["\']', html_content or "", re.IGNORECASE):
            stream_url = self._normalize_stream(href, license_code)
            if self._is_stream_candidate(stream_url):
                urls.setdefault("download", stream_url)
        for source in re.findall(r'<source\b[^>]*\bsrc=["\']([^"\']+\.mp4/?[^"\']*)["\']', html_content or "", re.IGNORECASE):
            stream_url = self._normalize_stream(source, license_code)
            if self._is_stream_candidate(stream_url):
                urls.setdefault("source", stream_url)
        if self.prefer_default_stream:
            order = ["video_url", "video_alt_url", "video_alt_url2", "video_alt_url3", "video_alt_url4", "video_alt_url5", "source", "download", "event_reporting2"]
        else:
            order = ["video_alt_url5", "video_alt_url4", "video_alt_url3", "video_alt_url2", "video_alt_url", "video_url", "source", "download", "event_reporting2"]
        if self.verify_player_variants:
            variants = list(dict.fromkeys(urls[key] for key in order if key.startswith("video_") and key in urls))
            site_host = urllib.parse.urlsplit(self.base_url).hostname

            def from_player(url):
                parts = urllib.parse.urlsplit(url)
                return parts.scheme == "https" and parts.hostname == site_host and parts.path.startswith("/get_file/")

            if len(variants) > 1 and from_player(variants[0]):
                alternates = [url for url in variants[1:] if from_player(url)]
                if alternates:
                    default = urls.get("video_url")
                    alternate = default if default in alternates else alternates[0]
                    return self._select_player_variant(variants[0], alternate, referer or self.base_url)
        for key in order:
            if key in urls and "get_file/" in urls[key]:
                return urls[key]
            if key in urls and self._probe_stream(urls[key], referer or self.base_url):
                return urls[key]
        for key in order:
            if key in urls:
                return urls[key]
        # Some sites of this family dropped the KVS player variables and put a signed CDN
        # link (cdnN.<site>/<folder>/<id>/<id>.mp4?secure=...) straight into the page.
        site = urllib.parse.urlparse(self.base_url).netloc.split(".")[-2:]
        for candidate in re.findall(r'https://cdn\d*\.[a-z0-9.-]+/\d+/\d+/\d+(?:_\d+p)?\.mp4\?secure=[^"\'\s<>]+', html_content or "", re.IGNORECASE):
            if urllib.parse.urlparse(candidate).netloc.split(".")[-2:] == site:
                return html.unescape(candidate)
        return None

    def resolve_recording_stream(self, url):
        html_content = self._get(url, referer=self.base_url)
        referer = url
        stream_url = self._signed_content_url(html_content)
        # Some sites play from a partner's KVS embed (<iframe src=".../embed/<id>">) instead of
        # carrying the player variables themselves (extreme.adult, camhub via x-x-x.tube).
        if not stream_url and not re.search(r'video_?url\s*:', html_content or "", re.IGNORECASE):
            # iframes first, then the page's own "embedUrl"; the first one with a player wins.
            embeds = re.findall(r'<iframe\b[^>]+src=["\'](https?://[^"\']+/embed/\d+/?)["\']', html_content or "", re.IGNORECASE)
            embeds += re.findall(r'"embedUrl"\s*:\s*["\'](https?://[^"\']+/embed/\d+/?)["\']', html_content or "", re.IGNORECASE)
            from resources.lib.core_transport import bypass
            for embed_url in dict.fromkeys(embeds):
                parent = url
                # An embed may itself frame a sister site's embed (camhub.cc -> camhub.world); two hops.
                for _hop in range(2):
                    # Past the Core: the embed's signed link belongs to the session that fetched it.
                    with bypass():
                        embed_html = self._get(embed_url, referer=parent)
                    stream_url = self._extract_stream_url(embed_html, referer=embed_url)
                    if stream_url:
                        referer = embed_url
                        break
                    nested = re.search(r'<iframe\b[^>]+src=["\'](https?://[^"\']+/embed/\d+[^"\']*)["\']', embed_html or "", re.IGNORECASE)
                    if not nested:
                        break
                    parent, embed_url = embed_url, nested.group(1)
                if stream_url:
                    break
        if not stream_url:
            stream_url = self._extract_stream_url(html_content, referer=url)
        if not stream_url:
            return None
        headers = self._headers(referer, accept="*/*")
        cookies = self.session.cookies.get_dict() if self.session else {}
        if cookies:
            headers["Cookie"] = "; ".join("{}={}".format(key, value) for key, value in cookies.items())
        return {"url": stream_url, "headers": headers, "extension": "mp4"}

    def should_use_playback_proxy(self, page_url, stream_url):
        return self.use_playback_proxy

    def get_playback_startup_index(self, page_url, stream_url, headers):
        return None

    def create_playback_proxy(self, page_url, stream_url, headers):
        startup_prefix, startup_total_size = self.get_playback_startup_index(page_url, stream_url, headers) or (None, None)
        return ProxyController(
            upstream_url=stream_url,
            upstream_headers=headers,
            cookies=self.session.cookies.get_dict() if self.session else None,
            session=self.session,
            skip_resolve=True,
            probe_size=True,
            use_urllib=self.use_urllib_proxy,
            startup_prefix=startup_prefix,
            startup_total_size=startup_total_size,
        )

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("Could not resolve stream URL")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return
        play_url = resolved["url"]
        headers = resolved.get("headers") or {}
        playback_controller = None
        if self.should_use_playback_proxy(url, play_url):
            try:
                playback_controller = self.create_playback_proxy(url, play_url, headers)
                play_url = playback_controller.start()
                self.logger.info("%s using in-process Range proxy for playback", self.label or self.name)
            except Exception as exc:
                playback_controller = None
                self.logger.warning("%s Range proxy failed, falling back direct: %s", self.label or self.name, exc)
        if headers:
            if playback_controller is None:
                play_url = "{}|{}".format(play_url, urllib.parse.urlencode(headers))
        list_item = xbmcgui.ListItem(path=play_url)
        list_item.setProperty("IsPlayable", "true")
        list_item.setMimeType("video/mp4")
        list_item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, list_item)
        if playback_controller:
            PlaybackGuard(xbmc.Player(), xbmc.Monitor(), play_url, playback_controller).start()
