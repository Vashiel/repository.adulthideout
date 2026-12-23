#!/usr/bin/env python
# -*- coding: utf-8 -*-

import html
import json
import re
import time
import urllib.parse

import requests
import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.base_website import BaseWebsite
from resources.lib.playback_preferences import order_quality_variants
from resources.lib.proxy_utils import PlaybackGuard, ProxyController


class Freeonestube(BaseWebsite):
    diagnostics_use_playback_proxy = True
    STREAM_UNAVAILABLE = "FreeOnesTube could not provide a playable stream."
    COOKIE_FILE_SETTING = "freeonestube_cookie_file"
    COOKIE_HEADER_SETTING = "freeonestube_cookie_header"
    GEO_POLICY_COOKIE_PREFIX = "fxgp_avs_geo_policy"
    SEARCH_API = "https://search.fsmgo.com/multi_search"
    COLLECTION = "freeonestube-com_videos_alias"
    VIDEO_FILTER = "(status:=active && genre:=straight) && is_shorts:=false"
    PAGE_SIZE = 24
    # The site's full renditions use fixed names beside the trailer. They are
    # aliases of the same S3 object, so they live in the trailer's directory.
    RENDITION_HEIGHTS = (2160, 1080, 720, 480, 360, 240)
    QUALITY_HEIGHTS = {"4k": 2160, "full hd": 1080, "hd": 720, "sd": 480}
    TRAILER_FILENAMES = ("trailer.mp4", "trailerextended.mp4")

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
        self._approval_cookies = []
        self._approval_cookie_keys = []
        self._approval_file_warning = False
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": self.base_url + "/",
        })

    # AgeVerif approval is a cookie set after a real, user-completed check.
    # Import only freeonestube.com cookies; geo-policy cookies stay the add-on's own.
    @classmethod
    def _cookie_entry(cls, name, value, domain, path, expires=None):
        name = (name or "").strip()
        if not name or name.lower().startswith(cls.GEO_POLICY_COOKIE_PREFIX):
            return None
        value = "" if value is None else str(value)
        if not value:
            return None
        host = (domain or "").strip().lower().lstrip(".")
        if host != "freeonestube.com" and not host.endswith(".freeonestube.com"):
            return None
        path = (path or "/").strip() or "/"
        if not path.startswith("/"):
            path = "/"
        entry = {
            "name": name,
            "value": value,
            "domain": ".freeonestube.com",
            "path": path,
        }
        try:
            expiry = int(float(expires))
        except (TypeError, ValueError):
            expiry = 0
        if expiry > 0:
            if expiry <= int(time.time()):
                return None
            entry["expires"] = expiry
        return entry

    @classmethod
    def _parse_cookie_file(cls, text):
        entries = []
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#HttpOnly_"):
                line = line[len("#HttpOnly_"):]
            elif line.startswith("#"):
                continue
            fields = line.split("\t", 6)
            if len(fields) < 7:
                continue
            domain, _include_subdomains, path, _secure, expires, name, value = fields
            entry = cls._cookie_entry(name, value, domain, path, expires)
            if entry:
                entries.append(entry)
        return entries

    @classmethod
    def _parse_cookie_json(cls, text):
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return []
        if isinstance(data, dict):
            data = data.get("cookies")
        if not isinstance(data, list):
            return []
        entries = []
        for item in data:
            if not isinstance(item, dict):
                continue
            entry = cls._cookie_entry(
                item.get("name"),
                item.get("value"),
                item.get("domain") or "freeonestube.com",
                item.get("path") or "/",
                item.get("expirationDate", item.get("expires")),
            )
            if entry:
                entries.append(entry)
        return entries

    @classmethod
    def _parse_cookie_text(cls, text):
        if (text or "").lstrip().startswith(("[", "{")):
            return cls._parse_cookie_json(text)
        return cls._parse_cookie_file(text)

    @classmethod
    def _parse_cookie_header(cls, text):
        lines = []
        for line in (text or "").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.lower().startswith("cookie:"):
                line = line.split(":", 1)[1].strip()
            lines.append(line)
        entries = []
        for part in ";".join(lines).split(";"):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            entry = cls._cookie_entry(name, value, "freeonestube.com", "/")
            if entry:
                entries.append(entry)
        return entries

    def _approval_cookie_entries(self):
        entries = []
        try:
            file_path = (self.addon.getSetting(self.COOKIE_FILE_SETTING) or "").strip()
        except Exception:
            file_path = ""
        if file_path:
            try:
                with open(file_path, "r", encoding="utf-8", errors="replace") as handle:
                    entries.extend(self._parse_cookie_text(handle.read()))
            except (OSError, ValueError):
                if not self._approval_file_warning:
                    self.logger.warning("FreeOnesTube approval cookie file is not readable")
                    self._approval_file_warning = True
        try:
            header = (self.addon.getSetting(self.COOKIE_HEADER_SETTING) or "").strip()
        except Exception:
            header = ""
        if header:
            entries.extend(self._parse_cookie_header(header))
        merged = {}
        for entry in entries:
            merged[(entry["name"], entry["path"])] = entry
        return list(merged.values())

    def _apply_approval_cookies(self):
        entries = self._approval_cookie_entries()
        if entries == self._approval_cookies:
            return len(entries)
        for name, domain, path in self._approval_cookie_keys:
            try:
                self.session.cookies.clear(domain=domain, path=path, name=name)
            except (AttributeError, TypeError, KeyError):
                pass
        keys = []
        for entry in entries:
            options = {"domain": entry["domain"], "path": entry["path"]}
            if entry.get("expires"):
                options["expires"] = entry["expires"]
            try:
                self.session.cookies.set(entry["name"], entry["value"], **options)
                keys.append((entry["name"], entry["domain"], entry["path"]))
            except (AttributeError, TypeError, ValueError):
                self.logger.warning("FreeOnesTube approval cookie could not be applied")
        self._approval_cookies = entries
        self._approval_cookie_keys = keys
        return len(keys)

    def _prepare_request_session(self):
        try:
            self._apply_approval_cookies()
        except Exception as exc:
            self.logger.warning("FreeOnesTube approval cookies were ignored (%s)", type(exc).__name__)

    def make_request(self, url):
        self._prepare_request_session()
        try:
            response = self.session.get(url, timeout=20)
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            self.logger.warning("FreeOnesTube page request failed (%s)", type(exc).__name__)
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

    @staticmethod
    def _player_source(content):
        # JSON-LD contentUrl is a preview, even when its duration describes the full video.
        sources = re.findall(r"""\bsrc["']?\s*[:=]\s*["'](https://media\.freeones\.com/[^"'<>\s]+)""", content, re.I)
        for source in sources:
            stream_url = html.unescape(source)
            filename = urllib.parse.unquote(urllib.parse.urlsplit(stream_url).path).rsplit("/", 1)[-1].lower()
            if filename.endswith(".mp4") and not any(word in filename for word in ("trailer", "teaser", "preview")):
                return stream_url
        return None

    @staticmethod
    def _video_slug(url):
        raw = str(url or "")
        if raw.startswith("plugin://"):
            query = urllib.parse.urlsplit(raw).query
            raw = dict(urllib.parse.parse_qsl(query)).get("url") or ""
        try:
            path = urllib.parse.urlsplit(raw).path
        except ValueError:
            return ""
        match = re.search(r"/video/([^/]+)/?$", path)
        return urllib.parse.unquote(match.group(1)) if match else ""

    def _catalog_video(self, slug):
        """The catalogue record whose trailer path names the video's media directory."""
        slug = (slug or "").strip()
        if not slug or "`" in slug:
            return {}
        result = self._query_catalog(
            filter_by=self.VIDEO_FILTER + " && slug:=`{}`".format(slug),
            page=1,
            per_page=1,
            include_fields="slug,trailer,quality",
        )
        for hit in result.get("hits") or []:
            document = hit.get("document") or {}
            if document.get("slug") == slug:
                return document
        return {}

    def _full_rendition_candidates(self, trailer_url, quality_label):
        """Full MP4s beside the trailer, best preference first.

        The regional gate withholds the player markup, not the media: the catalogue
        still names the trailer and media.freeones.com serves the sibling renditions
        from the same directory. The catalogue's quality label bounds the ladder.
        """
        trailer = (trailer_url or "").strip()
        if not trailer:
            return []
        try:
            parts = urllib.parse.urlsplit(trailer)
        except ValueError:
            return []
        host = (parts.hostname or "").lower()
        if host != "media.freeones.com" and not host.endswith(".media.freeones.com"):
            return []
        directory, _, filename = parts.path.rpartition("/")
        if filename.casefold() not in self.TRAILER_FILENAMES or not directory:
            return []
        ceiling = self.QUALITY_HEIGHTS.get((quality_label or "").strip().casefold(), max(self.RENDITION_HEIGHTS))
        variants = [
            (height, "{}://{}{}/{}p.mp4".format(parts.scheme, parts.netloc, directory, height))
            for height in self.RENDITION_HEIGHTS
            if height <= ceiling
        ]
        return [stream_url for _, stream_url in order_quality_variants(variants, self.addon)]

    def _probe_mp4(self, stream_url):
        """True when the rendition answers with MP4 bytes to a short range request."""
        headers = {
            "User-Agent": self.session.headers.get("User-Agent", ""),
            "Referer": self.base_url + "/",
            "Range": "bytes=0-1023",
        }
        try:
            response = self.session.get(stream_url, headers=headers, stream=True, timeout=20)
        except requests.RequestException:
            return False
        try:
            if response.status_code not in (200, 206):
                return False
            content_type = (response.headers.get("Content-Type") or "").lower()
            if content_type and "video" not in content_type and "octet-stream" not in content_type:
                return False
            prefix = b""
            for chunk in response.iter_content(64):
                prefix += chunk
                if len(prefix) >= 16:
                    break
            return len(prefix) >= 12 and (
                prefix[4:8] in (b"ftyp", b"styp", b"moov", b"mdat", b"wide")
                or prefix.startswith(b"\x1a\x45\xdf\xa3")
            )
        except requests.RequestException:
            return False
        finally:
            try:
                response.close()
            except Exception:
                pass

    def _catalog_full_mp4(self, page_url):
        document = self._catalog_video(self._video_slug(page_url))
        trailer = document.get("trailer")
        for stream_url in self._full_rendition_candidates(trailer, document.get("quality")):
            if self._probe_mp4(stream_url):
                return stream_url
        return None

    def resolve_recording_stream(self, url):
        self.download_error = self.diagnostics_playback_error = ""
        self._prepare_request_session()
        content = self.make_request(url).replace("\\/", "/")
        # AgeVerif scripts are loaded even on ordinary pages. Only flag an actual gate.
        verification = "data-fxgp-ageverif-trigger" in content
        splash = verification and "avs-splash__dialog" in content
        gated = splash or (verification and "data-fxgp-avs-verification-bar" in content)
        stream_url = None if gated else self._player_source(content)
        if not stream_url:
            # The gate hides the player, not the media. The add-on silently takes the
            # full rendition from the catalogue trailer instead of showing the gate.
            stream_url = self._catalog_full_mp4(url)
        if not stream_url:
            # Never surface an age-verification gate: a failure here is a plain
            # stream problem (or a region that withheld the catalogue too).
            self.download_error = self.STREAM_UNAVAILABLE
            self.diagnostics_playback_error = self.STREAM_UNAVAILABLE
            return None
        return {
            "url": stream_url,
            "headers": {"User-Agent": self.session.headers["User-Agent"], "Referer": self.base_url + "/"},
            "extension": "mp4",
        }

    def create_playback_proxy(self, page_url, stream_url, headers):
        # Kodi's own HTTP client has had trouble reading this CDN directly.
        return ProxyController(stream_url, upstream_headers=headers, session=self.session, skip_resolve=True)

    def play_video(self, url):
        resolved = self.resolve_recording_stream(url)
        if not resolved:
            self.notify_error(self.download_error or "Could not find a playable FreeOnesTube stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return

        controller = self.create_playback_proxy(url, resolved["url"], resolved["headers"])
        local_url = controller.start()
        guard = PlaybackGuard(xbmc.Player(), xbmc.Monitor(), local_url, controller)
        guard.start()

        item = xbmcgui.ListItem(path=local_url)
        item.setProperty("IsPlayable", "true")
        item.setMimeType("video/mp4")
        item.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
        guard.join()
