# -*- coding: utf-8 -*-
import base64
import hashlib
import hmac
import html
import json
import re
import time
import urllib.parse

import requests
import xbmcgui
import xbmcplugin

from resources.lib.base_website import BaseWebsite
from resources.lib.core_transport import bypass as direct_session
from resources.lib.vendor.byse_crypto import cbc_decrypt, pkcs7_unpad

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
PLAYER_ORIGIN = "https://player.classicadultcinema.com"


class ClassicAdultCinema(BaseWebsite):
    label = "ClassicAdultCinema"
    sort_options = ["Latest", "Most Viewed", "Top Rated", "All Catalog"]
    sort_paths = {
        "Latest": "/videos/latest",
        "Most Viewed": "/videos/most-viewed",
        "Top Rated": "/videos/top-rated",
        "All Catalog": "/all-catalog",
    }

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="classicadultcinema",
            base_url="https://classicadultcinema.com",
            search_url="https://classicadultcinema.com/all-catalog?q={}",
            addon_handle=addon_handle,
            addon=addon,
        )

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})

    def _get(self, url, referer=None, extra_headers=None):
        # Kodi and Diagnostics route these page GETs through core_transport.
        headers = {"Referer": referer or (self.base_url + "/")}
        if extra_headers:
            headers.update(extra_headers)
        try:
            response = self.session.get(url, headers=headers, timeout=(4, 8))
            response.raise_for_status()
            return response.content.decode("utf-8", "replace")
        except requests.RequestException as exc:
            self.logger.warning("[%s] Page request failed: %s", self.name, type(exc).__name__)
            return ""

    @staticmethod
    def _clean_text(value):
        if not value:
            return ""
        text = re.sub(r"<[^>]+>", " ", value)
        return re.sub(r"\s+", " ", html.unescape(text)).strip()

    @staticmethod
    def _page_from_url(url, fallback=1):
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            if "page" in query and query["page"]:
                return max(1, int(query["page"][0]))
        except (ValueError, TypeError):
            pass
        return max(1, int(fallback or 1))

    @staticmethod
    def _page_url(url, page):
        parts = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        query["page"] = str(page)
        return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))

    @staticmethod
    def _extract_next_page(content, current_url, current_page):
        if not content:
            return None
        nav_match = re.search(
            r'<nav\b[^>]*class="[^"]*\bpagination\b[^"]*"[^>]*>(.*?)</nav>',
            content,
            re.IGNORECASE | re.DOTALL,
        )
        scope = nav_match.group(1) if nav_match else content
        next_match = re.search(
            r'<a\b[^>]+href="([^"]+)"[^>]*>\s*Next\b',
            scope,
            re.IGNORECASE,
        )
        if not next_match:
            next_page = int(current_page) + 1
            next_match = re.search(
                r'<a\b[^>]+href="([^"]*[?&]page={}(?:[&#"\']|$)[^"]*)"'.format(next_page),
                scope,
                re.IGNORECASE,
            )
        if not next_match:
            return None
        href = html.unescape(next_match.group(1).strip())
        return urllib.parse.urljoin(current_url, href)

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP":
            url, _ = self.get_start_url_and_label()

        url_page = self._page_from_url(url, page)
        fetch_url = url
        if int(page or 1) > 1 and "page=" not in urllib.parse.urlsplit(url).query:
            fetch_url = self._page_url(url, int(page))
            url_page = int(page)

        content = self._get(fetch_url)

        if self.is_primary_listing_url(fetch_url):
            self.add_dir("[COLOR blue]Search[/COLOR]", "", 5, self.icons["search"], self.fanart)
            self.add_dir("Categories", self.base_url + "/categories", 8, self.icons["categories"], self.fanart)
            self.add_dir("Decades", self.base_url + "/decade", 8, self.icons["categories"], self.fanart)
            self.add_dir("Models", self.base_url + "/models", 9, self.icons["pornstars"], self.fanart)

        seen = set()
        for block in re.split(r'<div\s+class="video-card"[^>]*>', content)[1:]:
            link_m = re.search(r'<a\b[^>]+href="(/videos/[^"?#]+)"', block, re.IGNORECASE)
            if not link_m:
                continue
            video_url = urllib.parse.urljoin(self.base_url, html.unescape(link_m.group(1)))
            if video_url in seen:
                continue
            seen.add(video_url)

            title_m = re.search(
                r'<a\b[^>]+class="[^"]*\bvideo-title\b[^"]*"[^>]*>(.*?)</a>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
            if not title_m:
                title_m = re.search(r'<img\b[^>]+alt="([^"]+)"', block, re.IGNORECASE)
            title = self._clean_text(title_m.group(1)) if title_m else video_url.rsplit("/", 1)[-1]

            thumb_m = re.search(r'<img\b[^>]+src="([^"]+)"', block, re.IGNORECASE)
            thumb = (
                urllib.parse.urljoin(self.base_url, html.unescape(thumb_m.group(1).strip()))
                if thumb_m
                else self.icon
            )

            dur_m = re.search(
                r'<span\b[^>]+class="[^"]*\bvideo-duration\b[^"]*"[^>]*>\s*([\d:]+)\s*</span>',
                block,
                re.IGNORECASE,
            )
            duration_str = dur_m.group(1).strip() if dur_m else ""
            label = f"{title} [COLOR lime]({duration_str})[/COLOR]" if duration_str else title

            self.add_link(
                label,
                video_url,
                4,
                thumb,
                self.fanart,
                info_labels={
                    "title": title,
                    "plot": title,
                    "duration": self.convert_duration(duration_str) if duration_str else 0,
                },
            )

        if seen:
            next_url = self._extract_next_page(content, fetch_url, url_page)
            if next_url:
                self.add_dir("[COLOR blue]Next Page >>>>[/COLOR]", next_url, 2, self.icons["default"], self.fanart)
        else:
            self.notify_error("No ClassicAdultCinema videos found")

        self.end_directory()

    def process_categories(self, url):
        target_url = url if (url and url.startswith("http")) else (self.base_url + "/categories")
        current_page = self._page_from_url(target_url, 1)
        content = self._get(target_url)

        seen = set()
        for match in re.finditer(
            r'<a\b[^>]*class="[^"]*\bcategory-card\b[^"]*"[^>]*>(.*?)</a>',
            content,
            re.IGNORECASE | re.DOTALL,
        ):
            tag = match.group(0)
            inner = match.group(1)
            href_m = re.search(r'href="(/(?:categories|decade)/[^"?#]+)"', tag, re.IGNORECASE)
            if not href_m:
                continue
            cat_url = urllib.parse.urljoin(self.base_url, html.unescape(href_m.group(1)))
            if cat_url in seen:
                continue
            seen.add(cat_url)

            name_m = re.search(r"<h3[^>]*>(.*?)</h3>", inner, re.IGNORECASE | re.DOTALL)
            name = self._clean_text(name_m.group(1)) if name_m else cat_url.rsplit("/", 1)[-1].replace("-", " ").title()

            count_m = re.search(r'<span\b[^>]*class="[^"]*\bcount\b[^"]*"[^>]*>(.*?)</span>', inner, re.IGNORECASE | re.DOTALL)
            count = self._clean_text(count_m.group(1)) if count_m else ""
            label = f"{name} [COLOR gray]({count})[/COLOR]" if count else name

            thumb_m = re.search(r'<img\b[^>]+src="([^"]+)"', inner, re.IGNORECASE)
            thumb = (
                urllib.parse.urljoin(self.base_url, html.unescape(thumb_m.group(1).strip()))
                if thumb_m
                else self.icons["categories"]
            )

            self.add_dir(label, cat_url, 2, thumb, self.fanart, name_param=name)

        next_url = self._extract_next_page(content, target_url, current_page)
        if next_url:
            self.add_dir("[COLOR blue]Next Page >>>>[/COLOR]", next_url, 8, self.icons["default"], self.fanart)

        self.end_directory("files")

    def process_pornstars(self, url):
        target_url = url if (url and url.startswith("http")) else (self.base_url + "/models")
        current_page = self._page_from_url(target_url, 1)
        content = self._get(target_url)

        seen = set()
        for match in re.finditer(
            r'<a\b[^>]*class="[^"]*\bmodel-card\b[^"]*"[^>]*>(.*?)</a>',
            content,
            re.IGNORECASE | re.DOTALL,
        ):
            tag = match.group(0)
            inner = match.group(1)
            href_m = re.search(r'href="(/models/[^"?#]+)"', tag, re.IGNORECASE)
            if not href_m:
                continue
            model_url = urllib.parse.urljoin(self.base_url, html.unescape(href_m.group(1)))
            if model_url in seen:
                continue
            seen.add(model_url)

            name_m = re.search(r"<h3[^>]*>(.*?)</h3>", inner, re.IGNORECASE | re.DOTALL)
            name = self._clean_text(name_m.group(1)) if name_m else model_url.rsplit("/", 1)[-1].replace("-", " ").title()

            count_m = re.search(r'<span\b[^>]*class="[^"]*\bcount\b[^"]*"[^>]*>(.*?)</span>', inner, re.IGNORECASE | re.DOTALL)
            count = self._clean_text(count_m.group(1)) if count_m else ""
            label = f"{name} [COLOR gray]({count})[/COLOR]" if count else name

            thumb_m = re.search(r'<img\b[^>]+src="([^"]+)"', inner, re.IGNORECASE)
            thumb = (
                urllib.parse.urljoin(self.base_url, html.unescape(thumb_m.group(1).strip()))
                if thumb_m
                else self.icons["pornstars"]
            )

            self.add_dir(label, model_url, 2, thumb, self.fanart, name_param=name)

        next_url = self._extract_next_page(content, target_url, current_page)
        if next_url:
            self.add_dir("[COLOR blue]Next Page >>>>[/COLOR]", next_url, 9, self.icons["default"], self.fanart)

        self.end_directory("files")

    def search(self, query):
        if query:
            self.process_content(self.search_url.format(urllib.parse.quote_plus(query.strip())))

    @staticmethod
    def _decrypt_meta(enc_b64, decrypt_key):
        raw = base64.b64decode(enc_b64)
        if len(raw) < 32 or (len(raw) - 16) % 16 != 0:
            raise ValueError("Invalid encrypted metadata length")
        iv, ciphertext = raw[:16], raw[16:]
        key = hashlib.sha256(decrypt_key.encode("utf-8")).digest()
        plaintext = pkcs7_unpad(cbc_decrypt(key, iv, ciphertext)).decode("utf-8")
        return json.loads(plaintext)

    @staticmethod
    def _player_config(embed_html):
        # StreamPlayer packs its session JSON behind a 12-byte prefix. Never eval page JS.
        match = re.search(
            r"""\b(?:const|let|var)\s+_p\s*=\s*\(function\b.*?\}\s*\)\s*\(\s*['"]([\w=-]+)['"]\s*\)""",
            embed_html, re.S,
        )
        if not match:
            return None
        data = base64.urlsafe_b64decode(match.group(1) + "===")
        config = json.loads(bytes(b ^ data[i % 12] for i, b in enumerate(data[12:])))
        if not isinstance(config, dict) or not isinstance(config.get("t"), str) or not config["t"]:
            raise ValueError("Invalid player configuration")
        return config

    @staticmethod
    def _player_mac(seed, message):
        return hmac.new(seed.encode("utf-8"), message.encode("utf-8"), hashlib.sha256)

    def _metadata_key(self, payload, token, seed):
        if not payload.get("_bk"):
            return payload.get("_dk")
        if not seed:
            raise ValueError("Missing player session")
        wrapped = base64.urlsafe_b64decode(payload["_bk"] + "===")
        key = bytearray()
        for offset in range(0, len(wrapped), 32):
            block = self._player_mac(seed, f"gdp-blind:{offset // 32}:{token}").digest()
            key.extend(a ^ b for a, b in zip(wrapped[offset:offset + 32], block))
        return self._player_mac(seed, f"gdp-wrap:{key.decode('utf-8')}:{token}").hexdigest()

    def _player_meta(self, embed_html, embed_url):
        config = self._player_config(embed_html)
        endpoint = PLAYER_ORIGIN + "/api/player/meta"
        if config is not None:
            # Use the player's HTTP mode for clients without a Service Worker.
            token, seed = config["t"], config.get("s") or ""
            if not isinstance(seed, str):
                raise ValueError("Invalid player session")
            headers = {"Origin": PLAYER_ORIGIN, "Referer": embed_url}
            if seed:
                ts = str(int(time.time()))
                headers["X-GDP-TS"] = ts
                headers["X-GDP-Proof"] = self._player_mac(seed, f"gdp-meta:{token}|{ts}|1").hexdigest()
            response = self.session.post(
                endpoint, json={"token": token, "direct": 1}, headers=headers,
                timeout=(4, 8), allow_redirects=False,
            )
            if response.status_code != 200:
                self.logger.warning("[%s] Player HTTP %s", self.name, response.status_code)
                return None
            payload = response.json()
        else:
            # Older embeds still use a plain _t token and the GET endpoint.
            match = re.search(r"""(?:const|let|var)\s+_t\s*=\s*['"]([^'"]+)['"]""", embed_html)
            if not match:
                self.logger.warning("[%s] Unknown player format", self.name)
                return None
            token, seed = match.group(1), ""
            raw = self._get(endpoint + "?token=" + urllib.parse.quote(token, safe=""),
                            referer=embed_url, extra_headers={"Accept": "application/json"})
            payload = json.loads(raw)
        if not isinstance(payload, dict):
            return None
        if payload.get("requireTurnstile"):
            self.logger.warning("[%s] Player requires Turnstile verification", self.name)
            return None
        key = self._metadata_key(payload, token, seed)
        if isinstance(key, str) and key and isinstance(payload.get("meta"), str):
            return self._decrypt_meta(payload["meta"], key)
        return None

    @staticmethod
    def _quality_sort_key(label):
        m = re.search(r"(\d+)", str(label or ""))
        return int(m.group(1)) if m else 0

    def _select_stream_candidates(self, meta):
        cf_urls = meta.get("cfStreamUrls")
        cf_fallbacks = meta.get("cfStreamFallbacks")
        if not isinstance(cf_urls, dict):
            cf_urls = {}
        if not isinstance(cf_fallbacks, dict):
            cf_fallbacks = {}

        quality_keys = sorted(
            set(list(cf_urls.keys()) + list(cf_fallbacks.keys())),
            key=self._quality_sort_key,
            reverse=True,
        )
        default_q = meta.get("defaultQuality")
        if isinstance(default_q, str) and default_q not in quality_keys:
            quality_keys.append(default_q)

        candidates = []
        seen = set()

        def add_candidate(u):
            if not u or not isinstance(u, str):
                return
            u = u.strip()
            if not (u.startswith("http://") or u.startswith("https://")):
                return
            if "storage.googleapis.com" in u:
                return
            if u not in seen:
                seen.add(u)
                candidates.append(u)

        for q in quality_keys:
            add_candidate(cf_urls.get(q))
            mirrors = cf_fallbacks.get(q)
            if isinstance(mirrors, list):
                for mirror in mirrors:
                    add_candidate(mirror)

        add_candidate(meta.get("cfStreamUrl"))
        return candidates

    def _pick_working_candidate(self, candidates):
        if not candidates:
            return None
        probe_headers = {
            "User-Agent": UA,
            "Referer": PLAYER_ORIGIN + "/",
            "Range": "bytes=0-31",
        }
        deadline = time.monotonic() + 8
        for candidate in candidates:
            remaining = deadline - time.monotonic()
            if remaining < 0.25:
                break
            try:
                with requests.get(candidate, headers=probe_headers, stream=True, timeout=min(3, remaining)) as resp:
                    if resp.status_code not in (200, 206):
                        continue
                    prefix = next(resp.iter_content(32), b"")
                    if prefix[4:8] in (b"ftyp", b"moov", b"mdat"):
                        return candidate
            except (requests.RequestException, OSError):
                continue
        return None

    def resolve_recording_stream(self, url):
        page = self._get(url)
        if not page:
            return None

        embed_m = re.search(
            r'<iframe\b[^>]+src="(https?://player\.classicadultcinema\.com/e/[^"]+)"',
            page,
            re.IGNORECASE,
        )
        if not embed_m:
            embed_m = re.search(
                r'"embedUrl"\s*:\s*"(https?://player\.classicadultcinema\.com/e/[^"]+)"',
                page,
                re.IGNORECASE,
            )
        if embed_m:
            embed_url = html.unescape(embed_m.group(1))
        else:
            thumb_m = re.search(
                r'https?://player\.classicadultcinema\.com/thumb/([A-Za-z0-9_-]+)_\d+\.jpg',
                page,
                re.IGNORECASE,
            )
            if not thumb_m:
                return None
            embed_url = "{}/e/{}".format(PLAYER_ORIGIN, thumb_m.group(1))

        # StreamPlayer binds its token to the issuing client. Core routes GETs
        # but not POSTs, so both player calls must stay in the same session.
        try:
            with direct_session():
                embed_html = self._get(embed_url, referer=url)
                if not embed_html:
                    return None
                meta = self._player_meta(embed_html, embed_url)
        except (requests.RequestException, ValueError, TypeError) as exc:
            self.logger.warning("[%s] Player metadata failed: %s", self.name, type(exc).__name__)
            return None
        if not isinstance(meta, dict):
            return None

        candidates = self._select_stream_candidates(meta)
        chosen = self._pick_working_candidate(candidates)
        if not chosen:
            return None

        return {
            "url": chosen,
            "headers": {"User-Agent": UA, "Referer": PLAYER_ORIGIN + "/"},
            "extension": "mp4",
        }

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error("No ClassicAdultCinema stream found")
            return xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())

        header_str = urllib.parse.urlencode(resolved["headers"])
        item = xbmcgui.ListItem(path=resolved["url"] + "|" + header_str)
        item.setMimeType("video/mp4")
        item.setContentLookup(False)
        item.setProperty("IsPlayable", "true")
        xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
