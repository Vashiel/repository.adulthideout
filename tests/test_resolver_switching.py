"""Verify global resolver filtering, ordering, preflight, and mirror switching."""

import io
import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "headless"))
import kvat_run

kvat_run._bootstrap()

from resources.lib.resolvers import resolver
from resources.websites.pornhoarder import PornhoarderWebsite
from resources.websites.streamporn import StreamPorn
from resources.websites.xopenload import XopenloadWebsite
from resources.websites.euroxxx import EuroXXX
from resources.websites.filmadult import FilmAdult


class FakeAddon:
    def __init__(self, settings=None):
        self._settings = dict(settings or {})

    def getSetting(self, key):
        return self._settings.get(key, "")


class FakeResponse:
    def __init__(self, body=b"", status=200, content_type="video/mp4"):
        self._body = body
        self._status = status
        self.headers = {"Content-Type": content_type}

    def getcode(self):
        return self._status

    def read(self, size=-1):
        return self._body[:size] if size and size > 0 else self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_preferred_key_parses_indices_and_select_labels():
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "0"})) is None
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "Default"})) is None
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "3"})) == "streamtape"
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "StreamTape"})) == "streamtape"
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "8"})) == "lulustream"
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "Lulu"})) == "lulustream"
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "Dood"})) == "doodstream"
    assert resolver._preferred_key(FakeAddon({"resolver_preferred": "Netu"})) == "dirtyvideo"


def test_resolve_blocks_disabled_before_core():
    addon = FakeAddon({"resolver_enable_doodstream": "false"})
    with patch.object(resolver.urllib.request, "urlopen", side_effect=AssertionError("Core must not be called")):
        url, hdrs = resolver.resolve("https://doodstream.com/e/abc", addon=addon)
    assert url == "" and hdrs == {}


def test_resolve_first_working_filters_orders_and_switches():
    addon = FakeAddon({
        "resolver_preferred": "Lulu",
        "resolver_enable_doodstream": "false",
        "resolver_preflight": "true",
    })
    urls = [
        "https://doodstream.com/e/disabled",
        "https://streamtape.com/e/fallback_ok",
        "https://lplaygo.com/e/lulu_fails",
    ]

    called = []

    def fake_resolve(candidate, referer="", headers=None, addon=None, use_core=True):
        called.append((candidate, use_core))
        if "lplaygo.com" in candidate:
            return "", {}
        return "https://cdn.invalid/video.mp4", {"User-Agent": "UA"}

    with patch.object(resolver.urllib.request, "urlopen", side_effect=urllib.error.URLError("no core")), \
         patch.object(resolver, "resolve", side_effect=fake_resolve), \
         patch.object(resolver, "probe_resolved_stream", return_value=True):
        stream, hdrs, winner = resolver.resolve_first_working(urls, addon=addon)

    assert stream == "https://cdn.invalid/video.mp4"
    assert winner == "https://streamtape.com/e/fallback_ok"
    assert called == [
        ("https://lplaygo.com/e/lulu_fails", False),
        ("https://streamtape.com/e/fallback_ok", False),
    ]


def test_resolve_first_working_rejects_raw_embed_and_gif_stub():
    addon = FakeAddon({"resolver_preflight": "true"})
    urls = [
        "https://streamcash.to/embed/unknown",
        "https://mygoodporn.tv/embed/gifstub",
        "https://streamtape.com/e/good",
    ]

    def fake_resolve(candidate, referer="", headers=None, addon=None, use_core=True):
        if "streamcash.to" in candidate:
            return candidate + "|User-Agent=UA", {}
        if "mygoodporn.tv" in candidate:
            return "https://mygoodporn.tv/fake.mp4", {}
        return "https://cdn.invalid/good.mp4", {}

    def fake_urlopen(req, timeout=7):
        u = req.full_url
        if "streamcash.to" in u:
            return FakeResponse(b"<html>error</html>", 200, "text/html; charset=utf-8")
        if "mygoodporn.tv" in u:
            return FakeResponse(b"GIF89a" + b"\x00" * 37, 200, "image/gif")
        return FakeResponse(b"\x00\x00\x00\x20ftypmp42" + b"\x00" * 200, 200, "video/mp4")

    with patch.object(resolver.urllib.request, "urlopen", side_effect=fake_urlopen), \
         patch.object(resolver, "resolve", side_effect=fake_resolve):
        # First urlopen is Core (return non-json/raise? no, fake_urlopen returns FakeResponse, so patch Core URL separately)
        pass

    def fake_urlopen_split(req, timeout=7):
        if "127.0.0.1:8191" in req.full_url:
            raise urllib.error.URLError("no core")
        return fake_urlopen(req, timeout=timeout)

    with patch.object(resolver.urllib.request, "urlopen", side_effect=fake_urlopen_split), \
         patch.object(resolver, "resolve", side_effect=fake_resolve):
        stream, _, winner = resolver.resolve_first_working(urls, addon=addon)

    assert stream == "https://cdn.invalid/good.mp4"
    assert winner == "https://streamtape.com/e/good"


def test_resolve_first_working_string_guard():
    assert resolver.resolve_first_working("<html>not a list</html>") == ("", {}, "")


def test_pornhoarder_multi_server_switching_and_settings():
    ph = PornhoarderWebsite.__new__(PornhoarderWebsite)
    ph.base_url = "https://pornhoarder.tv"
    ph.player_base = "https://pornhoarder.net"
    ph.ua = "UA"
    ph.addon = FakeAddon({"resolver_preferred": "Lulu", "resolver_enable_doodstream": "true"})

    page_dood = (
        '<iframe src="https://pornhoarder.net/player.php?video=DOOD1"></iframe>'
        '<div class="item" title="hosted on doodstream">doodstream</div>'
        '<div class="video-detail-servers"><ul class="server-list">'
        '<li><a href="/pornvideo/v/dood" title="Watch this video on doodstream"><img alt="doodstream"> doodstream</a></li>'
        '<li><a href="/pornvideo/v/lulu" title="Watch this video on lulustream"><img alt="lulustream"> lulustream</a></li>'
        '</ul></div>'
    )
    page_lulu = '<iframe src="https://pornhoarder.net/player.php?video=LULU1"></iframe>'
    player_lulu = '<iframe src="https://lplaygo.com/e/abc123"></iframe>'

    pages = {
        "https://pornhoarder.tv/pornvideo/v/dood": page_dood,
        "https://pornhoarder.tv/pornvideo/v/lulu": page_lulu,
        "https://pornhoarder.net/player.php?video=LULU1": player_lulu,
    }
    ph._make_request = lambda u, referer=None, method="GET", data=None: pages.get(u, "")

    servers = ph._extract_server_pages(page_dood, "https://pornhoarder.tv/pornvideo/v/dood")
    assert [s[1] for s in servers] == ["lulustream", "doodstream"]

    with patch.object(resolver, "resolve_first_working", return_value=("https://cdn.invalid/lulu.m3u8", {"Referer": "https://lplaygo.com/"}, "https://lplaygo.com/e/abc123")):
        res = ph.resolve_recording_stream("https://pornhoarder.tv/pornvideo/v/dood")
    assert res["url"] == "https://cdn.invalid/lulu.m3u8"
    assert res["extension"] == "m3u8"


def test_migrated_sites_accept_registry_alias():
    alias = "https://new-example.invalid/e/sample"
    entry = next(item for item in resolver.RESOLVERS if item["key"] == "lulustream")
    markup = f'<iframe src="{alias}"></iframe><a href="{alias}">watch</a>'
    with patch.dict(entry, hosts=entry["hosts"] + ("new-example.invalid",)):
        sp = StreamPorn.__new__(StreamPorn)
        assert alias in sp._host_links(f'<a href="{alias}" id="#iframe"></a>')
        xo = XopenloadWebsite.__new__(XopenloadWebsite)
        assert alias in xo._extract_host_links(markup)
        fa = FilmAdult.__new__(FilmAdult)
        assert alias in fa._host_links(markup)
        eu = EuroXXX.__new__(EuroXXX)
        eu._get = lambda *a, **kw: markup
        eu.base_url = "https://euroxxx.invalid/"
        assert alias in eu._host_links("https://euroxxx.invalid/v1")


def test_streamcash_resolver_and_mygoodporn_kvs_fallback():
    import base64
    from resources.lib.resolvers import streamcash_resolver
    from resources.lib.kvs_tube import KVSTubeWebsite
    from resources.websites.mygoodporn import MyGoodPorn

    payload = base64.b64encode(json.dumps({"src": "https://cdn.streamcash.to/videos/abc/index.m3u8"}).encode("utf-8")).decode("ascii")
    html_body = f"<script>window.__PCr='{payload}';</script>"

    class Resp:
        status_code = 200
        text = html_body

    with patch.object(streamcash_resolver.requests, "get", return_value=Resp()):
        stream_url, hdrs = streamcash_resolver.resolve("https://streamcash.to/embed/abc", referer="https://premiumporn.org/")
    assert stream_url == "https://cdn.streamcash.to/videos/abc/index.m3u8"
    assert hdrs.get("Referer") == "https://streamcash.to/"
    assert hdrs.get("Origin") == "https://streamcash.to"
    assert resolver.resolver_key_for_embed("https://streamcash.to/embed/abc") == "streamcash"

    mgp = MyGoodPorn.__new__(MyGoodPorn)
    mgp.base_url = "https://mygoodporn.tv/"
    mgp.addon = FakeAddon()
    mgp._headers = lambda *a, **kw: {}
    mgp._get = lambda *a, **kw: '<iframe src="https://mygoodporn.tv/embed/12345"></iframe>'
    with patch.object(KVSTubeWebsite, "resolve_recording_stream", return_value={"url": "https://mygoodporn.tv/get_file/12345.mp4", "headers": {}, "extension": "mp4"}) as kvs_res:
        res = mgp.resolve_recording_stream("https://mygoodporn.tv/video/12345/test/")
    assert kvs_res.called
    assert res["url"] == "https://mygoodporn.tv/get_file/12345.mp4"


def test_xtremestream_resolver_xsftk():
    import hashlib
    import urllib.request
    from resources.lib.resolvers import xtremestream_resolver

    assert resolver.resolver_key_for_embed("https://perv.xtremestream.xyz/player/index.php?data=abc") == "xtremestream"

    vid, vt = "vid123", "tok456"
    manifest_obj = {
        "1080": {"td": 6, "durs": [6.0], "bw": 3500000, "res": "1920x1080"},
        "cdn": ["cdn1.xspcdn01.click"],
    }
    xor_key = hashlib.sha256(f"M|{vid}|{vt}".encode("utf-8")).digest()
    raw_manifest = json.dumps(manifest_obj).encode("utf-8")
    enc_manifest = bytes(b ^ xor_key[i % len(xor_key)] for i, b in enumerate(raw_manifest))
    aes_key = b"0123456789abcdef"
    seg_bytes = b"\x00" * 188

    class Resp:
        def __init__(self, content=b"", text="", status_code=200):
            self.content = content
            self.text = text
            self.status_code = status_code

    import threading
    from resources.lib import core_transport

    bypass_states = []

    def fake_get(url, headers=None, timeout=15, verify=True):
        if "op=manifest" in url or "op=key" in url or "cdn1.xspcdn01.click" in url:
            bypass_states.append((url, getattr(threading.current_thread(), core_transport._BYPASS_ATTR, False)))
        if "op=manifest" in url:
            return Resp(content=enc_manifest)
        if "op=key" in url:
            return Resp(content=aes_key)
        if "cdn1.xspcdn01.click" in url:
            return Resp(content=seg_bytes)
        return Resp(status_code=404)

    iframe_html = f'<script>XSFTK.boot("{vid}", "{vt}", player);</script>'
    with patch.object(xtremestream_resolver.requests, "get", side_effect=fake_get), \
         patch.object(xtremestream_resolver.requests.Session, "get", side_effect=fake_get):
        master_url, hdrs = xtremestream_resolver.resolve(
            "https://perv.xtremestream.xyz/player/index.php?data=vid123",
            referer="https://pervtube.net/",
            fetch_fn=lambda u, referer="": iframe_html,
        )
        assert master_url.startswith("http://127.0.0.1:") and master_url.endswith("/master.m3u8")
        assert hdrs == {}
        base = master_url.rsplit("/", 1)[0]
        local_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        master_txt = local_open(master_url, timeout=5).read().decode("utf-8")
        assert "/playlist/1080.m3u8" in master_txt
        pl_txt = local_open(base + "/playlist/1080.m3u8", timeout=5).read().decode("utf-8")
        assert "#EXT-X-KEY:METHOD=AES-128" in pl_txt and "/seg/1080/0.ts" in pl_txt
        assert local_open(base + "/key", timeout=5).read() == aes_key
        seg_resp = local_open(base + "/seg/1080/0.ts", timeout=5)
        assert seg_resp.headers.get("Content-Type") == "video/mp2t"
        assert seg_resp.read() == seg_bytes
        for head_path in ("/master.m3u8", "/playlist/1080.m3u8", "/key", "/seg/1080/0.ts"):
            head_req = urllib.request.Request(base + head_path, method="HEAD")
            head_resp = local_open(head_req, timeout=5)
            assert head_resp.status == 200
        assert bypass_states and all(state is True for _, state in bypass_states), bypass_states
        with xtremestream_resolver._ACTIVE_LOCK:
            for srv in list(xtremestream_resolver._ACTIVE_SERVERS):
                srv.stop()
            xtremestream_resolver._ACTIVE_SERVERS.clear()


def test_core_transport_rejects_binary_disguised_as_html_and_settings_enum():
    import http.client
    import os
    from resources.lib import core_transport

    fake_payload = json.dumps({
        "solution": {
            "status": 200,
            "url": "https://cdn.example/seg.html",
            "headers": {"content-type": "text/html; charset=utf-8"},
            "response": "\x00\x01\x02" + ("\ufffd" * 20),
        }
    }).encode("utf-8")

    class FakeReply:
        status = 200
        def read(self):
            return fake_payload

    class FakeConn:
        def __init__(self, *a, **kw): pass
        def request(self, *a, **kw): pass
        def getresponse(self): return FakeReply()
        def close(self): pass

    with patch.object(http.client, "HTTPConnection", FakeConn):
        assert core_transport._core_solution("https://cdn.example/seg.html", {}, 10) is None

    settings_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "plugin.video.adulthideout",
        "resources",
        "settings.xml",
    )
    with open(settings_path, "r", encoding="utf-8") as handle:
        settings_xml = handle.read()
    assert 'id="resolver_preferred" type="enum"' in settings_xml
    assert 'default="0"' in settings_xml


def test_loadvid_pornflicks_siska_and_retro_fixes():
    import threading
    from resources.lib import core_transport
    from resources.lib.resolvers import loadvid_resolver, local_hls_proxy, pornflicks_resolver
    from resources.websites.siska import SiskaWebsite
    from resources.lib.retro_stream_network import RetroStreamNetworkWebsite

    assert resolver.resolver_key_for_embed("https://xxvideoss.net/e/abc") == "lulustream"
    assert resolver.resolver_key_for_embed("https://oisauh.co/e/abc") == "pornflicks"
    assert resolver.resolver_key_for_embed("https://stream.pornflicks.tv/e/abc") == "pornflicks"

    class Resp:
        def __init__(self, text="", content=b"", status_code=200, url=""):
            self.text = text
            self.content = content or text.encode("utf-8")
            self.status_code = status_code
            self.url = url
        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")
        def json(self):
            return json.loads(self.text)

    # 1. loadvid_resolver: core_bypass + .png -> /seg/{id}.ts + PNG prefix strip
    lv_bypass = []
    png_ts = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00IEND\xaeB`\x82" + (b"\x47" + b"\x00" * 187) * 2
    def fake_lv_get(self, url, headers=None, timeout=20, verify=True):
        lv_bypass.append(getattr(threading.current_thread(), core_transport._BYPASS_ATTR, False))
        if "loadvid.com/videos/play/" in url:
            return Resp(text='<meta name="csrf-token" content="tok1"><script>videoHash: \'h1\', videoToken: \'t1\'</script>')
        if "seg0.png" in url:
            return Resp(content=png_ts)
        return Resp(status_code=404)
    def fake_lv_post(self, url, headers=None, data=None, timeout=20):
        lv_bypass.append(getattr(threading.current_thread(), core_transport._BYPASS_ATTR, False))
        return Resp(text="#EXTM3U\n#EXTINF:5.0,\nhttps://cdn.example/seg0.png\n#EXT-X-ENDLIST\n")

    with patch.object(loadvid_resolver.requests.Session, "get", fake_lv_get), \
         patch.object(loadvid_resolver.requests.Session, "post", fake_lv_post):
        lv_url, lv_hdrs = loadvid_resolver.resolve("https://cdn.loadvid.com/videos/play/abc", referer="https://pornbusy.com/")
        assert lv_url.startswith("http://127.0.0.1:") and lv_url.endswith("/master.m3u8")
        assert lv_hdrs == {}
        local_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        m3u8_txt = local_open(lv_url, timeout=5).read().decode("utf-8")
        seg_line = next(l for l in m3u8_txt.splitlines() if "/seg/" in l)
        assert seg_line.endswith(".ts")
        seg_resp = local_open(seg_line, timeout=5)
        assert seg_resp.headers.get("Content-Type") == "video/mp2t"
        assert seg_resp.read().startswith(b"\x47")
        assert all(lv_bypass)

    # 2. pornflicks_resolver: .js -> /seg/{id}.ts
    pf_bypass = []
    def fake_pf_post(url, headers=None, json=None, timeout=15, verify=True):
        pf_bypass.append(getattr(threading.current_thread(), core_transport._BYPASS_ATTR, False))
        return Resp(text='{"streaming_url": "https://cdn.example/hls/master.m3u8"}')
    def fake_pf_get(self, url, headers=None, timeout=20, verify=True):
        pf_bypass.append(getattr(threading.current_thread(), core_transport._BYPASS_ATTR, False))
        if "master.m3u8" in url:
            return Resp(text="#EXTM3U\n#EXTINF:5.0,\nhttps://cdn.example/hls/seg_000.js\n#EXT-X-ENDLIST\n", url=url)
        if "seg_000.js" in url:
            return Resp(content=(b"\x47" + b"\x00" * 187) * 2)
        return Resp(status_code=404)

    with patch.object(pornflicks_resolver.requests, "post", fake_pf_post), \
         patch.object(local_hls_proxy.requests.Session, "get", fake_pf_get):
        pf_url, _ = pornflicks_resolver.resolve("https://oisauh.co/e/xyz123", referer="https://pornbusy.com/")
        assert pf_url.startswith("http://127.0.0.1:") and pf_url.endswith("/master.m3u8")
        local_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        pf_m3u8 = local_open(pf_url, timeout=5).read().decode("utf-8")
        pf_seg = next(l for l in pf_m3u8.splitlines() if "/seg/" in l)
        assert pf_seg.endswith(".ts")
        assert local_open(pf_seg, timeout=5).headers.get("Content-Type") == "video/mp2t"
        assert all(pf_bypass)

    local_hls_proxy.stop_all_local_proxies()

    # 3. Siska rotating nonce
    siska = SiskaWebsite.__new__(SiskaWebsite)
    siska.base_url = "https://siska.tv"
    siska.ua = "UA"
    siska.addon = None
    nonces_seen = []
    class FakeSess:
        def post(self, url, headers=None, json=None, timeout=15):
            nonces_seen.append(headers.get("X-Stream-Nonce"))
            if json.get("player") == "player1":
                return Resp(text='{"url":"https://lplaygo.com/e/111","nextNonce":"n2"}')
            return Resp(text='{"url":"https://playmogo.com/e/222","nextNonce":"n3"}')
    siska.session = FakeSess()
    html_siska = '<div data-post-id="42"><button data-player="player1"></button><button data-player="player2"></button></div><script>window.__PLAYER_CFG__={api:"/api/stream.php",nonce:"n1"};</script>'
    links = siska._extract_ajax_player_links(html_siska, "https://siska.tv/video.php?videoID=42")
    assert nonces_seen == ["n1", "n2"]
    assert links == ["https://lplaygo.com/e/111", "https://playmogo.com/e/222"]

    # 4. RetroStreamNetworkWebsite sends a confirmed challenge to the solver (wowxxx transfer)
    retro = RetroStreamNetworkWebsite.__new__(RetroStreamNetworkWebsite)
    retro.name = "vintagehunterporn"
    retro.base_url = "https://vintagehunterporn.com/"
    retro.headers = {"User-Agent": "UA"}
    retro.logger = type("L", (), {"info": lambda *a: None, "warning": lambda *a: None, "error": lambda *a: None, "debug": lambda *a: None})()
    retro._get_cached_page = lambda *a, **kw: None
    retro._load_cached_cookies = lambda: None
    cache_writes = []
    retro._save_cached_cookies = lambda *a: cache_writes.append(("cookies", a))
    retro._save_cached_page = lambda *a: cache_writes.append(("page", a))

    def solver_answer(url, timeout):
        solver_calls.append((url, timeout))
        return {"status": 200, "response": "<html>ok</html>", "cookies": [], "userAgent": "UA"}

    for label, headers, text in (
        ("confirmed challenge", {"cf-mitigated": "challenge"}, "Just a moment"),
        ("unmarked 403", {}, "forbidden"),
    ):
        solver_calls = []
        retro._core_solution = solver_answer
        retro.session = type("S", (), {
            "cookies": type("C", (), {"clear": lambda self: None, "set": lambda *a, **kw: None, "__iter__": lambda self: iter([])})(),
            "get": lambda *a, **kw: type("R", (), {"status_code": 403, "headers": dict(headers), "text": text})(),
        })()
        body = retro.make_request("https://vintagehunterporn.com/vintage/abc")
        assert body == "<html>ok</html>", (label, body)
        assert len(solver_calls) == 1, (label, solver_calls)
        assert any(kind == "page" for kind, _ in cache_writes), (label, cache_writes)
        cache_writes.clear()


def test_stream_requests_reject_invalid_tls():
    import requests
    from resources.lib.resolvers import local_hls_proxy, pornflicks_resolver, xtremestream_resolver

    bad_cert = requests.exceptions.SSLError("untrusted certificate")
    url = "https://player.invalid/e/sample"
    proxy = local_hls_proxy.LocalHlsProxyServer(master_url=url)
    with patch.object(proxy._session(), "get", side_effect=bad_cert) as get:
        try:
            proxy._fetch(url)
        except requests.exceptions.SSLError:
            pass
        else:
            raise AssertionError("Proxy swallowed the certificate failure")
        get.assert_called_once()
        assert get.call_args.kwargs["verify"] is True

    with patch.object(requests, "post", side_effect=bad_cert) as post:
        assert pornflicks_resolver.resolve(url) == ("", {})
        post.assert_called_once()
        assert post.call_args.kwargs["verify"] is True

    with patch.object(requests, "get", side_effect=bad_cert) as get, \
         patch.object(xtremestream_resolver.resolver_utils, "http_get") as fallback:
        assert xtremestream_resolver.resolve(url) == ("", {})
        get.assert_called_once()
        assert get.call_args.kwargs["verify"] is True
        fallback.assert_not_called()


if __name__ == "__main__":
    test_stream_requests_reject_invalid_tls()
    test_preferred_key_parses_indices_and_select_labels()
    test_resolve_blocks_disabled_before_core()
    test_resolve_first_working_filters_orders_and_switches()
    test_resolve_first_working_rejects_raw_embed_and_gif_stub()
    test_resolve_first_working_string_guard()
    test_pornhoarder_multi_server_switching_and_settings()
    test_migrated_sites_accept_registry_alias()
    test_streamcash_resolver_and_mygoodporn_kvs_fallback()
    test_xtremestream_resolver_xsftk()
    test_core_transport_rejects_binary_disguised_as_html_and_settings_enum()
    test_loadvid_pornflicks_siska_and_retro_fixes()
    print("Global resolver switching tests: all passed")
