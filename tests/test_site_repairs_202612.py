"""Run: python tests/test_site_repairs_202612.py

Parsers repaired after the sites changed their markup (12/2026), checked on small samples.
"""
import importlib, os, sys, tempfile, types
from unittest.mock import MagicMock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PLUGIN = os.path.join(ROOT, "plugin.video.adulthideout")
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = sys.modules["xbmc"].LOGERROR = sys.modules["xbmc"].LOGDEBUG = 0
sys.modules["xbmcvfs"].translatePath = lambda path: path
addon = MagicMock()
addon.getAddonInfo.side_effect = lambda key: PLUGIN if key == "path" else tempfile.gettempdir()
addon.getSetting.return_value = ""
sys.modules["xbmcaddon"].Addon = lambda *a, **k: addon
sys.argv = ["plugin://plugin.video.adulthideout/", "1", ""]
sys.path.insert(0, PLUGIN)


def site(name, cls):
    return getattr(importlib.import_module("resources.websites." + name), cls)(-1, addon=addon)


# NetFapX minifies its HTML: unquoted attribute values.
module = importlib.import_module("resources.websites.netfapx")
from resources.lib.base_website import BaseWebsite
cls = next(c for c in vars(module).values() if isinstance(c, type) and issubclass(c, BaseWebsite) and c.__module__ == module.__name__)
netfapx = cls(-1, addon=addon)
card = ('<article\nclass=pinbox><div class="post-1"><a\nhref=https://netfapx.com/a/ ><img\nid=1 src=https://netfapx.com/t.jpg width=350></a>'
        '<div\nclass=title><h3 class="title-2"><a\nhref=https://netfapx.com/a/ title="Sample A">Sample A</a></h3></div>'
        '<img\nsrc=https://netfapx.com/d.png alt=Duration title=Duration>12:34</div></article>')
videos = netfapx._extract_videos(card)
assert videos == [("Sample A [COLOR lime](12:34)[/COLOR]", "https://netfapx.com/a/", "https://netfapx.com/t.jpg",
                   {"title": "Sample A", "plot": "Sample A", "duration": 754})], videos
print("netfapx ok")

# HentaiSea left WordPress: /video/<slug> cards, ?page=N, stream named in JSON-LD.
hentaisea = site("hentaisea", "Hentaisea")
card = ('<article class="card"><a class="card__thumb" href="/video/sample-episode-1"><img src="/media/aa/sample-480.webp" alt="Sample">'
        '<span class="badge badge--dur">19:56</span></a><h3 class="card__title"><a href="/video/sample-episode-1">Sample - Episode 1</a></h3></article>'
        '<a href="/videos?page=2" rel="next">')
videos = hentaisea._extract_videos(card)
assert [(v["url"], v["thumb"], v["info"]["duration"]) for v in videos] == [
    ("https://hentaisea.com/video/sample-episode-1", "https://hentaisea.com/media/aa/sample-480.webp", 1196)], videos
assert hentaisea._extract_next_page(card, "https://hentaisea.com/videos", 1) == "https://hentaisea.com/videos?page=2"
assert hentaisea.get_page_url("https://hentaisea.com/search?q=a+b", 3) == "https://hentaisea.com/search?q=a+b&page=3"
hentaisea._get = lambda url, referer=None: '{"@type":"VideoObject","contentUrl":"https://hentaisea.com/stream/9911.mp4"}'
assert hentaisea.resolve_recording_stream("https://hentaisea.com/video/x")["url"] == "https://hentaisea.com/stream/9911.mp4"
print("hentaisea ok")

# PimpBunny: generated card classes, AVIF thumbnails, Astro player props with get_video links.
pimpbunny = site("pimpbunny", "PimpBunny")
card = ('<a class="_link_x1 b6m-video" href="/videos/sample-clip/"><div><img src="https://pimpbunny.com/s/1.jpg?format=avif&amp;quality=100" '
        'alt="Sample\'s Clip"><div class="_duration_x2 text-sm">21:52<span>4K</span></div></div></a>')
videos = pimpbunny._extract_videos(card)
assert [(v["label"], v["thumb"]) for v in videos] == [
    ("Sample's Clip [COLOR lime](21:52)[/COLOR]", "https://pimpbunny.com/s/1.jpg")], videos
props = 'props="{&quot;initialSource&quot;:[0,&quot;https://pimpbunny.com/get_video/52/h/1/1_720p.mp4/?v-acctoken=t&quot;]}"'
assert pimpbunny._extract_stream_url(props) == "https://pimpbunny.com/get_video/52/h/1/1_720p.mp4/?v-acctoken=t"
print("pimpbunny ok")

# InPorn reads on through API pages until enough full-length videos are listed.
inporn = site("inporn", "InPorn")
pages = {1: ["08:00"] * 60, 2: ["12:00"] * 8 + ["07:00"] * 52, 3: ["15:00"] * 15 + ["05:00"] * 45}
requested = []


def fake_json(url, referer=None):
    page = int(url.split("..")[1].split(".")[0])
    requested.append(page)
    return {"pages": 99, "videos": [{"video_id": str(page * 100 + i), "dir": "v", "title": "T", "duration": d}
                                    for i, d in enumerate(pages.get(page, []))]}


links, dirs = [], []
inporn._json = fake_json
inporn.add_link = lambda *a, **k: links.append(a)
inporn.add_dir = lambda name, url, mode, *a, **k: dirs.append((name, k.get("page")))
inporn.end_directory = inporn.notify_error = lambda *a, **k: None
inporn.process_content("BOOTSTRAP")
assert requested == [1, 2, 3] and len(links) == 23 and ("Next Page", 4) in dirs, (requested, len(links), dirs)
print("inporn ok")
print("site repairs ok")
