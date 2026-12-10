# -*- coding: utf-8 -*-
import contextlib
import re
import urllib.parse
import sys
import os
import xbmcgui
import xbmcplugin
import html
from resources.lib.base_website import BaseWebsite

try:
    import xbmcaddon
    addon_path = xbmcaddon.Addon().getAddonInfo('path')
    vendor_path = os.path.join(addon_path, 'resources', 'lib', 'vendor')
    if vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)
except Exception:
    pass

import cloudscraper


def _core_transport_bypass():
    try:
        from resources.lib.core_transport import bypass
        return bypass()
    except ImportError:
        try:
            from core_transport import bypass
            return bypass()
        except ImportError:
            return contextlib.nullcontext()

class PerfectGirls(BaseWebsite):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="perfectgirls",
            base_url="https://www.perfectgirls.xxx",
            search_url="https://www.perfectgirls.xxx/search/{}/?sort={}",
            addon_handle=addon_handle,
            addon=addon
        )
        self.sort_options = [
            "Latest",
            "Popular",
            "Trending"
        ]
        self.sort_paths = {
            "Latest": "",
            "Popular": "popular/",
            "Trending": "trending/"
        }
        
        self.categories = [
            ("Teen", "teen"),
            ("Amateur", "amateur"),
            ("Solo", "solo"),
            ("Blowjob", "blowjob"),
            ("Compilation", "compilation"),
            ("MILF", "milf"),
            ("Creampie", "creampie"),
            ("Anal", "anal"),
            ("Big Tits", "big-tits"),
            ("Asian", "asian"),
            ("Lesbian", "lesbian"),
            ("Hardcore", "hardcore"),
            ("POV", "pov")
        ]
    
    def _get_sort_param(self):
        saved = self.addon.getSetting(f"{self.name}_sort_by")
        try:
            sort_idx = int(saved)
            opt = self.sort_options[sort_idx]
            return self.sort_paths[opt]
        except Exception:
            return ""

    def search(self, query):
        if not query: 
            return
        sort_param = self._get_sort_param()
        search_url = self.search_url.format(urllib.parse.quote_plus(query), sort_param)
        self.process_content(search_url)

    def extract_videos(self, url):
        scraper = cloudscraper.create_scraper(browser={'browser': 'chrome', 'platform': 'windows', 'mobile': False})
        try:
            self.logger.info(f"Fetching: {url}")
            resp = scraper.get(url, timeout=10)
            html_content = resp.text
        except Exception as e:
            self.logger.error(f"Error fetching {url}: {e}")
            return []
            
        videos = []
        cards = re.split(r'<div[^>]*class=["\'](?:[^"\']* )?thumb-video(?: [^"\']*)?["\'][^>]*>', html_content)[1:]
        
        for card in cards:
            # href
            href_m = re.search(r'<a[^>]*href=["\']([^"\']+)["\']', card, re.IGNORECASE)
            if not href_m: continue
            href = href_m.group(1)
            
            # thumbnail
            thumb = ""
            img_m = re.search(r'data-original=["\']([^"\']+)["\']', card, re.IGNORECASE)
            if img_m:
                thumb = img_m.group(1)
            else:
                img_m = re.search(r'data-src=["\']([^"\']+)["\']', card, re.IGNORECASE)
                if img_m:
                    thumb = img_m.group(1)
                else:
                    img_m2 = re.search(r'<img[^>]*src=["\']([^"\']+)["\']', card, re.IGNORECASE)
                    thumb = img_m2.group(1) if img_m2 else ""
            
            if thumb.startswith("//"):
                thumb = "https:" + thumb
                
            if "base64" in thumb:
                thumb = ""
                
            # title
            title = ""
            title_m = re.search(r'title=["\']([^"\']+)["\']', card, re.IGNORECASE)
            if title_m:
                title = title_m.group(1).strip()
            else:
                title_m2 = re.search(r'alt=["\']([^"\']+)["\']', card, re.IGNORECASE)
                title = title_m2.group(1).strip() if title_m2 else "Video"
            
            # duration
            dur_m = re.search(r'<span[^>]*class=["\']duration_item["\'][^>]*>(.*?)</span>', card, re.IGNORECASE | re.DOTALL)
            dur = f"[{dur_m.group(1).strip()}] " if dur_m else ""
            
            vid_url = self.base_url + href if href.startswith('/') else href
            
            # If the card is just a promo or redirect that shouldn't be matched
            if '/video/' not in vid_url:
                continue
                
            videos.append({
                'title': html.unescape(dur + title).strip(),
                'url': vid_url,
                'thumb': thumb or self.icons.get('default', self.icon)
            })
            
        next_url = None
        next_match = re.search(
            r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>\s*Next',
            html_content,
            re.IGNORECASE
        )
        if next_match:
            next_url = urllib.parse.urljoin(self.base_url, next_match.group(1))

        if videos and next_url:
            videos.append({
                'title': 'Next Page',
                'url': next_url,
                'type': 'next_page',
                'icon': self.icons.get('default', self.icon)
            })
            
        return videos

    def process_content(self, url):
        if url == "categories":
            self.add_dir("Search", "", 5, self.icons.get('search', self.icon))
            for name, slug in self.categories:
                # URL is /search/slug/
                cat_url = f"{self.base_url}/search/{slug}/"
                self.add_dir(name, cat_url, 2, self.icons.get('categories', self.icon))
            self.end_directory("videos")
            return
            
        if url == "BOOTSTRAP":
            url = self.base_url + "/"

        videos = self.extract_videos(url)
        
        self.add_dir("Search", "", 5, self.icons.get('search', self.icon))
        self.add_dir("Categories", "categories", 2, self.icons.get('categories', self.icon))
        
        for v in videos:
            if v.get('type') == 'next_page':
                self.add_dir(v['title'], v['url'], 2, v['icon'])
            else:
                self.add_link(
                    name=v['title'],
                    url=v['url'],
                    mode=4,
                    icon=v['thumb'],
                    fanart=self.fanart,
                    info_labels={'plot': v['title']}
                )
        self.end_directory("videos")

    @staticmethod
    def _pick_best_hls_variant(playlist_text, base_url):
        best_score = None
        best_url = base_url
        pending_score = None
        for idx, raw_line in enumerate((playlist_text or "").splitlines()):
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#EXT-X-STREAM-INF:"):
                height = 0
                res_m = re.search(r"RESOLUTION=\d+x(\d+)", line, re.IGNORECASE)
                if res_m:
                    height = int(res_m.group(1))
                bw = 0
                bw_m = re.search(r"BANDWIDTH=(\d+)", line, re.IGNORECASE)
                if bw_m:
                    bw = int(bw_m.group(1))
                pending_score = (height, bw, idx)
                continue
            if line.startswith("#"):
                continue
            if pending_score is not None:
                candidate_url = urllib.parse.urljoin(base_url, line)
                if best_score is None or pending_score > best_score:
                    best_score = pending_score
                    best_url = candidate_url
                pending_score = None
        return best_url

    def _extract_best_source(self, url):
        scraper = cloudscraper.create_scraper(browser={'browser': 'chrome', 'platform': 'windows', 'mobile': False})
        self.logger.info(f"Extracting video from {url}")
        resp = scraper.get(url, timeout=10)
        html_content = resp.text

        sources = re.findall(r'<source[^>]+src=["\']([^"\']+)["\'][^>]*title=["\'](.*?)["\']', html_content, re.IGNORECASE)
        if not sources:
            sources_no_title = re.findall(r'<source[^>]+src=["\']([^"\']+)["\'][^>]*>', html_content, re.IGNORECASE)
            if sources_no_title:
                sources = [(sources_no_title[0], 'Auto')]

        if not sources:
            return None, scraper

        resolutions = {}
        for src, title in sources:
            if src.startswith('//'):
                src = 'https:' + src
            elif not src.startswith('http'):
                src = 'https://' + src.lstrip('/')
            res_val = 0
            if '1080' in title: res_val = 1080
            elif '720' in title: res_val = 720
            elif '480' in title: res_val = 480
            elif '360' in title: res_val = 360

            if 'Auto' not in title:
                resolutions[res_val] = src
            else:
                if -1 not in resolutions:
                    resolutions[-1] = src

        if resolutions:
            best_url = max(resolutions.items(), key=lambda x: x[0])[1]
        else:
            best_url = sources[0][0]
            if best_url.startswith('//'):
                best_url = 'https:' + best_url
            elif not best_url.startswith('http'):
                best_url = 'https://' + best_url.lstrip('/')
        return best_url, scraper

    def resolve_recording_stream(self, url):
        try:
            best_url, scraper = self._extract_best_source(url)
        except Exception as exc:
            self.logger.error(f"PerfectGirls download resolve failed: {exc}")
            return None
        if not best_url:
            return None

        ua = scraper.headers.get("User-Agent") or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )
        headers = {"User-Agent": ua, "Referer": url}

        try:
            with _core_transport_bypass():
                resp = scraper.get(best_url, headers={"Referer": url}, stream=True, timeout=15, allow_redirects=True)
                try:
                    content_type = (resp.headers.get("Content-Type") or "").lower()
                    final_url = resp.url or best_url
                    chunk_iter = resp.iter_content(chunk_size=65536)
                    first_chunk = b""
                    for chunk in chunk_iter:
                        if chunk:
                            first_chunk = chunk
                            break
                    is_hls = (
                        "mpegurl" in content_type
                        or ".m3u8" in final_url.lower()
                        or first_chunk.lstrip().startswith(b"#EXTM3U")
                    )
                    if is_hls:
                        chunks = [first_chunk]
                        total = len(first_chunk)
                        for chunk in chunk_iter:
                            if not chunk:
                                continue
                            chunks.append(chunk)
                            total += len(chunk)
                            if total >= 524288:
                                break
                        playlist_text = b"".join(chunks).decode("utf-8", "replace")
                        target_url = (
                            self._pick_best_hls_variant(playlist_text, final_url)
                            if "#EXT-X-STREAM-INF" in playlist_text
                            else final_url
                        )
                        return {"url": target_url, "headers": headers, "extension": "m3u8"}
                    return {"url": final_url, "headers": headers, "extension": "mp4"}
                finally:
                    resp.close()
        except Exception as exc:
            self.logger.warning(f"PerfectGirls download probe failed, falling back to direct URL: {exc}")
            return {
                "url": best_url,
                "headers": headers,
                "extension": "m3u8" if ".m3u8" in best_url.lower() else "mp4",
            }

    def play_video(self, url):
        try:
            best_url, _ = self._extract_best_source(url)
            if not best_url:
                self.logger.error("PerfectGirls get_file URL not found!")
                xbmcgui.Dialog().notification("PerfectGirls", "Video stream not found", xbmcgui.NOTIFICATION_ERROR)
                xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
                return

            self.logger.info(f"Resolved video URL: {best_url}")

            li = xbmcgui.ListItem(path=best_url)
            li.setProperty('IsPlayable', 'true')
            li.setMimeType('video/mp4')
            li.setContentLookup(False)

            xbmcplugin.setResolvedUrl(self.addon_handle, True, li)

        except Exception as e:
            self.logger.error(f"PLAYBACK ERROR: {e}")
            xbmcgui.Dialog().notification("PerfectGirls", f"Error: {e}", xbmcgui.NOTIFICATION_ERROR)
            xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())