# -*- coding: utf-8 -*-
import json
import os
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from resources.lib.kodi_compat import safe_art, set_video_info
from resources.lib.view_utils import end_directory_with_view


ADDON = xbmcaddon.Addon("plugin.video.adulthideout")
FILENAME = "cam_favorites.json"
PREFIX = "CAM_FAVORITES:"

_SITE_LABELS = {
    "chaturbate": "Chaturbate",
    "stripchat": "Stripchat",
}


def _text(string_id, fallback):
    return ADDON.getLocalizedString(string_id) or fallback


def _path():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    os.makedirs(profile, exist_ok=True)
    return os.path.join(profile, FILENAME)


def _load():
    try:
        with open(_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("favorites"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 1, "favorites": {}}


def _save(data):
    target = _path()
    temporary = target + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, target)


def _key(site, username):
    return "{}:{}".format((site or "").lower(), (username or "").lower())


def count_all():
    return len(_load().get("favorites") or {})


def is_favorite(site, username):
    return _key(site, username) in _load()["favorites"]


def context_menu(site, username, label, url, thumb):
    exists = is_favorite(site, username)
    action = "remove" if exists else "add"
    text = _text(30954, "Remove from Cam Favorites") if exists else _text(30953, "Add to Cam Favorites")
    command = (
        "RunPlugin({}?mode=90&action={}&site={}&username={}&label={}&url={}&thumb={})".format(
            sys.argv[0], action,
            urllib.parse.quote_plus(site or ""),
            urllib.parse.quote_plus(username or ""),
            urllib.parse.quote_plus(label or username or ""),
            urllib.parse.quote_plus(url or ""),
            urllib.parse.quote_plus(thumb or ""),
        )
    )
    return [(text, command)]


def add(site, username, label="", url="", thumb=""):
    if not site or not username:
        return
    data = _load()
    key = _key(site, username)
    previous = data["favorites"].get(key, {})
    now = int(time.time())
    data["favorites"][key] = {
        "site": site.lower(),
        "username": username,
        "label": label or username,
        "url": url,
        "thumb": thumb,
        "added_at": previous.get("added_at") or now,
        "last_seen": previous.get("last_seen") or 0,
        "last_online": previous.get("last_online") or now,
        "online": True,
    }
    _save(data)
    xbmcgui.Dialog().notification("AdultHideout", _text(30955, "Added to Cam Favorites"), xbmcgui.NOTIFICATION_INFO, 2500)


def remove(site, username):
    data = _load()
    if data["favorites"].pop(_key(site, username), None) is not None:
        _save(data)
    xbmcgui.Dialog().notification("AdultHideout", _text(30956, "Removed from Cam Favorites"), xbmcgui.NOTIFICATION_INFO, 2500)


def touch(site, username):
    data = _load()
    entry = data["favorites"].get(_key(site, username))
    if entry:
        entry["last_seen"] = int(time.time())
        _save(data)


def _add_group(addon_handle, site, label, group, icon, fanart):
    item = xbmcgui.ListItem(str(label or ""))
    item.setArt(safe_art({"thumb": icon, "icon": icon, "poster": icon, "fanart": fanart}))
    url = "{}?mode=2&website={}&url={}".format(
        sys.argv[0], urllib.parse.quote_plus(site), urllib.parse.quote_plus(PREFIX + group)
    )
    xbmcplugin.addDirectoryItem(addon_handle, url, item, isFolder=True)


def _add_vault_group(addon_handle, plugin_url, label, group, icon, fanart):
    item = xbmcgui.ListItem(str(label or ""))
    item.setArt(safe_art({"thumb": icon, "icon": icon, "poster": icon, "fanart": fanart}))
    url = "{}?mode=90&action=vault_browse&group={}".format(
        plugin_url, urllib.parse.quote_plus(group)
    )
    xbmcplugin.addDirectoryItem(addon_handle, url, item, isFolder=True)


def _offline_item(addon_handle, site_name, icon, fanart, entry, show_site_tag=False):
    base_label = entry.get("label") or entry.get("username") or ""
    if show_site_tag:
        site_tag = _SITE_LABELS.get(site_name, site_name.title())
        label = "[COLOR grey]{} [{}][/COLOR]".format(base_label, site_tag)
    else:
        label = "[COLOR grey]{}[/COLOR]".format(base_label)
    item = xbmcgui.ListItem(label)
    thumb = entry.get("thumb") or icon
    item.setArt(safe_art({"thumb": thumb, "icon": thumb, "poster": thumb, "fanart": fanart}))
    set_video_info(item, {"title": entry.get("username") or base_label, "plot": _text(30961, "Currently offline")})
    item.addContextMenuItems(context_menu(site_name, entry.get("username"), entry.get("label"), entry.get("url"), thumb))
    xbmcplugin.addDirectoryItem(addon_handle, "", item, isFolder=False)


def _load_cam_site_instance(site_name, addon_handle, addon):
    if site_name == "chaturbate":
        from resources.websites.chaturbate import ChaturbateWebsite
        return ChaturbateWebsite(addon_handle, addon=addon)
    if site_name == "stripchat":
        from resources.websites.stripchat import StripchatWebsite
        return StripchatWebsite(addon_handle, addon=addon)
    return None


def show(site_object, group="root"):
    if group == "root":
        _add_group(site_object.addon_handle, site_object.name, _text(30958, "Online"), "online", site_object.icon, site_object.fanart)
        _add_group(site_object.addon_handle, site_object.name, _text(30959, "Offline"), "offline", site_object.icon, site_object.fanart)
        _add_group(site_object.addon_handle, site_object.name, _text(30960, "Recently Seen"), "recent", site_object.icon, site_object.fanart)
        _add_group(site_object.addon_handle, site_object.name, _text(30933, "All"), "all", site_object.icon, site_object.fanart)
        site_object.end_directory("videos")
        return

    data = _load()
    entries = [entry for entry in data["favorites"].values() if entry.get("site") == site_object.name]
    live = site_object.get_cam_favorite_status(entries) if entries else {}
    now = int(time.time())
    for entry in entries:
        model = live.get((entry.get("username") or "").lower())
        entry["online"] = bool(model)
        if model:
            entry["last_online"] = now
            entry["label"] = model.get("username") or entry.get("label")
    _save(data)

    if group == "online":
        entries = [entry for entry in entries if entry.get("online")]
    elif group == "offline":
        entries = [entry for entry in entries if not entry.get("online")]
    elif group == "recent":
        entries = [entry for entry in entries if int(entry.get("last_seen") or 0) > 0]
        entries.sort(key=lambda entry: int(entry.get("last_seen") or 0), reverse=True)
    else:
        entries.sort(key=lambda entry: (not entry.get("online"), (entry.get("label") or "").lower()))

    for entry in entries:
        model = live.get((entry.get("username") or "").lower())
        if model:
            site_object.add_cam_favorite_model(model)
        else:
            _offline_item(site_object.addon_handle, site_object.name, site_object.icon, site_object.fanart, entry)
    if not entries:
        xbmcgui.Dialog().notification("AdultHideout", _text(30962, "No Cam Favorites in this group"), xbmcgui.NOTIFICATION_INFO, 2500)
    site_object.end_directory("videos")


def show_vault_cams(addon_handle, plugin_url, group="root", addon=None):
    """Combined live-status Cam Favorites view across Chaturbate and Stripchat inside Vault."""
    addon_obj = addon or ADDON
    addon_path = addon_obj.getAddonInfo("path")
    icon = os.path.join(addon_path, "resources", "logos", "vault.png")
    if not os.path.exists(icon):
        icon = os.path.join(addon_path, "resources", "logos", "icon.png")
    fanart = os.path.join(addon_path, "resources", "logos", "fanart.jpg")

    if group == "root":
        _add_vault_group(addon_handle, plugin_url, "[COLOR lime]{}[/COLOR]".format(_text(30958, "Online")), "online", icon, fanart)
        _add_vault_group(addon_handle, plugin_url, _text(30959, "Offline"), "offline", icon, fanart)
        _add_vault_group(addon_handle, plugin_url, _text(30960, "Recently Seen"), "recent", icon, fanart)
        _add_vault_group(addon_handle, plugin_url, _text(30933, "All"), "all", icon, fanart)
        end_directory_with_view(addon_handle, addon_obj, content_type="videos")
        return

    data = _load()
    entries = list(data["favorites"].values())
    by_site = {}
    for entry in entries:
        site_name = (entry.get("site") or "").lower()
        if site_name:
            by_site.setdefault(site_name, []).append(entry)

    site_objects = {}
    live_by_site = {}

    def _poll_site(site_name, site_entries):
        instance = _load_cam_site_instance(site_name, addon_handle, addon_obj)
        if instance is None:
            return site_name, None, {}
        try:
            return site_name, instance, instance.get_cam_favorite_status(site_entries) or {}
        except Exception:
            return site_name, instance, {}

    if by_site:
        with ThreadPoolExecutor(max_workers=min(4, len(by_site))) as pool:
            futures = [pool.submit(_poll_site, s_name, s_entries) for s_name, s_entries in by_site.items()]
            for fut in as_completed(futures):
                s_name, instance, status_map = fut.result()
                if instance is not None:
                    site_objects[s_name] = instance
                live_by_site[s_name] = status_map

    now = int(time.time())
    for entry in entries:
        site_name = (entry.get("site") or "").lower()
        model = (live_by_site.get(site_name) or {}).get((entry.get("username") or "").lower())
        entry["online"] = bool(model)
        if model:
            entry["last_online"] = now
            entry["label"] = model.get("username") or entry.get("label")
    _save(data)

    if group == "online":
        filtered = [entry for entry in entries if entry.get("online")]
        filtered.sort(key=lambda entry: ((entry.get("site") or ""), (entry.get("label") or "").lower()))
    elif group == "offline":
        filtered = [entry for entry in entries if not entry.get("online")]
        filtered.sort(key=lambda entry: ((entry.get("site") or ""), (entry.get("label") or "").lower()))
    elif group == "recent":
        filtered = [entry for entry in entries if int(entry.get("last_seen") or 0) > 0]
        filtered.sort(key=lambda entry: int(entry.get("last_seen") or 0), reverse=True)
    else:
        filtered = list(entries)
        filtered.sort(key=lambda entry: (not entry.get("online"), (entry.get("site") or ""), (entry.get("label") or "").lower()))

    for entry in filtered:
        site_name = (entry.get("site") or "").lower()
        site_obj = site_objects.get(site_name)
        model = (live_by_site.get(site_name) or {}).get((entry.get("username") or "").lower())
        if model and site_obj is not None:
            site_obj.add_cam_favorite_model(model)
        else:
            item_icon = site_obj.icon if site_obj is not None else icon
            item_fanart = site_obj.fanart if site_obj is not None else fanart
            _offline_item(addon_handle, site_name, item_icon, item_fanart, entry, show_site_tag=True)

    if not filtered:
        xbmcgui.Dialog().notification("AdultHideout", _text(30962, "No Cam Favorites in this group"), xbmcgui.NOTIFICATION_INFO, 2500)
    end_directory_with_view(addon_handle, addon_obj, content_type="videos")


def handle(params):
    action = params.get("action")
    if action == "add":
        add(params.get("site"), params.get("username"), params.get("label"), params.get("url"), params.get("thumb"))
    elif action == "remove":
        remove(params.get("site"), params.get("username"))
    xbmc.executebuiltin("Container.Refresh")
