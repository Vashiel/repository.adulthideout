#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re
import urllib.parse
import html
import os
import xbmcgui
import xbmcplugin
import sys
import json
import base64
import hashlib
import xbmcvfs
from resources.lib.base_website import BaseWebsite

class Sextb(BaseWebsite):
    
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="sextb",
            base_url="https://sextb.net",
            search_url="https://sextb.net/search/{}",
            addon_handle=addon_handle,
            addon=addon
        )
        self.sort_options = ["Latest", "Coming Soon", "Most Liked", "Most Viewed", "Popular"]
        self.sort_paths = {
            "Latest": "/jav-censored-u5psppar?genre=all&studio=all&quality=all&year=all&sort=release",
            "Coming Soon": "/new-releases",
            "Most Liked": "/jav-censored-u5psppar?genre=all&studio=all&quality=all&year=all&sort=liked",
            "Most Viewed": "/jav-censored-u5psppar?genre=all&studio=all&quality=all&year=all&sort=viewed",
            "Popular": "/jav-censored-u5psppar?genre=all&studio=all&quality=all&year=all&sort=favorite"
        }
        self.ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        self.icon = os.path.join(self.addon.getAddonInfo('path'), 'resources', 'logos', 'sextb.png')
        self.icons['default'] = self.icon
        
        try:
            addon_root = self.addon.getAddonInfo('path')
            vendor_path = os.path.join(addon_root, "resources", "lib", "vendor")
            if vendor_path not in sys.path:
                sys.path.insert(0, vendor_path)
            import cloudscraper
            self.scraper = cloudscraper.create_scraper(browser={"custom": self.ua})
        except Exception as exc:
            self.logger.error("[sextb] Failed to import/initialize cloudscraper: %s", exc)
            self.scraper = None

        self._last_unplayable_reason = ""
        self._thumb_cache_dir = self._init_thumb_cache()

    def _init_thumb_cache(self):
        addon_profile = xbmcvfs.translatePath(self.addon.getAddonInfo("profile"))
        thumb_dir = os.path.join(addon_profile, "thumbs", "sextb")
        if not xbmcvfs.exists(thumb_dir):
            xbmcvfs.mkdirs(thumb_dir)
        return thumb_dir

    def _download_single_thumb(self, url):
        if not url or not url.startswith("http"):
            return None
        try:
            hashed = hashlib.md5(url.encode("utf-8")).hexdigest()
            for ext in (".jpg", ".png", ".gif", ".webp", ".bmp"):
                cached = os.path.join(self._thumb_cache_dir, hashed + ext)
                if xbmcvfs.exists(cached):
                    return cached
            
            headers = {
                "User-Agent": self.ua,
                "Referer": "https://sextb.net/"
            }
            data = None
            if self.scraper:
                try:
                    resp = self.scraper.get(url, headers=headers, timeout=10)
                    if resp.status_code == 200:
                        data = resp.content
                except Exception as e:
                    self.logger.warning(f"[sextb] cloudscraper thumb download failed: {e}")
            
            if not data:
                try:
                    import urllib.request
                    req = urllib.request.Request(url, headers=headers)
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        data = resp.read()
                except Exception as e:
                    self.logger.warning(f"[sextb] urllib thumb download failed: {e}")
                    
            if not data:
                return None
                
            signatures = {
                b"\xFF\xD8\xFF": ".jpg",
                b"\x89PNG\r\n\x1a\n": ".png",
                b"GIF89a": ".gif",
                b"GIF87a": ".gif",
                b"BM": ".bmp",
            }
            ext = None
            for sig, e in signatures.items():
                if data.startswith(sig):
                    ext = e
                    break
            if ext is None and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                ext = ".webp"
            if ext is None:
                ext = ".jpg"
                
            local_path = os.path.join(self._thumb_cache_dir, hashed + ext)
            with xbmcvfs.File(local_path, "wb") as f:
                f.write(data)
            return local_path
        except Exception as e:
            self.logger.warning(f"[sextb] Failed to download thumbnail {url}: {e}")
            return None

    def _batch_download_thumbs(self, urls):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        results = {}
        unique = list(set(u for u in urls if u and u.startswith("http")))
        if not unique:
            return results
        with ThreadPoolExecutor(max_workers=10) as pool:
            future_map = {pool.submit(self._download_single_thumb, u): u for u in unique}
            for future in as_completed(future_map):
                orig = future_map[future]
                try:
                    results[orig] = future.result()
                except Exception:
                    results[orig] = None
        return results

    def xor_decrypt(self, encoded, key):
        import base64
        decoded = base64.b64decode(encoded)
        key_bytes = key.encode('utf-8')
        key_len = len(key_bytes)
        return "".join(chr(decoded[i] ^ key_bytes[i % key_len]) for i in range(len(decoded)))

    def make_request(self, url, method="GET", data=None, headers=None):
        self.logger.info(f"[sextb] Requesting ({method}): {url}")
        req_headers = {
            "User-Agent": self.ua,
            "Referer": self.base_url
        }
        if headers:
            req_headers.update(headers)
        
        if self.scraper:
            try:
                if method == "POST":
                    response = self.scraper.post(url, data=data, headers=req_headers, timeout=20)
                else:
                    response = self.scraper.get(url, headers=req_headers, timeout=20)
                response.raise_for_status()
                return response.text.replace("\x00", "")
            except Exception as exc:
                self.logger.error("[sextb] cloudscraper request failed: %s", exc)

        if method == "POST":
            # The page came through the Core, which holds the site's session; a direct POST with
            # cloudscraper's own fingerprint is refused (HTTP 403 on Android).
            return self._core_post(url, data, req_headers)

        if method == "GET":
            try:
                import urllib.request
                req = urllib.request.Request(url, headers=req_headers)
                with urllib.request.urlopen(req, timeout=20) as response:
                    html_bytes = response.read()
                    return html_bytes.decode('utf-8', errors='ignore').replace("\x00", "")
            except Exception as exc:
                self.logger.error("[sextb] urllib request failed: %s", exc)
        return ""

    def _core_post(self, url, data, headers):
        try:
            import http.client
            body = json.dumps({
                "cmd": "request.post",
                "url": url,
                "postData": urllib.parse.urlencode(data or {}),
                "maxTimeout": 20000,
                "headers": {k: v for k, v in headers.items() if k.lower() not in ("user-agent", "cookie")},
            })
            connection = http.client.HTTPConnection("127.0.0.1", 8191, timeout=25)
            try:
                connection.request("POST", "/v1", body, {"Content-Type": "application/json"})
                solution = (json.loads(connection.getresponse().read().decode("utf-8")) or {}).get("solution") or {}
            finally:
                connection.close()
            if int(solution.get("status") or 0) == 200 and solution.get("response"):
                return solution["response"].replace("\x00", "")
            self.logger.error("[sextb] Core POST returned HTTP %s", solution.get("status"))
        except Exception as exc:
            self.logger.error("[sextb] Core POST failed: %s", exc)
        return ""

    def get_page_url(self, base_url, page_num):
        parsed = urllib.parse.urlparse(base_url)
        path = parsed.path
        path = re.sub(r'/pg-\d+/?', '', path)
        path = path.rstrip('/')
        if page_num > 1:
            path += f"/pg-{page_num}"
        return urllib.parse.urlunparse((
            parsed.scheme,
            parsed.netloc,
            path,
            parsed.params,
            parsed.query,
            parsed.fragment
        ))

    def process_content(self, url, page=1):
        self.logger.info(f"[sextb] process_content: {url} | Page: {page}")
        start_url, _ = self.get_start_url_and_label()
        
        self.add_dir("Search", "", 5, self.icons['search'], name_param=self.name)
        self.add_dir("Amateur", "https://sextb.net/jav-amateur-d7r86hnd", 2, self.icons['categories'])
        self.add_dir("Censored", "https://sextb.net/jav-censored-u5psppar", 2, self.icons['categories'])
        self.add_dir("Uncensored", "https://sextb.net/jav-uncensored-wwzd85vc", 2, self.icons['categories'])
        self.add_dir("English Subtitle", "https://sextb.net/jav-subtitle-o9apo8o4", 2, self.icons['categories'])
        self.add_dir("Coming Soon", "https://sextb.net/new-releases", 2, self.icons['categories'])
        self.add_dir("Actresses", "https://sextb.net/list-actress", 9, self.icons['pornstars'])
        self.add_dir("Studios", "https://sextb.net/list-studios", 8, self.icons['categories'])
        self.add_dir("Genres", "https://sextb.net/genres", 11, self.icons['categories'])
        
        target_url = url
        if not target_url or target_url == "BOOTSTRAP":
            target_url = start_url

        if "/search/" in target_url:
            query = urllib.parse.unquote(target_url.split('/search/')[-1].strip('/'))
            self.get_search_listing(query, page)
            return

        self.get_listing(target_url, page)

    def get_search_listing(self, query, page):
        self.logger.info(f"[sextb] Search listing: {query} | Page: {page}")
        ajax_url = "https://sextb.net/ajax/search"
        payload = {
            "q": query,
            "page": page
        }
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": self.base_url
        }
        
        resp_text = self.make_request(ajax_url, method="POST", data=payload, headers=headers)
        if not resp_text:
            return self.end_directory()
            
        try:
            data = json.loads(resp_text)
        except Exception as e:
            self.logger.error(f"[sextb] Failed to parse search JSON: {e}")
            return self.end_directory()
            
        hits = data.get("hits", [])
        total_pages = data.get("totalPages", 1)
        
        parsed_items = []
        for hit in hits:
            code = hit.get("code")
            if not code:
                continue
            video_url = f"/{code}"
            title = hit.get("name", "")
            thumb = hit.get("poster", "")
            
            runtime_min = hit.get("runtimes", "")
            if runtime_min:
                title = f"[{runtime_min} min] {title}"
            title = f"{title} ({code.upper()})"
            
            parsed_items.append({
                "title": title,
                "video_url": video_url,
                "thumb_url": thumb
            })
            
        thumb_urls = [item["thumb_url"] for item in parsed_items if item["thumb_url"]]
        thumb_map = self._batch_download_thumbs(thumb_urls)
        
        for item in parsed_items:
            thumb_local = thumb_map.get(item["thumb_url"]) if item["thumb_url"] else None
            thumb_local = thumb_local or self.icons['default']
            self.add_link(item["title"], item["video_url"], 4, thumb_local, self.fanart)
            
        if page < total_pages and len(hits) > 0:
            next_page = page + 1
            search_url = f"https://sextb.net/search/{urllib.parse.quote_plus(query)}"
            self.add_dir(f"[COLOR blue]Next Page ({next_page}) >>[/COLOR]", search_url, 2, self.icons['default'], page=next_page)
            
        self.end_directory()

    def get_listing(self, url, page):
        target_url = url
        if page > 1:
            target_url = self.get_page_url(url, page)
            
        html_content = self.make_request(target_url)
        if not html_content:
            return self.end_directory()
            
        chunks = re.split(r'<div class="tray-item[\s">]', html_content)
        parsed_items = []
        
        for chunk in chunks[1:]:
            block = chunk[:1500]
            
            href_match = re.search(r'href="([^"]+)"', block)
            if not href_match:
                continue
            video_url = href_match.group(1)
            
            if not video_url.startswith('/'):
                continue
                
            alt_match = re.search(r'alt="([^"]+)"', block)
            title = html.unescape(alt_match.group(1).strip()) if alt_match else "Video"
            
            src_match = re.search(r'data-src="([^"]+)"', block)
            if not src_match:
                src_match = re.search(r'src="([^"]+)"', block)
            thumb = src_match.group(1) if src_match else ""
            
            code_match = re.search(r'class="tray-item-code">([^<]+)<', block)
            code = code_match.group(1).strip() if code_match else ""
            
            runtime_match = re.search(r'class="tray-item-runtime">([^<]+)<', block)
            runtime = runtime_match.group(1).strip() if runtime_match else ""
            
            if runtime:
                title = f"[{runtime}] {title}"
            if code:
                title = f"{title} ({code.upper()})"
                
            parsed_items.append({
                "title": title,
                "video_url": video_url,
                "thumb_url": thumb
            })
            
        thumb_urls = [item["thumb_url"] for item in parsed_items if item["thumb_url"]]
        thumb_map = self._batch_download_thumbs(thumb_urls)
        
        items_added = 0
        for item in parsed_items:
            thumb_local = thumb_map.get(item["thumb_url"]) if item["thumb_url"] else None
            thumb_local = thumb_local or self.icons['default']
            self.add_link(item["title"], item["video_url"], 4, thumb_local, self.fanart)
            items_added += 1
            
        if items_added > 0:
            next_page = page + 1
            self.add_dir(f"[COLOR blue]Next Page ({next_page}) >>[/COLOR]", url, 2, self.icons['default'], page=next_page)
                 
        self.end_directory()

    @staticmethod
    def _clean_taxonomy_label(inner_html):
        """Format gx-tile (<b>+<small>), gx-item (<span>+<small>), navbar (<span class=caret-sub> Name) and legacy links."""
        small_match = re.search(r'<small[^>]*>(.*?)</small>', inner_html, re.IGNORECASE | re.DOTALL)
        count = ""
        if small_match:
            count = html.unescape(re.sub(r'<[^>]*>', '', small_match.group(1)))
            count = re.sub(r'\s+', ' ', count).strip()
        without_small = re.sub(r'<small[^>]*>.*?</small>', ' ', inner_html, flags=re.IGNORECASE | re.DOTALL)
        bold_match = re.search(r'<b[^>]*>(.*?)</b>', without_small, re.IGNORECASE | re.DOTALL)
        if bold_match:
            name = html.unescape(re.sub(r'<[^>]*>', '', bold_match.group(1)))
        else:
            name = html.unescape(re.sub(r'<[^>]*>', ' ', without_small))
        name = re.sub(r'\s+', ' ', name).strip()
        if name and count:
            return f"{name} ({count})"
        return name

    def _extract_taxonomy_links(self, html_content, path_prefix):
        # On /genres, skip top navbar links like "Latest Updates" (?sort=...) by matching
        # real taxonomy entries (gx-tile / gx-item when present) and excluding query links.
        source = html_content or ""
        pattern = re.compile(
            r'<a[^>]+href=["\']((?:https?://[^/"\']+)?/' + re.escape(path_prefix) + r'/([^"\'/?#]+))["\'][^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        skip_labels = {
            "all genres a-z", "all studios a-z", "latest updates",
            "new releases", "most liked", "most viewed", "popular",
        }
        items = []
        seen = set()
        for href, _slug, inner_html in pattern.findall(source):
            link_full = urllib.parse.urljoin(self.base_url + "/", html.unescape(href.strip()))
            name = self._clean_taxonomy_label(inner_html)
            if not name or name.lower() in skip_labels:
                continue
            if link_full in seen:
                continue
            img_match = re.search(r'<img[^>]+(?:data-src|src)=["\']([^"\']+)["\']', inner_html, re.IGNORECASE)
            thumb = urllib.parse.urljoin(self.base_url + "/", html.unescape(img_match.group(1).strip())) if img_match else ""
            seen.add(link_full)
            items.append((name, link_full, thumb))
        return items

    def process_categories(self, url):
        html_content = self.make_request(url)
        if not html_content:
            return self.end_directory()

        for name, link_full, thumb in self._extract_taxonomy_links(html_content, "studio"):
            self.add_dir(name, link_full, 2, thumb or self.icons['categories'])

        next_match = re.search(
            r'''href=["']([^"']+)["'][^>]*>\s*Next\b''',
            html_content,
            re.IGNORECASE | re.DOTALL,
        )
        if next_match:
            next_url = urllib.parse.urljoin(self.base_url + "/", html.unescape(next_match.group(1)))
            current_match = re.search(
                r'''class=["'][^"']*\bcurrent\b[^"']*["'][^>]*>\s*([^<\s]+)''',
                html_content,
                re.IGNORECASE,
            )
            label = "Next Page"
            if current_match:
                label = "Next Page (Currently in Page {})".format(current_match.group(1))
            self.add_dir("[COLOR blue]{} >>[/COLOR]".format(label), next_url, 8, self.icons['default'])

        self.end_directory()

    def process_pornstars(self, url):
        html_content = self.make_request(url)
        if not html_content:
            return self.end_directory()

        for name, link_full, thumb in self._extract_taxonomy_links(html_content, "actress"):
            self.add_dir(name, link_full, 2, thumb or self.icons['pornstars'])

        self.end_directory()

    def process_collections(self, url):
        html_content = self.make_request(url)
        if not html_content:
            return self.end_directory()

        for name, link_full, thumb in self._extract_taxonomy_links(html_content, "genre"):
            self.add_dir(name, link_full, 2, thumb or self.icons['categories'])

        self.end_directory()

    @staticmethod
    def _is_hls_url(url):
        lowered = (url or "").lower().split("?", 1)[0]
        return (
            ".m3u8" in lowered
            or "cf-master" in lowered
            or lowered.endswith(".txt")
            or "/hls" in lowered
        )

    def play_video(self, url):
        self.logger.info(f"[sextb] play_video: {url}")
        self._last_unplayable_reason = ""
        resolved = self.resolve_recording_stream(url)
        if not resolved or not resolved.get("url"):
            message = self._last_unplayable_reason or "No playable streams found."
            self.logger.error("[sextb] No playable direct stream links found: %s", message)
            self.notify_error(message)
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
            return
             
        resolved_url = resolved["url"]
        headers = resolved.get("headers") or {}
        is_hls = resolved.get("extension") == "m3u8" or self._is_hls_url(resolved_url)
        
        self.logger.info(f"[sextb] Playing resolved stream: {resolved_url} (hls={is_hls})")
        if is_hls:
            from resources.lib.proxy_utils import HlsProxyController, PlaybackGuard
            import xbmc
            controller = None
            try:
                controller = HlsProxyController(
                    resolved_url,
                    headers=headers,
                    session=self.scraper,
                    force_local=True,
                )
                play_url = controller.start()
            except Exception as exc:
                controller = None
                self.logger.warning("[sextb] HLS proxy failed, falling back direct: %s", exc)
                header_str = urllib.parse.urlencode(headers) if headers else ""
                play_url = f"{resolved_url}|{header_str}" if header_str else resolved_url

            liz = xbmcgui.ListItem(path=play_url)
            liz.setProperty('IsPlayable', 'true')
            liz.setMimeType('application/vnd.apple.mpegurl')
            liz.setContentLookup(False)
            if controller is None and xbmc.getCondVisibility('System.HasAddon(inputstream.adaptive)'):
                liz.setProperty('inputstream', 'inputstream.adaptive')
                liz.setProperty('inputstream.adaptive.manifest_type', 'hls')
                if headers:
                    encoded_headers = urllib.parse.urlencode(headers)
                    liz.setProperty('inputstream.adaptive.manifest_headers', encoded_headers)
                    liz.setProperty('inputstream.adaptive.stream_headers', encoded_headers)
            xbmcplugin.setResolvedUrl(self.addon_handle, True, listitem=liz)
            if controller:
                PlaybackGuard(xbmc.Player(), xbmc.Monitor(), play_url, controller).start()
            return

        header_str = urllib.parse.urlencode(headers) if headers else ""
        play_url = f"{resolved_url}|{header_str}" if "|" not in resolved_url and header_str else resolved_url
        liz = xbmcgui.ListItem(path=play_url)
        liz.setProperty('IsPlayable', 'true')
        liz.setMimeType('video/mp4')
        liz.setContentLookup(False)
        xbmcplugin.setResolvedUrl(self.addon_handle, True, listitem=liz)

    def resolve_recording_stream(self, url):
        target_url = url
        if not target_url.startswith("http"):
            target_url = urllib.parse.urljoin(self.base_url, target_url)
             
        html_content = self.make_request(target_url)
        if not html_content:
            return None

        if self._is_updating_links_page(html_content):
            self._last_unplayable_reason = "Sextb is still updating links for this video."
            self.logger.warning("[sextb] Video has no public server links yet: %s", target_url)
            return None

        context = self._extract_player_context(html_content)
        if not context:
            self._last_unplayable_reason = "Sextb player data could not be parsed."
            self.logger.warning("[sextb] Failed to parse filmId, pt, or pk from page")
            return None

        film_id, pt, pk, servers = context
        if not servers:
            self._last_unplayable_reason = "Sextb has no public server links for this video."
            self.logger.warning("[sextb] No player server buttons found on video page")
            return None
             
        from resources.lib.resolvers import resolver

        server_resolver_urls = {
            "ST": "https://streamtape.net/",
            "DD": "https://dsvplay.com/",
            "TB": "https://turboplayers.xyz/",
            "SW": "https://hglink.to/",
            "FL": "https://ryderjet.com/",
            "US": "https://player.upn.one/",
            "PP": "https://stb.strp2p.com/",
        }
        priority = ['ST', 'DD', 'TB', 'SW', 'FL', 'US', 'PP']
        enabled_servers = []
        for server in servers:
            resolver_url = server_resolver_urls.get(server[0])
            if resolver_url and not resolver.is_resolver_enabled(resolver_url, self.addon):
                self.logger.info(f"[sextb] Skipping disabled resolver server: {server[0]}")
                continue
            enabled_servers.append(server)

        servers = enabled_servers
        servers.sort(
            key=lambda x: (
                resolver.resolver_sort_key_for_url(server_resolver_urls.get(x[0], ""), self.addon),
                priority.index(x[0]) if x[0] in priority else 99,
            )
        )
         
        ajax_url = "https://sextb.net/ajax/player"
        page_html = html_content
        ad_urls = self._prepare_ad_script_urls(page_html, target_url)

        for index, (name, epi_id) in enumerate(servers):
            self.logger.info(f"[sextb] Attempting server: {name} (ID: {epi_id})")
            if index > 0:
                refreshed_html = self.make_request(target_url)
                refreshed_context = self._extract_player_context(refreshed_html) if refreshed_html else None
                if refreshed_context:
                    page_html = refreshed_html
                    film_id, pt, pk, refreshed_servers = refreshed_context
                    refreshed_map = dict(refreshed_servers)
                    epi_id = refreshed_map.get(name, epi_id)
                    ad_urls = self._prepare_ad_script_urls(page_html, target_url)

            ajax_headers = self._build_player_ajax_headers(target_url, page_html)
            payload = {
                "episode": epi_id,
                "filmId": film_id,
                "pt": pt,
                "av": json.dumps(ad_urls, separators=(",", ":")),
            }

            resp_text = self.make_request(ajax_url, method="POST", data=payload, headers=ajax_headers)
            if not resp_text:
                continue
                 
            try:
                data = json.loads(resp_text)
            except Exception as je:
                self.logger.warning(f"[sextb] Failed to parse player AJAX JSON response: {je}")
                continue
                 
            if data.get("error"):
                err_msg = str(data.get("error") or "")
                self.logger.warning(f"[sextb] Server error for episode {epi_id}: {err_msg}")
                lowered_err = err_msg.lower()
                if "ad blocker" in lowered_err or "adblock" in lowered_err or data.get("need_human"):
                    self._last_unplayable_reason = "SexTB server limited playback for this session (ad/browser check)."
                    return None
                continue
                 
            player_enc = data.get("player_enc")
            if not player_enc:
                continue
                 
            try:
                decrypted_html = self.xor_decrypt(player_enc, pk)
            except Exception as de:
                self.logger.warning(f"[sextb] Failed to decrypt player payload: {de}")
                continue
                 
            iframe_match = re.search(r'src="([^"]+)"', decrypted_html)
            if not iframe_match:
                self.logger.warning("[sextb] Failed to extract iframe src from decrypted player HTML")
                continue
                 
            iframe_url = iframe_match.group(1)
            if iframe_url.startswith('//'):
                iframe_url = 'https:' + iframe_url
                 
            self.logger.info(f"[sextb] Decrypted iframe URL: {iframe_url}")
             
            try:
                res_url, headers = resolver.resolve(iframe_url, referer=target_url, addon=self.addon)
                if res_url and not res_url.startswith("http://localhost") and not "ERROR" in res_url:
                    parts = res_url.split('|')
                    direct_url = parts[0]
                    url_headers = headers or {}
                    if len(parts) > 1:
                        extra_headers = dict(urllib.parse.parse_qsl(parts[1]))
                        url_headers.update(extra_headers)
                    is_hls = self._is_hls_url(direct_url)
                    ext = "m3u8" if is_hls else "mp4"
                    key = resolver.resolver_key_for_embed(iframe_url)
                    if not key and direct_url == iframe_url.split('|')[0]:
                        if not resolver.probe_resolved_stream(direct_url, url_headers):
                            continue
                    elif key not in resolver.SKIP_PREFLIGHT_KEYS and resolver.resolver_preflight_enabled(self.addon):
                        if not resolver.probe_resolved_stream(direct_url, url_headers):
                            self.logger.warning(
                                f"[sextb] Resolver server {name} failed stream preflight; trying next server"
                            )
                            continue
                    return {
                        "url": direct_url,
                        "headers": url_headers,
                        "extension": ext,
                        "hls_proxy": is_hls,
                    }
            except Exception as e:
                self.logger.warning(f"[sextb] Failed to resolve iframe URL {iframe_url}: {e}")
                 
        self._last_unplayable_reason = "All available Sextb servers failed."
        return None

    def _extract_player_auth_tokens(self, html_content):
        """The player POST is protected by Basic auth built from the page's meta tokens."""
        tokens = {}
        for tag in re.findall(r"<meta\b[^>]*>", html_content or "", re.IGNORECASE):
            name_match = re.search(r'\bname=["\']([^"\']+)["\']', tag, re.IGNORECASE)
            if not name_match:
                continue
            name = name_match.group(1).strip().lower()
            if name not in ("_token", "_socket") or name in tokens:
                continue
            value_match = re.search(r'\b(?:value|content)=["\']([^"\']*)["\']', tag, re.IGNORECASE)
            if value_match:
                tokens[name] = value_match.group(1)
        return tokens

    def _extract_ad_script_urls(self, html_content, page_url):
        """Ad scripts marked with data-ad/data-spot are listed in the player's ad proof."""
        ad_urls = []
        for tag in re.findall(
            r'<script\b[^>]*(?<![\w-])data-(?:spots?|ad)(?=[\s=>])[^>]*>',
            html_content or "",
            re.IGNORECASE,
        ):
            src_match = re.search(r'(?<![\w-])src=["\']([^"\']+)["\']', tag, re.IGNORECASE)
            if not src_match:
                continue
            ad_url = urllib.parse.urljoin(page_url, src_match.group(1))
            if ad_url not in ad_urls:
                ad_urls.append(ad_url)
        return ad_urls[:10]

    def _prepare_ad_script_urls(self, html_content, page_url):
        """Collect the ad URLs and register the site's own ad script in the session."""
        ad_urls = self._extract_ad_script_urls(html_content, page_url)
        page_host = urllib.parse.urlparse(page_url).netloc
        for ad_url in ad_urls:
            if urllib.parse.urlparse(ad_url).netloc == page_host:
                self.logger.info("[sextb] Registering local ad script: %s", ad_url)
                self.make_request(ad_url, headers={"Referer": page_url})
        return ad_urls

    def _build_player_ajax_headers(self, page_url, html_content):
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": page_url,
            "Origin": self.base_url.rstrip("/"),
        }
        tokens = self._extract_player_auth_tokens(html_content)
        token = tokens.get("_token")
        socket = tokens.get("_socket")
        if token and socket:
            credentials = "{}:{}".format(token, socket).encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode("ascii")
        else:
            self.logger.warning(
                "[sextb] _token/_socket meta tags missing; sending player request without Basic auth"
            )
        return headers

    def _extract_player_context(self, html_content):
        film_id_match = re.search(r'var\s+filmId\s*=\s*(\d+);', html_content)
        pt_match = re.search(r'window\.__pt\s*=\s*"([^"]+)";', html_content)
        pk_match = re.search(r'window\.__pk\s*=\s*"([^"]+)";', html_content)
        if not film_id_match or not pt_match or not pk_match:
            return None

        buttons = re.findall(
            r'<button[^>]+class="[^"]*btn-player[^"]*"[^>]*data-id="(\d+)"[^>]*>([\s\S]*?)</button>',
            html_content,
            re.IGNORECASE,
        )
        servers = []
        for epi_id, name_raw in buttons:
            name = re.sub(r'<[^>]*>', '', name_raw).strip()
            if not name or name.upper() == "VIP":
                continue
            servers.append((name, epi_id))

        return film_id_match.group(1), pt_match.group(1), pk_match.group(1), servers

    def _is_updating_links_page(self, html_content):
        lower = (html_content or "").lower()
        return (
            "coming-soon" in lower
            or "we are updating the link for this movie" in lower
            or "please come back later" in lower
        )
