"""Run: python tests/test_kodi22_compat.py. Verifies Kodi 22 (Piers) / Python 3.14 compatibility."""
import os
import re
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN = os.path.join(ROOT, "plugin.video.adulthideout")
if PLUGIN not in sys.path:
    sys.path.insert(0, PLUGIN)

from resources.lib.kodi_compat import safe_art, safe_str, set_video_info


class FakeVideoInfoTag:
    def __init__(self):
        self.calls = {}

    def setTitle(self, v):
        assert isinstance(v, str)
        self.calls["title"] = v

    def setPlot(self, v):
        assert isinstance(v, str)
        self.calls["plot"] = v

    def setPlotOutline(self, v):
        assert isinstance(v, str)
        self.calls["plotoutline"] = v

    def setMediaType(self, v):
        assert isinstance(v, str)
        self.calls["mediatype"] = v

    def setDuration(self, v):
        assert isinstance(v, int)
        self.calls["duration"] = v

    def setYear(self, v):
        assert isinstance(v, int)
        self.calls["year"] = v

    def setStudios(self, v):
        assert isinstance(v, list) and all(isinstance(x, str) for x in v)
        self.calls["studios"] = v

    def setGenres(self, v):
        assert isinstance(v, list) and all(isinstance(x, str) for x in v)
        self.calls["genres"] = v

    def setCountries(self, v):
        assert isinstance(v, list) and all(isinstance(x, str) for x in v)
        self.calls["countries"] = v


class Kodi22ListItem:
    def __init__(self):
        self.tag = FakeVideoInfoTag()
        self.legacy_called = False

    def getVideoInfoTag(self):
        return self.tag

    def setInfo(self, *args, **kwargs):
        self.legacy_called = True
        raise AssertionError("setInfo must not be called when InfoTagVideo is available")


class Kodi19ListItem:
    def __init__(self):
        self.legacy_info = None

    def setInfo(self, kind, values):
        assert kind == "video"
        self.legacy_info = values


class Kodi22CompatTests(unittest.TestCase):
    def test_uses_infotagvideo_with_strict_types(self):
        item = Kodi22ListItem()
        set_video_info(
            item,
            {
                "title": "Sample Title",
                "plot": None,
                "duration": "125",
                "year": "2026",
                "mediatype": "video",
                "studio": "Studio A, Studio B",
                "genre": "Tag1, Tag2",
                "country": "DE",
            },
        )
        self.assertFalse(item.legacy_called)
        self.assertEqual(item.tag.calls["title"], "Sample Title")
        self.assertNotIn("plot", item.tag.calls)
        self.assertEqual(item.tag.calls["duration"], 125)
        self.assertEqual(item.tag.calls["year"], 2026)
        self.assertEqual(item.tag.calls["mediatype"], "video")
        self.assertEqual(item.tag.calls["studios"], ["Studio A", "Studio B"])
        self.assertEqual(item.tag.calls["genres"], ["Tag1", "Tag2"])
        self.assertEqual(item.tag.calls["countries"], ["DE"])

    def test_kodi19_fallback_sanitizes_none_and_types(self):
        item = Kodi19ListItem()
        set_video_info(item, {"title": "Legacy", "plot": None, "duration": "90", "year": 0})
        self.assertEqual(item.legacy_info, {"title": "Legacy", "duration": 90, "year": 0})

    def test_safe_art_and_safe_str_strip_none(self):
        self.assertEqual(safe_art({"thumb": "a.jpg", "fanart": None, "icon": ""}), {"thumb": "a.jpg"})
        self.assertEqual(safe_str(None), "")
        self.assertEqual(safe_str(42), "42")

    def test_no_direct_deprecated_setinfo_outside_kodi_compat(self):
        offenders = []
        for root, dirs, files in os.walk(PLUGIN):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "vendor")]
            for fname in files:
                if not fname.endswith(".py") or fname == "kodi_compat.py":
                    continue
                path = os.path.join(root, fname)
                with open(path, encoding="utf-8", errors="ignore") as handle:
                    text = handle.read()
                if re.search(r"\.setInfo\s*\(", text):
                    offenders.append(os.path.relpath(path, ROOT))
        self.assertEqual(offenders, [], "Direct deprecated setInfo() calls remain: {}".format(offenders))


if __name__ == "__main__":
    unittest.main()
