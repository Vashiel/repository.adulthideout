import contextlib
import hashlib
import http.client
import importlib
import inspect
import json
import os
import platform
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs


try:
    # The plugin modules run inside this script, so their bare Addon() would give this script's
    # settings (resolvers then count as switched off). Only callers from AdultHideout's own files
    # get AdultHideout; Tactile runs all add-ons in one process, so everyone else is untouched.
    if not getattr(xbmcaddon.Addon, "_kvat_wrapped", False):
        _orig_xbmcaddon_Addon = xbmcaddon.Addon

        def _safe_xbmcaddon_Addon(*args, **kwargs):
            if not args and not kwargs:
                caller = sys._getframe(1).f_code.co_filename.replace("\\", "/")
                if "/plugin.video.adulthideout/" in caller:
                    return _orig_xbmcaddon_Addon("plugin.video.adulthideout")
            return _orig_xbmcaddon_Addon(*args, **kwargs)
        _safe_xbmcaddon_Addon._kvat_wrapped = True
        xbmcaddon.Addon = _safe_xbmcaddon_Addon
except Exception:
    pass

ADDON_ID = "script.adulthideout.kvat"
TARGET_ADDON_ID = "plugin.video.adulthideout"
THUMB_SAMPLE_POSITIONS = (0, 8, 4, 2, 6, 1, 3, 5, 7)
THUMB_MIN_SAMPLES = 5
THUMB_SAMPLE_BUDGET = 6.0
THUMB_READ_LIMIT = 8193

try:
    _target_obj = xbmcaddon.Addon(TARGET_ADDON_ID)
    _target_path = xbmcvfs.translatePath(_target_obj.getAddonInfo("path"))
    if _target_path and _target_path not in sys.path:
        sys.path.insert(0, _target_path)
    _target_lib = os.path.join(_target_path, "resources", "lib")
    if _target_lib and _target_lib not in sys.path:
        sys.path.insert(0, _target_lib)
    _target_res = os.path.join(_target_path, "resources")
    import resources
    if hasattr(resources, "__path__") and _target_res not in resources.__path__:
        resources.__path__.append(_target_res)
    import resources.lib
    if hasattr(resources.lib, "__path__") and _target_lib not in resources.lib.__path__:
        resources.lib.__path__.append(_target_lib)
    import resources.lib.view_utils
    import resources.lib.base_website
    import resources.lib.kvs_tube
except Exception:
    pass

REPORT_SCHEMA_VERSION = 2

# External outages are reported separately and never sent into the repair loop.
KNOWN_EXTERNAL_ISSUES = {}

ADDON = xbmcaddon.Addon(ADDON_ID)
PROFILE_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
REPORTS_PATH = os.path.join(PROFILE_PATH, "reports")
JOBS_PATH = os.path.join(PROFILE_PATH, "jobs")

COLOR_TAG_RE = re.compile(r"\[/?COLOR(?:\s+[^\]]+)?\]", re.IGNORECASE)
STYLE_TAG_RE = re.compile(r"\[/?(?:B|I|LIGHT|UPPERCASE|LOWERCASE)\]", re.IGNORECASE)
URL_RE = re.compile(r"https?://([^/\s|]+)(?:[^\s]*)?", re.IGNORECASE)
RELATIVE_REQUEST_URL_RE = re.compile(r"(\burl:[ \t]*)/[^\s'\"]+", re.IGNORECASE)
SECRET_RE = re.compile(
    r"(?i)\b(authorization|cookie|token|signature|sig|key|password)\s*[:=]\s*([^&,;\s]+)"
)


_SITE_BUDGET = threading.local()


def _bounded_dns(lookup):
    def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        args = (host, port, family, type, proto, flags)
        stop = getattr(_SITE_BUDGET, "stop", None)
        if stop is None:
            return lookup(*args)
        _check_budget()
        key = (str(host or "").lower(), port, family, type, proto, flags)
        # Reuse only successful lookups within this one site's image sample.
        cache = getattr(_SITE_BUDGET, "image_dns", None)
        if cache is not None and key in cache:
            return cache[key]
        start = time.monotonic()
        try:
            result = lookup(*args)
        except socket.gaierror as exc:
            if exc.errno not in (11001, 11002):
                raise
            # The socket timeout does not include DNS. Never repeat a slow OS lookup.
            now = time.monotonic()
            deadline = min(_SITE_BUDGET.deadline, getattr(_SITE_BUDGET, "image_deadline", float("inf")))
            if now - start >= 0.5 or now + 0.15 >= deadline or stop.wait(0.15):
                raise
            result = lookup(*args)
        if cache is not None and result:
            cache[key] = result
        return result

    return getaddrinfo


if os.name == "nt" and not getattr(socket, "_ah_diagnostics_retry", False):
    socket.getaddrinfo = _bounded_dns(socket.getaddrinfo)
    socket._ah_diagnostics_retry = True


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_directories():
    for path in (PROFILE_PATH, REPORTS_PATH, JOBS_PATH):
        if not xbmcvfs.exists(path):
            xbmcvfs.mkdirs(path)


def log(message, level=xbmc.LOGINFO):
    xbmc.log("[AdultHideout Diagnostics] {}".format(message), level)


def clean_label(value):
    value = COLOR_TAG_RE.sub("", str(value or ""))
    return STYLE_TAG_RE.sub("", value).strip()


def website_label(site):
    overrides = {
        "giantessporn": "Giantess Porn",
        "tickleporn": "Tickle Porn",
        "85po": "85po",
        "whereismyporn": "MoneyPornVideo",
    }
    return overrides.get(site, site.replace("_", " ").replace("-", " ").title())


def get_target_addon():
    return xbmcaddon.Addon(TARGET_ADDON_ID)


def stop_target_plugin():
    try:
        addon_path = xbmcvfs.translatePath(get_target_addon().getAddonInfo("path"))
        xbmc.executebuiltin(
            'StopScript("{}")'.format(os.path.join(addon_path, "default.py"))
        )
    except Exception:
        pass


def list_websites():
    target = get_target_addon()
    addon_path = xbmcvfs.translatePath(target.getAddonInfo("path"))
    websites_path = os.path.join(addon_path, "resources", "websites")
    directories, files = xbmcvfs.listdir(websites_path)
    del directories
    sites = sorted(
        filename[:-3]
        for filename in files
        if filename.endswith(".py") and filename != "__init__.py"
    )
    return [{"id": site, "label": website_label(site)} for site in sites]


def website_url(site):
    query = urllib.parse.urlencode({
        "mode": "2",
        "website": site,
        "url": "BOOTSTRAP",
    })
    return "plugin://{}/?{}".format(TARGET_ADDON_ID, query)


def execute_jsonrpc(method, params=None):
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params or {},
    }
    response = json.loads(xbmc.executeJSONRPC(json.dumps(payload)))
    if "error" in response:
        error = response.get("error") or {}
        raise RuntimeError("JSON-RPC {}: {}".format(
            error.get("code", "error"),
            error.get("message", "unknown error"),
        ))
    return response.get("result") or {}


# Same routing as plugin default.py, so the module lists exactly what the user would see.
_DIRECTORY_HANDLERS = {
    "2": ("process_content",),
    "3": ("process_categories", "process_content"),
    "8": ("process_categories",),
    "9": ("process_pornstars", "process_actresses_list"),
    "10": ("process_channels",),
    "11": ("process_collections",),
}
_INTERNAL_BOOTSTRAP = ("drtuber", "cumlouder", "pornhat")


# Kept on xbmcplugin, not here: Tactile loads this file anew on every run, while the routing
# installed by the first run stays in the process and must see the hooks of later runs.
_HOOKS = xbmcplugin.__dict__.setdefault("_kvat_hooks", threading.local())
_HOOK_LOCK = xbmcplugin.__dict__.setdefault("_kvat_hook_lock", threading.Lock())


def _install_routing():
    """Routes xbmcplugin calls and PlaybackGuard.join to the hooks of the calling thread.

    Sites are tested in parallel, and in Tactile the add-on runs in this same process, so a
    global swap would hand one site's items to another or swallow a real listing. Threads
    without hooks reach the original functions.
    """
    with _HOOK_LOCK:
        if xbmcplugin.__dict__.get("_kvat_routed"):
            return
        targets = [(xbmcplugin, name, name) for name in
                   ("addDirectoryItem", "endOfDirectory", "setResolvedUrl", "setContent")
                   if hasattr(xbmcplugin, name)]
        try:
            from resources.lib import proxy_utils
            targets.append((proxy_utils.PlaybackGuard, "join", "PlaybackGuardJoin"))
        except Exception:
            pass
        for owner, attr, key in targets:
            original = getattr(owner, attr)

            def routed(*args, _original=original, _key=key, **kwargs):
                hook = (getattr(_HOOKS, "active", None) or {}).get(_key)
                return (hook or _original)(*args, **kwargs)

            setattr(owner, attr, routed)
        xbmcplugin._kvat_routed = True


@contextlib.contextmanager
def thread_hooks(**hooks):
    _install_routing()
    previous = getattr(_HOOKS, "active", None)
    _HOOKS.active = dict(previous or {}, **hooks)
    try:
        yield
    finally:
        _HOOKS.active = previous


def list_module_directory(url):
    """Runs the site module in this process and returns its items in Files.GetDirectory form.

    Works in Kodi and in Tactile (whose JSON-RPC has no Files.GetDirectory). None if the
    plugin URL is not a module listing.
    """
    query = urllib.parse.urlsplit(str(url)).query
    params = dict(urllib.parse.parse_qsl(query))
    site = (params.get("website") or "").replace("-", "_")
    inst = load_website_instance(site) if site else None
    handler = None
    for name in _DIRECTORY_HANDLERS.get(params.get("mode", ""), ()):
        if inst is not None and callable(getattr(inst, name, None)):
            handler = getattr(inst, name)
            break
    if handler is None:
        return None
    target = params.get("url") or ""
    if target == "BOOTSTRAP" and site not in _INTERNAL_BOOTSTRAP:
        if hasattr(inst, "get_start_url_and_label"):
            target = inst.get_start_url_and_label()[0]
        else:
            target = inst.base_url

    def run():
        if (params.get("page") or params.get("mode") == "2") and "page" in inspect.signature(handler).parameters:
            handler(target, page=int(params.get("page") or 1))
        else:
            handler(target)

    return _capture_items(run)


def _capture_items(run):
    """The items a site module adds while run() is working; [] if it reports a failed listing."""
    items = []

    successful = True

    def finish(handle=None, succeeded=True, *args, **kwargs):
        nonlocal successful
        successful = successful and bool(succeeded)

    def capture(handle=None, url="", listitem=None, isFolder=False, *args, **kwargs):
        item_query = urllib.parse.urlsplit(str(url)).query
        values = dict(urllib.parse.parse_qsl(item_query))
        label = thumb = ""
        try:
            label = listitem.getLabel()
            thumb = listitem.getArt("thumb")
        except Exception:
            thumb = values.get("thumbnail", "")
        items.append({
            "file": "plugin://{}/?{}".format(TARGET_ADDON_ID, item_query) if item_query else str(url),
            "filetype": "directory" if isFolder else "file",
            "label": label or values.get("name", ""),
            "thumbnail": thumb or values.get("thumbnail", ""),
        })
        return True

    with thread_hooks(addDirectoryItem=capture, endOfDirectory=finish, setContent=lambda *a, **k: None):
        run()
    return items if successful else []


class _SiteExpired(TimeoutError):
    pass


def _check_budget():
    # A running Kodi RPC cannot be interrupted. Do not start another request
    # when the worker has already reported this site as timed out.
    deadline = getattr(_SITE_BUDGET, "deadline", None)
    if deadline is not None and (time.monotonic() >= deadline or _SITE_BUDGET.stop.is_set()):
        raise _SiteExpired("website test exceeded {} seconds".format(SITE_TIMEOUT))


def get_directory(url):
    _check_budget()
    # Kodi must launch the add-on normally so its routing and initialization run.
    # Tactile has no Files.GetDirectory support.
    if "tactile" in xbmc.getInfoLabel("System.BuildVersion").lower():
        items = list_module_directory(url)
        if items is not None:
            return items
    params = {
        "directory": url,
        "media": "video",
        "properties": ["thumbnail"],
    }
    result = execute_jsonrpc("Files.GetDirectory", params)
    return result.get("files") or []


def is_video_item(item):
    path = str(item.get("file") or "")
    if item.get("filetype") == "directory":
        return False
    if path.startswith("plugin://"):
        query = urllib.parse.urlsplit(path).query
        mode = dict(urllib.parse.parse_qsl(query)).get("mode")
        return mode == "4"
    if item.get("filetype") == "file":
        return True
    lowered = path.lower().split("|", 1)[0]
    return lowered.endswith((".mp4", ".m3u8", ".mpd", ".mkv", ".webm"))


def is_folder_item(item):
    return item.get("filetype") == "directory"


def useful_child_folders(items):
    skipped_modes = {"5", "6", "20", "21", "30", "31", "32", "40"}
    skipped_labels = ("search", "next", "reload", "download", "vault")
    candidates = []
    for item in items:
        if not is_folder_item(item):
            continue
        label = clean_label(item.get("label")).lower()
        if any(word in label for word in skipped_labels):
            continue
        path = str(item.get("file") or "")
        mode = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(path).query)).get("mode")
        if mode in skipped_modes:
            continue
        priority = 50
        if any(word in label for word in ("latest", "recent", "new", "videos", "home")):
            priority = 0
        elif any(word in label for word in ("popular", "viewed", "rated", "featured")):
            priority = 10
        elif any(word in label for word in ("category", "tag", "model", "pornstar")):
            priority = 40
        candidates.append((priority, label, item))
    candidates.sort(key=lambda entry: (entry[0], entry[1]))
    return [entry[2] for entry in candidates]


def next_page_url(items):
    """Address behind the Next button; ">>" counts only when no label says next ("All Tags >>")."""
    folders = [(clean_label(item.get("label")).lower(), str(item.get("file") or "")) for item in items if is_folder_item(item)]
    return next((path for word in ("next", ">>") for label, path in folders if word in label), "")


def video_page(path):
    """The page a video item leads to, without the title and picture in its plugin address."""
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(path).query)).get("url") or path


def listed_entries(items, albums=False):
    """What a page offers: its videos, or its folders on sites that list albums or series."""
    videos = [item for item in items if is_video_item(item)]
    return videos or (useful_child_folders(items) if albums else [])


def entry_pages(items):
    return {video_page(str(item.get("file") or "")) for item in items}


def thumbnail_from_item(item):
    return str(item.get("thumbnail") or "")


def unwrap_image_url(url):
    value = str(url or "")
    if value.startswith("image://"):
        value = value[len("image://"):]
        if value.endswith("/"):
            value = value[:-1]
        value = urllib.parse.unquote(value)
    return value


# Kodi's curl offers ALPN; Python's default context does not, and Jetpack's image CDN
# (i0-i3.wp.com) answers a handshake without it with 404 (watchpornx artwork, 12/2026).
_THUMB_TLS = ssl.create_default_context()
_THUMB_TLS.set_alpn_protocols(["http/1.1"])


def _kodi_user_agent():
    try:
        agent = xbmc.getUserAgent()
    except Exception:
        agent = ""
    return agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def probe_thumbnail(url, timeout=3.0):
    if not url:
        return {"status": "missing"}
    source = unwrap_image_url(url)
    request_source, separator, encoded_headers = source.partition("|")
    supplied_headers = dict(urllib.parse.parse_qsl(encoded_headers)) if separator else {}
    handle = None
    complete = True
    try:
        if request_source.startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(request_source)
            headers = {
                # Kodi loads artwork with its own User-Agent; some hosts (fastpic) answer
                # Python's default "Python-urllib" with an HTML 404 although Kodi gets the image.
                "User-Agent": _kodi_user_agent(),
                "Referer": "{}://{}/".format(parsed.scheme, parsed.netloc),
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Accept-Encoding": "identity",
            }
            headers.update(supplied_headers)
            # Use the image URL directly, with a timeout and no page resolver or retries.
            try:
                from resources.lib.core_transport import bypass
            except ImportError:
                bypass = contextlib.nullcontext
            with bypass():
                request = urllib.request.Request(request_source, headers=headers)
                with urllib.request.urlopen(request, timeout=timeout, context=_THUMB_TLS) as response:
                    data = response.read(THUMB_READ_LIMIT)
                    complete = getattr(response, "status", 200) != 206
        else:
            handle = xbmcvfs.File(source)
            data = handle.readBytes(THUMB_READ_LIMIT)
        if not data:
            return {"status": "failed", "error": "empty response"}
        if isinstance(data, str):
            data = data.encode("latin-1", "ignore")
        prefix = bytes(data[:32]).lstrip().lower()
        if prefix.startswith((b"<html", b"<!doctype", b"<script")):
            return {"status": "failed", "error": "HTML returned instead of image data"}
        raw = bytes(data[:32])
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            if (len(raw) < 20 or raw[12:16] not in (b"VP8 ", b"VP8L", b"VP8X")
                    or (complete and len(data) < THUMB_READ_LIMIT and
                        int.from_bytes(raw[4:8], "little") + 8 > len(data))):
                return {"status": "failed", "error": "invalid or incomplete WebP response"}
        if not (raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM"))
                or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
                or (raw[4:8] == b"ftyp" and any(b in raw for b in (b"avif", b"avis", b"heic", b"mif1")))):
            return {"status": "failed", "error": "response is not a recognized image"}
        result = {"status": "loaded", "bytes_checked": len(data)}
        # Compare complete small images only; large images can share the same prefix.
        if complete and len(data) < THUMB_READ_LIMIT:
            result["fingerprint"] = hashlib.sha256(data).hexdigest()
        return result
    except Exception as exc:
        cause = getattr(exc, "reason", exc)
        if isinstance(cause, socket.gaierror):
            problem = "dns"
        elif isinstance(cause, (TimeoutError, socket.timeout)):
            problem = "timeout"
        elif isinstance(exc, urllib.error.HTTPError):
            problem = "http_{}".format(exc.code)
        else:
            problem = "transport"
        return {"status": "failed", "error": sanitize_text(exc), "problem": problem}
    finally:
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass


def inspect_listing(site, verify_thumbnail=True, deep=False, icon="", quick=False, in_worker=False):
    started = time.monotonic()
    url = website_url(site)
    if in_worker:
        root_items = list_module_directory(url) or []
        route = "worker"
    else:
        root_items = get_directory(url)
        route = "module" if "tactile" in xbmc.getInfoLabel("System.BuildVersion").lower() else "kodi"
    _check_budget()
    videos = [item for item in root_items if is_video_item(item)]
    followed_folders = 0
    folder_errors = []
    more_folders = False

    if not videos and deep:
        queue = [(folder, 1) for folder in useful_child_folders(root_items)]
        visited = set()
        while queue and followed_folders < (2 if quick else 8) and not videos:
            folder, depth = queue.pop(0)
            folder_url = str(folder.get("file") or "")
            if not folder_url or folder_url in visited:
                continue
            visited.add(folder_url)
            followed_folders += 1
            try:
                _check_budget()
                if in_worker:
                    # Never start a native plugin interpreter during screening. Unknown
                    # folder actions and different add-ons belong in the Kodi pass.
                    child = urllib.parse.urlsplit(folder_url)
                    params = dict(urllib.parse.parse_qsl(child.query))
                    if (child.scheme != "plugin" or child.netloc != TARGET_ADDON_ID
                            or params.get("website", "").replace("-", "_") != site
                            or params.get("mode") not in ("2", "8")):
                        break
                    child_items = list_module_directory(folder_url)
                    if child_items is None:
                        break
                else:
                    child_items = get_directory(folder_url)
            except _SiteExpired:
                raise
            except Exception as exc:
                log("{} child listing failed: {}".format(site, sanitize_text(exc)), xbmc.LOGWARNING)
                folder_errors.append(sanitize_text(exc))
                continue
            videos.extend(item for item in child_items if is_video_item(item))
            if not videos and depth < 2:
                queue.extend((child, depth + 1) for child in useful_child_folders(child_items))
        more_folders = any(item.get("file") not in visited for item, _ in queue)

    _check_budget()
    folders = [item for item in root_items if is_folder_item(item)]
    thumbs = [thumbnail_from_item(item) for item in videos]
    listed = time.monotonic()
    thumbnail = check_thumbnails(thumbs, icon=icon, verify=verify_thumbnail, quick=quick)

    status = "PASS"
    messages = []
    if not root_items:
        status = "FAILED"
        messages.append("website returned no directory items")
    elif not videos and quick and more_folders:
        status = "WARNING"
        messages.append("no videos in sampled folders; detailed check needed")
    elif not videos:
        status = "FAILED" if deep else "WARNING"
        messages.append(
            "no playable video found after inspecting useful folders"
            if deep else "no playable video found in the inspected listing"
        )
    if videos and thumbnail["check"]["status"] == "WARNING":
        if status == "PASS":
            status = "WARNING"
        messages.append(thumbnail["check"]["detail"])

    return {
        "status": status,
        "route": route,
        "directory_seconds": round(listed - started, 2),
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "items": len(root_items),
        "folders": len(folders),
        "videos": len(videos),
        "followed_folders": followed_folders,
        "folder_errors": folder_errors[:3],
        "thumbnail": thumbnail,
        "messages": messages,
        "playback_urls": [str(item.get("file") or "") for item in videos],
        "next_url": next_page_url(root_items),
        "start_entries": listed_entries(root_items, albums=True),
        "buttons": [
            (clean_label(item.get("label")), query.get("mode", ""), query.get("url", ""))
            for item in root_items if is_folder_item(item)
            for query in [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(str(item.get("file") or "")).query))]
        ],
    }


def wait(monitor, seconds):
    return monitor.waitForAbort(seconds)


def inspect_playback(url, start_timeout=15, seek_enabled=True):
    result = {
        "status": "FAILED",
        "started": False,
        "seek_tested": False,
        "seek_succeeded": False,
        "messages": [],
    }
    if not url:
        result["messages"].append("no playable item was available")
        return result

    player = xbmc.Player()
    monitor = xbmc.Monitor()
    if player.isPlaying():
        try:
            xbmc.executebuiltin("PlayerControl(Stop)")
            wait(monitor, 1.0)
        except Exception:
            pass
        if player.isPlaying():
            result["messages"].append("previous diagnostic playback could not be stopped")
            result["status"] = "WARNING"
            return result

    started_at = time.time()
    playback_requested = False
    try:
        playback_requested = True
        execute_jsonrpc("Player.Open", {"item": {"file": url}})
        while time.time() - started_at < start_timeout:
            if monitor.abortRequested():
                result["messages"].append("Kodi is shutting down")
                return result
            if player.isPlayingVideo():
                result["started"] = True
                break
            wait(monitor, 0.25)

        result["startup_seconds"] = round(time.time() - started_at, 2)
        if not result["started"]:
            result["messages"].append("video did not start before the timeout")
            return result

        total = 0
        before = 0
        duration_deadline = time.time() + 6.0
        while time.time() < duration_deadline and player.isPlayingVideo():
            try:
                total = float(player.getTotalTime() or 0)
                before = float(player.getTime() or 0)
            except Exception:
                total = 0
                before = 0
            if total > 0:
                break
            wait(monitor, 0.5)
        result["duration_seconds"] = round(total, 2)
        result["status"] = "PASS" if total > 0 else "WARNING"
        if seek_enabled and total <= 0:
            result["messages"].append("video started but duration and seeking were unavailable")

        if seek_enabled and total >= 30:
            result["seek_tested"] = True
            target = min(total * 0.5, total - 10)
            player.seekTime(target)
            wait(monitor, 3.0)
            try:
                after = float(player.getTime() or 0)
            except Exception:
                after = 0
            result["seek_succeeded"] = player.isPlayingVideo() and after > before + 3
            if not result["seek_succeeded"]:
                result["status"] = "WARNING"
                result["messages"].append("video started but the seek check did not advance")
        return result
    except Exception as exc:
        result["messages"].append(sanitize_text(exc))
        return result
    finally:
        if playback_requested:
            try:
                xbmc.executebuiltin("PlayerControl(Stop)")
                for _ in range(10):
                    if not player.isPlaying():
                        break
                    wait(monitor, 0.25)
            except Exception:
                pass
            stop_target_plugin()
            wait(monitor, 0.5)


def inspect_playback_candidates(urls, max_attempts=3, seek_enabled=True):
    attempts = []
    for index, url in enumerate(list(urls or [])[:max_attempts]):
        attempt = inspect_playback(url, seek_enabled=seek_enabled)
        attempt["attempt"] = index + 1
        attempts.append(attempt)
        if attempt.get("status") == "PASS":
            return {
                "status": "PASS" if index == 0 else "WARNING",
                "working_attempt": index + 1,
                "attempts": attempts,
                "messages": [] if index == 0 else [
                    "playback required fallback to video attempt {}".format(index + 1)
                ],
            }
    if any(attempt.get("started") for attempt in attempts):
        return {
            "status": "WARNING",
            "working_attempt": None,
            "attempts": attempts,
            "messages": ["video playback started, but seeking could not be verified"],
        }
    return {
        "status": "FAILED",
        "working_attempt": None,
        "attempts": attempts,
        "messages": [
            "none of the tested videos started and sought successfully"
            if seek_enabled else "none of the tested videos started successfully"
        ],
    }


CORE_API_URL = "http://127.0.0.1:8191"
_BASE_URL_CACHE = {}


def core_health():
    """Report the running engine, not the version printed on the service add-on."""
    endpoint = urllib.parse.urlsplit(CORE_API_URL)
    conn = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=1.5)
    try:
        conn.request("GET", "/health")
        with conn.getresponse() as response:
            if response.status != 200:
                return {"status": "unavailable"}
            data = json.loads(response.read(4096))
        if isinstance(data, dict) and data.get("msg") == "AdultHideout Core is ready":
            version = str(data.get("version") or "")
            if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][\w.-]+)?", version):
                return {"status": "ready", "version": version}
        return {"status": "invalid"}
    except (OSError, http.client.HTTPException):
        return {"status": "unavailable"}
    except ValueError:
        return {"status": "invalid"}
    finally:
        conn.close()


_BASE_URL_PATTERNS = [
    re.compile(r'base_url\s*=\s*["\'](https?://[^"\']+)["\']', re.IGNORECASE),
    re.compile(r'["\']base_url["\']\s*:\s*["\'](https?://[^"\']+)["\']', re.IGNORECASE),
    re.compile(r'BASE_URL_STR\s*=\s*["\'](https?://[^"\']+)["\']', re.IGNORECASE),
    re.compile(r'BASE_URL\s*=\s*["\'](https?://[^"\']+)["\']', re.IGNORECASE),
    re.compile(r'DEFAULT_BASE_URL\s*=\s*["\'](https?://[^"\']+)["\']', re.IGNORECASE),
    re.compile(r'self\.base_url\s*=\s*["\'](https?://[^"\']+)["\']', re.IGNORECASE),
    re.compile(r'base_url\s*=\s*kwargs\.get\(["\']base_url["\'],\s*["\'](https?://[^"\']+)["\']\)', re.IGNORECASE),
    re.compile(r'super\([^)]*\)\.__init__\([^)]*?["\'](https?://[^"\']+)["\']', re.DOTALL),
    re.compile(r'["\'](https?://(?:www\.)?[a-zA-Z0-9-]+\.[a-z]{2,}(?::\d+)?)["\']'),
]
_SITE_URL_OVERRIDES = {
    "txxx": "https://txxx.com",
    "vxxx": "https://vxxx.com",
}


def get_website_base_url(site):
    if site in _SITE_URL_OVERRIDES:
        return _SITE_URL_OVERRIDES[site]
    if site in _BASE_URL_CACHE:
        return _BASE_URL_CACHE[site]
    try:
        target = get_target_addon()
        addon_path = xbmcvfs.translatePath(target.getAddonInfo("path"))
        site_py = os.path.join(addon_path, "resources", "websites", "{}.py".format(site))
        if os.path.exists(site_py):
            with open(site_py, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
                for pattern in _BASE_URL_PATTERNS:
                    match = pattern.search(content)
                    if match:
                        raw = match.group(1).rstrip("/")
                        parsed = urllib.parse.urlsplit(raw)
                        if parsed.scheme and parsed.netloc:
                            base_url = "{}://{}".format(parsed.scheme, parsed.netloc)
                            _BASE_URL_CACHE[site] = base_url
                            return base_url
    except Exception:
        pass
    return None


def module_start_url(site):
    """The page the module opens first (e.g. missav's /en/ section), else the site root."""
    inst = load_website_instance(site)
    try:
        if inst is not None and site not in _INTERNAL_BOOTSTRAP:
            start = str(inst.get_start_url_and_label()[0] or "")
            if start.startswith(("http://", "https://")):  # not module tokens like "listing:..."
                return start
    except Exception:
        pass
    return get_website_base_url(site)


def run_core_diagnostic(site, mode="quick", url=None):
    base_url = url or get_website_base_url(site)
    if not base_url:
        return None
    try:
        query = urllib.parse.urlencode({
            "url": base_url,
            "id": site,
            "timeout": "8000",
        })
        diag_url = "{}/diagnose?{}".format(CORE_API_URL, query)
        req = urllib.request.Request(diag_url)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=10) as resp:
            if resp.status == 200:
                return core_diagnostic_result(site, json.loads(resp.read().decode("utf-8")), mode)
    except Exception:
        pass
    return None


def core_diagnostic_result(site, data, mode):
    """A report entry from one site's Core /diagnose answer."""
    verdict = data.get("verdict", "PASS")
    items = data.get("items_found", 0)
    messages = data.get("messages") or []
    elapsed_sec = round(float(data.get("elapsed_ms", 0)) / 1000.0, 2)
    res = {
        "site": site,
        "label": website_label(site),
        "status": verdict,
        "started_at": now_iso(),
        "finished_at": now_iso(),
        "elapsed_seconds": elapsed_sec,
        "mode": mode,
        "core_accelerated": True,
        "listing": {
            "status": verdict,
            "elapsed_seconds": elapsed_sec,
            "items": items,
            "folders": 0,
            "videos": items,
            "followed_folders": 0,
            "folder_errors": [],
            "thumbnail": {
                "status": data.get("thumbnail_status", "missing"),
                "sample": data.get("sample_thumbnail"),
            },
            "messages": messages,
        },
        "dns_ok": data.get("dns_ok", True),
        "tls_ok": data.get("tls_ok", True),
        "http_status": data.get("http_status"),
        "challenge_detected": data.get("challenge_detected", False),
        "challenge_solved": data.get("challenge_solved", False),
        "core_page": {key: data.get(key) for key in ("final_url", "html_lang", "content_language")},
    }
    if messages:
        res["advisories"] = messages
        if verdict in ("FAILED", "WARNING"):
            res["error"] = "; ".join(messages)
    return res


def run_core_batch(sites, mode="quick", concurrency=20, timeout_ms=10000):
    """Express check of many sites in one Core request. {site: result}; {} without the Core."""
    items = []
    for site in sites:
        if site in KNOWN_EXTERNAL_ISSUES:
            continue
        url = get_website_base_url(site)
        if url:
            items.append({"id": site, "url": url})
    if not items:
        return {}
    payload = json.dumps({"concurrency": concurrency, "timeout_ms": timeout_ms, "sites": items}).encode("utf-8")
    req = urllib.request.Request(
        "{}/diagnose".format(CORE_API_URL), data=payload, headers={"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        # The Core checks every site within its own timeout, `concurrency` at a time.
        budget = 30 + (len(items) // max(concurrency, 1) + 1) * (timeout_ms / 1000.0) * 2
        with opener.open(req, timeout=budget) as resp:
            if resp.status != 200:
                return {}
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        log("Core batch diagnostic unavailable: {}".format(sanitize_text(exc)), xbmc.LOGWARNING)
        return {}
    return {
        entry["id"]: core_diagnostic_result(entry["id"], entry, mode)
        for entry in (data.get("results") or [])
        if entry.get("id")
    }


# 32 parallel tests overloaded a phone, so fast sites timed out. On an 8-core PC 32 took as
# long as 16: every site got twice as slow, so the count is not the limit.
PARALLEL_SITES = 16
EXPRESS_WORKERS = 8
CONFIRM_WORKERS = 2
SITE_TIMEOUT = 90


def run_parallel(sites, mode, progress_callback=None, cancelled_callback=None, collected=None, workers=None,
                 core_ready=True, screening_callback=None):
    """Tests sites in threads; a site still running after SITE_TIMEOUT is reported as TIMEOUT.

    Returns (results in the order of `sites`, cancelled). Quick checks use the actual module
    listings, as the Core does not see the artwork supplied to Kodi. `collected`, if given,
    receives each result as soon as it is in, for progress files.
    """
    sites = list(dict.fromkeys(sites))
    # A Kodi plugin invocation creates a separate Python interpreter for each directory.
    # Only the multi-site Express screen shares imports across installed site modules.
    fast = (mode == "quick" and len(sites) > 1 and core_ready
            and "tactile" not in xbmc.getInfoLabel("System.BuildVersion").lower()
            and _core_transport() is not None)
    if fast:
        _install_routing()
    results = {}
    verify = {}

    def keep(site, result):
        if site in verify:
            result.update(verify[site])
        results[site] = result
        if collected is not None:
            collected.append(result)

    def screen(site, result):
        if result["status"] in ("PASS", "IGNORED", "TIMEOUT"):
            keep(site, result)
        else:
            listing = result.get("listing") or {}
            thumb = listing.get("thumbnail") or {}
            reason = "listing"
            if listing.get("videos"):
                reason = "artwork" if thumb.get("placeholders") else thumb.get("problem", "image_probe")
            verify[site] = {
                "screening_status": result["status"],
                "screening_seconds": result.get("elapsed_seconds", 0),
                "screening_reason": reason,
            }

    def progress(current):
        if progress_callback:
            progress_callback(len(results), current)

    def screening_progress(current):
        if screening_callback:
            screening_callback(len(results) + len(verify), current)
        else:
            progress(current)

    limit = min(workers or PARALLEL_SITES, PARALLEL_SITES) if mode != "full" else 1
    if fast:
        # Don't start plugin interpreters while the worker is importing and running
        # site modules. Native directory calls can hold Kodi locks until shutdown.
        cancelled = _run_pool(sites, mode, core_ready, True, min(limit, EXPRESS_WORKERS),
                              screen, screening_progress, cancelled_callback)
        sites_to_check = [site for site in sites if site in verify]
        # Give slow sites a head start, without changing the report's order.
        sites_to_check.sort(key=lambda s: verify[s]["screening_seconds"], reverse=True)
        limit = min(limit, CONFIRM_WORKERS)
    else:
        cancelled = False
        sites_to_check = sites
    if sites_to_check and not cancelled:
        cancelled = _run_pool(sites_to_check, mode, core_ready, False, limit,
                              keep, progress, cancelled_callback)
    return [results[site] for site in sites if site in results], cancelled


def _run_pool(sites, mode, core_ready, fast, limit, keep, progress, cancelled_callback):
    import concurrent.futures

    started = {}
    stop = threading.Event()

    def test(site):
        started[site] = time.monotonic()
        _SITE_BUDGET.deadline = started[site] + SITE_TIMEOUT
        _SITE_BUDGET.stop = stop
        try:
            _check_budget()
            return run_site_test(site, mode=mode, core_ready=core_ready, fast=fast)
        except _SiteExpired as exc:
            return {"site": site, "label": website_label(site), "status": "TIMEOUT", "mode": mode,
                    "error": str(exc)}
        except Exception as exc:
            return {"site": site, "label": website_label(site), "status": "FAILED", "mode": mode,
                    "error": sanitize_text(exc)}
        finally:
            del _SITE_BUDGET.deadline, _SITE_BUDGET.stop

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=limit)
    futures = {}
    expired = set()
    cancelled = False
    monitor = xbmc.Monitor()
    next_site = 0
    try:
        while next_site < len(sites) or futures:
            expired = {future for future in expired if not future.done()}
            if len(expired) >= limit or monitor.abortRequested() or (cancelled_callback and cancelled_callback()):
                cancelled = True
                break
            # Keep the executor queue bounded. No backlog of scripts on abort or Kodi exit.
            while next_site < len(sites) and len(futures) + len(expired) < limit:
                site = sites[next_site]
                futures[pool.submit(test, site)] = site
                next_site += 1
            if not futures:
                continue
            done, _ = concurrent.futures.wait(futures, timeout=0.5,
                                             return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                keep(futures.pop(future), future.result())
            now = time.monotonic()
            for future, site in list(futures.items()):
                if site in started and now - started[site] > SITE_TIMEOUT:
                    del futures[future]
                    expired.add(future)
                    known = _MAIN_RESULTS.get(site)
                    keep(site, dict(known, elapsed_seconds=SITE_TIMEOUT, finished_at=now_iso()) if known else {
                        "site": site, "label": website_label(site), "status": "TIMEOUT", "mode": mode,
                        "error": "website test exceeded {} seconds".format(SITE_TIMEOUT)})
            active = (site for site in futures.values() if site in started)
            upcoming = sites[next_site] if next_site < len(sites) else ""
            progress(min(active, key=started.get, default=upcoming))
    finally:
        stop.set()
        for future in futures:
            future.cancel()
        # Join idle workers before Kodi tears down this interpreter, never stalled network calls.
        pool.shutdown(wait=all(f.done() for f in futures) and all(f.done() for f in expired))
    return cancelled


_LOADED_WEBSITES = {}


def load_website_instance(site):
    if not site:
        return None
    site = site.replace("-", "_")
    if site in _LOADED_WEBSITES:
        return _LOADED_WEBSITES[site]
    try:
        target = get_target_addon()
        addon_path = xbmcvfs.translatePath(target.getAddonInfo("path"))
        if addon_path not in sys.path:
            sys.path.insert(0, addon_path)
        target_resources = os.path.join(addon_path, "resources")
        target_lib = os.path.join(target_resources, "lib")
        if target_lib not in sys.path:
            sys.path.insert(0, target_lib)

        if "resources" in sys.modules and hasattr(sys.modules["resources"], "__path__"):
            if target_resources not in sys.modules["resources"].__path__:
                sys.modules["resources"].__path__.append(target_resources)
        if "resources.lib" in sys.modules and hasattr(sys.modules["resources.lib"], "__path__"):
            if target_lib not in sys.modules["resources.lib"].__path__:
                sys.modules["resources.lib"].__path__.append(target_lib)

        BaseWebsite = None
        if "resources.lib.base_website" in sys.modules:
            BaseWebsite = getattr(sys.modules["resources.lib.base_website"], "BaseWebsite", None)

        if BaseWebsite is None:
            if "resources.lib.base_website" in sys.modules:
                del sys.modules["resources.lib.base_website"]
            try:
                from resources.lib.base_website import BaseWebsite
            except Exception:
                bw_path = os.path.join(target_lib, "base_website.py")
                if os.path.isfile(bw_path):
                    bw_spec = importlib.util.spec_from_file_location("resources.lib.base_website", bw_path)
                    bw_mod = importlib.util.module_from_spec(bw_spec)
                    sys.modules["resources.lib.base_website"] = bw_mod
                    bw_spec.loader.exec_module(bw_mod)
                    BaseWebsite = getattr(bw_mod, "BaseWebsite", None)
                else:
                    return None

        if BaseWebsite is None:
            return None

        site_py = os.path.join(addon_path, "resources", "websites", "{}.py".format(site))
        if not os.path.isfile(site_py):
            return None
        try:
            module = importlib.import_module("resources.websites.{}".format(site))
        except Exception:
            mod_name = "resources.websites.{}".format(site)
            spec = importlib.util.spec_from_file_location(mod_name, site_py)
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)

        cls = None
        for attribute in dir(module):
            candidate = getattr(module, attribute)
            if (
                isinstance(candidate, type)
                and issubclass(candidate, BaseWebsite)
                and candidate is not BaseWebsite
                and candidate.__module__ == module.__name__
            ):
                cls = candidate
                break

        if not cls:
            for attribute in dir(module):
                candidate = getattr(module, attribute)
                if (
                    isinstance(candidate, type)
                    and issubclass(candidate, BaseWebsite)
                    and candidate is not BaseWebsite
                ):
                    cls = candidate
                    break

        if cls:
            try:
                # By keyword: in some modules the second parameter is "name", not "addon".
                inst = cls(-1, addon=target)
            except TypeError:
                inst = cls(-1)
            _LOADED_WEBSITES[site] = inst
            return inst
    except Exception as exc:
        log("Failed loading website instance for {}: {}".format(site, exc), xbmc.LOGWARNING)
    return None


def _media_probe(code, content_type, data):
    """A small byte sample is evidence of a stream, not of playback or seeking."""
    result = {"http_status": code, "content_type": content_type.split(";", 1)[0][:80]}
    if code not in (200, 206):
        return dict(result, status="FAILED", error="Stream returned HTTP {}".format(code))
    prefix = bytes(data or b"")
    if prefix.startswith(b"\xef\xbb\xbf"):
        prefix = prefix[3:]
    prefix = prefix.lstrip()
    if not prefix:
        return dict(result, status="FAILED", error="Stream returned no data")
    if (prefix.startswith(b"#EXTM3U") or re.search(br"<MPD(?:\s|>)", prefix)
            or (len(data) >= 12 and data[4:8] in (b"ftyp", b"styp", b"moov", b"moof", b"mdat", b"wide", b"free"))
            or data.startswith((b"\x1aE\xdf\xa3", b"FLV", b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"))
            or (data.startswith(b"RIFF") and data[8:12] == b"AVI ")
            or (len(data) > 188 and data[0] == data[188] == 0x47)):
        return dict(result, status="PASS", bytes_verified=len(data))
    if prefix.startswith((b"<", b"{", b"[")) or content_type.lower().startswith(("text/", "application/json")):
        return dict(result, status="FAILED", error="Stream returned a document instead of media")
    return dict(result, status="WARNING", error="Unrecognized stream format; playback not verified")


def probe_stream_reachability(stream_url, headers=None, timeout=15):
    if not stream_url:
        return {"status": "FAILED", "error": "Empty stream URL"}

    target_url = str(stream_url).strip()
    clean_url, sep, pipe_headers = target_url.partition("|")
    clean_url = clean_url.strip()

    try:
        parts = urllib.parse.urlsplit(clean_url)
        safe_chars = "/%:@!$&'()*+,;=-_~."
        quoted_path = urllib.parse.quote(parts.path, safe=safe_chars)
        clean_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, quoted_path, parts.query, parts.fragment))
    except Exception:
        pass

    is_m3u8 = ".m3u8" in clean_url.lower()
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/134.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
    }
    if not is_m3u8:
        req_headers["Range"] = "bytes=0-1024"

    if sep and pipe_headers:
        for k, v in urllib.parse.parse_qsl(pipe_headers):
            if k.lower() in ("accept-encoding", "connection", "upgrade-insecure-requests"):
                continue
            if k.lower() == "accept" and "html" in str(v).lower():
                continue
            if is_m3u8 and k.lower() == "range":
                continue
            req_headers[k] = v
    if headers:
        for k, v in headers.items():
            if k.lower() in ("accept-encoding", "connection", "upgrade-insecure-requests"):
                continue
            if is_m3u8 and k.lower() == "range":
                continue
            if k.lower() == "accept" and "html" in str(v).lower():
                continue
            req_headers[k] = v

    sanitized_headers = {}
    for k, v in req_headers.items():
        try:
            sk = str(k).encode("ascii", "ignore").decode("ascii")
            sv = str(v).encode("latin-1", "ignore").decode("latin-1")
            sanitized_headers[sk] = sv
        except Exception:
            pass

    def fetch():
        # requests like the add-on's playback proxy: on a redirect it drops the page's Cookie
        # header and keeps cookies the redirect sets (KVS get_file -> CDN refuses otherwise).
        try:
            import requests
        except ImportError:
            requests = None
        if requests is not None:
            with requests.get(clean_url, headers=sanitized_headers, timeout=timeout, stream=True) as resp:
                if resp.status_code < 400:
                    return resp.status_code, resp.headers.get("Content-Type", ""), next(resp.iter_content(512), b"")
        # The proxy's other client (use_urllib=True) sends no Accept header and keeps the Cookie
        # on redirects; neporn's video server accepts only that.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(clean_url, headers=sanitized_headers), timeout=timeout) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read(512)

    try:
        code, content_type, data = fetch()
        return _media_probe(code, content_type, data)
    except urllib.error.HTTPError as exc:
        return {
            "status": "FAILED",
            "http_status": exc.code,
            "error": "Stream server returned HTTP {}".format(exc.code),
        }
    except Exception as exc:
        return {
            "status": "FAILED",
            "error": "Stream check failed: {}".format(sanitize_text(exc)),
        }


def _probe_playback_proxy(inst, page_url, stream_url, stream_headers):
    controller = None
    connection = None
    result = {"status": "FAILED", "via": "playback_proxy"}
    try:
        controller = inst.create_playback_proxy(page_url, stream_url, stream_headers)
        local = urllib.parse.urlsplit(controller.start())
        if local.scheme != "http" or local.hostname not in ("127.0.0.1", "localhost", "::1") or not local.port:
            return dict(result, error="Playback proxy did not provide a loopback URL")

        # Connect directly to the playback proxy without Kodi or system HTTP proxies.
        connection = http.client.HTTPConnection(local.hostname, local.port, timeout=15)
        path = urllib.parse.urlunsplit(("", "", local.path or "/", local.query, ""))
        connection.request("GET", path, headers={"Range": "bytes=0-511"})
        with connection.getresponse() as response:
            result["http_status"] = response.status
            if response.status not in (200, 206):
                return dict(result, error="Playback proxy returned HTTP {}".format(response.status))
            data = response.read(512)
            if len(data) < 12 or not (data[4:8] in (b"ftyp", b"styp", b"moov", b"mdat", b"wide")
                                      or data.startswith(b"\x1a\x45\xdf\xa3")):  # MP4 or WebM/Matroska
                return dict(result, error="Playback proxy did not return video data")
            return dict(result, status="PASS", content_type=response.getheader("Content-Type", ""),
                        bytes_verified=len(data))
    except Exception as exc:
        return dict(result, error="Playback proxy check failed: {}".format(sanitize_text(exc)))
    finally:
        if connection is not None:
            connection.close()
        if controller is not None:
            controller.stop()


def resolve_and_probe_stream(site, playback_url):
    if not playback_url:
        return {"status": "FAILED", "error": "No playable video found to test"}

    page_url = playback_url
    original_site = site
    if playback_url.startswith("plugin://"):
        parsed = urllib.parse.urlsplit(playback_url)
        params = dict(urllib.parse.parse_qsl(parsed.query))
        page_url = params.get("url") or playback_url
        site = (params.get("website") or site or "").replace("-", "_")

    # Direct media URL
    if page_url.startswith(("http://", "https://")) and any(
        page_url.lower().split("?", 1)[0].endswith(ext)
        for ext in (".mp4", ".m3u8", ".mpd", ".mkv", ".webm")
    ):
        return probe_stream_reachability(page_url)

    # The link names the module's own name (e.g. "Rapelust"), which may differ from its file.
    inst = load_website_instance(site) or load_website_instance(original_site)
    if not inst:
        return {
            "status": "FAILED",
            "error": "Website scraper could not be loaded",
        }

    stream_url = None
    stream_headers = {}
    use_playback_proxy = getattr(inst, "diagnostics_use_playback_proxy", False)

    # 1. Try resolve_recording_stream
    resolver = getattr(inst, "resolve_recording_stream", None)
    if resolver and callable(resolver):
        try:
            resolved = resolver(page_url)
            if resolved:
                if isinstance(resolved, dict):
                    stream_url = resolved.get("url")
                    stream_headers = resolved.get("headers") or {}
                elif isinstance(resolved, (tuple, list)) and len(resolved) > 0:
                    stream_url = resolved[0]
                    stream_headers = resolved[1] if len(resolved) > 1 else {}
                elif isinstance(resolved, str):
                    stream_url = resolved
        except Exception as exc:
            log("[{}] resolve_recording_stream error: {}".format(site, exc), xbmc.LOGWARNING)

    # 2. Fallback to play_video with intercepted xbmcplugin.setResolvedUrl
    captured = {}
    if not stream_url and not use_playback_proxy:
        play_video_fn = getattr(inst, "play_video", None)
        if play_video_fn and callable(play_video_fn):
            def mock_set_resolved(handle=None, succeeded=True, item=None, listitem=None, *args, **kwargs):
                li = item or listitem or (args[0] if args else None)
                captured["succeeded"] = succeeded
                path = li.getPath() if li and hasattr(li, "getPath") else ""
                captured["path"] = path
                captured["item"] = li
                # A local stream proxy serves only after play_video returns; probing it here deadlocks.
                if succeeded and path and not path.startswith(("http://127.0.0.1", "http://localhost")):
                    try:
                        captured["probe"] = probe_stream_reachability(path, headers=stream_headers)
                    except Exception as probe_err:
                        captured["probe_err"] = str(probe_err)

            try:
                with thread_hooks(setResolvedUrl=mock_set_resolved, PlaybackGuardJoin=lambda *a, **kw: None):
                    play_video_fn(page_url)
            except Exception as exc:
                log("[{}] play_video error: {}".format(site, exc), xbmc.LOGWARNING)

            if captured.get("probe"):
                return captured["probe"]

            if captured.get("succeeded") and captured.get("path"):
                stream_url = captured["path"]

    if not stream_url:
        reason = getattr(inst, "diagnostics_playback_error", "")
        if isinstance(reason, str) and reason:
            return {"status": "FAILED", "error": sanitize_text(reason)}
        return {
            "status": "FAILED",
            "error": "Stream resolution failed (scraper could not resolve stream)",
        }

    if use_playback_proxy:
        return _probe_playback_proxy(inst, page_url, stream_url, stream_headers)

    probe = probe_stream_reachability(stream_url, headers=stream_headers)
    if (probe.get("status") != "PASS" and captured.get("succeeded")
            and urllib.parse.urlsplit(stream_url).hostname in ("127.0.0.1", "localhost", "::1")):
        return dict(probe, status="WARNING", error="Local proxy resolved but media was not verified")
    return probe


# The user's checklist per website: reachable, English by default, buttons, videos, real
# thumbnails, the 5th video plays, and whether the pages came through the Rust Core.
# "next_page" and "site_search" open what the buttons promise; "search" is the Global Search.
CHECK_ORDER = ("reachable", "english", "buttons", "videos", "thumbnails", "playback", "next_page", "site_search", "search", "core")
# Only these make a website FAILED; the others warn. "core" is information only.
BLOCKING_CHECKS = ("reachable", "videos", "playback")
MIN_VIDEOS = 8  # fewer on the start page means the parser misses most of them (2026-12: every healthy site lists 8+)
EXTRA_CHECK_SECONDS = 30  # page 2 and the site search only start with this much of the time limit left
TEST_VIDEO_INDEX = 4  # the 5th video; the first ones are often pinned or promoted
_LANGUAGE_CODES = {
    "de", "fr", "es", "it", "nl", "pt", "ru", "pl", "cs", "cz", "ja", "jp", "zh", "cn", "tr",
    "sv", "da", "fi", "hu", "ro", "ko", "ar", "el", "he", "th", "vi", "uk", "kategorien",
}
_PLACEHOLDER_WORDS = (
    "placeholder", "no-image", "noimage", "no_image", "no-thumb", "nothumb", "blank.", "lazy.",
    "loading.", "spacer.", "pixel.gif", "default.jpg", "default.png", "/logos/",
)
_BUTTON_RULES = (
    ("Search", lambda label, mode: mode == "5" or "search" in label),
    ("Next", lambda label, mode: "next" in label or ">>" in label),
    ("Categories", lambda label, mode: mode == "8" or "categor" in label or "genre" in label),
    ("Tags", lambda label, mode: "tags" in label),
    ("Models", lambda label, mode: mode == "9" or any(w in label for w in ("pornstar", "model", "actress"))),
    ("Channels", lambda label, mode: mode == "10" or "channel" in label or "studio" in label),
)
_SOURCE_LABEL_RE = re.compile(r"""(?:add_dir\(\s*|['"]name['"]\s*:\s*)f?["']([^"'\n]+)["']""")
_SEARCH_ENGINES = None
_CORE_SOURCES = {}
_SEARCH_LOCK = threading.Lock()


def make_check(status, detail):
    return {"status": status, "detail": detail}


def _language_marker(url):
    parts = urllib.parse.urlsplit(str(url or ""))
    host_label = parts.netloc.lower().split(".")[0]
    path_label = parts.path.strip("/").split("/")[0].lower()
    for code in (host_label, path_label):
        if code in _LANGUAGE_CODES:
            return code
    return ""


# Sites written in their own language; German and Russian pages are what they are (checked 2026-11-28).
NATIVE_LANGUAGE = {
    "deutschepornos": "de", "porno24": "de", "pornoaffe": "de", "pornoente": "de", "pornohirsch": "de",
    "borntobefuck": "de",
    "ebalka26": "ru", "hotmovies": "ru", "mixporn": "ru", "pezdwood": "ru", "pornofeya": "ru",
    "ruporno": "ru", "terebon": "ru", "x24video": "ru", "yabuchka": "ru",
    "akih": "th", "javrate": "zh-tw",
    "tgtsporn": "tg (declared by the site; its titles are English)",
}


def check_language(base_url, core_page, button_urls=(), site=None):
    core_page = core_page or {}
    if site in NATIVE_LANGUAGE:
        return make_check("PASS", "site language {}".format(NATIVE_LANGUAGE[site]))
    # The module's own links are what Kodi shows.
    for url in [base_url] + list(button_urls):
        code = _language_marker(url)
        if code:
            parts = urllib.parse.urlsplit(url)
            return make_check("WARNING", "non-English URL '{}' ({}{})".format(code, parts.netloc, parts.path))
    # The Core's plain visit asks for German (its built-in browser profile) and comes from this
    # device's IP; the modules ask for English, so a German answer here is only reported.
    lang = _language_marker(core_page.get("final_url") or "") or str(
        core_page.get("html_lang") or core_page.get("content_language") or "").lower()
    if not lang:
        return make_check("PASS", "language not declared")
    if lang.startswith("en"):
        return make_check("PASS", lang)
    return make_check("PASS", "module links English; the Core's plain visit got '{}'".format(lang))


def offered_buttons(site):
    """Buttons the module creates somewhere, found by their literal labels in its source."""
    try:
        target = get_target_addon()
        path = os.path.join(
            xbmcvfs.translatePath(target.getAddonInfo("path")), "resources", "websites", "{}.py".format(site)
        )
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            labels = [clean_label(label).lower() for label in _SOURCE_LABEL_RE.findall(handle.read())]
    except Exception:
        return set()
    # "All Tags >>>>" style links sit inside sub-listings, not on the start page.
    labels = [label for label in labels if ">>" not in label]
    return {name for name, rule in _BUTTON_RULES if any(rule(label, "") for label in labels)}


# Start pages without a second page by the site's own design (checked in a browser 2026-11-28).
SINGLE_PAGE_START = {
    "goperv": "pay site, visitors only get one page of trailers",
    "pornzog": "the Popular front page has no paging (the sorted lists do)",
}


# Sites left out of Global Search on purpose; same list as _DISABLED_SEARCH_SOURCES in global_search.py.
# The search page of the first two is blocked too, the last two sites have no video search.
SITE_SEARCH_OFF = {"cumlouder", "pervclips", "hentaicosplay", "taxi69"}
SITE_SEARCH_FOLDERS = {"archivebate"}  # its search lists profiles
SITE_SEARCH_ONCE = {"pornmz"}  # HTTP 429 for a second search within seconds, and the Global Search check was the first
SEARCH_DISABLED = {"cumlouder", "pervclips", "latestleaks", "vintageworldp", "mangoporn", "pandamovies", "camhub", "myporntape", "pornzog",
                   "hentaicosplay", "taxi69"}


def check_buttons(buttons, offered, video_count, site=None):
    present = {
        name for name, rule in _BUTTON_RULES
        if any(rule(str(label).lower(), mode) for label, mode, _ in buttons)
    }
    expected = set(offered) | ({"Search"} if site not in SITE_SEARCH_OFF else set())
    if video_count and site not in SINGLE_PAGE_START:
        expected.add("Next")
    missing = [name for name, _ in _BUTTON_RULES if name in expected and name not in present]
    shown = ", ".join(name for name, _ in _BUTTON_RULES if name in present) or "none"
    if missing:
        return make_check("WARNING", "missing: {} (shown: {})".format(", ".join(missing), shown))
    if site in SINGLE_PAGE_START and "Next" not in present:
        shown += "; no Next: " + SINGLE_PAGE_START[site]
    return make_check("PASS", shown)


def _thumb_source(url):
    value = unwrap_image_url(url)
    if "/thumb?" in value and value.startswith(("http://127.0.0.1", "http://localhost")):
        value = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(value).query)).get("u", value)
    return value.split("|", 1)[0].strip()


def is_placeholder_thumb(source, icon=""):
    lowered = source.lower().replace("\\", "/")
    if lowered.rsplit("/", 1)[-1] in ("defaultvideo.png", "defaultvideo.jpg", "defaultvideocover.png"):
        return True
    if (icon and source == icon) or any(word in lowered for word in _PLACEHOLDER_WORDS):
        return True
    if lowered.startswith(("http://", "https://")):
        return False
    # In Tactile modules cache thumbnails as local files; those are real images.
    return not (os.path.isfile(source) and os.path.getsize(source) > 0)


def check_thumbnails(thumbs, icon="", verify=True, quick=False):
    sources = [_thumb_source(thumb) for thumb in thumbs]
    total = len(sources)
    summary = {"status": "missing", "attempts": 0, "loaded": 0, "failed": 0, "placeholders": 0}
    if not sources:
        return dict(summary, check=make_check("FAILED", "no videos to check"))

    counts = Counter(sources)
    icon = _thumb_source(icon)

    def placeholder(source):
        # A web address named like a placeholder is one only when several videos share it:
        # bdsmvilla serves each real cover as .../cover/<id>/default.jpg.
        if not is_placeholder_thumb(source, icon):
            return False
        remote = source.lower().startswith(("http://", "https://"))
        return not remote or source == icon or total == 1 or counts[source] > 1

    placeholder_sources = {source for source in counts if placeholder(source)}
    placeholders = sum(counts[source] for source in placeholder_sources)
    summary["placeholders"] = placeholders
    if placeholders < total:
        summary["status"] = "present"
    most_common = max(counts.values())
    # A few videos without a picture are normal (up to 7% over all sites, 2026-12); broken lists start at 22%.
    if placeholders * 2 > total or (placeholders > 1 and placeholders * 5 > total):
        return dict(summary, check=make_check(
            "WARNING", "{} of {} thumbnails are missing or placeholders".format(placeholders, total)
        ))
    if total >= 4 and most_common * 2 > total:
        return dict(summary, check=make_check(
            "WARNING", "{} of {} videos share the same image URL".format(most_common, total)
        ))
    if not verify:
        return dict(summary, check=make_check("PASS", "{} thumbnail URLs listed".format(total - placeholders)))

    distinct = {}
    for source, original in zip(sources, thumbs):
        if source not in placeholder_sources:
            distinct.setdefault(source, original)
    candidates = list(distinct.values())
    # Spread the first probes across the list before filling in the gaps.
    span = len(THUMB_SAMPLE_POSITIONS) - 1
    positions = dict.fromkeys((len(candidates) - 1) * p // span for p in THUMB_SAMPLE_POSITIONS)
    sample = [candidates[i] for i in positions]
    if quick:
        sample = sample[:THUMB_MIN_SAMPLES]
    deadline = time.monotonic() + THUMB_SAMPLE_BUDGET
    image_dns = {}
    fingerprints = Counter()
    first_error = ""
    for url in sample:
        _check_budget()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        _SITE_BUDGET.image_deadline = deadline
        _SITE_BUDGET.image_dns = image_dns
        try:
            probe = probe_thumbnail(url, timeout=min(3.0, remaining))
        finally:
            del _SITE_BUDGET.image_deadline, _SITE_BUDGET.image_dns
        summary["attempts"] += 1
        if probe.get("status") == "loaded":
            summary["loaded"] += 1
            if probe.get("fingerprint"):
                fingerprints[probe["fingerprint"]] += 1
        else:
            summary["failed"] += 1
            summary.setdefault("problem", probe.get("problem", "image_probe"))
            first_error = first_error or probe.get("error", "")

    loaded = summary["loaded"]
    attempts = summary["attempts"]
    summary["distinct_complete_images"] = len(fingerprints)
    summary["complete_images"] = sum(fingerprints.values())
    summary["status"] = "loaded" if loaded else "failed"
    detail = "{}/{} sampled thumbnails loaded; {}/{} placeholders".format(loaded, attempts, placeholders, total)
    if attempts < len(sample):
        detail += "; image probe time budget reached ({} of {})".format(attempts, len(sample))
        summary.setdefault("problem", "image_budget")
    repeated = max(fingerprints.values(), default=0)
    if attempts >= 3 and repeated * 2 > attempts:
        detail += "; {} of {} sampled thumbnails are identical".format(repeated, attempts)
        status = "WARNING"
    elif not loaded or summary["failed"] >= 2 or attempts < min(THUMB_MIN_SAMPLES, len(sample)):
        status = "WARNING"
        if first_error:
            detail += "; " + first_error
    else:
        status = "PASS"
    return dict(summary, check=make_check(status, detail))


def search_engine(site):
    """How Global Search reaches the site: Core with a site profile, Core generic, or Python."""
    global _SEARCH_ENGINES
    # Other workers must never see a partially loaded registry and skip their searches.
    with _SEARCH_LOCK:
        if _SEARCH_ENGINES is None:
            target = get_target_addon()
            path = os.path.join(
                xbmcvfs.translatePath(target.getAddonInfo("path")), "resources", "core_search_sources.json"
            )
            sources = read_json(path, []) or []
            _CORE_SOURCES.update({entry["id"]: entry for entry in sources if isinstance(entry, dict) and entry.get("id")})
            _SEARCH_ENGINES = {
                name: "core profile" if entry.get("profile") else "core generic"
                for name, entry in _CORE_SOURCES.items()
            }
        return _SEARCH_ENGINES.get(site, "python")


# Russian sites only match Cyrillic words; "секс" is tried last, only when the English words found nothing.
CORE_SEARCH_QUERIES = ("sex", "hot", "секс")
# Two unlike words: on porcore "sex" and "hot" really give the start page, a broken search does so for any word.
SITE_SEARCH_QUERIES = ("sex", "blonde", "секс")

# Searches the site itself blocks; checked 2026-11-28. The warning stays, with the reason.
KNOWN_SEARCH_ISSUES = {
    "pervclips": "the site's search page sits behind a Cloudflare challenge",
    "porndoe": "the site's search page sits behind a Cloudflare challenge",
    "cumlouder": "the site's search form sits behind a Cloudflare challenge; only tag words (anal, blowjob ...) find videos",
}


def check_core_search(site, engine):
    """Global Search through the Core finds videos on this site.

    A page change can break a site profile without any error: the Core then reports success
    with 0 results and Global Search never asks the module. Python searches are not probed.
    """
    entry = _CORE_SOURCES.get(site)
    if site in SEARCH_DISABLED:
        return make_check("SKIPPED", "search disabled for this site")
    if not entry or not engine.startswith("core"):
        return make_check("SKIPPED", "Python search not probed")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    reason = ""
    for query in CORE_SEARCH_QUERIES:
        _check_budget()
        payload = json.dumps({"query": query, "sources": [entry], "concurrency": 1,
                              "timeout_ms": 12000, "max_results_per_site": 20}).encode("utf-8")
        request = urllib.request.Request("{}/search".format(CORE_API_URL), data=payload,
                                         headers={"Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=30) as handle:
                data = json.loads(handle.read().decode("utf-8"))
        except Exception as exc:
            return make_check("WARNING", "core search unavailable: {}".format(sanitize_text(exc)))
        found = [item for item in data.get("results") or [] if item.get("page_url")]
        if found:
            with_thumb = sum(1 for item in found if item.get("thumb"))
            return make_check("PASS", "{}: {} results for '{}', {} with thumbnail".format(
                engine, len(found), query, with_thumb))
        reason = (data.get("failed_reasons") or {}).get(site) or reason
    if site in KNOWN_SEARCH_ISSUES:
        reason = "external: " + KNOWN_SEARCH_ISSUES[site]
    return make_check("WARNING", "{}: no results for {}{}".format(
        engine, " / ".join("'{}'".format(q) for q in CORE_SEARCH_QUERIES),
        "; {}".format(sanitize_text(reason)) if reason else " (profile outdated?)"))


def _time_for_extra_checks():
    return getattr(_SITE_BUDGET, "deadline", float("inf")) - time.monotonic() > EXTRA_CHECK_SECONDS


def check_video_count(count, albums=False):
    what = "folders with videos" if albums else "videos"
    if count < MIN_VIDEOS and not albums:  # a menu may well have three entries
        return make_check("WARNING", "only {} {}, normal are {} or more".format(count, what, MIN_VIDEOS))
    return make_check("PASS", "{} {}".format(count, what))


def check_next_page(next_url, first, albums=False):
    """The Next button leads to other videos, not to an empty page or the same ones again."""
    if not next_url:
        return make_check("SKIPPED", "no Next button")
    if not _time_for_extra_checks():
        return make_check("SKIPPED", "no time left")
    try:
        items = get_directory(next_url)
    except _SiteExpired:
        raise
    except Exception as exc:
        return make_check("WARNING", "page 2 failed: {}".format(sanitize_text(exc)))
    second = entry_pages(listed_entries(items, albums))
    if not second:
        return make_check("WARNING", "page 2 lists no videos")
    new = len(second - first)
    # Some sites repeat a featured block on every page; only warn when more than three quarters are known.
    return make_check("WARNING" if new * 4 < len(second) else "PASS",
                      "{} of {} {} on page 2 are new".format(new, len(second), "folders" if albums else "videos"))


def check_site_search(site, first, icon="", albums=False):
    """The search inside the website finds videos, with pictures, and not just the start page again."""
    if site in SITE_SEARCH_OFF:
        return make_check("SKIPPED", "search disabled for this site")
    if site in SITE_SEARCH_ONCE:
        return make_check("SKIPPED", "the site allows one search at a time, used by the Global Search check")
    inst = load_website_instance(site)
    if not callable(getattr(inst, "search", None)):
        return make_check("SKIPPED", "no search in this module")
    reason, tried = "", []
    for query in SITE_SEARCH_QUERIES:
        if not _time_for_extra_checks():
            # One word without results proves nothing (mygoodporn hides most hits for "sex").
            return make_check("SKIPPED", "no time left")
        tried.append("'{}'".format(query))
        try:
            results = listed_entries(_capture_items(lambda: inst.search(query)), albums or site in SITE_SEARCH_FOLDERS)
        except _SiteExpired:
            raise
        except Exception as exc:
            reason = sanitize_text(exc)
            continue
        found = entry_pages(results)
        if not found:
            continue
        if len(found & first) * 5 >= len(found) * 4:
            reason = "shows the start page instead of results"
            continue
        if site in SITE_SEARCH_FOLDERS:
            return make_check("PASS", "{} folders for '{}'".format(len(results), query))
        thumbs = check_thumbnails([thumbnail_from_item(item) for item in results], icon=icon, quick=True)["check"]
        return make_check(thumbs["status"], "{} results for '{}'; {}".format(len(results), query, thumbs["detail"]))
    return make_check("WARNING", "no results for {}{}".format(" / ".join(tried), "; " + reason if reason else ""))


def _core_transport():
    try:
        from resources.lib import core_transport
        core_transport.install()
        return core_transport
    except Exception:
        return None


def check_core(before, after, engine):
    if before is None or after is None:
        return make_check("WARNING", "core transport unavailable; search: {}".format(engine))
    via_core = after.get("core", 0) - before.get("core", 0)
    fallback = after.get("fallback", 0) - before.get("fallback", 0)
    detail = "pages: {} via core, {} via python fallback; search: {}".format(via_core, fallback, engine)
    if not via_core and not fallback:
        # Kodi's own add-on call fetches the pages in another process, where these counters do not reach.
        return make_check("SKIPPED", "pages fetched through Kodi's add-on call, not counted here; search: {}".format(engine))
    if via_core and not fallback:
        return make_check("PASS", detail)
    return make_check("WARNING", detail)


def summarize_checks(checks):
    status = "PASS"
    problems = []
    for name in CHECK_ORDER:
        entry = checks.get(name)
        if not entry or entry["status"] in ("PASS", "SKIPPED") or name == "core":
            continue
        problems.append("{}: {}".format(name, entry["detail"]))
        if entry["status"] == "FAILED" and name in BLOCKING_CHECKS:
            status = "FAILED"
        elif status == "PASS":
            status = "WARNING"
    return status, problems


# What is known about a site before its two extra checks; reported if those hit the time limit.
_MAIN_RESULTS = {}


def _conclude(result, checks):
    result["checks"] = dict(checks)
    result["status"], problems = summarize_checks(checks)
    if problems:
        result["error"] = "; ".join(problems)
    return result


def run_checklist(site, result, core_ready=True):
    checks = {}
    transport = _core_transport()
    # Older add-ons have no per-thread counts; their global counts are right when run serially.
    count = (getattr(transport, "thread_stats", None) or transport.stats) if transport else None
    before = count() if count else None
    try:
        inst = load_website_instance(site)
        listing = inspect_listing(site, verify_thumbnail=True, deep=True, icon=getattr(inst, "icon", ""))
    except _SiteExpired:
        raise
    except Exception as exc:
        listing = {"status": "FAILED", "messages": [sanitize_text(exc)], "videos": 0}
    _check_budget()
    after = count() if count else None
    playback_urls = listing.pop("playback_urls", [])
    buttons = listing.pop("buttons", [])
    next_url = listing.pop("next_url", "")
    start_entries = listing.pop("start_entries", [])
    # Videos found one folder deeper: the start page itself lists albums, series or categories.
    albums = bool(listing.get("followed_folders"))
    result["listing"] = listing

    video_count = len(playback_urls)
    start_url = module_start_url(site)
    core_page = None
    if video_count:
        checks["reachable"] = make_check("PASS", "videos returned by the add-on")
        checks["videos"] = check_video_count(len(start_entries) if albums else video_count, albums)
    else:
        # A separate network probe only explains empty lists. It cannot certify or veto a Kodi listing.
        probe = run_core_diagnostic(site, mode=result["mode"], url=start_url) if core_ready else None
        if probe:
            core_page = probe.get("core_page")
            code = int(probe.get("http_status") or 0)
            reason = "; ".join((probe.get("listing") or {}).get("messages") or [])
            if 200 <= code < 400:
                checks["reachable"] = make_check("PASS", "HTTP {}".format(code))
            else:
                detail = "HTTP {}".format(code) if code else "No HTTP response"
                checks["reachable"] = make_check("FAILED", sanitize_text(reason) or detail)
        else:
            checks["reachable"] = make_check("SKIPPED", "no domain probe available")
        checks["videos"] = make_check("FAILED", "; ".join(listing.get("messages") or []) or "no videos listed")
    checks["english"] = check_language(start_url, core_page, [url for _, _, url in buttons], site)
    checks["buttons"] = check_buttons(buttons, offered_buttons(site), video_count, site)
    if video_count:
        checks["thumbnails"] = (listing.get("thumbnail") or {}).get("check") or make_check("WARNING", "no thumbnail data")
        index = min(TEST_VIDEO_INDEX, video_count - 1)
        if result["mode"] == "retest":
            # A single broken upload is not evidence that the whole site is broken.
            first_url = playback_urls[index]
            index = next((i for i, url in enumerate(playback_urls) if url and url != first_url), index)
        _check_budget()
        stream = resolve_and_probe_stream(site, playback_urls[index])
        result["stream_probe"] = dict(stream, video_number=index + 1)
        if stream.get("status") == "PASS":
            via = " via playback proxy" if stream.get("via") == "playback_proxy" else ""
            checks["playback"] = make_check("PASS", "video #{} resolved and reachable{}".format(index + 1, via))
        else:
            checks["playback"] = make_check(
                stream.get("status", "FAILED"), "video #{}: {}".format(index + 1, stream.get("error") or "stream test failed")
            )
    else:
        checks["thumbnails"] = checks["playback"] = make_check("SKIPPED", "no videos listed")
    _check_budget()
    engine = search_engine(site)
    if not video_count or not core_ready:
        checks["search"] = make_check("SKIPPED", "no videos listed" if not video_count else "Core unavailable")
    else:
        checks["search"] = check_core_search(site, engine)
    checks["core"] = check_core(before, after, engine)
    checks["next_page"] = checks["site_search"] = make_check("SKIPPED", "no time left" if video_count else "no videos listed")
    _conclude(result, checks)
    if video_count:
        first = entry_pages(start_entries)
        _MAIN_RESULTS[site] = dict(result)
        checks["next_page"] = check_next_page(next_url, first, albums)
        _MAIN_RESULTS[site] = dict(_conclude(result, checks))
        checks["site_search"] = check_site_search(site, first, getattr(inst, "icon", ""), albums)
        _conclude(result, checks)
    return result


def run_site_test(site, mode="smart", core_ready=True, fast=False):
    started = time.monotonic()
    _MAIN_RESULTS.pop(site, None)
    result = {
        "site": site,
        "label": website_label(site),
        "status": "FAILED",
        "started_at": now_iso(),
        "mode": mode,
    }
    if site in KNOWN_EXTERNAL_ISSUES:
        result["status"] = "IGNORED"
        result["external_issue"] = KNOWN_EXTERNAL_ISSUES[site]
        result["elapsed_seconds"] = round(time.monotonic() - started, 2)
        result["finished_at"] = now_iso()
        return result

    try:
        if mode in ("quick", "full"):
            listing = inspect_listing(site, deep=True, quick=mode == "quick",
                                      in_worker=fast and mode == "quick")
            playback_urls = listing.pop("playback_urls", [])
            listing.pop("buttons", None)
            listing.pop("next_url", None)
            listing.pop("start_entries", None)
            result.update(status=listing["status"], listing=listing)
            if listing.get("messages"):
                result["error"] = "; ".join(listing["messages"])
            if mode == "full" and playback_urls:
                playback = inspect_playback_candidates(playback_urls, seek_enabled=True)
                result["playback"] = playback
                if playback.get("status") == "FAILED":
                    result["status"] = "FAILED"
                    result["error"] = "; ".join(playback.get("messages") or ["Playback failed"])
                elif playback.get("status") == "WARNING":
                    result["status"] = "WARNING"
        else:
            run_checklist(site, result, core_ready=core_ready)
        _check_budget()
    except _SiteExpired as exc:
        result = dict(_MAIN_RESULTS.get(site) or dict(result, status="TIMEOUT", error=str(exc)))
    except Exception as exc:
        result["error"] = sanitize_text(exc)
        result["status"] = "FAILED"
    finally:
        # Only the private Kodi screening worker owns these module instances.
        # Tactile and real Kodi directories may still need their image servers.
        if fast and mode == "quick":
            close = getattr(_LOADED_WEBSITES.get(site), "close_diagnostic_resources", None)
            if close:
                try:
                    close()
                except Exception as exc:
                    log("{}: cleanup failed ({})".format(site, type(exc).__name__), xbmc.LOGWARNING)

    result["elapsed_seconds"] = round(time.monotonic() - started, 2)
    result["finished_at"] = now_iso()
    return result


def sanitize_text(value):
    text = str(value or "")
    try:
        home = os.path.expanduser("~")
        if home:
            text = text.replace(home, "<home>")
    except Exception:
        pass
    text = URL_RE.sub(
        lambda match: "https://{}/<redacted>".format(match.group(1).rsplit("@", 1)[-1]),
        text,
    )
    text = RELATIVE_REQUEST_URL_RE.sub(r"\1/<redacted>", text)
    text = SECRET_RE.sub(lambda match: "{}=<redacted>".format(match.group(1)), text)
    return text[:1000]


def environment_info(health=None):
    target = get_target_addon()
    try:
        service_version = xbmcaddon.Addon("service.adulthideout.core").getAddonInfo("version")
    except Exception:
        service_version = ""
    if xbmc.getCondVisibility("System.Platform.Android"):
        platform_name = "Android"
    elif xbmc.getCondVisibility("System.Platform.Windows"):
        platform_name = "Windows"
    elif xbmc.getCondVisibility("System.Platform.OSX"):
        platform_name = "macOS"
    elif xbmc.getCondVisibility("System.Platform.Linux"):
        platform_name = "Linux"
    else:
        platform_name = "Unknown"
    return {
        "platform": platform_name,
        "architecture": platform.machine() or "unknown",
        "kodi_version": xbmc.getInfoLabel("System.BuildVersion"),
        "python_version": platform.python_version(),
        "skin": xbmc.getSkinDir(),
        "adult_hideout_version": target.getAddonInfo("version"),
        "diagnostics_version": ADDON.getAddonInfo("version"),
        "core_service_version": service_version,
        "core": health if health is not None else core_health(),
    }


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return default


def write_json(path, payload, compact=False):
    ensure_directories()
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        if compact:
            json.dump(payload, handle, separators=(",", ":"), ensure_ascii=True)
        else:
            json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=True)
    for attempt in range(8):
        try:
            os.replace(temporary, path)
            break
        except OSError:
            if attempt == 7:
                raise
            time.sleep(0.05 * (attempt + 1))


def report_summary(results):
    counts = {"PASS": 0, "WARNING": 0, "FAILED": 0, "TIMEOUT": 0, "IGNORED": 0}
    for result in results:
        status = result.get("status", "FAILED")
        counts[status] = counts.get(status, 0) + 1
    counts["total"] = len(results)
    return counts


def cleanup_old_reports(keep=10):
    ensure_directories()
    reports = sorted(
        (os.path.join(REPORTS_PATH, name) for name in os.listdir(REPORTS_PATH) if name.endswith(".json")),
        key=lambda path: os.path.getmtime(path),
        reverse=True,
    )
    for path in reports[keep:]:
        try:
            os.remove(path)
        except OSError:
            pass


def build_report(mode, results, started_at, cancelled=False, requested_sites=None, health=None):
    seen = {item.get("site") for item in results if item.get("site")}
    expected = set(requested_sites) if requested_sites is not None else seen
    complete = bool(expected) and not cancelled and seen == expected and len(seen) == len(results)
    coverage = {
        "with_videos": sum(bool((item.get("listing") or {}).get("videos")) for item in results),
        "listing_routes": dict(Counter(item["listing"]["route"] for item in results
                                       if (item.get("listing") or {}).get("route"))),
        "thumbnail_samples": sum(((item.get("listing") or {}).get("thumbnail") or {}).get("attempts", 0)
                                 for item in results),
        "stream_probes": sum("stream_probe" in item for item in results),
        "verified_streams": sum((item.get("stream_probe") or {}).get("status") == "PASS" for item in results),
        "player_tests": sum("playback" in item for item in results),
    }
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "run": {
            "mode": mode,
            "started_at": started_at,
            "finished_at": now_iso(),
            "cancelled": bool(cancelled),
            "requested": len(expected),
            "completed": len(seen & expected),
            "complete": complete,
        },
        "environment": environment_info(health),
        "coverage": coverage,
        "summary": report_summary(results),
        "sites": results,
        "privacy": {
            "video_titles_included": False,
            "stream_urls_included": False,
            "credentials_included": False,
        },
    }
