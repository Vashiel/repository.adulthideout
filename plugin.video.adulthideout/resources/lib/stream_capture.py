# -*- coding: utf-8 -*-
"""Thread-safe playback stream capture for universal VOD download support."""

import sys
import threading
import urllib.parse

_HOP_BY_HOP_HEADERS = frozenset({
    "accept-encoding",
    "connection",
    "host",
    "content-length",
    "keep-alive",
    "transfer-encoding",
    "te",
    "trailer",
    "upgrade",
})

_PATCH_LOCK = threading.Lock()
_PATCH_DEPTH = 0
_ORIG_HOOKS = {}
_STATE = threading.local()


class _StreamCaptured(BaseException):
    """Control-flow signal raised on the capture thread once a stream is captured."""


def _clean_headers(raw_headers):
    cleaned = {}
    if not raw_headers:
        return cleaned
    items = raw_headers.items() if hasattr(raw_headers, "items") else raw_headers
    for key, value in items:
        if key is None or value is None:
            continue
        k = str(key).strip()
        v = str(value).strip()
        if not k or not v or k.lower() in _HOP_BY_HOP_HEADERS:
            continue
        cleaned[k] = v
    return cleaned


def _parse_header_query(query_str):
    if not query_str:
        return {}
    parsed = urllib.parse.parse_qsl(query_str, keep_blank_values=False)
    if parsed:
        return _clean_headers(parsed)
    pairs = []
    for part in query_str.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            pairs.append((urllib.parse.unquote_plus(k), urllib.parse.unquote_plus(v)))
    return _clean_headers(pairs)


def _split_pipe_url(raw_url):
    text = str(raw_url or "").strip()
    if "|" not in text:
        return text, {}
    base_url, _, query_str = text.partition("|")
    return base_url.strip(), _parse_header_query(query_str)


def _unwrap_local_relay(url, headers):
    parsed = urllib.parse.urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if host in ("127.0.0.1", "localhost") and parsed.port == 8191:
        path = (parsed.path or "").lower()
        if path.startswith(("/stream", "/proxy")):
            qs = urllib.parse.parse_qs(parsed.query)
            upstream = (qs.get("url") or qs.get("u") or [""])[0].strip()
            referer = (qs.get("r") or qs.get("referer") or [""])[0].strip()
            if referer and not any(k.lower() == "referer" for k in headers):
                headers["Referer"] = referer
            return upstream, headers, path.startswith("/stream")
    return url, headers, False


def _is_localhost_url(url):
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _extract_session_cookies(session, target_url):
    jar = getattr(session, "cookies", None)
    if jar is None:
        return ""
    host = (urllib.parse.urlparse(target_url or "").hostname or "").lower()
    matched = []
    fallback = []
    try:
        for cookie in jar:
            name = getattr(cookie, "name", "")
            value = getattr(cookie, "value", "")
            if not name or value is None:
                continue
            pair = "{}={}".format(name, value)
            domain = (getattr(cookie, "domain", "") or "").lstrip(".").lower()
            if domain and host and (host == domain or host.endswith("." + domain)):
                matched.append(pair)
            else:
                fallback.append(pair)
    except Exception:
        return ""
    return "; ".join(matched or fallback)


def _infer_extension(url, mime_type="", manifest_type=""):
    lowered_url = (url or "").lower()
    path = urllib.parse.urlparse(lowered_url).path
    mime = (mime_type or "").lower()
    mtype = (manifest_type or "").lower()
    if ".m3u8" in lowered_url or "mpegurl" in mime or mtype == "hls":
        return "m3u8"
    if ".mpd" in lowered_url or "dash+xml" in mime or mtype == "mpd":
        return "mpd"
    for ext in ("mp4", "webm", "mkv", "mov", "ts"):
        if path.endswith("." + ext):
            return ext
    return "mp4"


class _CapturingListItem(object):
    """Composition wrapper around a real xbmcgui.ListItem without C++ subclassing."""

    def __init__(self, real_cls, *args, **kwargs):
        real_item = real_cls(*args, **kwargs)
        object.__setattr__(self, "_real_item", real_item)
        object.__setattr__(self, "_captured_path", kwargs.get("path", "") or (args[2] if len(args) > 2 else ""))
        object.__setattr__(self, "_captured_props", {})
        object.__setattr__(self, "_captured_mime", "")

    def setPath(self, path):
        object.__setattr__(self, "_captured_path", path or "")
        return self._real_item.setPath(path)

    def getPath(self):
        return self._captured_path or self._real_item.getPath()

    def setProperty(self, key, value):
        self._captured_props[str(key)] = "" if value is None else str(value)
        return self._real_item.setProperty(key, value)

    def getProperty(self, key):
        if str(key) in self._captured_props:
            return self._captured_props[str(key)]
        return self._real_item.getProperty(key)

    def setProperties(self, values):
        for key, value in (values or {}).items():
            self._captured_props[str(key)] = "" if value is None else str(value)
        return self._real_item.setProperties(values)

    def setMimeType(self, mime):
        object.__setattr__(self, "_captured_mime", mime or "")
        return self._real_item.setMimeType(mime)

    def getMimeType(self):
        return self._captured_mime or (
            self._real_item.getMimeType() if hasattr(self._real_item, "getMimeType") else ""
        )

    def __getattr__(self, name):
        return getattr(self._real_item, name)


class _CapturingDialog(object):
    """Composition wrapper around Kodi's immutable C++ xbmcgui.Dialog type."""

    def __init__(self, real_cls, *args, **kwargs):
        object.__setattr__(self, "_real_dialog", real_cls(*args, **kwargs))

    def notification(self, heading, message, *args, **kwargs):
        state = getattr(_STATE, "active", None)
        if state is not None:
            if message and not state["error"]:
                state["error"] = str(message)
            return None
        return self._real_dialog.notification(heading, message, *args, **kwargs)

    def ok(self, *args, **kwargs):
        if getattr(_STATE, "active", None) is not None:
            return False
        return self._real_dialog.ok(*args, **kwargs)

    def yesno(self, *args, **kwargs):
        if getattr(_STATE, "active", None) is not None:
            return False
        return self._real_dialog.yesno(*args, **kwargs)

    def select(self, *args, **kwargs):
        if getattr(_STATE, "active", None) is not None:
            return -1
        return self._real_dialog.select(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real_dialog, name)


def _proxy_modules():
    mods = []
    for mod_name in ("resources.lib.proxy_utils", "proxy_utils"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            mods.append(mod)
    if not mods:
        import resources.lib.proxy_utils as mod
        mods.append(mod)
    return mods


def _restore_hooks_unlocked():
    import xbmcgui
    import xbmcplugin
    from resources.lib.base_website import BaseWebsite

    for cls, orig in _ORIG_HOOKS.get("proxy_starts", []):
        cls.start = orig
    for cls, orig in _ORIG_HOOKS.get("hls_starts", []):
        cls.start = orig
    if "listitem" in _ORIG_HOOKS:
        xbmcgui.ListItem = _ORIG_HOOKS["listitem"]
    if "dialog" in _ORIG_HOOKS:
        xbmcgui.Dialog = _ORIG_HOOKS["dialog"]
    if "set_resolved" in _ORIG_HOOKS:
        xbmcplugin.setResolvedUrl = _ORIG_HOOKS["set_resolved"]
    if "notify_error" in _ORIG_HOOKS:
        BaseWebsite.notify_error = _ORIG_HOOKS["notify_error"]
    _ORIG_HOOKS.clear()


def _install_hooks():
    global _PATCH_DEPTH
    with _PATCH_LOCK:
        _PATCH_DEPTH += 1
        if _PATCH_DEPTH > 1:
            return

        import xbmcgui
        import xbmcplugin
        from resources.lib.base_website import BaseWebsite

        try:
            proxy_mods = _proxy_modules()
            _ORIG_HOOKS["proxy_starts"] = []
            _ORIG_HOOKS["hls_starts"] = []
            for mod in proxy_mods:
                if hasattr(mod, "ProxyController"):
                    orig_pc_start = mod.ProxyController.start
                    _ORIG_HOOKS["proxy_starts"].append((mod.ProxyController, orig_pc_start))

                    def _pc_start(self, _orig=orig_pc_start):
                        state = getattr(_STATE, "active", None)
                        if state is None:
                            return _orig(self)
                        up = getattr(self, "up", None)
                        stream_url = getattr(up, "resolved_url", None) or getattr(up, "original_url", "")
                        session = getattr(up, "session", None)
                        raw_headers = getattr(session, "headers", None) if session is not None else getattr(up, "headers", None)
                        headers = _clean_headers(raw_headers)
                        cookie_str = _extract_session_cookies(session, stream_url) or getattr(up, "cookie_str", "")
                        if cookie_str and not any(k.lower() == "cookie" for k in headers):
                            headers["Cookie"] = cookie_str
                        stream_url, headers, _ = _unwrap_local_relay(stream_url, headers)
                        if stream_url and stream_url.startswith(("http://", "https://")) and not _is_localhost_url(stream_url):
                            state["result"] = {
                                "url": stream_url,
                                "headers": headers,
                                "extension": _infer_extension(stream_url),
                            }
                        raise _StreamCaptured()

                    mod.ProxyController.start = _pc_start

                if hasattr(mod, "HlsProxyController"):
                    orig_hls_start = mod.HlsProxyController.start
                    _ORIG_HOOKS["hls_starts"].append((mod.HlsProxyController, orig_hls_start))

                    def _hls_start(self, _orig=orig_hls_start):
                        state = getattr(_STATE, "active", None)
                        if state is None:
                            return _orig(self)
                        stream_url = getattr(self, "master_url", "")
                        headers = _clean_headers(getattr(self, "headers", None))
                        cookie_str = _extract_session_cookies(getattr(self, "session", None), stream_url)
                        if cookie_str and not any(k.lower() == "cookie" for k in headers):
                            headers["Cookie"] = cookie_str
                        stream_url, headers, _ = _unwrap_local_relay(stream_url, headers)
                        if stream_url and stream_url.startswith(("http://", "https://")) and not _is_localhost_url(stream_url):
                            state["result"] = {
                                "url": stream_url,
                                "headers": headers,
                                "extension": "m3u8",
                                "hls_proxy": True,
                                "preserve_query": bool(getattr(self, "preserve_query", False)),
                            }
                        raise _StreamCaptured()

                    mod.HlsProxyController.start = _hls_start

            orig_listitem = xbmcgui.ListItem
            _ORIG_HOOKS["listitem"] = orig_listitem

            def _capturing_listitem(*args, **kwargs):
                if getattr(_STATE, "active", None) is None:
                    return orig_listitem(*args, **kwargs)
                return _CapturingListItem(orig_listitem, *args, **kwargs)

            xbmcgui.ListItem = _capturing_listitem

            orig_dialog = xbmcgui.Dialog
            _ORIG_HOOKS["dialog"] = orig_dialog

            def _capturing_dialog(*args, **kwargs):
                if getattr(_STATE, "active", None) is None:
                    return orig_dialog(*args, **kwargs)
                return _CapturingDialog(orig_dialog, *args, **kwargs)

            xbmcgui.Dialog = _capturing_dialog

            orig_set_resolved = xbmcplugin.setResolvedUrl
            _ORIG_HOOKS["set_resolved"] = orig_set_resolved

            def _capturing_set_resolved(handle, succeeded, listitem=None, *args, **kwargs):
                state = getattr(_STATE, "active", None)
                if state is None:
                    return orig_set_resolved(handle, succeeded, listitem, *args, **kwargs)
                li = listitem or kwargs.get("item") or kwargs.get("listitem")
                if not succeeded or li is None:
                    state["failed"] = True
                    raise _StreamCaptured()
                raw_path = li.getPath() if hasattr(li, "getPath") else getattr(li, "path", "")
                props = dict(getattr(li, "_captured_props", {}) or {})
                if not props and hasattr(li, "getProperty"):
                    for key in (
                        "inputstream.adaptive.manifest_type",
                        "inputstream.adaptive.manifest_headers",
                        "inputstream.adaptive.stream_headers",
                    ):
                        val = li.getProperty(key)
                        if val:
                            props[key] = val
                mime = li.getMimeType() if hasattr(li, "getMimeType") else getattr(li, "_captured_mime", "")
                clean_url, headers = _split_pipe_url(raw_path)
                for hkey in ("inputstream.adaptive.manifest_headers", "inputstream.adaptive.stream_headers"):
                    for k, v in _parse_header_query(props.get(hkey, "")).items():
                        if not any(existing.lower() == k.lower() for existing in headers):
                            headers[k] = v
                clean_url, headers, from_core_stream = _unwrap_local_relay(clean_url, headers)
                if clean_url and _is_localhost_url(clean_url):
                    try:
                        from resources.lib.resolvers.local_hls_proxy import unwrap_local_proxy
                        unwrapped = unwrap_local_proxy(clean_url, stop=True)
                    except Exception:
                        unwrapped = None
                    if unwrapped:
                        merged_headers = dict(unwrapped.get("headers") or {})
                        for k, v in headers.items():
                            if not any(existing.lower() == k.lower() for existing in merged_headers):
                                merged_headers[k] = v
                        unwrapped["headers"] = merged_headers
                        state["result"] = unwrapped
                        raise _StreamCaptured()
                if clean_url and clean_url.startswith(("http://", "https://")) and not _is_localhost_url(clean_url):
                    ext = _infer_extension(
                        clean_url,
                        mime_type=mime,
                        manifest_type=props.get("inputstream.adaptive.manifest_type", ""),
                    )
                    result = {"url": clean_url, "headers": headers, "extension": ext}
                    if from_core_stream:
                        result["hls_proxy"] = True
                    state["result"] = result
                raise _StreamCaptured()

            xbmcplugin.setResolvedUrl = _capturing_set_resolved

            orig_notify_error = BaseWebsite.notify_error
            _ORIG_HOOKS["notify_error"] = orig_notify_error

            def _capturing_notify_error(self, message, *args, **kwargs):
                state = getattr(_STATE, "active", None)
                if state is None:
                    return orig_notify_error(self, message, *args, **kwargs)
                if message:
                    state["error"] = str(message)
                    self.download_error = str(message)
                return None

            BaseWebsite.notify_error = _capturing_notify_error
        except Exception:
            _restore_hooks_unlocked()
            _PATCH_DEPTH = 0
            raise


def _uninstall_hooks():
    global _PATCH_DEPTH
    with _PATCH_LOCK:
        _PATCH_DEPTH = max(0, _PATCH_DEPTH - 1)
        if _PATCH_DEPTH > 0:
            return
        _restore_hooks_unlocked()


def capture_playback_stream(website, url):
    """Run website.play_video(url) in capture mode and return download stream metadata."""
    website.download_error = ""
    state = {"result": None, "failed": False, "error": ""}
    prev_state = getattr(_STATE, "active", None)
    _STATE.active = state
    hooks_installed = False
    try:
        _install_hooks()
        hooks_installed = True
        website.play_video(url)
    except _StreamCaptured:
        pass
    finally:
        if hooks_installed:
            _uninstall_hooks()
        _STATE.active = prev_state

    if state["error"] and not getattr(website, "download_error", ""):
        website.download_error = state["error"]
    return state["result"]
