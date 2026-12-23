# -*- coding: utf-8 -*-
import html
import importlib
import time
import urllib.parse
import urllib.error
import urllib.request

import xbmc
import xbmcaddon

from resources.lib.resolvers import resolver_utils


RESOLVERS = [
    {
        "key": "recordplay",
        "setting": "",
        "module": "recordplay_resolver",
        "hosts": ("recordplay.biz", "playrecord.biz", "playerrecord.cfd"),
    },
    {
        "key": "loadvid",
        "setting": "",
        "module": "loadvid_resolver",
        "hosts": ("loadvid.com",),
    },
    {
        "key": "upload18",
        "setting": "",
        "module": "upload18_resolver",
        "hosts": ("upload18.org",),
    },
    {
        "key": "avseeks",
        "setting": "",
        "module": "avseeks_resolver",
        "hosts": ("av.seeks.cloud",),
    },
    {
        "key": "gupload",
        "setting": "",
        "module": "gupload_resolver",
        "hosts": ("gupload.xyz",),
    },
    {
        "key": "vsonic",
        "setting": "resolver_enable_vsonic",
        "module": "vsonic_resolver",
        "hosts": ("vsonic.click", "vsonic", "vixeo.io"),
    },
    {
        "key": "hglink",
        "setting": "resolver_enable_hglink",
        "module": "hglink_resolver",
        "hosts": ("hglink.to", "hanerix.com", "hgcloud.to", "74k.io"),
    },
    {
        "key": "vidara",
        "setting": "",
        "module": "vidara_resolver",
        "hosts": ("vidara.to", "vidara.so", "vidara.net", "vidara.org", "vidara"),
    },
    {
        "key": "luvstream",
        "setting": "",
        "module": "luvstream_resolver",
        "hosts": ("luvstream.cc", "luvstream"),
    },
    {
        "key": "upbolt",
        "setting": "",
        "module": "upbolt_resolver",
        "hosts": ("upbolt.to", "upbolt.net", "upbolt.org", "upbolt.com", "upbolt"),
    },
    {
        "key": "veev",
        "setting": "",
        "module": "veev_resolver",
        "hosts": ("veev.to", "veev.pro", "poophq.com", "doods.to"),
    },
    {
        "key": "doodstream",
        "setting": "resolver_enable_doodstream",
        "module": "doodstream_resolver",
        "hosts": (
            "dood", "dooood", "dsvplay", "ds2play", "myvidplay", "playmogo.com", "vide0.net", "vidply.com",
            "dood.stream", "dood.li", "doodstream.link", "doodstream.co",
            "d000d.com", "d0000d.com", "d0o0d.com", "do0od.com", "my3cloud.com", "do7go.com", "dooodster.com",
        ),
    },
    {
        "key": "streamtape",
        "setting": "resolver_enable_streamtape",
        "module": "streamtape_resolver",
        "hosts": ("streamtape", "stape"),
    },
    {
        "key": "turboplayers",
        "setting": "resolver_enable_turboplayers",
        "module": "turboplayers_resolver",
        "hosts": ("turboplayers.xyz", "turboviplay.com"),
    },
    {
        "key": "vidhide",
        "setting": "resolver_enable_vidhide",
        "module": "vidhide_resolver",
        "hosts": (
            "vidhide.com", "vidhidepre.com", "minochinos.com",
            "callistanise.com", "sunflowercreativeworks.cyou", "ryderjet.com",
            "morencius.com", "javclan.com",
        ),
    },
    {
        "key": "voe",
        "setting": "resolver_enable_voe",
        "module": "voesx_resolver",
        "hosts": (
            "voe.sx", "voe-unblock", "voeunblock", "un-block-voe",
            "v-o-e-unblock", "audaciousdefaulthouse.com",
            "launchreliantcleaverriver.com", "fittingcentermondaysunday.com",
            "matthewhotelscience.com", "hentaisword.com",
        ),
    },
    {
        "key": "mixdrop",
        "setting": "resolver_enable_mixdrop",
        "module": "mixdrop_resolver",
        "hosts": ("mixdrop", "m1xdrop", "mxdrop", "miiixdrop"),
    },
    {
        "key": "mydaddy",
        "setting": "resolver_enable_mydaddy",
        "module": "mydaddy_resolver",
        "hosts": ("mydaddy.cc", "mydaddy", "myxstudio.top"),
    },
    {
        "key": "88z",
        "setting": "resolver_enable_88z",
        "module": "eightyeightz_resolver",
        "hosts": ("88z.io", "65s.io", "38x.io"),
    },
    {
        "key": "byse_frontend",
        "setting": "",
        "module": "byse_frontend_resolver",
        "hosts": ("klcams.com", "klcams", "bysewihe.com", "bysewihe"),
    },
    {
        "key": "lulustream",
        "setting": "resolver_enable_lulustream",
        "module": "lulustream_resolver",
        "hosts": ("lulu", "lulustream", "luluvdo", "lplaygo.com", "lplaygo", "luplaylu.com", "luplaylu", "xxvideoss.net"),
    },
    {
        "key": "vtube",
        "setting": "resolver_enable_vtube",
        "module": "vtube_resolver",
        "hosts": ("vtube.to", "vtplay.net", "vtbe.net", "vtbe.to", "vtube.network", "nuvorel.top"),
    },
    {
        "key": "vidello",
        "setting": "resolver_enable_vidello",
        "module": "vidello_resolver",
        "hosts": ("vidello.net",),
    },
    {
        "key": "dirtyvideo",
        "setting": "resolver_enable_dirtyvideo",
        "module": "dirtyvideo_resolver",
        "hosts": (
            "dirtyvideo.fun", "dirtyvideo", "netu.ac", "netu.tv", "netu.to",
            "waaw.ac", "waaw.tv", "waaw.to", "hqq.ac", "hqq.tv", "hqq.to",
        ),
    },
    {
        "key": "bigwarp",
        "setting": "resolver_enable_bigwarp",
        "module": "bigwarp_resolver",
        "hosts": ("bigwarp", "bgwp"),
    },
    {
        "key": "tubexplayer",
        "setting": "resolver_enable_tubexplayer",
        "module": "tubexplayer_resolver",
        "hosts": ("tubexplayer.com", "tubexplayer"),
    },
    {
        "key": "watchstreamhd",
        "setting": "resolver_enable_watchstreamhd",
        "module": "watchstreamhd_resolver",
        "hosts": ("watchstreamhd.com", "watchstreamhd", "video-mart.com", "videostreamingworld.com"),
    },
    {
        "key": "txxxembed",
        "setting": "",
        "module": "txxxembed_resolver",
        "hosts": ("videohotmovs.com", "videopornl.com", "pornl.com"),
    },
    {
        "key": "streamcash",
        "setting": "",
        "module": "streamcash_resolver",
        "hosts": ("streamcash.to", "streamcash"),
    },
    {
        "key": "xtremestream",
        "setting": "",
        "module": "xtremestream_resolver",
        "hosts": ("xtremestream.xyz", "xtremestream"),
    },
    {
        "key": "pornflicks",
        "setting": "",
        "module": "pornflicks_resolver",
        "hosts": ("pornflicks.tv", "oisauh.co"),
    },
]

PREFERRED_KEYS = [
    None,
    "hglink",
    "doodstream",
    "streamtape",
    "turboplayers",
    "vidhide",
    "voe",
    "mixdrop",
    "lulustream",
    "vtube",
    "vidello",
    "dirtyvideo",
    "mydaddy",
    "88z",
    "tubexplayer",
    "watchstreamhd",
    "bigwarp",
    "vsonic",
]

SKIP_PREFLIGHT_KEYS = ("veev", "lulustream", "88z")

_PREFERRED_ALIASES = {
    "": None,
    "default": None,
    "hglink": "hglink",
    "dood": "doodstream",
    "doodstream": "doodstream",
    "streamtape": "streamtape",
    "turboplayers": "turboplayers",
    "vidhide": "vidhide",
    "voe": "voe",
    "voe.sx": "voe",
    "mixdrop": "mixdrop",
    "lulu": "lulustream",
    "lulustream": "lulustream",
    "vtube": "vtube",
    "vidello": "vidello",
    "netu": "dirtyvideo",
    "dirtyvideo": "dirtyvideo",
    "waaw": "dirtyvideo",
    "hqq": "dirtyvideo",
    "mydaddy": "mydaddy",
    "88z": "88z",
    "tubexplayer": "tubexplayer",
    "watchstreamhd": "watchstreamhd",
    "bigwarp": "bigwarp",
    "vsonic": "vsonic",
}


def _addon():
    try:
        return xbmcaddon.Addon()
    except Exception:
        return None


def _setting_bool(addon, setting_id, default=True):
    if not setting_id or not addon:
        return default
    try:
        value = addon.getSetting(setting_id)
        if value == "":
            return default
        return value.lower() == "true"
    except Exception:
        return default


def _preferred_key(addon=None):
    addon = addon or _addon()
    raw = ""
    if addon:
        try:
            raw = str(addon.getSetting("resolver_preferred") or "").strip()
        except Exception:
            raw = ""
    if not raw:
        return None
    try:
        index = int(raw)
        if 0 <= index < len(PREFERRED_KEYS):
            return PREFERRED_KEYS[index]
        return None
    except (TypeError, ValueError):
        pass
    lowered = raw.lower()
    if lowered in _PREFERRED_ALIASES:
        return _PREFERRED_ALIASES[lowered]
    return resolver_key_for_label(raw) or None


def _hostname(url):
    try:
        return urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        xbmc.log("[AdultHideout][resolver] Failed to parse hostname from URL: {}".format(url), xbmc.LOGWARNING)
        return ""


def _host_matches(hostname, url, host_key):
    host_key = host_key.lower()
    lowered_url = url.lower()
    return (
        host_key == hostname
        or hostname.endswith("." + host_key)
        or host_key in hostname
        or host_key in lowered_url
    )


def resolver_entry_for_url(url):
    hostname = _hostname(url)
    for entry in RESOLVERS:
        for host_key in entry["hosts"]:
            if _host_matches(hostname, url, host_key):
                return entry
    return None


def resolver_key_for_url(url):
    entry = resolver_entry_for_url(url)
    return entry["key"] if entry else ""


def resolver_entry_for_embed(url):
    """Classify a discovered player link by its hostname, not its path or query."""
    try:
        parts = urllib.parse.urlsplit(url or "")
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    for entry in RESOLVERS:
        for host_key in entry["hosts"]:
            hk = host_key.lower()
            if hk == host or host.endswith("." + hk) or hk in host:
                return entry
    return None


def resolver_key_for_embed(url):
    """Classify a discovered player link by its hostname, not its path or query."""
    entry = resolver_entry_for_embed(url)
    return entry["key"] if entry else ""


def resolver_entry_for_key(key):
    key = (key or "").strip().lower()
    if not key:
        return None
    for entry in RESOLVERS:
        if entry["key"].lower() == key:
            return entry
    return None


def resolver_key_for_label(label):
    token = (label or "").strip().lower()
    if not token:
        return ""
    if token in _PREFERRED_ALIASES:
        return _PREFERRED_ALIASES[token] or ""
    entry = resolver_entry_for_key(token)
    if entry:
        return entry["key"]
    for entry in RESOLVERS:
        for host_key in entry["hosts"]:
            hk = host_key.lower()
            if hk == token or token in hk or hk in token:
                return entry["key"]
    return ""


def is_resolver_key_enabled(key, addon=None):
    if not key:
        return True
    entry = resolver_entry_for_key(key)
    if not entry:
        return True
    return _setting_bool(addon or _addon(), entry.get("setting"), True)


def is_resolver_enabled(url, addon=None):
    entry = resolver_entry_for_embed(url)
    if entry is None and "://" not in str(url or ""):
        entry = resolver_entry_for_key(url) or resolver_entry_for_url(url)
    if not entry:
        return True
    return _setting_bool(addon or _addon(), entry.get("setting"), True)


def resolver_sort_key_for_key(key, addon=None, site_priority=None):
    addon = addon or _addon()
    if not key:
        return 1000
    entry = resolver_entry_for_key(key)
    if not entry:
        return 1000
    if not _setting_bool(addon, entry.get("setting"), True):
        return 2000
    preferred = _preferred_key(addon)
    if preferred and entry["key"] == preferred:
        return -1
    if site_priority:
        normalized = []
        for item in site_priority:
            norm = resolver_key_for_label(item) or str(item).strip().lower()
            if norm not in normalized:
                normalized.append(norm)
        if entry["key"] in normalized:
            return 100 + normalized.index(entry["key"])
        return 500
    return 100


def resolver_sort_key_for_url(url, addon=None, site_priority=None):
    key = resolver_key_for_embed(url)
    if not key and "://" not in str(url or ""):
        key = resolver_key_for_label(url)
    return resolver_sort_key_for_key(key, addon=addon, site_priority=site_priority)


def sort_urls_by_resolver_preference(urls, addon=None, site_priority=None):
    addon = addon or _addon()
    return sorted(
        urls,
        key=lambda item: resolver_sort_key_for_url(item, addon=addon, site_priority=site_priority),
    )


def prepare_candidate_urls(urls, addon=None, site_priority=None, only_known=False):
    if isinstance(urls, (str, bytes)):
        xbmc.log("[AdultHideout][resolver] prepare_candidate_urls received str/bytes instead of list", xbmc.LOGWARNING)
        return []
    addon = addon or _addon()
    deduped = []
    seen = set()
    for raw in urls or []:
        if not isinstance(raw, str):
            continue
        candidate = raw.strip()
        if not candidate.startswith(("http://", "https://")) or candidate in seen:
            continue
        if only_known and not resolver_key_for_embed(candidate):
            continue
        if not is_resolver_enabled(candidate, addon):
            continue
        seen.add(candidate)
        deduped.append(candidate)
    return sort_urls_by_resolver_preference(deduped, addon=addon, site_priority=site_priority)


def resolver_preflight_enabled(addon=None):
    return _setting_bool(addon or _addon(), "resolver_preflight", True)


def _urlopen(req, timeout):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def probe_resolved_stream(url, headers=None, timeout=7):
    if not url:
        return False

    direct_url = url
    request_headers = {}
    if "|" in direct_url:
        direct_url, header_string = direct_url.split("|", 1)
        request_headers.update(dict(urllib.parse.parse_qsl(header_string)))

    if direct_url.startswith("http://127.0.0.1") or direct_url.startswith("http://localhost"):
        return True

    if not direct_url.startswith(("http://", "https://")):
        return False

    request_headers.setdefault("User-Agent", resolver_utils.get_ua())
    request_headers.setdefault("Accept", "*/*")
    request_headers.setdefault("Connection", "close")
    request_headers.setdefault("Range", "bytes=0-65535")
    if headers:
        for key, value in headers.items():
            if value and key.lower() != "accept-encoding":
                request_headers[key] = value
    request_headers["Accept-Encoding"] = "identity"

    start = time.time()
    try:
        req = urllib.request.Request(direct_url, headers=request_headers)
        with _urlopen(req, timeout=timeout) as response:
            status = response.getcode() or 200
            content_type = response.headers.get("Content-Type", "").lower()
            chunk = response.read(65536)

        if response.headers.get("Content-Encoding", "").lower() == "gzip" or chunk.startswith(b"\x1f\x8b"):
            try:
                import zlib
                chunk = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(chunk)
            except Exception:
                pass

        elapsed = time.time() - start
        if status >= 400:
            xbmc.log(
                "[AdultHideout][resolver] Stream preflight failed HTTP {} for {}".format(status, direct_url),
                xbmc.LOGWARNING,
            )
            return False
        if not chunk:
            xbmc.log(
                "[AdultHideout][resolver] Stream preflight failed with empty response for {}".format(direct_url),
                xbmc.LOGWARNING,
            )
            return False

        is_hls = ".m3u8" in direct_url.lower() or "mpegurl" in content_type
        if is_hls and b"#EXTM3U" not in chunk and b"#EXT-X-" not in chunk:
            xbmc.log(
                "[AdultHideout][resolver] Stream preflight rejected non-HLS playlist for {}".format(direct_url),
                xbmc.LOGWARNING,
            )
            return False
        sample = chunk.lstrip().lower()
        looks_like_error_document = (
            content_type.startswith("image/")
            or any(
                bad in content_type
                for bad in ("text/html", "application/json", "text/xml", "application/xml", "text/css", "javascript")
            )
            or ("text/plain" in content_type and sample.startswith((b"<", b"{", b"[")))
            or (
                not is_hls
                and (
                    sample.startswith((b"<!doctype html", b"<html", b"<?xml", b"gif89a", b"gif87a", b"\x89png\r\n"))
                    or len(chunk) < 64
                )
            )
        )
        if not is_hls and looks_like_error_document:
            xbmc.log(
                "[AdultHideout][resolver] Stream preflight rejected non-media content type {} for {}".format(
                    content_type or "unknown", direct_url
                ),
                xbmc.LOGWARNING,
            )
            return False

        xbmc.log(
            "[AdultHideout][resolver] Stream preflight OK in {:.2f}s for {}".format(elapsed, direct_url),
            xbmc.LOGINFO,
        )
        return True
    except urllib.error.HTTPError as exc:
        xbmc.log(
            "[AdultHideout][resolver] Stream preflight HTTPError {} for {}".format(exc.code, direct_url),
            xbmc.LOGWARNING,
        )
    except Exception as exc:
        xbmc.log(
            "[AdultHideout][resolver] Stream preflight failed for {}: {}".format(direct_url, exc),
            xbmc.LOGWARNING,
        )
    return False


def resolve_first_working(urls, referer="", headers=None, addon=None, site_priority=None, only_known=False):
    """Resolve preferred enabled mirrors until one passes the optional probe."""
    if isinstance(urls, (str, bytes)):
        xbmc.log("[AdultHideout][resolver] resolve_first_working received str/bytes instead of list", xbmc.LOGWARNING)
        return "", {}, ""

    addon = addon or _addon()
    candidates = prepare_candidate_urls(urls, addon=addon, site_priority=site_priority, only_known=only_known)
    if not candidates:
        return "", {}, ""

    preferred = _preferred_key(addon)
    if preferred and is_resolver_key_enabled(preferred, addon):
        tier1 = [u for u in candidates if resolver_key_for_embed(u) == preferred]
        tier2 = [u for u in candidates if resolver_key_for_embed(u) != preferred]
        tiers = [t for t in (tier1, tier2) if t]
    else:
        tiers = [candidates]

    preflight = resolver_preflight_enabled(addon)
    core_unreachable = False

    for tier in tiers:
        # 1. Turbo Parallel Resolving via AdultHideout Core (Race-to-Play in < 500ms)
        if not core_unreachable:
            try:
                import json
                payload = json.dumps({
                    "urls": tier,
                    "referer": referer or "",
                    "timeout_ms": 6000,
                    "probe_stream": preflight,
                }).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:8191/resolve",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                )
                with _urlopen(req, timeout=7) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    resolved_stream = data.get("stream_url")
                    if data.get("status") == "ok" and resolved_stream and str(resolved_stream).strip().startswith(("http://", "https://", "//")):
                        stream_url = html.unescape(str(resolved_stream).strip())
                        if stream_url.startswith("//"):
                            stream_url = "https:" + stream_url
                        stream_headers = data.get("headers") or {}
                        winner_candidate = data.get("candidate_url") or tier[0]
                        if is_resolver_enabled(winner_candidate, addon):
                            if not resolver_key_for_embed(winner_candidate) and preflight:
                                if not probe_resolved_stream(stream_url, stream_headers):
                                    winner_candidate = ""
                            if winner_candidate:
                                xbmc.log(
                                    "[AdultHideout][resolver] Core Race-to-Play WON in {}ms ({}) for {}".format(
                                        data.get("elapsed_ms", 0), data.get("hoster", "unknown"), winner_candidate
                                    ),
                                    xbmc.LOGINFO,
                                )
                                return stream_url, stream_headers, winner_candidate
            except (urllib.error.URLError, OSError) as exc:
                core_unreachable = True
                xbmc.log("[AdultHideout][resolver] Core parallel resolve skipped/failed: {}".format(exc), xbmc.LOGDEBUG)
            except Exception as exc:
                xbmc.log("[AdultHideout][resolver] Core parallel resolve skipped/failed: {}".format(exc), xbmc.LOGDEBUG)

        # 2. Fallback to sequential Python resolvers
        for candidate in tier:
            try:
                try:
                    result = resolve(candidate, referer=referer, headers=headers, addon=addon, use_core=False)
                except TypeError:
                    result = resolve(candidate, referer=referer, headers=headers)
                if isinstance(result, tuple):
                    stream_url, stream_headers = result
                else:
                    stream_url, stream_headers = result, {}
                if not stream_url or not str(stream_url).startswith("http"):
                    continue
                key = resolver_key_for_embed(candidate)
                if not key and str(stream_url).split("|", 1)[0] == candidate.split("|", 1)[0]:
                    if not probe_resolved_stream(stream_url, stream_headers):
                        continue
                elif key not in SKIP_PREFLIGHT_KEYS and preflight:
                    if not probe_resolved_stream(stream_url, stream_headers):
                        continue
                return stream_url, stream_headers or {}, candidate
            except Exception as exc:
                xbmc.log("[AdultHideout][resolver] Mirror failed for {}: {}".format(candidate, exc), xbmc.LOGWARNING)
    return "", {}, ""


def resolve(url, referer="", headers=None, addon=None, use_core=True):
    xbmc.log("[AdultHideout][resolver] Input: {}".format(url), xbmc.LOGINFO)

    entry = resolver_entry_for_embed(url) or resolver_entry_for_url(url)
    if entry and not _setting_bool(addon or _addon(), entry.get("setting"), True):
        xbmc.log(
            "[AdultHideout][resolver] Resolver {} disabled in settings for {}".format(entry["key"], url),
            xbmc.LOGINFO,
        )
        return "", {}

    # Fast-path: try AdultHideout Core zero-browser resolver
    if use_core:
        try:
            import json
            payload = json.dumps({
                "urls": [url],
                "referer": referer or "",
                "timeout_ms": 5000,
                "probe_stream": False
            }).encode("utf-8")
            req = urllib.request.Request(
                "http://127.0.0.1:8191/resolve",
                data=payload,
                headers={"Content-Type": "application/json"}
            )
            with _urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                resolved_stream = data.get("stream_url")
                if data.get("status") == "ok" and resolved_stream and str(resolved_stream).strip().startswith(("http://", "https://", "//")):
                    # The Core copies links out of HTML as they stand; "&amp;" in a signed URL gets HTTP 403.
                    resolved_stream = html.unescape(str(resolved_stream).strip())
                    if resolved_stream.startswith("//"):
                        resolved_stream = "https:" + resolved_stream
                    xbmc.log(
                        "[AdultHideout][resolver] Core resolved in {}ms: {}".format(
                            data.get("elapsed_ms", 0), resolved_stream
                        ),
                        xbmc.LOGINFO,
                    )
                    return resolved_stream, data.get("headers") or {}
        except Exception:
            pass

    if entry:
        try:
            selected_module = importlib.import_module(
                "resources.lib.resolvers.{}".format(entry["module"])
            )
            xbmc.log(
                "[AdultHideout][resolver] Executing custom resolver {} ({}) for {}".format(
                    selected_module.__name__, entry["key"], url
                ),
                xbmc.LOGINFO,
            )
            resolved_url, resolved_headers = selected_module.resolve(url, referer, headers)
            return resolved_url, resolved_headers
        except Exception as e:
            import traceback
            module_name = "resources.lib.resolvers.{}".format(entry["module"])
            xbmc.log(
                "[AdultHideout][resolver] Error in custom resolver {}: {}\n{}".format(
                    module_name, e, traceback.format_exc()
                ),
                xbmc.LOGERROR,
            )
            return "", {}

    xbmc.log(
        "[AdultHideout][resolver] No custom resolver found for {}. Passing URL to Kodi/ResolveURL.".format(url),
        xbmc.LOGINFO,
    )
    final_headers = headers or {}
    final_headers.setdefault("User-Agent", resolver_utils.get_ua())
    if referer:
        final_headers["Referer"] = referer

    header_string = urllib.parse.urlencode(final_headers)
    return url + "|" + header_string, {}
