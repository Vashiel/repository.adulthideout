import base64
import os
import html
import re
import sys
import json
import urllib.parse
import urllib.request
import xbmc
import xbmcgui
import xbmcplugin
from resources.lib.base_website import BaseWebsite
from resources.lib.resolvers import resolver

class SxyPrnWebsite(BaseWebsite):
    def __init__(self, addon_handle, addon=None):
        super().__init__(
            name="sxyprn",
            base_url="https://sxyprn.net",
            search_url="https://sxyprn.net/{}.html",
            addon_handle=addon_handle,
            addon=addon
        )
        self.sort_options = ["Newest", "Top Rated", "Most Viewed", "Orgasmic", "Hot 24"]
        self.content_types = ["All"]  # SxyPrn doesn't have separate content sections
        
        self.sort_paths = {
            0: "/blog/all/0",           # Newest (default); "/" is the unpaged "Hot 24" wall
            1: "/popular/top-pop.html",  # Top Rated
            2: "/popular/top-viewed.html",  # Most Viewed
            3: "/orgasm",                # Orgasmic
            4: "/"                       # Hot 24 (direct videos only)
        }

    def get_start_url_and_label(self):
        sort_id = f"{self.name}_sort_by"
        try:
            sort_index = int(self.addon.getSetting(sort_id) or '0')
        except (TypeError, ValueError):
            sort_index = 0
        if sort_index < 0 or sort_index >= len(self.sort_options):
            sort_index = 0
        
        path = self.sort_paths.get(sort_index, "/")
        label = f"SxyPrn - {self.sort_options[sort_index]}"
        
        if path == "/":
            return self.base_url, label
        return f"{self.base_url}{path}", label

    def make_request(self, url):
        headers = {'User-Agent': "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"}
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.read().decode('utf-8')
        except Exception:
            fallback_url = None
            if "sxyprn.net" in url:
                fallback_url = url.replace("sxyprn.net", "sxyprn.com")
            elif "sxyprn.com" in url:
                fallback_url = url.replace("sxyprn.com", "sxyprn.net")
            if fallback_url:
                try:
                    req = urllib.request.Request(fallback_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=15) as response:
                        return response.read().decode('utf-8')
                except Exception:
                    pass
            return None

    def process_content(self, url):
        if url == self.base_url or url.endswith('BOOTSTRAP') or 'page=' not in url:
            self.add_basic_dirs(url)
        self.process_video_list(url)

    def add_basic_dirs(self, current_url):
        """Add search and categories navigation"""
        self.add_dir('[COLOR blue]Search[/COLOR]', '', 5, self.icons.get('search'))
        self.add_dir('Categories (Tags)', f'{self.base_url}/searches/0.html', 8, self.icons.get('categories'))

    def process_video_list(self, url, page=1):
        if page > 1:
            if url == self.base_url or url == self.base_url + '/':
                url = f"{self.base_url}/{page}.html"
            elif re.search(r'\d+\.html$', url):
                 url = re.sub(r'(\d+)\.html$', f'{page}.html', url)
            else:
                 url = f"{url.rstrip('/')}/{page}.html"

        content = self.make_request(url)
        if not content:
            self.notify_error(f"Failed to load: {url}")
            self.end_directory()
            return

        blocks = re.split(r"<div class='post_el_small[^>]*'>", content)[1:]
        
        items_added = 0
        for block in blocks:
            link_match = re.search(r"<a class='(?:tdn )?post_time' href='(/post/[^']+)'[^>]*title='([^']+)'", block)
            if not link_match:
                continue
                
            video_rel = link_match.group(1)
            video_url = urllib.parse.urljoin(self.base_url, video_rel)
            
            title_raw = html.unescape(link_match.group(2))
            title = re.sub(r'\{[^\}]+\}|https?://\S+', '', title_raw)
            title = re.sub(r'Copy link for low ads alternative player\s*-*>?', '', title, flags=re.I)
            title = re.sub(r'FULL HD\s*-*>?$', '', title, flags=re.I)
            title = re.sub(r'\s+', ' ', title).strip()
            
            thumb_match = re.search(r"data-src='([^']+)'", block)
            thumb = ""
            if thumb_match:
                thumb = thumb_match.group(1)
                if thumb.startswith("//"):
                    thumb = "https:" + thumb
                
            dur_span = re.search(r"class=['\"]duration_small['\"]([\s\S]*?)</span>", block, re.I)
            dur_text = dur_span.group(1).rsplit('>', 1)[-1].strip() if dur_span else ""
            info = {'duration': self.convert_duration(dur_text)} if re.match(r'^\d+:\d{2}(?::\d{2})?$', dur_text) else None
            self.add_link(title, video_url, 4, thumb, self.fanart, info_labels=info)
            items_added += 1

        if items_added > 0:
             self.add_next_page(url, page, content)
        else:
             if page == 1:
                 self.notify_error("No videos found")
                 
        self.end_directory()

    def _extract_first_post_url(self, content):
        match = re.search(r"<a class='(?:tdn )?post_time' href='(/post/[^']+)'", content)
        if not match:
            return None
        return urllib.parse.urljoin(self.base_url, match.group(1))

    def add_next_page(self, url, page, current_content):
        next_page = page + 1
        current = urllib.parse.urlsplit(url)
        current_offset = urllib.parse.parse_qs(current.query).get("page", ["0"])[0]
        path = re.sub(r"\.html$", "", current.path.rstrip("/"), flags=re.I).casefold()
        pager = []
        for href in re.findall(r"""\bhref=['"]([^'"]+)['"]""", current_content):
            candidate = urllib.parse.urljoin(url, html.unescape(href))
            parts = urllib.parse.urlsplit(candidate)
            value = urllib.parse.parse_qs(parts.query).get("page", [""])[0]
            if (parts.netloc == current.netloc and parts.scheme == current.scheme
                    and re.sub(r"\.html$", "", parts.path.rstrip("/"), flags=re.I).casefold() == path
                    and value.isdecimal()):
                pager.append((int(value), candidate))
        if pager and current_offset.isdecimal():
            following = [item for item in pager if item[0] > int(current_offset)]
            if following:
                self.add_dir(f"[COLOR blue]Next Page >>[/COLOR]", min(following)[1], 2, self.icons.get('default'))
            return
        offset = re.search(r'^(.*/blog/[^/?]+/)(\d+)(\?.*)?$', url)
        if offset:
            # Blog lists page by post offset: /blog/all/0, /blog/all/20, ...
            next_url = "{}{}{}".format(offset.group(1), int(offset.group(2)) + 20, offset.group(3) or "")
        elif url == self.base_url or url == self.base_url + '/':
             next_url = f"{self.base_url}/{next_page}.html"
        elif re.search(r'\d+\.html$', url):
             next_url = re.sub(r'(\d+)\.html$', f'{next_page}.html', url)
        else:
             next_url = f"{url.rstrip('/')}/{next_page}.html"

        next_content = self.make_request(next_url)
        if not next_content:
            return

        current_first = self._extract_first_post_url(current_content or '')
        next_first = self._extract_first_post_url(next_content)
        if not next_first or next_first == current_first:
            return

        self.add_dir(f"[COLOR blue]Next Page ({next_page}) >>[/COLOR]", next_url, 2, self.icons.get('default'))

    def process_categories(self, url):
        """Parse the tags/searches page and list all categories"""
        content = self.make_request(url)
        if not content:
            self.notify_error("Failed to load categories")
            self.end_directory()
            return
        
        categories = []
        
        tag_links = re.findall(r"href='(/([A-Za-z0-9-]+)\.html\?sm=trending[^']*)'", content)
        
        for full_link, tag_name in tag_links:
            if tag_name and len(tag_name) > 1:
                display_name = tag_name.replace('-', ' ').title()
                cat_url = urllib.parse.urljoin(self.base_url, full_link)
                categories.append((display_name, cat_url))
        
        seen = set()
        unique_cats = []
        for name, cat_url in categories:
            key = name.lower()
            if key not in seen:
                seen.add(key)
                unique_cats.append((name, cat_url))
        
        unique_cats.sort(key=lambda x: x[0].lower())
        
        for name, cat_url in unique_cats:
            self.add_dir(name, cat_url, 2, self.icons.get('categories'))
        
        if not unique_cats:
            self.notify_error("No categories found")
            
        self.end_directory()


    def _decode_vnfo_candidates(self, response_html, page_url):
        vnfo_match = re.search(r"data-vnfo='([^']+)'", response_html)
        if not vnfo_match:
            return []
        try:
            data = json.loads(vnfo_match.group(1))
            raw_path = list(data.values())[0] if data else None
        except Exception as e:
            xbmc.log(f"[SxyPrn] URL decode error: {e}", xbmc.LOGWARNING)
            return []
        if not raw_path:
            return []

        def ssut51(arg):
            digits = ''.join(c for c in arg if c.isdigit())
            return sum(int(d) for d in digits) if digits else 0

        def boo(ss, es, host):
            text = f"{ss}-{host}-{es}"
            b = base64.b64encode(text.encode()).decode()
            return b.replace('+', '-').replace('/', '_').replace('=', '.')

        tmp_base = raw_path.split("/")
        if len(tmp_base) < 8:
            return []

        parsed_host = (urllib.parse.urlsplit(page_url).hostname or "").lower()
        if "sxyprn.com" in parsed_host:
            pairs = [("sxyprn.com", "8"), ("sxyprn.net", "5")]
        else:
            pairs = [("sxyprn.net", "5"), ("sxyprn.com", "8")]

        candidates = []
        for host, cdn_ver in pairs:
            try:
                tmp = list(tmp_base)
                ss = ssut51(tmp[6])
                es = ssut51(tmp[7])
                tmp[1] = tmp[1] + cdn_ver + "/" + boo(ss, es, host)
                tmp[5] = str(int(tmp[5]) - (ss + es))
                decoded_path = "/".join(tmp)
                if decoded_path.startswith('/'):
                    candidates.append(f"https://{host}{decoded_path}")
                else:
                    candidates.append(decoded_path)
            except Exception as e:
                xbmc.log(f"[SxyPrn] URL decode error ({host}): {e}", xbmc.LOGWARNING)
        return candidates

    def _extract_external_links(self, response_html):
        pt = re.search(r"<div class=['\"]post_text['\"][^>]*>([\s\S]*?)</div>", response_html, re.I)
        scope = pt.group(1) if pt else response_html
        raw_urls = re.findall(r"https?://[^\s'\"<>\\]+", scope, re.I)
        ignored = (
            "sxyprn.", "trafficdeposit.", "exoclick.", "magsrv.",
            "tarqivo.", "vitting.", "googletagmanager.", "googleapis.",
        )
        links = []
        for raw in raw_urls:
            u = html.unescape(raw).strip().rstrip(".,;)")
            host = (urllib.parse.urlsplit(u).hostname or "").lower()
            if not host or any(bad in host for bad in ignored):
                continue
            u = re.sub(r"(doodstream\.[^/]+)/d/", r"\1/e/", u, flags=re.I)
            u = re.sub(r"(streamtape\.[^/]+)/v/", r"\1/e/", u, flags=re.I)
            u = re.sub(r"(mixdrop\.[^/]+)/f/", r"\1/e/", u, flags=re.I)
            u = re.sub(r"(miiixdrop\.[^/]+)/f/", r"\1/e/", u, flags=re.I)
            links.append(u)
        return resolver.prepare_candidate_urls(links, addon=self.addon, only_known=True)

    def _probe_direct_video(self, session, video_url, referer):
        headers = {"Referer": referer}
        try:
            resp = session.head(video_url, headers=headers, allow_redirects=True, timeout=8)
            if resp.status_code == 405:
                resp = session.get(
                    video_url,
                    headers={**headers, "Range": "bytes=0-0"},
                    allow_redirects=True,
                    stream=True,
                    timeout=8,
                )
                resp.close()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if resp.status_code in (200, 206) and "text/html" not in ctype:
                try:
                    clen = int(resp.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    clen = 0
                return True, clen
        except Exception as e:
            xbmc.log(f"[SxyPrn] Direct probe failed for {video_url[:80]}: {e}", xbmc.LOGDEBUG)
        return False, 0

    def _play_direct_proxy(self, video_url, page_url, session):
        try:
            from resources.lib.proxy_utils import ProxyController, PlaybackGuard

            controller = ProxyController(video_url, session=session)
            local_url = controller.start()

            monitor = xbmc.Monitor()
            player = xbmc.Player()
            guard = PlaybackGuard(player, monitor, local_url, controller)
            guard.start()

            li = xbmcgui.ListItem(path=local_url)
            li.setMimeType('video/mp4')
            li.setProperty('IsPlayable', 'true')
            li.setContentLookup(False)

            xbmcplugin.setResolvedUrl(self.addon_handle, True, li)

            guard.join()
            return
        except ImportError:
            headers_str = 'User-Agent={}&Referer={}'.format(
                urllib.parse.quote(session.headers['User-Agent']),
                urllib.parse.quote(page_url)
            )
            li = xbmcgui.ListItem(path=video_url + '|' + headers_str)
            li.setMimeType('video/mp4')
            li.setProperty('IsPlayable', 'true')
            xbmcplugin.setResolvedUrl(self.addon_handle, True, li)

    def play_video(self, url):
        try:
            addon_path = self.addon.getAddonInfo('path')
            vendor_path = os.path.join(addon_path, 'resources', 'lib', 'vendor')
            if vendor_path not in sys.path:
                sys.path.insert(0, vendor_path)

            import requests
        except ImportError:
            self.notify_error("Requests module missing")
            return

        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            "Referer": f"{self.base_url}/",
        })

        active_url = url
        response = None
        try:
            r = session.get(active_url, timeout=15)
            response = r.text
            active_url = r.url or active_url
        except Exception as e:
            fallback_url = None
            if "sxyprn.net" in url:
                fallback_url = url.replace("sxyprn.net", "sxyprn.com")
            elif "sxyprn.com" in url:
                fallback_url = url.replace("sxyprn.com", "sxyprn.net")
            if fallback_url:
                try:
                    r = session.get(fallback_url, timeout=15)
                    response = r.text
                    active_url = r.url or fallback_url
                except Exception:
                    pass
            if response is None:
                self.notify_error(f"Failed to load page: {e}")
                xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
                return

        parsed_active = urllib.parse.urlsplit(active_url)
        active_origin = f"{parsed_active.scheme or 'https'}://{parsed_active.netloc or 'sxyprn.net'}"

        pid_m = re.search(r"pid:'([^']+)'", response)
        ut_m = re.search(r"ut:'([^']+)'", response)
        cipid_m = re.search(r"cipid:'([^']+)'", response)

        if pid_m and ut_m and cipid_m:
            try:
                post_url = f"{active_origin}/php/cjs.php"
                params = {
                    'pid': pid_m.group(1),
                    'ut': ut_m.group(1),
                    'cipid': cipid_m.group(1)
                }
                headers = {
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": active_url,
                    "Origin": active_origin,
                }
                session.post(post_url, data=params, headers=headers, timeout=5)
            except Exception as e:
                xbmc.log(f"[SxyPrn] CJS Post failed: {e}", xbmc.LOGWARNING)

        short_direct_fallback = None
        for cand_url in self._decode_vnfo_candidates(response, active_url):
            ok, clen = self._probe_direct_video(session, cand_url, active_origin + "/")
            if ok and clen >= 2_000_000:
                xbmc.log(f"[SxyPrn] Playing direct video ({clen} B): {cand_url[:100]}...", xbmc.LOGINFO)
                self._play_direct_proxy(cand_url, active_url, session)
                return
            if ok and short_direct_fallback is None:
                short_direct_fallback = cand_url

        external_links = self._extract_external_links(response)
        if external_links:
            xbmc.log(f"[SxyPrn] Trying {len(external_links)} external hoster link(s)", xbmc.LOGINFO)
            stream_url, stream_headers, host_url = resolver.resolve_first_working(
                external_links,
                referer=active_url,
                headers={"User-Agent": session.headers["User-Agent"], "Referer": active_url},
                addon=self.addon,
                only_known=True,
            )
            if stream_url:
                xbmc.log(f"[SxyPrn] Resolved external mirror ({host_url}): {stream_url[:100]}...", xbmc.LOGINFO)
                lowered = stream_url.lower().split("?", 1)[0]
                is_hls = ".m3u8" in lowered or "/hls" in lowered or lowered.endswith("master.txt")
                play_url = stream_url
                if is_hls and not xbmc.getCondVisibility("System.Platform.Android"):
                    from resources.lib.proxy_utils import HlsProxyController, PlaybackGuard

                    controller = HlsProxyController(
                        play_url, headers=stream_headers or {}, session=session, force_local=True
                    )
                    play_url = controller.start()
                    PlaybackGuard(xbmc.Player(), xbmc.Monitor(), play_url, controller).start()
                elif stream_headers and "|" not in play_url:
                    play_url += "|" + urllib.parse.urlencode(stream_headers)

                item = xbmcgui.ListItem(path=play_url)
                item.setProperty("IsPlayable", "true")
                if is_hls:
                    item.setMimeType("application/vnd.apple.mpegurl")
                    if xbmc.getCondVisibility("System.Platform.Android"):
                        item.setProperty("inputstream", "inputstream.adaptive")
                        item.setProperty("inputstream.adaptive.manifest_type", "hls")
                        encoded_headers = urllib.parse.urlencode(stream_headers or {})
                        item.setProperty("inputstream.adaptive.manifest_headers", encoded_headers)
                        item.setProperty("inputstream.adaptive.stream_headers", encoded_headers)
                    elif xbmc.getCondVisibility("System.HasAddon(inputstream.adaptive)"):
                        item.setProperty("inputstream", "inputstream.adaptive")
                        item.setProperty("inputstream.adaptive.manifest_type", "hls")
                else:
                    item.setMimeType("video/mp4")
                item.setContentLookup(False)
                xbmcplugin.setResolvedUrl(self.addon_handle, True, item)
                return

        if short_direct_fallback:
            xbmc.log(f"[SxyPrn] Falling back to short direct clip: {short_direct_fallback[:100]}...", xbmc.LOGWARNING)
            self._play_direct_proxy(short_direct_fallback, active_url, session)
            return

        self.notify_error("No playable video source found")
        xbmcplugin.setResolvedUrl(self.addon_handle, False, xbmcgui.ListItem())
