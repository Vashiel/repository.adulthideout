"""Run: python tests/test_site_repairs_202612.py

Parsers repaired after the sites changed their markup (12/2026), checked on small samples.
"""
import importlib, json, os, sys, tempfile, types
from unittest.mock import MagicMock, patch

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

# Streams, 12/2026: moved domains, changed player markup and links bound to their page.
from resources.lib.resolvers import resolver, vtube_resolver

assert resolver.resolver_key_for_embed("https://my3cloud.com/e/abc") == "doodstream"
assert resolver.resolver_key_for_embed("https://nuvorel.top/embed-abc.html") == "vtube"
assert vtube_resolver._normalise_embed_url("https://nuvorel.top/embed-abc.html") == "https://nuvorel.top/embed-abc.html"
assert vtube_resolver._normalise_embed_url("https://vtplay.net/embed-abc.html") == "https://vtbe.to/embed-abc.html"

letmejerk = site("letmejerk", "LetmejerkWebsite")
for host in ("app", "com"):
    stream = "https://stream.letmejerk.{}/live/abc_1.m3u8".format(host)
    letmejerk.make_request = lambda url, *a, **k: '<source src="{}">'.format(stream)
    assert letmejerk.resolve_recording_stream("https://www.letmejerk.com/j/abc/title")["url"] == stream

javtiful = site("javtiful", "Javtiful")
posted = []


class Reply:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b'{"success": true, "sources": [{"src": "/playback/token=t", "size": 720}]}'


with patch("urllib.request.urlopen", side_effect=lambda request, **k: posted.append(request.full_url) or Reply()):
    for playback in ('{"ticket":"t"}', '{"endpoint":"/video/7/playback","ticket":"t"}'):
        page = '{"videoId":7,"playback":' + playback + ',"videoTitle":"T"}'
        assert javtiful._extract_stream_url(page, "https://javtiful.com/video/7/x") == "https://javtiful.com/playback/token=t"
assert posted == ["https://javtiful.com/video/7/playback"] * 2, posted

eightk = site("8kporner", "EightKPorner")
eightk._get = lambda *a, **k: ""
eightk._stream_variants = lambda page: [(720, "https://ok6-31.vkuser.net/?urls=176.112.172.39&id=1")]
resolved = eightk.resolve_recording_stream("https://8kporner.com/watch/x.html")
assert resolved["url"].startswith("https://ok6-31.vkuser.net/") and "Host" not in resolved["headers"], resolved

allpornstream = site("allpornstream", "AllPornStream")
asked = []
allpornstream._make_request = lambda url: asked.append(url) or ""
allpornstream.resolve_recording_stream("https://allpornstream.com/post/1/a-\U0001f351%20b")
assert asked == ["https://allpornstream.com/post/1/a-%F0%9F%8D%91%20b"], asked
print("streams ok")

# Next page: <link> with href before rel, and a "Show more" link without a <span>.
link_next = '<link href="https://{}/page/2/" rel="next">'
justfullporn = site("justfullporn", "JustFullPornWebsite")
assert justfullporn._extract_next_page(link_next.format("bestporn4free.com"), "") == "https://bestporn4free.com/page/2/"
assert justfullporn._extract_next_page('<link href="https://bestporn4free.com/" rel="prev">', "") is None

for module_name, class_name, page, expected in (
    ("freepornsex", "FreePornSex", link_next.format("www.freepornsex.net"), "https://www.freepornsex.net/page/2/"),
    ("tubeorigin", "TubeOrigin", '<a href="/@u/video/a-1">A</a><a class="x" href="/?page=2&amp;hl=en">Show more</a>',
     "https://www.tubeorigin.com/?page=2&hl=en"),
):
    website, folders = site(module_name, class_name), []
    website._get = lambda *a, **k: page
    website.add_link = website.end_directory = website.notify_error = lambda *a, **k: None
    website.add_dir = lambda name, url, mode, *a, **k: folders.append((name, url))
    website.process_content("BOOTSTRAP")
    assert ("Next Page", expected) in folders, (module_name, folders)

# AllPornStream: every card counts, whatever classes the card <div> carries.
card = ('<div class="group relative isolate flex h-full" data-thumb-id="{0}" data-href="/post/{0}/a" data-slug="/post/{0}/a" '
        'data-title="Clip {0}"><img src="/api/images?src={0}.jpg"></div>')
videos = allpornstream._extract_videos(card.format(1) + card.format(2))
assert [v["title"] for v in videos] == ["Clip 1", "Clip 2"], videos

# JizzBerry: the image host only has frame 1 of new videos.
jizzberry = site("jizzberry", "JizzBerry")
card = ('<div class="item"><a href="/video/5/a/"><img src="https://i.jizzberry.com/contents/videos_screenshots/0/5/640x360/7.jpg" '
        'alt="Clip"></a></div>')
assert jizzberry._extract_videos(card)[0]["thumb"] == "https://i.jizzberry.com/contents/videos_screenshots/0/5/640x360/1.jpg"

# TabooJizz, HDPorn92: the API has no artwork, so the page itself is listed.
taboojizz = site("taboojizz", "TabooJizz")
assert taboojizz._html_listing_url("https://taboojizz.com/", 2) == "https://taboojizz.com/page/2/?filter=latest"
assert taboojizz._html_listing_url("https://taboojizz.com/?s=x", 1) == "https://taboojizz.com/?s=x"
post = lambda name: {"link": "https://taboojizz.com/{}/".format(name), "title": {"rendered": name}, "featured_media": 0}
article = '<article data-main-thumb="https://cdn2.taboojizz.com/{0}.jpg" class="loop-video"><a href="https://taboojizz.com/{0}/" title="{0}"></a></article>'
taboojizz._get_json = lambda *a, **k: ([post("a"), post("b")], {"X-WP-TotalPages": "9"})
taboojizz._get = lambda *a, **k: article.format("b") + article.format("a")
items, has_next = taboojizz._listing_items("https://taboojizz.com/", 1)
assert [i["thumb"][-5:] for i in items] == ["b.jpg", "a.jpg"] and not has_next, items
taboojizz._get = lambda *a, **k: ""
items, has_next = taboojizz._listing_items("https://taboojizz.com/", 1)
assert [i["title"] for i in items] == ["a", "b"] and has_next, items
taboojizz._get = lambda *a, **k: article.format("c") + article.format("a") + '<a href="/page/2/?s=x">2</a>'
items, has_next = taboojizz._listing_items("https://taboojizz.com/?s=x", 1)
assert [i["thumb"][-5:] for i in items] == ["c.jpg", "a.jpg"] and has_next, items

# HeavyFetish: new videos have no number in the link, and "Next" is broken over lines or a script link.
heavyfetish = site("heavyfetish", "HeavyFetish")
card = ('<div class="item"><a href="https://heavyfetish.com/videos/{0}/" title="{0}"><img data-webp="https://heavyfetish.com/contents/'
        'videos_screenshots/1/{1}/800x450/1.jpg?format=avif"><div class="duration">{1}:00</div></a></div>')
cards = card.format("new-clip", 5) + card.format("77/old-clip", 6)
links, folders = [], []
heavyfetish.add_link = lambda title, url, mode, thumb, *a, **k: links.append((title, url, thumb))
heavyfetish.add_dir = lambda name, url, *a, **k: folders.append(url)
heavyfetish.end_directory = lambda *a, **k: None
heavyfetish.make_request = lambda url: cards + '<li class="next">\n<a href="/2/\t\t?\t&sort_by=post_date\t">Next</a></li>'
heavyfetish.process_content("BOOTSTRAP")
assert [(u.split("/videos/")[1], th.split("/")[-3]) for _, u, th in links] == [("new-clip/", "5"), ("77/old-clip/", "6")], links
assert "5:00" in links[0][0] and "6:00" in links[1][0] and folders[-1] == "https://heavyfetish.com/2/?&sort_by=post_date", (links, folders)
heavyfetish.make_request = lambda url: cards + '<li class="next"><a href="#search" data-action="ajax" data-parameters="q:x;from_videos+from_albums:3">Next</a></li>'
heavyfetish.process_content("https://heavyfetish.com/search/x/?from_videos=2&from_albums=2")
assert folders[-1] == "https://heavyfetish.com/search/x/?from_videos=3&from_albums=3", folders

# watchpornx, mangoporn, pandamovies: searches use the public API, posters sit in the post's meta.
from resources.lib.wordpress_api_tube import WordPressApiTube
film = {"link": "https://mangoporn.net/movies/a/", "title": {"rendered": "A"}, "meta": {"featued_image_url": "https://img.test/a.jpg"}}
assert taboojizz._thumbnail(film) == "https://img.test/a.jpg" and taboojizz._thumbnail({"meta": []}) == taboojizz.icon
for module_name, class_name in (("mangoporn", "MangoPorn"), ("pandamovies", "PandaMoviesWebsite")):
    website, shown = site(module_name, class_name), []
    with patch.object(WordPressApiTube, "_get_json", lambda self, url, referer=None: (shown.append((self.name, url)) or [film], {"X-WP-TotalPages": "3"})), \
            patch.object(WordPressApiTube, "add_link", lambda self, *a, **k: shown.append(a[:4])), \
            patch.object(WordPressApiTube, "add_dir", lambda self, *a, **k: shown.append((a[0], a[1], k.get("page")))), \
            patch.object(WordPressApiTube, "end_directory", lambda self, *a, **k: None):
        website.search("two words")
    assert shown[0][0] == module_name and "/wp-json/" in shown[0][1] and "search=two+words" in shown[0][1], shown
    assert shown[1] == ("A", film["link"], 4, "https://img.test/a.jpg") and shown[2][0] == "Next Page" and shown[2][2] == 2 and "/?s=two" in shown[2][1], shown

# Retro network: result pages link ?viewkey= or ?watch=, and "s" no longer searches.
for module_name, class_name, link in (("myclassicp", "MyClassicP", "/vintage/?viewkey=abc"), ("vintageworldp", "VintageWorldP", "/?watch=abc&c=x")):
    website = site(module_name, class_name)
    assert website.search_url == website.base_url + "?keywords={}"
    card = "<div class=fuo><a href='{}'><div><img src='//img.test/1.jpg' ></div><div class=ebs>Clip</div><div>10:40</div></a></div>".format(link)
    videos = website._extract_videos(card)
    assert [(v["url"], v["info"]["title"]) for v in videos] == [(website.base_url.rstrip("/") + link, "Clip")], videos
print("listings and search ok")
print("site repairs ok")


def module_site(name):
    """The one website class a module defines, with its lists recorded instead of shown."""
    module = importlib.import_module("resources.websites." + name)
    cls = next(c for c in vars(module).values() if isinstance(c, type) and issubclass(c, BaseWebsite) and c.__module__ == module.__name__)
    made = cls(-1, addon=addon)
    made.links, made.folders = [], []
    made.add_link = lambda title, url, mode, thumb, *a, **k: made.links.append((title, url, thumb))
    made.add_dir = lambda title, url, mode, *a, **k: made.folders.append((title, url, k.get("page")))
    made.end_directory = made.notify_error = lambda *a, **k: None
    return made


# Searches and page numbers that moved.
milfzr = module_site("milfzr")
assert milfzr.get_page_url("https://milfzr.com/search?s=a+b", 2) == "https://milfzr.com/search?s=a+b&page=2"
assert milfzr.get_page_url("https://milfzr.com/", 3) == "https://milfzr.com/?page=3"
fetishshrine = module_site("fetishshrine")
search = fetishshrine.search_url.format("a+b")
assert fetishshrine._extract_next_page('<a rel="next" href="/search/2/?q=a+b">', search, 1) == "https://www.fetishshrine.com/search/2/?q=a+b"
assert fetishshrine._extract_next_page("<a>last</a>", search, 1) is None
pornmedium = module_site("pornmedium")
assert pornmedium.get_page_url(pornmedium.search_url.format("a"), 2) == "https://pornmedium.com/search/a/all/2/"
letmejerk = module_site("letmejerk")
letmejerk._add_next_page('<a class="x" href="/seek?k=a&amp;page=3" rel="next">')
letmejerk._add_next_page("<a>last</a>")
assert [url for _, url, _ in letmejerk.folders] == ["https://letmejerk.app/seek?k=a&page=3"], letmejerk.folders
archivebate = module_site("archivebate")
archivebate._search_profiles = lambda query, page=1: archivebate.links.append(query)
archivebate.search(" a b ")
assert archivebate.links == ["a b"]
print("moved searches ok")

# bananamovies and speedporn: search through the WordPress API.
for name in ("bananamovies", "speedporn"):
    made = module_site(name)
    post = '{"title":{"rendered":"A &amp; B"},"link":"https://x/a/","meta":{"poster_source_url":"https://x/a.jpg"}}'
    seen = []
    answer = lambda url, referer=None, body="[" + ",".join([post] * 24) + "]": seen.append(url) or body
    made.make_request = made._make_request = answer
    made.search("a b")
    assert made.links[0] == ("A & B", "https://x/a/", "https://x/a.jpg"), made.links[0]
    assert seen[0].endswith("&page=1&search=a+b") and made.folders[0][1].endswith("&page=2&search=a+b"), (seen, made.folders)
    made.folders = []
    made.make_request = made._make_request = lambda url, referer=None: None
    made.search("a")
    assert made.folders == []
print("wordpress search ok")

# New result cards.
retro = module_site("retropornarchives")
card = ("<div data-v='1'><a href='/amateur/kM4uxUog48k'><div class=rlx><img src='//art.example/1.jpg' ></div></a>"
        "<div class=yvz><div class=xjf>Sample</div></div><div>04:24</div></div><a href='/amateur/not-a-video'>Tag</a>")
assert [v["url"] for v in retro._extract_videos(card)] == ["https://retropornarchives.com/amateur/kM4uxUog48k"]
xmovies = module_site("xmoviesforyou")
xmovies.make_request = lambda url: '<a href="/sample" class="card">\n<div class="thumb">\n<img src="https://x/a.webp" alt="Sample" width="480">'
xmovies._get_listing("https://xmoviesforyou.com/new-search?q=a")
assert xmovies.links == [("Sample", "https://xmoviesforyou.com/sample", "https://x/a.webp")], xmovies.links
freaky = module_site("shesfreaky")
card = ('<div id="item-%d" class="video-card mb-5"><a href="/video/sample-%d.html"><div><img class="w-full" src="//cdn/x-%d.jpg" />'
        '<div class="absolute">0:33</div></div></a><a href="/video/sample-%d.html">My Clip</a></div>')
videos = freaky._extract_videos("".join(card % ((n,) * 4) for n in (1, 2)))
assert [(v["info"], v["thumb"]) for v in videos] == [({"title": "My Clip", "plot": "My Clip", "duration": 33}, "https://cdn/x-%d.jpg" % n) for n in (1, 2)], videos
print("new cards ok")

# Pictures: private videos on thisvid, series posters on watchhentai.
thisvid = module_site("thisvid")
thisvid.parse_video_list('<a href="https://thisvid.com/videos/a/" title="A" class="tumbpu"><span style="background: url(//static.x/2.jpg) left top"><img src="p.gif"></span></a>', "")
assert thisvid.links[0][2] == "https://static.x/2.jpg", thisvid.links
watchhentai = module_site("watchhentai")
fetched = []
watchhentai._get = lambda url, referer=None: fetched.append(url) or '<a href="https://watchhentai.net/videos/a-id-01/">'
videos = watchhentai._series_videos('<link href="https://watchhentai.net/series/feed/"><article><img src="data:x" data-src="https://watchhentai.net/p.jpg">'
                                    '<a href="https://watchhentai.net/series/a/"></a></article>', "")
assert fetched == ["https://watchhentai.net/series/a/"] and "p.jpg" in videos[0]["thumb"], (fetched, videos)
print("pictures ok")

# Players that moved: bondagevalley reads the video from the Core in pieces, pornez and fulleroticmovies.
valley = module_site("bondagevalley")
valley._get = lambda url, referer=None: '<source srcset="https://bondagevalley.cc/i.webp"><source src="https://r.bondagevalley.cc/m/a.webm" type="video/webm">'
stream = valley.resolve_recording_stream("https://bondagevalley.cc/watch/a.html")
assert (stream["url"], stream["extension"]) == ("https://r.bondagevalley.cc/m/a.webm", "webm"), stream
module = importlib.import_module("resources.websites.bondagevalley")
video, asked = bytes(range(250)), []


def core_answer(url, params, headers, timeout):
    first, last = map(int, headers["Range"][6:].split("-"))
    asked.append((first, last))
    answer = module.requests.Response()
    answer.status_code, answer._content = 206, video[first:last + 1]
    answer.headers["Content-Range"] = "bytes {}-{}/250".format(first, min(last, 249))
    return answer


real_get, module.requests.get = module.requests.get, core_answer
try:
    pieces = module._CorePieces()
    pieces.PIECE = 100
    for wanted, status, start, end in (("bytes=0-", 206, 0, 249), ("bytes=120-", 206, 120, 249), ("bytes=5-9", 206, 5, 9), (None, 200, 0, 249)):
        answer = pieces.get("https://x/a", headers={"Range": wanted} if wanted else {})
        assert (answer.status_code, answer.headers["Content-Length"]) == (status, str(end - start + 1)), wanted
        assert b"".join(answer.iter_content()) == video[start:end + 1], wanted
    assert max(last - first for first, last in asked) == 99, asked
finally:
    module.requests.get = real_get
pornez = module_site("pornez")
frame = '<iframe srcdoc="&lt;video&gt;&lt;source src=&quot;https://{}/a.mp4&quot; type=&quot;video/mp4&quot;&gt;&lt;/video&gt;"></iframe>'
pornez._get = lambda url, referer=None: frame.format("ahcdn.pornez.cam/shorts") + frame.format("cdn.x")
assert pornez.resolve_recording_stream("https://pornez.cam/a/")["url"] == "https://cdn.x/a.mp4"
fullerotic = module_site("fulleroticmovies")
fullerotic._get = lambda url, referer=None: "video_url: 'https://www.fulleroticmovies.net/get_stream/1.mp4?md5=a', generate_mp4('x')"
fullerotic._resolve_player_api_stream = lambda url, content: {"url": "api"}
assert fullerotic.resolve_recording_stream("https://www.fulleroticmovies.net/video/a") == {"url": "api"}
# pornavhd: page with a token, check-in, then the same page again with the stream address.
player = importlib.import_module("resources.lib.resolvers.recordplay_resolver")
calls, stream_url = [], "https://o1.x/file/master.m3u8"


class PlayerSession:
    def __init__(self):
        self.headers = {}

    def get(self, url, params=None, timeout=None):
        calls.append(("GET", url, params))
        ready = calls[-2:-1] and calls[-2][0] == "POST" and params["ad"] == "tok"
        data = {"hls": stream_url} if ready else {"hls": "", "ad": "tok", "view": "v", "file_code": "abc"}
        text = '<script id="so-play" type="application/json">{}</script>'.format(json.dumps({"data": data}))
        return types.SimpleNamespace(text=text if player_works else "<html></html>")

    def post(self, url, json=None, timeout=None):
        calls.append(("POST", url, json))


real_session, player.requests.Session = player.requests.Session, PlayerSession
try:
    pornavhd, player_works = module_site("pornavhd"), True
    pornavhd._get = lambda url, referer=None: '<iframe src="window.x"></iframe><iframe src="https://video.playerrecord.cfd/e/abc"></iframe>'
    stream = pornavhd.resolve_recording_stream("https://pornavhd.com/a/")
    assert stream["url"] == stream_url and list(stream["headers"]) == ["User-Agent"], stream
    assert [(kind, url) for kind, url, _ in calls] == [
        ("GET", "https://video.playerrecord.cfd/e/abc"), ("POST", "https://video.playerrecord.cfd/app/v1/play/abc/beat"),
        ("GET", "https://video.playerrecord.cfd/e/abc")], calls
    assert calls[1][2]["view"] == "v" and calls[1][2]["adblock"] is True and calls[2][2]["ref"] == "https://pornavhd.com/"
    player_works = False
    assert pornavhd.resolve_recording_stream("https://pornavhd.com/a/") is None
finally:
    player.requests.Session = real_session
module = importlib.import_module("resources.websites.javhdporn")
jav = module.JavhdpornWebsite(-1)
jav.folders, jav.add_link, jav.end_directory = [], lambda *a, **k: None, lambda *a, **k: None
jav.add_dir = lambda title, url, *a, **k: jav.folders.append((title, url))
module.javhdporn_resolver.resolve = lambda url, referer=None: ("https://s1.x/a.m3u8", {"Referer": "https://p/"})
stream = jav.resolve_recording_stream("https://www.javhdporn.net/video/a/")
assert stream["url"].startswith("http://127.0.0.1:8191/stream/playlist.m3u8?url=https%3A%2F%2Fs1.x%2Fa.m3u8&r=https") and stream["headers"] == {}, stream
jav._fetch = lambda url: '<a href="https://www.javhdporn.net/page/2/">2</a>'
jav.process_content("BOOTSTRAP")
assert jav.folders[-1][1] == "https://www.javhdporn.net/v3/category/censored/page/2/", jav.folders
print("moved players ok")
