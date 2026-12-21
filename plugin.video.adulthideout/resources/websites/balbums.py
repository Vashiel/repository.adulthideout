#!/usr/bin/env python
# -*- coding: utf-8 -*-

import html
import json
import os
import re
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.base_website import BaseWebsite
from resources.lib.proxy_utils import ProxyController, PlaybackGuard


class BalbumsWebsite(BaseWebsite):
    """Bunkr album archive with direct playback from Bunkr CDN files (powered by Findr / Bunkr)."""

    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="balbums",
            base_url="https://findr.to",
            search_url="https://findr.to/search?q={}&view=albums&provider=bunkr&albumPage=1",
            addon_handle=addon_handle,
            addon=addon,
        )
        self.sort_options = ["Latest", "Oldest", "Most Files"]
        self.sort_values = ["latest", "oldest", "files"]
        self.sort_paths = {
            "Latest": "/search?q=video&view=albums&sort=latest&provider=bunkr&albumPage=1",
            "Oldest": "/search?q=video&view=albums&sort=oldest&provider=bunkr&albumPage=1",
            "Most Files": "/search?q=video&view=albums&sort=files&provider=bunkr&albumPage=1",
        }
        self.icon = os.path.join(self.addon.getAddonInfo("path"), "resources", "logos", "balbums.png")
        self._sign_cache = {}

    def get_headers(self, referer=None):
        return {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Encoding": "identity",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": referer or "https://bunkr.cr/",
        }

    def make_request(self, url):
        vendor_path = os.path.join(self.addon.getAddonInfo("path"), "resources", "lib", "vendor")
        if vendor_path not in sys.path:
            sys.path.insert(0, vendor_path)
        try:
            import requests
            if not hasattr(self, "_session") or self._session is None:
                self._session = requests.Session()
            response = self._session.get(url, headers=self.get_headers(url), timeout=20)
            if response.status_code == 200:
                self.logger.info("[Balbums] Request %s -> %s", url, response.status_code)
                return response.text
        except Exception as exc:
            self.logger.warning("[Balbums] Direct request failed for %s: %s", url, exc)

        # Core proxy fallback
        try:
            import requests
            proxy_url = f"http://127.0.0.1:8191/proxy?url={urllib.parse.quote(url)}"
            pr = requests.get(proxy_url, headers=self.get_headers(url), timeout=20)
            if pr.status_code == 200:
                self.logger.info("[Balbums] Proxy request %s -> 200", url)
                return pr.text
        except Exception:
            pass

        return None

    def get_start_url_and_label(self):
        try:
            index = int(self.addon.getSetting("balbums_sort_by") or "0")
        except (TypeError, ValueError):
            index = 0
        index = max(0, min(index, len(self.sort_options) - 1))
        return self.base_url + self.sort_paths[self.sort_options[index]], "Balbums - " + self.sort_options[index]

    def process_content(self, url, page=1):
        if not url or url == "BOOTSTRAP" or url.rstrip("/") == self.base_url:
            url, _ = self.get_start_url_and_label()
        content = self.make_request(url)
        if not content:
            self.notify_error("Failed to load page")
            self.end_directory()
            return

        if re.search(r"/a/[A-Za-z0-9_\-]+", urllib.parse.urlparse(url).path):
            self.process_album(content, url)
        else:
            self.add_basic_dirs()
            self.process_album_list(content, url)
        self.end_directory()

    def add_basic_dirs(self):
        self.add_dir("[COLOR blue]Search[/COLOR]", "", 5, self.icons.get("search", self.icon), self.fanart)
        self.add_dir("[COLOR yellow]Recent Releases[/COLOR]", "https://findr.to/search?q=video&view=albums&sort=latest&provider=bunkr&albumPage=1", 2, self.icon, self.fanart)

    def _extract_findr_albums(self, content):
        """Extract albums list from Findr Next.js hydration payload or HTML."""
        pushes = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', content)
        data = "".join(pushes).replace('\\"', '"').replace('\\\\', '\\')

        # 1. Search results payload
        pos = data.find('"albumResult":')
        if pos != -1:
            start = pos + len('"albumResult":')
            brace = 0
            end = start
            for i in range(start, len(data)):
                if data[i] == '{':
                    brace += 1
                elif data[i] == '}':
                    brace -= 1
                    if brace == 0:
                        end = i + 1
                        break
            try:
                res = json.loads(data[start:end])
                return res.get('albums', []), res.get('page', 1), res.get('total_pages', 1)
            except Exception:
                pass

        # 2. Homepage results payload
        pos = data.find('{"albums":[')
        if pos != -1:
            start = pos + len('{"albums":')
            bracket = 0
            end = start
            for i in range(start, len(data)):
                if data[i] == '[':
                    bracket += 1
                elif data[i] == ']':
                    bracket -= 1
                    if bracket == 0:
                        end = i + 1
                        break
            try:
                res = json.loads(data[start:end])
                return res, 1, 1
            except Exception:
                pass

        return [], 1, 1

    def process_album_list(self, content, current_url):
        albums, current_page, total_pages = self._extract_findr_albums(content)
        seen = set()
        count = 0

        # Handle structured albums from Findr JSON
        for album in albums:
            album_url = album.get("original_url")
            if not album_url:
                continue
            provider = str(album.get("provider") or "").strip().lower()
            if provider and provider != "bunkr":
                continue
            if not re.search(r"/a/[A-Za-z0-9_\-]+", urllib.parse.urlparse(album_url).path):
                continue
            if album_url in seen:
                continue
            seen.add(album_url)

            name = album.get("name") or "Bunkr Album"
            file_count = album.get("file_count")
            if file_count is not None:
                title = f"{name} ({file_count} files)"
            else:
                title = name

            thumbs = album.get("thumbnails") or []
            thumb = thumbs[0] if thumbs else self.icon

            context = [
                ("Play Album", "RunPlugin(%s?mode=7&action=play_album&website=%s&original_url=%s)" % (sys.argv[0], self.name, urllib.parse.quote_plus(album_url))),
                ("Play All From Here", "RunPlugin(%s?mode=7&action=play_all_from_here&website=%s&original_url=%s)" % (sys.argv[0], self.name, urllib.parse.quote_plus(album_url + "|" + current_url))),
                ("Sort by...", "RunPlugin(%s?mode=7&action=select_sort&website=%s)" % (sys.argv[0], self.name)),
            ]
            self.add_dir(html.unescape(title), album_url, 2, thumb, self.fanart, context_menu=context)
            count += 1

        # Fallback to HTML scraping if no Next.js payload matched
        if not albums:
            pattern = re.compile(
                r'<a[^>]+href=["\'](https?://(?:bunkr\.[a-z]+|turbo\.[a-z]+)/a/[A-Za-z0-9_\-]+|/a/[A-Za-z0-9_\-]+)["\'][^>]*>(.*?)</a>',
                re.IGNORECASE | re.DOTALL,
            )
            for match in pattern.finditer(content):
                album_url = urllib.parse.urljoin("https://bunkr.cr/", html.unescape(match.group(1)))
                if album_url in seen:
                    continue
                seen.add(album_url)
                block = match.group(2)
                title_match = re.search(r'<h[1-6][^>]*>(.*?)</h[1-6]>|alt=["\']([^"\']+)', block, re.I | re.S)
                title = next((html.unescape(value).strip() for value in title_match.groups() if value), "Bunkr Album") if title_match else "Bunkr Album"
                count_match = re.search(r'(\d+)\s+files?', block, re.I)
                if count_match:
                    title = "%s (%s files)" % (title, count_match.group(1))
                thumb_values = re.findall(r'(?:data-src|src)=["\']([^"\']+)', block, re.I)
                thumb = self.icon
                for thumb_value in thumb_values:
                    candidate = urllib.parse.urljoin(current_url, html.unescape(thumb_value))
                    if "/img/bunkr.svg" not in candidate.lower():
                        thumb = candidate
                        break
                context = [
                    ("Play Album", "RunPlugin(%s?mode=7&action=play_album&website=%s&original_url=%s)" % (sys.argv[0], self.name, urllib.parse.quote_plus(album_url))),
                    ("Play All From Here", "RunPlugin(%s?mode=7&action=play_all_from_here&website=%s&original_url=%s)" % (sys.argv[0], self.name, urllib.parse.quote_plus(album_url + "|" + current_url))),
                    ("Sort by...", "RunPlugin(%s?mode=7&action=select_sort&website=%s)" % (sys.argv[0], self.name)),
                ]
                self.add_dir(title, album_url, 2, thumb, self.fanart, context_menu=context)
                count += 1

        # Pagination
        match = re.search(r'[?&](?:albumPage|page)=(\d+)', current_url)
        c_page = int(match.group(1)) if match else current_page
        if total_pages > c_page or (not albums and count > 0):
            next_page = c_page + 1
            if "albumPage=" in current_url:
                next_url = re.sub(r'albumPage=\d+', f'albumPage={next_page}', current_url)
            elif "page=" in current_url:
                next_url = re.sub(r'page=\d+', f'albumPage={next_page}', current_url)
            elif "?" in current_url:
                next_url = f"{current_url}&albumPage={next_page}"
            else:
                next_url = f"{current_url}?albumPage={next_page}"
            self.add_dir("[COLOR blue]Next Page >>[/COLOR]", next_url, 2, self.icon, self.fanart)

        self.logger.info("[Balbums] Found %s albums", count)

    VIDEO_EXTENSIONS = ('.mp4', '.m4v', '.mkv', '.webm', '.mov', '.avi', '.wmv', '.flv', '.ts', '.m3u8', '.mpeg', '.mpg')
    NON_VIDEO_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.zip', '.rar', '.7z', '.tar', '.gz', '.pdf', '.txt')

    def _is_video_url(self, url):
        if not url:
            return False
        path = urllib.parse.urlparse(url).path.lower()
        if any(path.endswith(ext) for ext in self.NON_VIDEO_EXTENSIONS):
            return False
        if any(path.endswith(ext) for ext in self.VIDEO_EXTENSIONS):
            return True
        return False

    def _extract_media(self, content):
        urls = re.findall(r'var\s+jsCDN\s*=\s*["\']([^"\']+)', content, re.I)
        urls += re.findall(r'<source[^>]+src=["\']([^"\']+)', content, re.I)
        urls += re.findall(r'<video[^>]+src=["\']([^"\']+)', content, re.I)
        result = []
        for url in urls:
            url = html.unescape(url).replace(r"\/", "/").replace("\\/", "/").strip()
            if url.startswith("https://") and url not in result:
                if self._is_video_url(url):
                    result.append(url)
        return result

    def _extract_file_items(self, content, album_url):
        title_match = re.search(r'<h1[^>]*>(.*?)</h1>|property=["\']og:title["\'][^>]+content=["\']([^"\']+)', content, re.I | re.S)
        album_title = next((html.unescape(value).strip() for value in title_match.groups() if value), "Bunkr Album") if title_match else "Bunkr Album"

        card_pattern = re.compile(
            r'<div\b[^>]*class="[^"]*theItem[^"]*"[^>]*title="([^"]*)"[^>]*>([\s\S]*?)href=["\']((?:https?://bunkr\.[a-z]+)?/f/[A-Za-z0-9]+)["\']',
            re.I
        )

        cards = []
        for match in card_pattern.finditer(content):
            filename = html.unescape(match.group(1)).strip()
            inner = match.group(2)
            slug_url = urllib.parse.urljoin(album_url, html.unescape(match.group(3)))

            is_video = False
            if 'type-Video' in inner or 'type-video' in inner:
                is_video = True
            elif any(filename.lower().endswith(ext) for ext in self.VIDEO_EXTENSIONS):
                is_video = True

            image_tag = re.search(r'<img\b[^>]*class=["\'][^"\']*grid-images_box-img[^"\']*["\'][^>]*>', inner, re.I)
            thumb_match = re.search(r'(?:data-src|src)=["\']([^"\']+)["\']', image_tag.group(0) if image_tag else inner)
            thumb = html.unescape(thumb_match.group(1)) if thumb_match else ''
            if thumb and not thumb.startswith('http'):
                thumb = urllib.parse.urljoin(album_url, thumb)
            if any('/images/' + kind + '.svg' in thumb for kind in ('file', 'image', 'video', 'audio')):
                thumb = ''

            cards.append({
                'title': filename or f"{album_title} - Video {len(cards)+1}",
                'url': slug_url,
                'is_video': is_video,
                'thumb': thumb or self.icon
            })

        if not cards:
            links = re.findall(r'href=["\']((?:https?://bunkr\.[a-z]+)?/f/[A-Za-z0-9]+)["\']', content, re.I)
            seen = set()
            for link in links:
                full = urllib.parse.urljoin(album_url, html.unescape(link))
                if full not in seen:
                    seen.add(full)
                    cards.append({
                        'title': f"{album_title} - Video {len(cards)+1}",
                        'url': full,
                        'is_video': True,
                        'thumb': self.icon
                    })

        return album_title, cards

    def _sign_media_url(self, media_url):
        if not media_url or "token=" in media_url:
            return media_url
        parsed = urllib.parse.urlparse(media_url)
        path = parsed.path
        if path in self._sign_cache:
            token, expires = self._sign_cache[path]
            separator = "&" if "?" in media_url else "?"
            return "%s%stoken=%s&ex=%s" % (media_url, separator, urllib.parse.quote(str(token)), urllib.parse.quote(str(expires)))
        try:
            sign_url = "https://glb-apisign.cdn.cr/sign?path=" + urllib.parse.quote(path, safe="")
            session = getattr(self, "_session", None) or getattr(self, "session", None)
            response = session.get(sign_url, headers=self.get_headers("https://bunkr.cr/"), timeout=10)
            if response.status_code == 200:
                data = response.json()
                token = data.get("token")
                expires = data.get("ex")
                if token and expires:
                    self._sign_cache[path] = (token, expires)
                    separator = "&" if "?" in media_url else "?"
                    return "%s%stoken=%s&ex=%s" % (media_url, separator, urllib.parse.quote(str(token)), urllib.parse.quote(str(expires)))
        except Exception as exc:
            self.logger.warning("[Balbums] CDN signing failed: %s", exc)
        return media_url

    def _fetch_single_file(self, file_url):
        file_content = self.make_request(file_url)
        if not file_content:
            return None
        thumb_match = re.search(r'var\s+videoCoverUrl\s*=\s*["\']([^"\']+)', file_content, re.I)
        thumb = html.unescape(thumb_match.group(1)).replace(r"\/", "/").replace("\\/", "/") if thumb_match else self.icon
        thumb = urllib.parse.urljoin(file_url, thumb)

        # 1. Direct extracted media
        extracted = self._extract_media(file_content)
        if extracted:
            return [(self._sign_media_url(media_url), thumb) for media_url in extracted]

        # 2. Download button with API endpoint
        dl_match = re.search(r'id=["\']download-btn["\'][^>]*data-id=["\']([^"\']+)["\']', file_content, re.I)
        if not dl_match:
            dl_match = re.search(r'href=["\'](?:https?://dl\.bunkr\.[a-z]+)?/file/(\d+)["\']', file_content, re.I)

        if dl_match:
            file_id = dl_match.group(1)
            api_url = 'https://dl.bunkr.cr/api/_001_v2'
            try:
                session = getattr(self, "_session", None) or getattr(self, "session", None)
                api_resp = session.post(
                    api_url,
                    headers={
                        **self.get_headers(file_url),
                        'Referer': f'https://dl.bunkr.cr/file/{file_id}',
                        'Origin': 'https://dl.bunkr.cr',
                        'Content-Type': 'application/json'
                    },
                    json={'id': file_id},
                    timeout=10
                )
                if api_resp.status_code == 200:
                    meta = api_resp.json()
                    media_base = meta.get('mediafiles', '')
                    media_path = meta.get('path', '')
                    if media_base and media_path:
                        full_media = media_base + media_path
                        if self._is_video_url(full_media):
                            signed = self._sign_media_url(full_media)
                            return [(signed, thumb)]
            except Exception as exc:
                self.logger.warning("[Balbums] DL API resolution failed: %s", exc)

        return None

    def process_album(self, content, album_url):
        album_title, items = self._extract_file_items(content, album_url)
        video_items = [x for x in items if x['is_video']]

        if video_items:
            action_url = "%s?mode=7&action=play_album&website=%s&original_url=%s" % (
                sys.argv[0], self.name, urllib.parse.quote_plus(album_url)
            )
            action_item = xbmcgui.ListItem(f"[COLOR green]Play All Videos ({len(video_items)})[/COLOR]")
            action_item.setArt({"thumb": self.icon, "icon": self.icon, "fanart": self.fanart})
            xbmcplugin.addDirectoryItem(
                handle=self.addon_handle,
                url=action_url,
                listitem=action_item,
                isFolder=False,
            )

            for index, item in enumerate(video_items, 1):
                title = item['title']
                thumb = item['thumb'] or self.icon
                self.add_link(html.unescape(title), item['url'], 4, thumb, self.fanart)
            self.logger.info("[Balbums] Rendered %s video files in album", len(video_items))
        else:
            info_item = xbmcgui.ListItem("[COLOR red]No video files found in this album (contains images/archives)[/COLOR]")
            info_item.setArt({"thumb": self.icon, "icon": self.icon, "fanart": self.fanart})
            xbmcplugin.addDirectoryItem(
                handle=self.addon_handle,
                url="",
                listitem=info_item,
                isFolder=False,
            )
            self.logger.info("[Balbums] Album contains 0 video files (skipped non-video files)")

    def resolve_recording_stream(self, url):
        target_stream = None
        if "/f/" in url or "bunkr" in url:
            file_results = self._fetch_single_file(url)
            if file_results and file_results[0] and file_results[0][0]:
                target_stream = file_results[0][0]
        elif url.startswith("http") and not any(k in url for k in ("bunkr.", "turbo.")):
            target_stream = self._sign_media_url(url)

        if not target_stream or not target_stream.startswith("http") or any(k in target_stream for k in ("bunkr.", "turbo.")):
            return None

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://bunkr.cr/",
        }
        return {
            "url": target_stream + "|" + urllib.parse.urlencode(headers),
            "headers": headers,
            "extension": "mp4",
        }

    def play_video(self, url):
        target_stream = None
        if "/f/" in url or "bunkr" in url:
            file_results = self._fetch_single_file(url)
            if file_results and file_results[0] and file_results[0][0]:
                target_stream = file_results[0][0]
        elif url.startswith("http") and not any(k in url for k in ("bunkr.", "turbo.")):
            target_stream = self._sign_media_url(url)

        if not target_stream or not target_stream.startswith("http") or any(k in target_stream for k in ("bunkr.", "turbo.")):
            self.notify_error("Could not resolve video stream")
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem(path=url))
            return

        session = getattr(self, "_session", None) or getattr(self, "session", None)
        controller = ProxyController(
            target_stream,
            upstream_headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": "https://bunkr.cr/",
            },
            session=session,
            skip_resolve=True,
        )
        local_url = controller.start()
        PlaybackGuard(xbmc.Player(), xbmc.Monitor(), local_url, controller)

        item = xbmcgui.ListItem(path=local_url)
        item.setProperty("IsPlayable", "true")
        item.setMimeType("video/mp4")
        xbmcplugin.setResolvedUrl(self.addon_handle, True, item)

    def play_album(self, url):
        content = self.make_request(url)
        if not content:
            self.notify_error("Failed to load album")
            return

        album_title, items = self._extract_file_items(content, url)
        video_urls = [x['url'] for x in items if x['is_video']]
        if not video_urls:
            self.notify_error("No video files found in album")
            return

        self._playlist_for_albums(video_urls, "files")

    def _playlist_for_albums(self, items, label):
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        playlist.clear()
        progress = xbmcgui.DialogProgress()
        progress.create("Balbums", "Loading album videos...")
        added = 0
        total = len(items)
        session = getattr(self, "_session", None) or getattr(self, "session", None)
        for index, item_url in enumerate(items):
            if progress.iscanceled():
                break
            progress.update(int(index * 100 / max(1, total)), "Loading video %d of %d..." % (index + 1, total))
            if "/f/" in item_url:
                res = self._fetch_single_file(item_url)
                if res and res[0] and res[0][0]:
                    media_url, thumb = res[0]
                    if media_url.startswith("http") and not any(k in media_url for k in ("bunkr.", "turbo.")):
                        controller = ProxyController(
                            media_url,
                            upstream_headers={
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                                "Referer": "https://bunkr.cr/",
                            },
                            session=session,
                            skip_resolve=True,
                        )
                        play_url = controller.start()
                        listItem = xbmcgui.ListItem(f"Video {index + 1}")
                        listItem.setProperty("IsPlayable", "true")
                        listItem.setMimeType("video/mp4")
                        if thumb:
                            listItem.setArt({"thumb": thumb, "icon": thumb})
                        listItem.setPath(play_url)
                        playlist.add(url=play_url, listitem=listItem)
                        added += 1
            else:
                content = self.make_request(item_url)
                if not content:
                    continue
                album_media = self._extract_media(content)
                for video_index, media_url in enumerate(album_media, 1):
                    signed = self._sign_media_url(media_url)
                    controller = ProxyController(
                        signed,
                        upstream_headers={
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                            "Referer": "https://bunkr.cr/",
                        },
                        session=session,
                        skip_resolve=True,
                    )
                    play_url = controller.start()
                    listItem = xbmcgui.ListItem(f"Video {video_index}")
                    listItem.setProperty("IsPlayable", "true")
                    listItem.setMimeType("video/mp4")
                    listItem.setPath(play_url)
                    playlist.add(url=play_url, listitem=listItem)
                    added += 1
        progress.close()
        if added:
            self.logger.info("[Balbums] Playing playlist with %s videos", added)
            xbmc.Player().play(playlist)
        else:
            self.notify_error("No playable videos found")

    def play_all_from_here(self, packed_url):
        if not packed_url or "|" not in packed_url:
            return
        start_url, page_url = packed_url.split("|", 1)
        content = self.make_request(page_url)
        if not content:
            self.notify_error("Failed to load page")
            return
        albums = []
        for match in re.findall(r'href=["\'](https?://(?:bunkr\.[a-z]+|turbo\.[a-z]+)/a/[A-Za-z0-9_\-]+|/a/[A-Za-z0-9_\-]+)["\']', content, re.I):
            full = urllib.parse.urljoin("https://bunkr.cr/", html.unescape(match))
            if full not in albums:
                albums.append(full)
        if start_url in albums:
            albums = albums[albums.index(start_url):]
        self._playlist_for_albums(albums, "albums")

    def select_sort(self, original_url=None):
        index = xbmcgui.Dialog().select("Sort by...", self.sort_options)
        if index >= 0:
            self.addon.setSetting("balbums_sort_by", str(index))
            xbmc.executebuiltin("Container.Update(%s?mode=2&website=%s&url=BOOTSTRAP,replace)" % (sys.argv[0], self.name))

    def search(self, query):
        if query:
            self.process_content(self.search_url.format(urllib.parse.quote_plus(query)))
        else:
            self.end_directory()
