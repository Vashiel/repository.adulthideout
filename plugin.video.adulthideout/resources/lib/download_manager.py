# -*- coding: utf-8 -*-

import errno
import json
import importlib
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs
try:
    from resources.lib.json_store import write_json_atomic
except ImportError:
    from json_store import write_json_atomic


VIDEO_EXTENSIONS = ("mp4", "mkv", "webm", "mov", "ts")
VFS_PREFIXES = ("smb://", "nfs://")
JOB_STATES = ("queued", "running", "transferring", "submitted", "complete", "failed", "cancelled")
LOCAL_BACKENDS = ("internal", "ffmpeg")
ACTIVE_LOCAL_STATES = ("running", "transferring")
STALE_DOWNLOAD_SECONDS = 120
FRESH_STREAM_SECONDS = 60
ADDON_ID = "plugin.video.adulthideout"
STATUS_LABEL_IDS = {
    "queued": (30738, "Queued"),
    "running": (30739, "Running"),
    "transferring": (30740, "Transferring"),
    "submitted": (30741, "Submitted"),
    "complete": (30742, "Complete"),
    "failed": (30743, "Failed"),
    "cancelled": (30744, "Cancelled"),
}


def _addon():
    # The background worker is launched through RunScript, where Kodi cannot
    # infer an add-on id. Always bind settings and profile paths explicitly.
    return xbmcaddon.Addon(ADDON_ID)


def _lang(message_id, fallback, *args):
    value = _addon().getLocalizedString(message_id) or fallback
    return value.format(*args) if args else value


def _status_label(status):
    message_id, fallback = STATUS_LABEL_IDS.get(status, (30746, "Status"))
    return _lang(message_id, fallback)


def _profile_path(*parts):
    root = xbmcvfs.translatePath(_addon().getAddonInfo("profile"))
    return os.path.join(root, *parts)


def _jobs_dir():
    path = _profile_path("downloads", "jobs")
    os.makedirs(path, exist_ok=True)
    return path


def _staging_dir():
    path = _profile_path("downloads", "staging")
    os.makedirs(path, exist_ok=True)
    return path


def _job_path(job_id):
    return os.path.join(_jobs_dir(), "{}.json".format(job_id))


def _cancel_path(job_id):
    return os.path.join(_jobs_dir(), "{}.cancel".format(job_id))


def _queue_lock_path():
    return os.path.join(_jobs_dir(), "queue.lock")


def is_cancel_requested(job_id):
    return os.path.exists(_cancel_path(job_id))


def load_job(job_id):
    try:
        with open(_job_path(job_id), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def save_job(job):
    job["updated"] = int(time.time())
    write_json_atomic(_job_path(job["id"]), job, indent=2, sort_keys=True)


def update_job(job_id, **changes):
    job = load_job(job_id)
    if not job:
        return None
    job.update(changes)
    save_job(job)
    return job


def update_job_for_run(job_id, run_token, **changes):
    job = load_job(job_id)
    if not job or job.get("run_token") != run_token or job.get("status") == "cancelled" or is_cancel_requested(job_id):
        return None
    job.update(changes)
    save_job(job)
    return job


def list_jobs():
    jobs = []
    try:
        names = os.listdir(_jobs_dir())
    except OSError:
        return jobs
    for name in names:
        if not name.endswith(".json"):
            continue
        job = load_job(name[:-5])
        if job:
            jobs.append(job)
    return sorted(jobs, key=lambda item: item.get("created", 0), reverse=True)


def has_downloads():
    """Return whether the user has active jobs or retained download history."""
    return bool(list_jobs())


def has_active_downloads():
    return any(job.get("status") in ("queued", "running", "transferring", "submitted") for job in list_jobs())


def _acquire_queue_lock():
    path = _queue_lock_path()
    for _attempt in range(2):
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, str(os.getpid()).encode("ascii", "ignore"))
            os.close(descriptor)
            return True
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) > 30:
                    os.remove(path)
                    continue
            except OSError:
                pass
            return False
        except OSError:
            return False
    return False


def _release_queue_lock():
    try:
        os.remove(_queue_lock_path())
    except OSError:
        pass


def _launch_worker(job):
    worker = os.path.join(_addon().getAddonInfo("path"), "resources", "lib", "download_worker.py")
    xbmc.executebuiltin('RunScript("{}","{}","{}")'.format(worker, job["id"], job["run_token"]))


def start_next_download():
    """Start the oldest queued built-in job when no local worker is active."""
    if not _acquire_queue_lock():
        return False
    try:
        now = int(time.time())
        jobs = list_jobs()
        for job in jobs:
            if job.get("backend") not in LOCAL_BACKENDS or job.get("status") not in ACTIVE_LOCAL_STATES:
                continue
            if now - int(job.get("updated") or now) > STALE_DOWNLOAD_SECONDS:
                job.update({
                    "status": "queued",
                    "error": _lang(30680, "Interrupted download queued for continuation."),
                    "run_token": uuid.uuid4().hex,
                })
                save_job(job)

        jobs = list_jobs()
        if any(job.get("backend") in LOCAL_BACKENDS and job.get("status") in ACTIVE_LOCAL_STATES for job in jobs):
            return False

        queued = sorted(
            (
                job for job in jobs
                if job.get("backend") in LOCAL_BACKENDS and job.get("status") == "queued"
            ),
            key=lambda item: item.get("created", 0),
        )
        if not queued:
            return False

        # Stream links expire while a job waits, so resolve again only if the job has been queued a bit.
        job = None
        now = time.time()
        for candidate in queued:
            resolved_at = candidate.get("updated") or candidate.get("created") or 0
            if candidate.get("stream_url") and (now - resolved_at) < FRESH_STREAM_SECONDS:
                job = candidate
                break
            if _refresh_job_stream(candidate):
                job = candidate
                break
        if job is None:
            return False
        job.update({"status": "running", "error": "", "run_token": uuid.uuid4().hex})
        save_job(job)
        _launch_worker(job)
        return True
    finally:
        _release_queue_lock()


_DOWNLOAD_SUPPORT = {}


def site_supports_download(name):
    # Same test base_website uses: the site must not opt out via supports_download = False.
    key = (name or "").strip().lower()
    if not key:
        return False
    if key not in _DOWNLOAD_SUPPORT:
        supported = False
        try:
            from resources.lib.base_website import BaseWebsite
            module = importlib.import_module("resources.websites.{}".format(key))
            for attribute in dir(module):
                candidate = getattr(module, attribute)
                if (
                    isinstance(candidate, type)
                    and issubclass(candidate, BaseWebsite)
                    and candidate is not BaseWebsite
                    and candidate.__module__ == module.__name__
                ):
                    supported = bool(getattr(candidate, "supports_download", True))
                    break
        except Exception as exc:
            xbmc.log("[AdultHideout][downloads] support check failed for {}: {}".format(key, exc), xbmc.LOGWARNING)
        _DOWNLOAD_SUPPORT[key] = supported
    return _DOWNLOAD_SUPPORT[key]


def download_command(plugin_url, website, page_url, title="", thumbnail=""):
    params = {
        "mode": "30",
        "action": "enqueue",
        "website": website or "",
        "original_url": page_url or "",
        "name": title or "",
        "thumbnail": thumbnail or "",
    }
    return "RunPlugin({}?{})".format(plugin_url, urllib.parse.urlencode(params))


def page_url_from_target(target_url):
    # Plugin URLs keep the page URL in their "url" parameter; anything else is already a page URL.
    target_url = target_url or ""
    parsed = urllib.parse.urlparse(target_url)
    if parsed.scheme != "plugin":
        return target_url
    return urllib.parse.parse_qs(parsed.query).get("url", [""])[0]


def add_download_context(website, context_menu, page_url, title, thumbnail=""):
    items = list(context_menu or [])
    command = download_command(sys.argv[0], website.name, page_url, title, thumbnail)
    label = website.addon.getLocalizedString(30633) or "Download video"
    items.append((label, command))
    return items


def _notify(message, error=False):
    icon = xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO
    xbmcgui.Dialog().notification("AdultHideout", str(message), icon, 5000)


# Known block pages, checked when a site's resolver finds no stream.
BLOCK_PAGE_MARKERS = (
    (30846, "This video is members-only on the site. A members login is needed.",
     ("only active members", "only members can", "members-only video", "private video")),
    (30847, "The site is asking for a login before it shows this video.",
     ("log in to watch", "login required", "please log in or sign up")),
    (30848, "The site is blocking this connection (IP limit). Try another network.",
     ("ip-limit", "ip limit", "your ip has been")),
)


def _diagnose_page(page_url):
    """Explain why a page has no stream, using the page's own wording. Returns "" when unsure."""
    if not page_url:
        return ""
    request = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            text = response.read(400000).decode("utf-8", "replace").lower()
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return _lang(30849, "The video page is gone (HTTP {}).", exc.code)
        return ""
    except Exception:
        return ""
    for message_id, fallback, markers in BLOCK_PAGE_MARKERS:
        if any(marker in text for marker in markers):
            return _lang(message_id, fallback)
    return ""


def _resolve_failure_message(website, page_url):
    # A site's own message wins; otherwise look at the page; otherwise the generic text.
    return (
        getattr(website, "download_error", "")
        or _diagnose_page(page_url)
        or _lang(30753, "Could not resolve a downloadable stream.")
    )


def _setting(name, fallback=""):
    try:
        value = _addon().getSetting(name)
        return value if value != "" else fallback
    except Exception:
        return fallback


def _is_vfs(path):
    return (path or "").lower().startswith(VFS_PREFIXES)


def _join_path(folder, name):
    if _is_vfs(folder):
        return folder.rstrip("/\\") + "/" + name
    return os.path.join(xbmcvfs.translatePath(folder), name)


def _safe_filename(value):
    value = re.sub(r"\[[^\]]+\]", " ", value or "")
    value = re.sub(r"[\\/:*?\"<>|]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return (value or "video")[:120]


def _extension(stream_url, explicit=""):
    explicit = (explicit or "").lower().lstrip(".")
    if explicit in VIDEO_EXTENSIONS:
        return explicit
    path = urllib.parse.urlparse(stream_url or "").path.lower()
    if ".m3u8" in path or ".mpd" in path:
        return "mp4"
    match = re.search(r"\.([a-z0-9]{2,5})$", path)
    if match and match.group(1) in VIDEO_EXTENSIONS:
        return match.group(1)
    return "mp4"


def _looks_hls(url):
    lowered = (url or "").lower()
    return ".m3u8" in lowered or ".mpd" in lowered


def _unique_destination(folder, filename):
    candidate = _join_path(folder, filename)
    if not xbmcvfs.exists(candidate):
        return candidate
    root, ext = os.path.splitext(filename)
    index = 2
    while True:
        candidate = _join_path(folder, "{} ({}){}".format(root, index, ext))
        if not xbmcvfs.exists(candidate):
            return candidate
        index += 1


def _write_probe(folder):
    probe = _join_path(folder, ".adulthideout-write-test-{}.tmp".format(uuid.uuid4().hex[:8]))
    try:
        if _is_vfs(folder):
            if not xbmcvfs.exists(folder):
                xbmcvfs.mkdirs(folder)
            handle = xbmcvfs.File(probe, "w")
            written = handle.write("AdultHideout")
            handle.close()
            ok = bool(written) and xbmcvfs.exists(probe)
            xbmcvfs.delete(probe)
            return ok
        path = xbmcvfs.translatePath(folder)
        os.makedirs(path, exist_ok=True)
        with open(probe, "wb") as handle:
            handle.write(b"AdultHideout")
        os.remove(probe)
        return True
    except Exception as exc:
        xbmc.log("[AdultHideout][downloads] destination probe failed: {}".format(exc), xbmc.LOGWARNING)
        try:
            xbmcvfs.delete(probe)
        except Exception:
            pass
        return False


def _kodi_safe_download_folder():
    path = _profile_path("downloads", "files")
    os.makedirs(path, exist_ok=True)
    return path


def _browse_download_folder(heading):
    try:
        return xbmcgui.Dialog().browseSingle(3, heading, "files", "", False, False, "")
    except AttributeError:
        return xbmcgui.Dialog().browse(3, heading, "files")


def ensure_download_folder(interactive=True):
    addon = _addon()
    folder = (addon.getSetting("download_folder") or addon.getSetting("ffmpeg_download_folder") or "").strip()
    if folder and _write_probe(folder):
        if not addon.getSetting("download_folder"):
            addon.setSetting("download_folder", folder)
        return folder
    if not interactive:
        return ""
    heading = addon.getLocalizedString(30648) or "Choose a download folder"
    if folder:
        xbmcgui.Dialog().ok(
            "AdultHideout",
            addon.getLocalizedString(30672) or "AdultHideout cannot write to the configured download folder.",
        )

    while True:
        choice = xbmcgui.Dialog().select(
            addon.getLocalizedString(30673) or "Download storage",
            [
                addon.getLocalizedString(30674) or "Choose another folder",
                addon.getLocalizedString(30675) or "Use Kodi-safe storage",
                addon.getLocalizedString(30676) or "Cancel",
            ],
        )
        if choice < 0 or choice == 2:
            return ""
        if choice == 1:
            folder = _kodi_safe_download_folder()
        else:
            folder = (_browse_download_folder(heading) or "").strip()
            if not folder:
                continue

        if _write_probe(folder):
            addon.setSetting("download_folder", folder)
            if choice == 1:
                _notify(addon.getLocalizedString(30677) or "Kodi-safe download storage selected.")
            return folder

        xbmcgui.Dialog().ok(
            "AdultHideout",
            addon.getLocalizedString(30678) or "Kodi cannot write to this folder. Choose another folder or use Kodi-safe storage.",
        )


def normalize_resolved(result):
    url = None
    headers = {}
    extension = ""
    options = {}

    if isinstance(result, dict):
        url = result.get("url")
        headers = dict(result.get("headers") or {})
        extension = result.get("extension") or ""
        options = {
            "hls_proxy": bool(result.get("hls_proxy")),
            "preserve_query": bool(result.get("preserve_query")),
        }
        if result.get("local_hls_spec"):
            options["local_hls_spec"] = result["local_hls_spec"]
    elif isinstance(result, (tuple, list)):
        url = result[0] if len(result) > 0 else None
        headers = dict(result[1] or {}) if len(result) > 1 and result[1] else {}
        extension = result[2] if len(result) > 2 and result[2] else ""
    elif isinstance(result, str):
        url = result

    if isinstance(url, str) and "|" in url:
        base_url, _, pipe_q = url.partition("|")
        for key, value in urllib.parse.parse_qsl(pipe_q, keep_blank_values=False):
            if key and value and not any(str(existing).lower() == key.lower() for existing in headers):
                headers[key] = value
        url = base_url.strip()

    if isinstance(url, str) and url:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        if host in ("127.0.0.1", "localhost", "::1"):
            path = (parsed.path or "").lower()
            if parsed.port == 8191 and path.startswith(("/stream", "/proxy")):
                qs = urllib.parse.parse_qs(parsed.query)
                upstream = (qs.get("url") or qs.get("u") or [""])[0].strip()
                referer = (qs.get("r") or qs.get("referer") or [""])[0].strip()
                if referer and not any(str(k).lower() == "referer" for k in headers):
                    headers["Referer"] = referer
                if path.startswith("/stream"):
                    options["hls_proxy"] = True
                url = upstream or None
            else:
                unwrapped = None
                try:
                    from resources.lib.resolvers.local_hls_proxy import unwrap_local_proxy
                    unwrapped = unwrap_local_proxy(url, stop=True)
                except Exception:
                    unwrapped = None
                if unwrapped:
                    url = unwrapped.get("url")
                    for key, value in (unwrapped.get("headers") or {}).items():
                        if key and value and not any(str(existing).lower() == str(key).lower() for existing in headers):
                            headers[key] = value
                    extension = unwrapped.get("extension") or extension or "m3u8"
                    options["hls_proxy"] = bool(options.get("hls_proxy") or unwrapped.get("hls_proxy"))
                    options["preserve_query"] = bool(options.get("preserve_query") or unwrapped.get("preserve_query"))
                    if unwrapped.get("local_hls_spec"):
                        options["local_hls_spec"] = unwrapped["local_hls_spec"]

        if url:
            final_host = (urllib.parse.urlparse(url).hostname or "").lower()
            if final_host in ("127.0.0.1", "localhost", "::1") and not options.get("local_hls_spec"):
                return None, {}, "", {}

    return url, headers, extension, options


def _backend_for(stream_url, is_hls=None):
    values = ("auto", "internal", "ffmpeg", "aria2", "jdownloader")
    try:
        index = int(_setting("download_backend", "0"))
    except ValueError:
        index = 0
    requested = values[index] if 0 <= index < len(values) else "auto"
    if requested == "auto":
        if is_hls is None:
            is_hls = _looks_hls(stream_url)
        return "ffmpeg" if is_hls else "internal"
    return requested


def _resolve_ffmpeg():
    configured = _setting("ffmpeg_path").strip().strip('"')
    if configured:
        configured = xbmcvfs.translatePath(configured)
        if os.path.isfile(configured):
            return configured
    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _confirm_before_download_enabled():
    value = str(_setting("download_confirm_before_start", "true")).strip().lower()
    return value not in ("false", "0", "no", "off")


def _session_for_probe(requests_mod, stream_url, headers):
    session = requests_mod.Session()
    req_headers = dict(headers or {})
    cookie_key = next((k for k in req_headers if str(k).lower() == "cookie"), None)
    if cookie_key:
        cookie_raw = req_headers.pop(cookie_key) or ""
        host = (urllib.parse.urlparse(stream_url or "").hostname or "").lower()
        parts = host.split(".")
        is_ip = all(p.isdigit() for p in parts) if parts else True
        domain = ("." + ".".join(parts[-2:])) if (len(parts) >= 2 and not is_ip) else host
        for pair in str(cookie_raw).split(";"):
            name, sep, value = pair.strip().partition("=")
            if sep and name:
                kwargs = {"path": "/"}
                if domain:
                    kwargs["domain"] = domain
                session.cookies.set(name, value, **kwargs)
    return session, req_headers


def _parse_content_range_total(header_value):
    text = str(header_value or "").strip()
    if "/" not in text:
        return None
    total = text.rsplit("/", 1)[-1].strip()
    if total.isdigit():
        val = int(total)
        return val if val > 0 else None
    return None


def _estimate_hls_playlist_bytes(session, req_headers, text, base_url, preserve_query=False, bandwidth=0, timeout=4):
    if "#EXT-X-STREAM-INF" in (text or ""):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        best = None
        for idx, line in enumerate(lines):
            if not line.startswith("#EXT-X-STREAM-INF"):
                continue
            uri = None
            for next_idx in range(idx + 1, len(lines)):
                if not lines[next_idx].startswith("#"):
                    uri = lines[next_idx]
                    break
            if not uri:
                continue
            res_h = 0
            res_m = re.search(r"RESOLUTION=\d+x(\d+)", line, re.IGNORECASE)
            if res_m:
                res_h = int(res_m.group(1))
            bw = 0
            bw_m = re.search(r"(?:AVERAGE-BANDWIDTH|BANDWIDTH)=(\d+)", line, re.IGNORECASE)
            if bw_m:
                bw = int(bw_m.group(1))
            if best is None or (res_h, bw) > (best[0], best[1]):
                best = (res_h, bw, uri)
        if best is not None:
            variant_url = urllib.parse.urljoin(base_url, best[2])
            if preserve_query:
                pq = urllib.parse.urlparse(base_url).query
                vp = urllib.parse.urlparse(variant_url)
                if pq and not vp.query:
                    variant_url = urllib.parse.urlunparse(vp._replace(query=pq))
            try:
                vr = session.get(variant_url, headers=req_headers, timeout=(timeout, timeout), allow_redirects=True)
                if vr.status_code in (200, 206) and (vr.text or "").lstrip().startswith("#EXTM3U"):
                    text = vr.text
                    base_url = getattr(vr, "url", None) or variant_url
                    if best[1] > 0:
                        bandwidth = best[1]
            except Exception:
                pass

    segments = []
    total_duration = 0.0
    pending_dur = 0.0
    for raw_line in (text or "").splitlines():
        sline = raw_line.strip()
        if not sline:
            continue
        if sline.startswith("#EXTINF:"):
            dur_str = sline[8:].split(",", 1)[0].strip()
            try:
                pending_dur = float(dur_str)
            except (TypeError, ValueError):
                pending_dur = 0.0
            continue
        if sline.startswith("#"):
            continue
        seg_url = urllib.parse.urljoin(base_url, sline)
        if preserve_query:
            pq = urllib.parse.urlparse(base_url).query
            sp = urllib.parse.urlparse(seg_url)
            if pq and not sp.query:
                seg_url = urllib.parse.urlunparse(sp._replace(query=pq))
        segments.append((pending_dur, seg_url))
        total_duration += pending_dur
        pending_dur = 0.0

    if bandwidth > 0 and total_duration > 0:
        return int(total_duration * bandwidth / 8.0)

    if segments:
        sample_dur, sample_url = segments[len(segments) // 2]
        seg_bytes = None
        try:
            hr = session.head(sample_url, headers=req_headers, timeout=(3, 4), allow_redirects=True)
            if hr.status_code in (200, 206):
                cl = hr.headers.get("Content-Length") or ""
                if cl.isdigit() and int(cl) > 0:
                    seg_bytes = int(cl)
        except Exception:
            pass
        if not seg_bytes:
            try:
                range_hdrs = dict(req_headers)
                range_hdrs["Range"] = "bytes=0-0"
                gr = session.get(sample_url, headers=range_hdrs, stream=True, timeout=(3, 4), allow_redirects=True)
                try:
                    if gr.status_code in (200, 206):
                        seg_bytes = _parse_content_range_total(gr.headers.get("Content-Range"))
                        if not seg_bytes and gr.status_code == 200:
                            cl = gr.headers.get("Content-Length") or ""
                            if cl.isdigit() and int(cl) > 0:
                                seg_bytes = int(cl)
                finally:
                    gr.close()
            except Exception:
                pass
        if seg_bytes and seg_bytes > 0:
            if sample_dur > 0 and total_duration > 0:
                return int(seg_bytes * (total_duration / sample_dur))
            return int(seg_bytes * len(segments))
    return None


def _probe_download_size(stream_url, headers=None, is_hls=False, preserve_query=False, local_hls_spec=None, timeout=5):
    result = {"size_bytes": None, "estimated": False, "detected_hls": bool(is_hls), "final_url": None}
    try:
        if local_hls_spec:
            kind = local_hls_spec.get("kind")
            if kind == "xtremestream":
                manifest = local_hls_spec.get("manifest") or {}
                best = None
                for q_key, info in manifest.items():
                    if q_key == "cdn" or not isinstance(info, dict):
                        continue
                    durs = info.get("durs") or []
                    if not durs:
                        continue
                    try:
                        score = int(re.sub(r"\D+", "", str(q_key)) or "0")
                    except ValueError:
                        score = 0
                    if best is None or score > best[0]:
                        best = (score, info)
                if best is not None:
                    total_dur = sum(float(d) for d in (best[1].get("durs") or []))
                    bw = int(best[1].get("bw") or 0)
                    if total_dur > 0 and bw > 0:
                        result["size_bytes"] = int(total_dur * bw / 8.0)
                        result["estimated"] = True
                result["detected_hls"] = True
                return result
            if kind == "local_hls" and local_hls_spec.get("static_playlist"):
                try:
                    import requests
                except ImportError:
                    from resources.lib.vendor import requests
                session, req_headers = _session_for_probe(requests, local_hls_spec.get("base_url") or "", local_hls_spec.get("headers") or {})
                try:
                    est = _estimate_hls_playlist_bytes(
                        session,
                        req_headers,
                        local_hls_spec["static_playlist"],
                        local_hls_spec.get("base_url") or stream_url or "",
                        preserve_query=preserve_query,
                        timeout=4,
                    )
                    if est:
                        result["size_bytes"] = est
                        result["estimated"] = True
                finally:
                    session.close()
                result["detected_hls"] = True
                return result

        if ".mpd" in (stream_url or "").lower():
            result["detected_hls"] = True
            return result

        try:
            import requests
        except ImportError:
            from resources.lib.vendor import requests
        try:
            from resources.lib.core_transport import _install_browser_tls, bypass
            _install_browser_tls()
        except Exception:
            import contextlib
            bypass = contextlib.nullcontext

        session, req_headers = _session_for_probe(requests, stream_url, headers)
        try:
            with bypass():
                if not is_hls:
                    try:
                        hr = session.head(stream_url, headers=req_headers, timeout=(4, timeout), allow_redirects=True)
                        ct = (hr.headers.get("Content-Type") or "").lower()
                        if "mpegurl" in ct or "dash+xml" in ct:
                            result["detected_hls"] = True
                            result["final_url"] = getattr(hr, "url", None) or stream_url
                        elif hr.status_code in (200, 206):
                            cl = hr.headers.get("Content-Length") or ""
                            if cl.isdigit() and int(cl) > 0:
                                result["size_bytes"] = int(cl)
                                result["final_url"] = getattr(hr, "url", None) or stream_url
                                return result
                    except Exception:
                        pass

                    if not result["detected_hls"]:
                        try:
                            range_hdrs = dict(req_headers)
                            range_hdrs["Range"] = "bytes=0-1023"
                            gr = session.get(stream_url, headers=range_hdrs, stream=True, timeout=(4, timeout), allow_redirects=True)
                            try:
                                ct = (gr.headers.get("Content-Type") or "").lower()
                                chunk = b""
                                for part in gr.iter_content(chunk_size=1024):
                                    if part:
                                        chunk = part
                                        break
                                head_low = chunk.lstrip()[:512].lower()
                                if "mpegurl" in ct or "dash+xml" in ct or chunk.lstrip().startswith(b"#EXTM3U") or b"<mpd" in head_low:
                                    result["detected_hls"] = True
                                    result["final_url"] = getattr(gr, "url", None) or stream_url
                                elif gr.status_code in (200, 206):
                                    total = _parse_content_range_total(gr.headers.get("Content-Range"))
                                    if not total and gr.status_code == 200:
                                        cl = gr.headers.get("Content-Length") or ""
                                        if cl.isdigit() and int(cl) > 0:
                                            total = int(cl)
                                    if total:
                                        result["size_bytes"] = total
                                        result["final_url"] = getattr(gr, "url", None) or stream_url
                                        return result
                            finally:
                                gr.close()
                        except Exception:
                            pass

                if is_hls or result["detected_hls"]:
                    target = result["final_url"] or stream_url
                    if ".mpd" in (target or "").lower():
                        result["detected_hls"] = True
                        return result
                    mr = session.get(target, headers=req_headers, timeout=(4, timeout), allow_redirects=True)
                    if mr.status_code in (200, 206) and (mr.text or "").lstrip().startswith("#EXTM3U"):
                        murl = getattr(mr, "url", None) or target
                        result["final_url"] = murl
                        est = _estimate_hls_playlist_bytes(session, req_headers, mr.text, murl, preserve_query=preserve_query, timeout=4)
                        if est:
                            result["size_bytes"] = est
                            result["estimated"] = True
        finally:
            try:
                session.close()
            except Exception:
                pass
    except Exception:
        pass
    return result


def _free_space_bytes(folder):
    if not folder or _is_vfs(folder):
        return None
    try:
        return int(shutil.disk_usage(xbmcvfs.translatePath(folder)).free)
    except Exception:
        return None


def _confirm_download(filename, folder, size_info, is_hls=False):
    size_bytes = (size_info or {}).get("size_bytes")
    if size_bytes:
        if size_info.get("estimated"):
            size_text = _lang(31034, "~{} (estimated)", _format_size(size_bytes))
        else:
            size_text = _format_size(size_bytes)
    else:
        size_text = _lang(31035, "Unknown") + (" (HLS)" if is_hls else "")

    lines = [
        "{}: {}".format(_lang(31032, "File"), filename),
        "{}: {}".format(_lang(31033, "Size"), size_text),
    ]
    free_bytes = _free_space_bytes(folder)
    if free_bytes is not None:
        lines.append("{}: {}".format(_lang(31036, "Free space"), _format_size(free_bytes)))
    lines.append("")
    lines.append(_lang(31037, "Start download?"))

    heading = _lang(31031, "Confirm Download")
    message = "\n".join(lines)
    dialog = xbmcgui.Dialog()
    try:
        return bool(dialog.yesno(heading, message, nolabel=_lang(31039, "Cancel"), yeslabel=_lang(31038, "Download")))
    except TypeError:
        return bool(dialog.yesno(heading, message))


def enqueue_download(website, page_url, title="", thumbnail=""):
    folder = ensure_download_folder(interactive=True)
    xbmc.log("[AdultHideout][downloads] enqueue folder={!r} site={} url={}".format(folder, website.name, page_url), xbmc.LOGINFO)
    if not folder:
        return False
    resolver = getattr(website, "resolve_recording_stream", None)
    if not resolver:
        _notify(_lang(30753, "Could not resolve a downloadable stream."), error=True)
        return False
    try:
        stream_url, headers, explicit_extension, resolved_options = normalize_resolved(resolver(page_url))
    except Exception as exc:
        xbmc.log("[AdultHideout][downloads] resolve failed: {}".format(exc), xbmc.LOGERROR)
        stream_url = None
        headers = {}
        explicit_extension = ""
        resolved_options = {}
    # Stream links are signed, so only the host goes to the log.
    xbmc.log("[AdultHideout][downloads] enqueue resolved host={} headers={}".format(urllib.parse.urlsplit(stream_url or "").netloc, sorted((headers or {}).keys())), xbmc.LOGINFO)
    if not stream_url:
        _notify(_resolve_failure_message(website, page_url), error=True)
        return False

    is_hls = (
        _looks_hls(stream_url)
        or explicit_extension.lower() in ("m3u8", "mpd")
        or bool(resolved_options.get("hls_proxy"))
        or bool(resolved_options.get("local_hls_spec"))
    )
    backend = _backend_for(stream_url, is_hls=is_hls)
    if backend == "internal" and is_hls:
        _notify(_addon().getLocalizedString(30661) or "HLS downloads require FFmpeg.", error=True)
        return False
    if backend == "ffmpeg" and not _resolve_ffmpeg():
        _notify(_addon().getLocalizedString(30635) or "FFmpeg executable was not found.", error=True)
        return False

    extension = _extension(stream_url, explicit_extension)
    filename = _safe_filename(title or website.name) + "." + extension
    size_info = None
    if _confirm_before_download_enabled():
        size_info = _probe_download_size(
            stream_url,
            headers=headers,
            is_hls=is_hls,
            preserve_query=bool(resolved_options.get("preserve_query")),
            local_hls_spec=resolved_options.get("local_hls_spec"),
        )
        if not is_hls and size_info.get("detected_hls"):
            is_hls = True
            stream_url = size_info.get("final_url") or stream_url
            backend = _backend_for(stream_url, is_hls=True)
            if backend == "internal" and is_hls:
                _notify(_addon().getLocalizedString(30661) or "HLS downloads require FFmpeg.", error=True)
                return False
            if backend == "ffmpeg" and not _resolve_ffmpeg():
                _notify(_addon().getLocalizedString(30635) or "FFmpeg executable was not found.", error=True)
                return False
            extension = "mp4"
            filename = _safe_filename(title or website.name) + "." + extension
        if not _confirm_download(filename, folder, size_info, is_hls=is_hls):
            return False

    destination = _unique_destination(folder, filename)
    total_bytes = size_info["size_bytes"] if (size_info and size_info.get("size_bytes") and not size_info.get("estimated")) else 0
    job = {
        "id": uuid.uuid4().hex,
        "created": int(time.time()),
        "updated": int(time.time()),
        "status": "queued",
        "backend": backend,
        "title": title or _safe_filename(filename),
        "website": website.name,
        "page_url": page_url or "",
        "stream_url": stream_url,
        "headers": dict(headers or {}),
        "hls_proxy": bool(resolved_options.get("hls_proxy")),
        "preserve_query": bool(resolved_options.get("preserve_query")),
        "local_hls_spec": resolved_options.get("local_hls_spec"),
        "extension": extension,
        "thumbnail": thumbnail or "",
        "folder": folder,
        "destination": destination,
        "progress": 0,
        "downloaded": 0,
        "total": total_bytes,
        "error": "",
        "run_token": uuid.uuid4().hex,
    }
    save_job(job)
    xbmc.log("[AdultHideout][downloads] enqueue saved job {} backend={}".format(job["id"], backend), xbmc.LOGINFO)

    if backend == "aria2":
        return _submit_aria2(job)
    if backend == "jdownloader":
        return _submit_jdownloader(job)
    _notify((_addon().getLocalizedString(30651) or "Download queued: {}").format(job["title"]))
    start_next_download()
    return True


def _json_rpc(url, method, params):
    payload = json.dumps({"jsonrpc": "2.0", "id": str(int(time.time() * 1000)), "method": method, "params": params}).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    if data.get("error"):
        raise RuntimeError(data["error"].get("message") or str(data["error"]))
    return data.get("result")


def _aria2_params(method_params):
    secret = _setting("aria2_secret").strip()
    return (["token:" + secret] if secret else []) + list(method_params)


def _submit_aria2(job):
    endpoint = _setting("aria2_rpc_url", "http://127.0.0.1:6800/jsonrpc").strip()
    options = {"out": os.path.basename(job["destination"])}
    remote_dir = _setting("aria2_directory").strip()
    if remote_dir:
        options["dir"] = remote_dir
    headers = ["{}: {}".format(key, value) for key, value in job.get("headers", {}).items() if value]
    if headers:
        options["header"] = headers
    try:
        gid = _json_rpc(endpoint, "aria2.addUri", _aria2_params([[job["stream_url"]], options]))
        update_job(job["id"], status="submitted", external_id=gid, progress=0)
        _notify((_addon().getLocalizedString(30662) or "Sent to aria2: {}").format(job["title"]))
        return True
    except Exception as exc:
        update_job(job["id"], status="failed", error=str(exc))
        _notify("aria2: {}".format(exc), error=True)
        return False


def _submit_jdownloader(job):
    if job.get("headers"):
        error = _addon().getLocalizedString(30664) or "This stream needs headers that JDownloader cannot receive through Click'n'Load."
        update_job(job["id"], status="failed", error=error)
        _notify(error, error=True)
        return False
    endpoint = _setting("jdownloader_url", "http://127.0.0.1:9666").rstrip("/") + "/flash/add"
    data = urllib.parse.urlencode({"urls": job["stream_url"], "package": "AdultHideout", "source": job.get("page_url", "")}).encode("utf-8")
    try:
        request = urllib.request.Request(endpoint, data=data)
        with urllib.request.urlopen(request, timeout=10) as response:
            answer = response.read().decode("utf-8", "replace").strip().lower()
        if answer and "success" not in answer and "true" not in answer:
            raise RuntimeError(answer[:200])
        update_job(job["id"], status="submitted", external_id="clicknload")
        _notify((_addon().getLocalizedString(30663) or "Sent to JDownloader: {}").format(job["title"]))
        return True
    except Exception as exc:
        update_job(job["id"], status="failed", error=str(exc))
        _notify("JDownloader: {}".format(exc), error=True)
        return False


def refresh_external_job(job):
    if job.get("backend") != "aria2" or job.get("status") not in ("submitted", "running"):
        return job
    gid = job.get("external_id")
    if not gid:
        return job
    try:
        endpoint = _setting("aria2_rpc_url", "http://127.0.0.1:6800/jsonrpc").strip()
        status = _json_rpc(endpoint, "aria2.tellStatus", _aria2_params([gid, ["status", "totalLength", "completedLength", "errorMessage", "files"]]))
        total = int(status.get("totalLength") or 0)
        done = int(status.get("completedLength") or 0)
        state = status.get("status")
        mapped = {"active": "running", "waiting": "submitted", "paused": "submitted", "complete": "complete", "error": "failed", "removed": "cancelled"}.get(state, "submitted")
        changes = {"status": mapped, "total": total, "downloaded": done, "progress": int(done * 100 / total) if total else 0}
        if status.get("errorMessage"):
            changes["error"] = status["errorMessage"]
        files = status.get("files") or []
        if files and files[0].get("path"):
            changes["final_path"] = files[0]["path"]
        return update_job(job["id"], **changes) or job
    except Exception:
        return job


def cancel_job(job_id):
    job = load_job(job_id)
    if not job or job.get("status") in ("complete", "failed", "cancelled"):
        return
    try:
        with open(_cancel_path(job_id), "wb") as handle:
            handle.write(b"cancel")
    except OSError:
        pass
    if job.get("backend") == "aria2" and job.get("external_id"):
        try:
            endpoint = _setting("aria2_rpc_url", "http://127.0.0.1:6800/jsonrpc").strip()
            _json_rpc(endpoint, "aria2.remove", _aria2_params([job["external_id"]]))
        except Exception:
            pass
    update_job(job_id, status="cancelled", error=_lang(30751, "Cancelled by user"))
    start_next_download()


def _load_website_for_download(name):
    # The worker process can import this module without the addon root on sys.path.
    addon_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if addon_root not in sys.path:
        sys.path.insert(0, addon_root)
    from resources.lib.base_website import BaseWebsite

    module = importlib.import_module("resources.websites.{}".format(name))
    for attribute in dir(module):
        candidate = getattr(module, attribute)
        if (
            isinstance(candidate, type)
            and issubclass(candidate, BaseWebsite)
            and candidate is not BaseWebsite
            and candidate.__module__ == module.__name__
        ):
            return candidate(-1)
    raise RuntimeError("Website module could not be loaded: {}".format(name))


def _refresh_job_stream(job):
    try:
        website = _load_website_for_download(job.get("website", ""))
        resolver = getattr(website, "resolve_recording_stream", None)
        if not resolver:
            raise RuntimeError(_lang(30753, "Could not resolve a downloadable stream."))
        stream_url, headers, explicit_extension, resolved_options = normalize_resolved(resolver(job.get("page_url", "")))
        if not stream_url:
            raise RuntimeError(_resolve_failure_message(website, job.get("page_url", "")))

        is_hls = (
        _looks_hls(stream_url)
        or explicit_extension.lower() in ("m3u8", "mpd")
        or bool(resolved_options.get("hls_proxy"))
        or bool(resolved_options.get("local_hls_spec"))
    )
        backend = _backend_for(stream_url, is_hls=is_hls)
        if backend == "internal" and is_hls:
            raise RuntimeError(_addon().getLocalizedString(30661) or "HLS downloads require FFmpeg.")
        if backend == "ffmpeg" and not _resolve_ffmpeg():
            raise RuntimeError(_addon().getLocalizedString(30635) or "FFmpeg executable was not found.")

        job.update({
            "stream_url": stream_url,
            "headers": dict(headers or {}),
            "extension": _extension(stream_url, explicit_extension),
            "backend": backend,
            "hls_proxy": bool(resolved_options.get("hls_proxy")),
            "preserve_query": bool(resolved_options.get("preserve_query")),
            "local_hls_spec": resolved_options.get("local_hls_spec"),
        })
        return True
    except Exception as exc:
        xbmc.log("[AdultHideout][downloads] stream refresh failed: {}".format(exc), xbmc.LOGERROR)
        job.update({"status": "failed", "error": str(exc)})
        save_job(job)
        _notify((_addon().getLocalizedString(30679) or "Could not refresh the download link: {}").format(exc), error=True)
        return False


def retry_job(job_id):
    job = load_job(job_id)
    if not job or job.get("status") not in ("failed", "cancelled"):
        return False
    try:
        os.remove(_cancel_path(job_id))
    except OSError:
        pass
    if not _refresh_job_stream(job):
        return False
    existing = staging_path(job)
    downloaded = os.path.getsize(existing) if os.path.isfile(existing) else 0
    job.update({
        "status": "queued",
        "error": "",
        "progress": 0,
        "downloaded": downloaded,
        "total": 0,
        "speed": 0,
        "eta": 0,
        "run_token": uuid.uuid4().hex,
    })
    save_job(job)
    if job.get("backend") == "aria2":
        return _submit_aria2(job)
    if job.get("backend") == "jdownloader":
        return _submit_jdownloader(job)
    start_next_download()
    return True


def delete_job(job_id):
    job = load_job(job_id)
    if not job:
        return
    if job.get("status") in ("running", "transferring"):
        _notify(_addon().getLocalizedString(30665) or "Cancel the active download before removing it.", error=True)
        return
    try:
        os.remove(_job_path(job_id))
    except OSError:
        pass
    try:
        os.remove(_cancel_path(job_id))
    except OSError:
        pass
    for leftover in (staging_path(job), staging_path(job) + ".log"):
        try:
            if os.path.exists(leftover):
                os.remove(leftover)
        except OSError:
            pass
    start_next_download()


def _format_size(value):
    size = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return "{:.1f} {}".format(size, unit)
        size /= 1024.0
    return "0 B"


def _format_duration(seconds):
    seconds = max(0, int(seconds or 0))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return "{}h {:02d}m".format(hours, minutes)
    if minutes:
        return "{}m {:02d}s".format(minutes, seconds)
    return "{}s".format(seconds)


def show_manager(handle, base_url):
    addon = _addon()
    refresh_url = "{}?mode=31&action=refresh".format(base_url)
    refresh_item = xbmcgui.ListItem(label="[COLOR yellow]{}[/COLOR]".format(addon.getLocalizedString(30654) or "Refresh"))
    xbmcplugin.addDirectoryItem(handle, refresh_url, refresh_item, True)
    for raw_job in list_jobs():
        job = refresh_external_job(raw_job)
        status = job.get("status", "queued")
        status_label = _status_label(status)
        progress = int(job.get("progress") or 0)
        title = job.get("title") or _lang(30747, "Download")
        label = "[{}] {}".format(status_label.upper(), title)
        if status in ("running", "transferring") and job.get("total"):
            label = "[{} {}%] {}".format(status_label.upper(), progress, title)
        item = xbmcgui.ListItem(label=label)
        item.setArt({"thumb": job.get("thumbnail") or "", "icon": job.get("thumbnail") or ""})
        details = "{} / {}".format(_format_size(job.get("downloaded")), _format_size(job.get("total"))) if job.get("total") else _format_size(job.get("downloaded"))
        plot = "{}: {}\n{}: {}\n{}".format(
            _lang(30745, "Backend"), job.get("backend"),
            _lang(30746, "Status"), status_label,
            details,
        )
        if job.get("error"):
            plot += "\n" + job["error"]
        from resources.lib.kodi_compat import set_video_info
        set_video_info(item, {"title": title, "plot": plot})
        menu = []
        if status not in ("complete", "failed", "cancelled"):
            menu.append((addon.getLocalizedString(30655) or "Cancel download", "RunPlugin({}?mode=31&action=cancel&job_id={})".format(base_url, job["id"])))
        else:
            if status in ("failed", "cancelled"):
                menu.append((addon.getLocalizedString(30667) or "Retry download", "RunPlugin({}?mode=31&action=retry&job_id={})".format(base_url, job["id"])))
            menu.append((addon.getLocalizedString(30656) or "Remove entry", "RunPlugin({}?mode=31&action=delete_job&job_id={})".format(base_url, job["id"])))
        item.addContextMenuItems(menu)
        playable = status == "complete" and bool(job.get("final_path")) and xbmcvfs.exists(job.get("final_path"))
        if playable:
            item.setProperty("IsPlayable", "true")
            xbmcplugin.addDirectoryItem(handle, job["final_path"], item, False)
        else:
            xbmcplugin.addDirectoryItem(handle, "", item, False)
    xbmcplugin.setContent(handle, "videos")
    xbmcplugin.endOfDirectory(handle, succeeded=True, cacheToDisc=False)


def handle_manager_action(handle, base_url, action, params):
    if action == "cancel":
        cancel_job(params.get("job_id", ""))
        xbmc.executebuiltin("Container.Refresh")
        xbmcplugin.endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=False)
        return
    if action == "delete_job":
        delete_job(params.get("job_id", ""))
        xbmc.executebuiltin("Container.Refresh")
        xbmcplugin.endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=False)
        return
    if action == "retry":
        retry_job(params.get("job_id", ""))
        xbmc.executebuiltin("Container.Refresh")
        xbmcplugin.endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=False)
        return
    show_manager(handle, base_url)


def ffmpeg_path():
    return _resolve_ffmpeg()


def staging_path(job):
    filename = "{}.part.{}".format(job["id"], job.get("extension") or "mp4")
    return os.path.join(_staging_dir(), filename)


def mark_cancelled(job_id, run_token):
    job = load_job(job_id)
    if not job or job.get("run_token") != run_token or not is_cancel_requested(job_id):
        return
    job.update({"status": "cancelled", "error": _lang(30751, "Cancelled by user")})
    save_job(job)


def write_metadata(job, final_path):
    metadata = {
        "title": job.get("title") or "",
        "website": job.get("website") or "",
        "source": job.get("page_url") or "",
        "thumbnail": job.get("thumbnail") or "",
        "downloaded": int(time.time()),
    }
    target = final_path + ".ah.json"
    try:
        handle = xbmcvfs.File(target, "w")
        handle.write(json.dumps(metadata, ensure_ascii=False, indent=2))
        handle.close()
    except Exception as exc:
        xbmc.log("[AdultHideout][downloads] metadata write failed: {}".format(exc), xbmc.LOGWARNING)


def finalize_file(job, staging_file, run_token=""):
    destination = job["destination"]
    if run_token:
        update_job_for_run(job["id"], run_token, status="transferring", progress=100)
    else:
        update_job(job["id"], status="transferring", progress=100)
    if _is_vfs(destination):
        if not xbmcvfs.copy(staging_file, destination):
            raise RuntimeError("Could not copy completed download to {}".format(destination))
        try:
            os.remove(staging_file)
        except OSError:
            pass
    else:
        parent = os.path.dirname(destination)
        os.makedirs(parent, exist_ok=True)
        try:
            os.replace(staging_file, destination)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise

            # Android commonly exposes Kodi's profile and public media folders
            # through different filesystems. Copy into the destination folder
            # first, verify it, then rename locally so incomplete files never
            # appear under their final name.
            transfer_file = "{}.{}.part".format(destination, job["id"])
            try:
                if os.path.exists(transfer_file):
                    os.remove(transfer_file)
                source_size = os.path.getsize(staging_file)
                shutil.copyfile(staging_file, transfer_file)
                if os.path.getsize(transfer_file) != source_size:
                    raise RuntimeError("Completed download could not be verified after transfer")
                os.replace(transfer_file, destination)
                os.remove(staging_file)
            except Exception:
                try:
                    if os.path.exists(transfer_file):
                        os.remove(transfer_file)
                except OSError:
                    pass
                raise
    write_metadata(job, destination)
    return destination


def build_ffmpeg_command(job, output_path):
    command = [ffmpeg_path(), "-hide_banner", "-y", "-loglevel", "warning"]
    headers = dict(job.get("headers") or {})
    if headers.get("User-Agent"):
        command.extend(["-user_agent", headers.pop("User-Agent")])
    if headers.get("Referer"):
        command.extend(["-referer", headers.pop("Referer")])
    header_lines = ["{}: {}".format(key, value) for key, value in headers.items() if value]
    if header_lines:
        command.extend(["-headers", "\r\n".join(header_lines) + "\r\n"])
    command.extend(["-i", job["stream_url"], "-c", "copy", output_path])
    return command


def hidden_process_options():
    startupinfo = None
    creationflags = 0
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return startupinfo, creationflags
