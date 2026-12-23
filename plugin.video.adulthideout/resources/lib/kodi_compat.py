# -*- coding: utf-8 -*-
"""Kodi 19-22 (Matrix through Piers) ListItem compatibility helpers.

Kodi 20+ deprecated ListItem.setInfo('video', ...) in favour of InfoTagVideo
via list_item.getVideoInfoTag(), and Kodi 22 (Piers, Python 3.14) enforces
strict SWIG types (rejecting None where a string is expected and non-int/float
numeric fields).
"""


def safe_str(value, default=""):
    if value is None:
        return default
    return str(value)


def safe_art(art_dict):
    if not isinstance(art_dict, dict):
        return {}
    cleaned = {}
    for key, value in art_dict.items():
        if key and value not in (None, ""):
            cleaned[str(key)] = str(value)
    return cleaned


def _as_str_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items = [str(item).strip() for item in value if item not in (None, "")]
        return [item for item in items if item]
    text = str(value).strip()
    if not text:
        return []
    return [part.strip() for part in text.split(",") if part.strip()]


def _as_int(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sanitize_legacy_info(info_labels):
    cleaned = {}
    for key, value in info_labels.items():
        if value is None:
            continue
        k = str(key).lower()
        if k in ("duration", "year", "playcount", "votes", "season", "episode"):
            num = _as_int(value)
            if num is not None:
                cleaned[k] = num
        elif k == "rating":
            num = _as_float(value)
            if num is not None:
                cleaned[k] = num
        elif isinstance(value, (list, tuple)):
            items = [str(item) for item in value if item not in (None, "")]
            if items:
                cleaned[k] = items
        else:
            cleaned[k] = str(value)
    return cleaned


def set_video_info(list_item, info_labels):
    """Apply video metadata using InfoTagVideo on Kodi 20-22+, with Kodi 19 fallback."""
    if not info_labels or not isinstance(info_labels, dict):
        return

    tag = None
    get_tag = getattr(list_item, "getVideoInfoTag", None)
    if callable(get_tag):
        try:
            candidate = get_tag()
            if candidate is not None and callable(getattr(candidate, "setTitle", None)):
                tag = candidate
        except Exception:
            tag = None

    if tag is not None:
        applied = False
        for raw_key, value in info_labels.items():
            if value is None:
                continue
            key = str(raw_key).lower()
            try:
                if key == "title":
                    tag.setTitle(str(value))
                    applied = True
                elif key == "originaltitle" and hasattr(tag, "setOriginalTitle"):
                    tag.setOriginalTitle(str(value))
                    applied = True
                elif key == "plot" and hasattr(tag, "setPlot"):
                    tag.setPlot(str(value))
                    applied = True
                elif key == "plotoutline" and hasattr(tag, "setPlotOutline"):
                    tag.setPlotOutline(str(value))
                    applied = True
                elif key == "tagline" and hasattr(tag, "setTagLine"):
                    tag.setTagLine(str(value))
                    applied = True
                elif key == "mediatype" and hasattr(tag, "setMediaType"):
                    text = str(value).strip()
                    if text:
                        tag.setMediaType(text)
                        applied = True
                elif key == "duration" and hasattr(tag, "setDuration"):
                    num = _as_int(value)
                    if num is not None and num > 0:
                        tag.setDuration(num)
                        applied = True
                elif key == "year" and hasattr(tag, "setYear"):
                    num = _as_int(value)
                    if num is not None and num > 0:
                        tag.setYear(num)
                        applied = True
                elif key == "rating" and hasattr(tag, "setRating"):
                    num = _as_float(value)
                    if num is not None:
                        tag.setRating(num)
                        applied = True
                elif key == "votes" and hasattr(tag, "setVotes"):
                    num = _as_int(value)
                    if num is not None and num >= 0:
                        tag.setVotes(num)
                        applied = True
                elif key == "playcount" and hasattr(tag, "setPlaycount"):
                    num = _as_int(value)
                    if num is not None and num >= 0:
                        tag.setPlaycount(num)
                        applied = True
                elif key == "premiered" and hasattr(tag, "setPremiered"):
                    text = str(value).strip()
                    if text:
                        tag.setPremiered(text)
                        applied = True
                elif key == "aired" and hasattr(tag, "setFirstAired"):
                    text = str(value).strip()
                    if text:
                        tag.setFirstAired(text)
                        applied = True
                elif key == "dateadded" and hasattr(tag, "setDateAdded"):
                    text = str(value).strip()
                    if text:
                        tag.setDateAdded(text)
                        applied = True
                elif key == "mpaa" and hasattr(tag, "setMpaa"):
                    text = str(value).strip()
                    if text:
                        tag.setMpaa(text)
                        applied = True
                elif key == "tvshowtitle" and hasattr(tag, "setTvShowTitle"):
                    text = str(value).strip()
                    if text:
                        tag.setTvShowTitle(text)
                        applied = True
                elif key == "season" and hasattr(tag, "setSeason"):
                    num = _as_int(value)
                    if num is not None:
                        tag.setSeason(num)
                        applied = True
                elif key == "episode" and hasattr(tag, "setEpisode"):
                    num = _as_int(value)
                    if num is not None:
                        tag.setEpisode(num)
                        applied = True
                elif key in ("studio", "studios") and hasattr(tag, "setStudios"):
                    items = _as_str_list(value)
                    if items:
                        tag.setStudios(items)
                        applied = True
                elif key in ("genre", "genres") and hasattr(tag, "setGenres"):
                    items = _as_str_list(value)
                    if items:
                        tag.setGenres(items)
                        applied = True
                elif key in ("country", "countries") and hasattr(tag, "setCountries"):
                    items = _as_str_list(value)
                    if items:
                        tag.setCountries(items)
                        applied = True
                elif key in ("tag", "tags") and hasattr(tag, "setTags"):
                    items = _as_str_list(value)
                    if items:
                        tag.setTags(items)
                        applied = True
                elif key in ("director", "directors") and hasattr(tag, "setDirectors"):
                    items = _as_str_list(value)
                    if items:
                        tag.setDirectors(items)
                        applied = True
                elif key in ("writer", "writers") and hasattr(tag, "setWriters"):
                    items = _as_str_list(value)
                    if items:
                        tag.setWriters(items)
                        applied = True
            except Exception:
                pass
        if applied:
            return

    legacy = _sanitize_legacy_info(info_labels)
    if legacy and callable(getattr(list_item, "setInfo", None)):
        list_item.setInfo("video", legacy)
