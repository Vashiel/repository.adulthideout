"""Run: python tests/test_kvat_checks.py"""
import importlib.util, os, sys, tempfile, threading, types
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from unittest.mock import Mock, patch

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PROFILE = tempfile.mkdtemp()
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = 0
sys.modules["xbmcvfs"].translatePath = lambda path: path
sys.modules["xbmcvfs"].exists = lambda path: True
addon_path = os.path.join(ROOT, "plugin.video.adulthideout")
sys.modules["xbmcaddon"].Addon = lambda *a: type("A", (), {"getAddonInfo": lambda s, k: addon_path if k == "path" else PROFILE})()

spec = importlib.util.spec_from_file_location("kvat_core", os.path.join(ROOT, "script.adulthideout.kvat", "resources", "lib", "core.py"))
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)

# English by default: a language subdomain, path or page language warns.
assert core.check_language("https://www.eporner.com", {"final_url": "https://www.eporner.com/", "html_lang": "en"})["status"] == "PASS"
# The Core's own visit asks for German; only the module's links decide.
geo = core.check_language("https://xhamster.com", {"final_url": "https://de.xhamster.com/"})
assert geo["status"] == "PASS" and "'de'" in geo["detail"], geo
assert core.check_language("https://www.analdin.com", {}, ["https://www.analdin.com/de/kategorien/"])["status"] == "WARNING"
assert core.check_language("https://x.com", {"html_lang": "ja"})["status"] == "PASS"
native = core.check_language("https://ruporno.net", {"html_lang": "ru"}, [], "ruporno")
assert native["status"] == "PASS" and "ru" in native["detail"], native
german = core.check_language("https://de.borntobefuck.com/", {}, site="borntobefuck")
assert german == {"status": "PASS", "detail": "site language de"}, german
print("language ok")

# Buttons: what the module offers in its source must show up in its start listing.
offered = core.offered_buttons("eporner")
assert {"Search", "Categories"} <= offered, offered
shown = [("Search", "5", ""), ("Next Page >>>>", "2", "u")]
check = core.check_buttons(shown, offered, video_count=30)
assert check["status"] == "WARNING" and "Categories" in check["detail"], check
assert core.check_buttons(shown + [("Categories", "8", "c")], {"Categories"}, 30)["status"] == "PASS"
search_only = [("Search", "5", "")]
assert core.check_buttons(search_only, set(), 30)["status"] == "WARNING"
single = core.check_buttons(search_only, set(), 30, "goperv")
assert single["status"] == "PASS" and "no Next" in single["detail"], single
print("buttons ok")

# Thumbnails: evaluate the whole list; sample five for Express, nine for Standard.
with patch.object(core.xbmc, "getInfoLabel", return_value="21.3"), \
        patch.object(core, "list_module_directory") as direct, \
        patch.object(core, "execute_jsonrpc", return_value={"files": [{"label": "Video"}]}) as rpc:
    assert core.get_directory(core.website_url("thisvid")) == [{"label": "Video"}]
    assert rpc.call_args.args[0] == "Files.GetDirectory"
    direct.assert_not_called()
with patch.object(core.xbmc, "getInfoLabel", return_value="Tactile"), \
        patch.object(core, "list_module_directory", return_value=[]) as direct:
    assert core.get_directory(core.website_url("thisvid")) == []
    direct.assert_called_once()

real = ["https://cdn.x/{}.jpg".format(i) for i in range(10)]
fifth_bad = real[:4] + ["/addon/resources/logos/x.png"] + real[5:]
with patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}) as probe:
    result = core.check_thumbnails(real)
    assert result["check"]["status"] == "PASS" and result["loaded"] == 9, result
    assert [call.args[0] for call in probe.call_args_list] == [real[i] for i in (0, 9, 4, 2, 6, 1, 3, 5, 7)]
    probe.reset_mock()
    result = core.check_thumbnails(fifth_bad)
    assert result["check"]["status"] == "PASS" and result["placeholders"] == 1, result
    assert fifth_bad[4] not in [call.args[0] for call in probe.call_args_list]
    probe.reset_mock()
    result = core.check_thumbnails([""] * 4 + [real[4]] + [""] * 5)
    assert result["check"]["status"] == "WARNING" and result["placeholders"] == 9, result
    assert core.check_thumbnails(["https://x/blank.gif"] * 10)["check"]["status"] == "WARNING"
    # hdporn92's search showed the logo for 11 of 24 videos and passed.
    assert core.check_thumbnails([""] * 11 + real)["check"]["status"] == "WARNING"
    assert core.check_thumbnails([""] * 3 + real[3:])["check"]["status"] == "WARNING"
    assert core.check_thumbnails([""] * 2 + real[2:], verify=False)["check"]["status"] == "PASS"
    assert core.check_thumbnails(["https://cdn.x/same.jpg"] * 8 + real[:2])["check"]["status"] == "WARNING"
    assert core.check_thumbnails(real, verify=False)["status"] == "present"
    probe.assert_not_called()

def only_fifth_loads(url, timeout):
    return {"status": "loaded"} if url == real[4] else {"status": "failed", "error": "404"}

with patch.object(core, "probe_thumbnail", side_effect=only_fifth_loads):
    result = core.check_thumbnails(real)
    assert result["check"]["status"] == "WARNING" and result["loaded"] == 1 and result["failed"] == 8, result
items = [
    {"file": "plugin://plugin.video.adulthideout/?mode=4&item={}".format(i), "thumbnail": url}
    for i, url in enumerate(fifth_bad)
]
with patch.object(core, "get_directory", return_value=items):
    with patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}):
        listing = core.inspect_listing("eroticmv")
        assert listing["status"] == "PASS" and listing["thumbnail"]["placeholders"] == 1, listing
        assert listing["thumbnail"]["loaded"] == 9 and listing["videos"] == 10, listing
with patch.object(core, "probe_thumbnail", side_effect=[
    {"status": "failed", "error": "404"}, *[{"status": "loaded"}] * 8
]):
    result = core.check_thumbnails(real)
    assert result["check"]["status"] == "PASS" and result["failed"] == 1, result
with patch.object(core, "probe_thumbnail", return_value={"status": "loaded", "fingerprint": "same"}):
    result = core.check_thumbnails(real)
    assert result["check"]["status"] == "WARNING" and "identical" in result["check"]["detail"], result
with patch.object(core, "probe_thumbnail", side_effect=lambda url, timeout: {
    "status": "loaded", "fingerprint": "real" if url == real[4] else "placeholder"
}):
    result = core.check_thumbnails(real)
    assert result["check"]["status"] == "WARNING" and "8 of 9" in result["check"]["detail"], result
with patch.object(core.time, "monotonic", side_effect=(0.0, 0.0, 3.0, 6.0)):
    with patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}) as probe:
        result = core.check_thumbnails(real)
        assert result["check"]["status"] == "WARNING" and "time budget" in result["check"]["detail"], result
        assert probe.call_count == 2
with patch.object(core.time, "monotonic", side_effect=(0.0, 0.0, 1.0, 2.0, 3.0, 4.0, 6.0)):
    with patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}) as probe:
        result = core.check_thumbnails(real)
        assert result["check"]["status"] == "PASS" and "5 of 9" in result["check"]["detail"], result
        assert probe.call_count == 5

proxied = "http://127.0.0.1:8191/thumb?u=https%3A%2F%2Fcdn.x%2Fa.jpg&r=x"
assert core._thumb_source(proxied) == "https://cdn.x/a.jpg"
with patch.object(core.urllib.request, "urlopen", return_value=BytesIO(b"GIF89a")) as opener:
    result = core.probe_thumbnail(real[0], timeout=2.5)
    assert result["status"] == "loaded" and result["fingerprint"], result
    assert opener.call_args.kwargs["timeout"] == 2.5
    # Like Kodi's artwork loader, never Python's default agent (fastpic answers that with HTML).
    assert "python" not in opener.call_args.args[0].get_header("User-agent", "python").lower()
    # With ALPN, as Kodi's curl does: Jetpack's image CDN answers 404 without it.
    assert opener.call_args.kwargs["context"] is core._THUMB_TLS
with patch.object(core.urllib.request, "urlopen", return_value=BytesIO(b"GIF89a" + b"0" * core.THUMB_READ_LIMIT)):
    result = core.probe_thumbnail(real[0])
    assert result["bytes_checked"] == core.THUMB_READ_LIMIT and "fingerprint" not in result, result
partial = BytesIO(b"GIF89a")
partial.status = 206
with patch.object(core.urllib.request, "urlopen", return_value=partial):
    result = core.probe_thumbnail(real[0])
    assert result["status"] == "loaded" and "fingerprint" not in result, result
with patch.object(core.urllib.request, "urlopen", return_value=BytesIO(b"<!doctype html><title>not an image</title>")):
    assert core.probe_thumbnail(real[0])["status"] == "failed"
print("thumbnails ok")
assert core.thumbnail_from_item({"fanart": "background.jpg"}) == ""
assert core.is_placeholder_thumb("DefaultVideo.png")
with patch.object(core.urllib.request, "urlopen", return_value=BytesIO(b"RIFF1234WEBPVP8 ")):
    assert core.probe_thumbnail(real[0])["status"] == "failed"
import base64
webp = base64.b64decode("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA")
with patch.object(core.urllib.request, "urlopen", return_value=BytesIO(webp)) as opener:
    assert core.probe_thumbnail(proxied)["status"] == "loaded"
    assert opener.call_args.args[0].full_url == proxied
assert core.check_core_search("cumlouder", "core generic")["status"] == "SKIPPED"
assert core.check_core_search("pervclips", "core generic")["status"] == "SKIPPED"
# Diagnostics must skip exactly the sites Global Search leaves out.
import ast, os, re
global_search = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin.video.adulthideout", "resources", "lib", "global_search.py"), encoding="utf-8").read()
disabled = re.search(r"_DISABLED_SEARCH_SOURCES = frozenset\((\(.*?\))\)", global_search, re.S).group(1)
assert set(ast.literal_eval(disabled)) == core.SEARCH_DISABLED
assert core.check_core_search("example", "python")["status"] == "SKIPPED"

# urllib3 puts a relative request URL in the exception, including any signed query.
network_error = "HTTPSConnectionPool(host='cdn.example'): Max retries exceeded with url: /media/video?file=sample&acctoken=test (connect timeout=15)"
assert core.sanitize_text(network_error) == (
    "HTTPSConnectionPool(host='cdn.example'): Max retries exceeded with url: /<redacted> (connect timeout=15)"
)


class PlaybackReply(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        self.server.requested_ranges.append(self.headers.get("Range"))
        self.server.language = self.headers.get("Accept-Language")
        status, payload = self.server.replies.pop(0)
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


mp4_header = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42"
with HTTPServer(("127.0.0.1", 0), PlaybackReply) as server:
    server.replies = [(206, mp4_header), (206, b""), (200, b"<!doctype html>not media"), (503, b"")]
    server.requested_ranges = []
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    try:
        controller = Mock()
        controller.start.return_value = "http://127.0.0.1:{}/stream".format(server.server_port)
        page = "https://publisher.example/videos/1/sample/"
        upstream = "https://cdn.example/get_file/sample"
        headers = {"Referer": page}
        instance = types.SimpleNamespace(
            diagnostics_use_playback_proxy=True,
            resolve_recording_stream=Mock(return_value={"url": upstream, "headers": headers}),
            create_playback_proxy=Mock(return_value=controller),
            play_video=Mock(),
        )
        with patch.object(core, "load_website_instance", return_value=instance):
            with patch.object(core, "probe_stream_reachability", side_effect=AssertionError("unexpected direct probe")) as direct:
                results = [core.resolve_and_probe_stream("thothub", page) for _ in range(4)]
                assert [r["status"] for r in results] == ["PASS", "FAILED", "FAILED", "FAILED"], results
                assert [r["http_status"] for r in results] == [206, 206, 200, 503], results
                assert results[0]["bytes_verified"] == len(mp4_header), results[0]
                assert all(r["via"] == "playback_proxy" for r in results), results
                assert server.requested_ranges == ["bytes=0-511"] * 4
                instance.create_playback_proxy.assert_called_with(page, upstream, headers)
                assert instance.create_playback_proxy.call_count == 4

                controller.start.side_effect = OSError("failed to bind")
                result = core.resolve_and_probe_stream("thothub", page)
                assert result["status"] == "FAILED" and "failed to bind" in result["error"], result
                assert controller.stop.call_count == 5

                instance.resolve_recording_stream.return_value = None
                assert core.resolve_and_probe_stream("thothub", page)["status"] == "FAILED"
                assert instance.create_playback_proxy.call_count == 5
                instance.play_video.assert_not_called()
                direct.assert_not_called()

        # pimpbunny refuses the stream (403) without the Accept-Language its page was loaded with.
        direct_url = "http://127.0.0.1:{}/sample.mp4".format(server.server_port)
        for url, sent in ((direct_url, {"Accept-Language": "en-US"}), (direct_url + "|Accept-Language=en-US", None)):
            server.replies, server.language = [(206, mp4_header)], None
            assert core.probe_stream_reachability(url, headers=sent)["status"] == "PASS"
            assert server.language == "en-US", (url, server.language)
        # neporn's video server refuses requests but serves urllib, the client its proxy uses.
        server.replies = [(403, b""), (206, mp4_header)]
        assert core.probe_stream_reachability(direct_url)["status"] == "PASS"
        server.replies = [(403, b""), (403, b"")]
        assert core.probe_stream_reachability(direct_url)["http_status"] == 403
    finally:
        server.shutdown()
        worker.join()
print("playback proxy ok")

# Only reachable, videos and playback fail a site; core is information only.
mk = core.make_check
status, problems = core.summarize_checks({"reachable": mk("PASS", ""), "english": mk("WARNING", "de"), "core": mk("WARNING", "x")})
assert status == "WARNING" and len(problems) == 1
assert core.summarize_checks({"playback": mk("FAILED", "x")})[0] == "FAILED"
assert core.check_core({"core": 1, "fallback": 0}, {"core": 4, "fallback": 0}, "core profile")["status"] == "PASS"
assert core.check_core({"core": 1, "fallback": 0}, {"core": 1, "fallback": 2}, "python")["status"] == "WARNING"
assert core.search_engine("anyporn") == "core profile"
print("summary ok")

# Parallel sites: each thread gets only its own listing; threads without hooks reach the original.
import xbmcplugin
calls = []
xbmcplugin.addDirectoryItem = lambda *a, **k: calls.append("plugin")
core._install_routing()
seen = {"a": [], "b": []}
barrier = threading.Barrier(2)
def lister(name):
    with core.thread_hooks(addDirectoryItem=lambda *a, **k: seen[name].append(a[0])):
        barrier.wait()
        for i in range(50):
            xbmcplugin.addDirectoryItem(name)
threads = [threading.Thread(target=lister, args=(n,)) for n in "ab"]
[t.start() for t in threads]; [t.join() for t in threads]
xbmcplugin.addDirectoryItem("x")
assert seen == {"a": ["a"] * 50, "b": ["b"] * 50} and calls == ["plugin"], (seen, calls)
print("parallel hooks ok")

# Tactile loads the diagnostics anew per run; a second copy must still reach the routing.
spec2 = importlib.util.spec_from_file_location("kvat_core2", spec.origin)
core2 = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(core2)
got = []
with core2.thread_hooks(addDirectoryItem=lambda *a, **k: got.append(a[0])):
    xbmcplugin.addDirectoryItem("second run")
assert got == ["second run"], got
print("reload ok")

# Tactile caches thumbnails as local files: an existing file is a real image, the logo is not.
cached = os.path.join(PROFILE, "thumb.jpg"); open(cached, "wb").write(b"\xff\xd8\xff")
assert not core.is_placeholder_thumb(cached)
assert core.is_placeholder_thumb(os.path.join(PROFILE, "missing.jpg"))
assert core.is_placeholder_thumb(os.path.join(addon_path, "resources", "logos", "x.png"))
print("local thumbs ok")

# Bare Addon() means AdultHideout only for AdultHideout's own code; ids and other callers pass through.
import xbmcaddon
asked = []
inner = core._orig_xbmcaddon_Addon if hasattr(core, "_orig_xbmcaddon_Addon") else None
core.xbmcaddon.Addon.__globals__["_orig_xbmcaddon_Addon"] = lambda *a, **k: asked.append((a, k))
plugin_code = compile("Addon()", "/x/plugin.video.adulthideout/resources/websites/m.py", "eval")
eval(plugin_code, {"Addon": xbmcaddon.Addon})
xbmcaddon.Addon(); xbmcaddon.Addon(id="script.common.plugin.cache")
assert asked == [(("plugin.video.adulthideout",), {}), ((), {}), ((), {"id": "script.common.plugin.cache"})], asked
print("addon ok")

# Read the live engine response, never a package version or the browser profile.
with patch.object(core.http.client, "HTTPConnection") as conn:
    response = conn.return_value.getresponse.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b'{"msg":"AdultHideout Core is ready","version":"0.4.1","userAgent":"private"}'
    ready = core.core_health()
    assert ready == {"status": "ready", "version": "0.4.1"}, ready
    conn.return_value.request.assert_called_once_with("GET", "/health")
    response.read.return_value = b"not json"
    assert core.core_health()["status"] == "invalid"
    conn.return_value.request.side_effect = TimeoutError()
    assert core.core_health()["status"] == "unavailable"
    assert conn.return_value.close.call_count == 3

sample_items = [dict(item, thumbnail=url) for item, url in zip(items, real)]
sample_items.append({"filetype": "directory", "label": "Next", "file": "plugin://x/?mode=2&url=private"})
with patch.object(core, "get_directory", return_value=sample_items), \
        patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}) as probe, \
        patch.object(core, "run_core_diagnostic") as domain, \
        patch.object(core, "module_start_url", return_value="https://example.org/"), \
        patch.object(core, "load_website_instance", return_value=None), \
        patch.object(core, "_core_transport", return_value=None), \
        patch.object(core, "resolve_and_probe_stream", return_value={"status": "PASS"}) as stream, \
        patch.object(core, "check_core_search", return_value=mk("PASS", "ok")) as search:
    quick = core.run_site_test("example", "quick")
    assert quick["status"] == "PASS" and probe.call_count == 5, quick
    assert [call.args[0] for call in probe.call_args_list] == [real[i] for i in (0, 9, 4, 2, 6)]
    assert not ({"buttons", "video_thumbs", "playback_urls"} & set(quick["listing"]))
    stream.assert_not_called()
    search.assert_not_called()
    smart = core.run_site_test("example", "smart")
    assert smart["checks"]["reachable"]["status"] == "PASS" and probe.call_count == 14, smart
    stream.assert_called_once_with("example", items[4]["file"])
    search.assert_called_once()
    offline = core.run_site_test("example", "smart", core_ready=False)
    assert offline["checks"]["search"]["status"] == "SKIPPED"
    search.assert_called_once()
    retry = core.run_site_test("example", "retest")
    assert retry["stream_probe"]["video_number"] == 1
    stream.assert_called_with("example", items[0]["file"])
    domain.assert_not_called()
    with patch.object(core, "get_directory", return_value=[]):
        domain.return_value = {"http_status": 403, "status": "FAILED"}
        empty = core.run_site_test("empty", "smart")
        domain.assert_called_once()
        assert empty["status"] == "FAILED" and empty["checks"]["playback"]["status"] == "SKIPPED"
        assert empty["checks"]["reachable"]["detail"] == "HTTP 403"
    with patch.object(core, "inspect_playback_candidates", return_value={"status": "PASS"}):
        full = core.run_site_test("example", "full")
        assert full["status"] == "PASS" and "buttons" not in full["listing"]
        domain.assert_called_once()

assert core._media_probe(200, "video/mp4", b"")["status"] == "FAILED"
assert core._media_probe(206, "video/mp4", mp4_header)["status"] == "PASS"
assert core._media_probe(200, "text/plain", b"#EXTM3U\n#EXTINF:12")["status"] == "PASS"
assert core._media_probe(200, "application/dash+xml", b'<?xml version="1.0"?><MPD type="static">')["status"] == "PASS"
assert core._media_probe(200, "video/mp4", b'{"error":"unavailable"}')["status"] == "FAILED"
assert core._media_probe(200, "video/mp4", b"unknown bytes")["status"] == "WARNING"
assert core._media_probe(404, "video/mp4", mp4_header)["status"] == "FAILED"
assert core.summarize_checks({"search": mk("SKIPPED", "off")}) == ("PASS", [])
print("engine, fast path and media checks ok")

with patch.object(core, "environment_info", return_value={"core": ready}):
    report = core.build_report("quick", [quick], "now", requested_sites=["example"], health=ready)
    assert report["run"]["complete"] and report["coverage"]["with_videos"] == 1
    assert report["coverage"]["thumbnail_samples"] == 5 and not report["coverage"]["stream_probes"]
    assert "private" not in str(report) and "cdn.x" not in str(report), report
    for batch, cancelled in (([quick], True), ([quick, quick], False), ([], False), ([empty], False)):
        report = core.build_report("quick", batch, "now", cancelled, ["example"], ready)
        assert not report["run"]["complete"], report
    report = core.build_report("smart", [smart, empty], "now", requested_sites=["example", "empty"])
    assert report["run"]["complete"] and report["coverage"]["verified_streams"] == 1
    assert report["summary"]["FAILED"] == 1
print("coverage and incomplete reports ok")

# A queued site has no clock until its thread starts. Saturation must not
# create fake failures for queued sites or hang the controller forever.
monitor = Mock()
monitor.abortRequested.return_value = False
release_worker = threading.Event()
started_sites = []


def stalled(site, **kwargs):
    started_sites.append(site)
    release_worker.wait(4)
    return {"site": site, "status": "PASS"}


with patch.object(core.xbmc, "Monitor", return_value=monitor), \
        patch.object(core, "run_site_test", side_effect=stalled), patch.object(core, "SITE_TIMEOUT", 0.01):
    try:
        batch, stopped = core.run_parallel(["stuck", "queued"], "quick", workers=1)
        assert stopped and started_sites == ["stuck"], (batch, stopped, started_sites)
        assert [(row["site"], row["status"]) for row in batch] == [("stuck", "TIMEOUT")]
    finally:
        release_worker.set()

with patch.object(core.xbmc, "Monitor", return_value=monitor), \
        patch.object(core, "run_site_test", side_effect=lambda site, **kwargs: {"site": site, "status": "PASS"}) as run:
    batch, stopped = core.run_parallel(["b", "a", "b"], "smart", core_ready=False)
    assert not stopped and [row["site"] for row in batch] == ["b", "a"]
    assert run.call_count == 2 and not run.call_args.kwargs["core_ready"]
print("bounded queue ok")

# Express in Kodi: the in-process screen runs first; only its warnings/failures go through
# Kodi's own directory call afterwards, never at the same time (that overlap caused timeouts).
calls = []
screened = {"pass": "PASS", "warn": "WARNING", "slow": "TIMEOUT"}


def two_phase(site, mode, core_ready, fast):
    calls.append((site, fast))
    return {"site": site, "status": screened[site] if fast else "PASS"}


with patch.object(core.xbmc, "Monitor", return_value=monitor), \
        patch.object(core.xbmc, "getInfoLabel", return_value="21.3"), \
        patch.object(core, "_core_transport", return_value=object()), \
        patch.object(core, "run_site_test", side_effect=two_phase):
    batch, stopped = core.run_parallel(["pass", "warn", "slow"], "quick")
assert not stopped and [row["site"] for row in batch] == ["pass", "warn", "slow"], batch
assert [row["status"] for row in batch] == ["PASS", "PASS", "TIMEOUT"], batch
assert batch[1]["screening_status"] == "WARNING" and "screening_status" not in batch[0]
assert calls[-1] == ("warn", False) and all(fast for _, fast in calls[:-1]), calls
print("express two-phase ok")

# Confirm slower screens first, but export each site only once, in requested order.
calls.clear()
screens = []
confirmations = []
collected = []


def screen_fixture(site, mode, core_ready, fast):
    calls.append((site, fast))
    if not fast:
        return {"site": site, "status": "PASS"}
    return {"site": site, "status": "WARNING", "elapsed_seconds": {"a": 1.0, "b": 5.0}[site],
            "listing": {"videos": 10, "thumbnail": {"problem": "dns"}}}


with patch.object(core.xbmc, "Monitor", return_value=monitor), \
        patch.object(core.xbmc, "getInfoLabel", return_value="21.3"), \
        patch.object(core, "_core_transport", return_value=object()), \
        patch.object(core, "run_site_test", side_effect=screen_fixture):
    batch, stopped = core.run_parallel(["a", "b"], "quick", workers=1, collected=collected,
                                       progress_callback=lambda n, site: confirmations.append((n, site)),
                                       screening_callback=lambda n, site: screens.append((n, len(collected))))
    assert calls == [("a", True), ("b", True), ("b", False), ("a", False)], calls
    assert not stopped and screens[-1] == (2, 0) and len(collected) == 2, screens
    assert (1, "a") in confirmations, confirmations
    assert [row["site"] for row in batch] == ["a", "b"]
    assert batch[1]["screening_seconds"] == 5.0 and batch[1]["screening_reason"] == "dns"
    calls.clear()
    batch, stopped = core.run_parallel(["a", "b"], "quick", workers=1,
                                       cancelled_callback=lambda: bool(calls))
    assert stopped and not batch and calls == [("a", True)], calls
    calls.clear()
    core.run_parallel(["a"], "quick")
    core.run_parallel(["a", "b"], "quick", core_ready=False)
    assert len(calls) == 3 and not any(fast for _, fast in calls)
print("express progress, ordering and cancellation ok")

# A slow DNS failure must not consume the entire thumbnail budget again on retries.
dns_error = core.socket.gaierror(11001, "host not found")
stop = Mock()
stop.wait.return_value = False
stop.is_set.return_value = False
core._SITE_BUDGET.stop = stop
core._SITE_BUDGET.deadline = 60.0
try:
    lookup = Mock(side_effect=dns_error)
    with patch.object(core.time, "monotonic", side_effect=[1.0, 1.0, 4.0]):
        try:
            core._bounded_dns(lookup)("example.org", 443)
        except core.socket.gaierror:
            pass
        assert lookup.call_count == 1 and not stop.wait.called
    lookup = Mock(side_effect=[dns_error, ["ok"]])
    with patch.object(core.time, "monotonic", return_value=3.0):
        assert core._bounded_dns(lookup)("example.org", 443) == ["ok"]
        assert lookup.call_count == 2 and stop.wait.call_count == 1
        lookup = Mock(return_value=["ok"])
        resolve = core._bounded_dns(lookup)
        def image(url, timeout):
            assert resolve("cdn.example.org", 443) == ["ok"]
            return {"status": "loaded"}
        with patch.object(core, "probe_thumbnail", side_effect=image):
            for expected in (1, 2):
                check = core.check_thumbnails(real, quick=True)
                assert check["loaded"] == 5 and lookup.call_count == expected
                assert not hasattr(core._SITE_BUDGET, "image_dns")
finally:
    del core._SITE_BUDGET.stop, core._SITE_BUDGET.deadline
with patch.object(core.urllib.request, "urlopen", side_effect=core.urllib.error.URLError(dns_error)):
    assert core.probe_thumbnail(real[0])["problem"] == "dns"
print("bounded DNS ok")

def child_listing(mode, owner="example"):
    return [{"filetype": "directory", "label": "Folder",
             "file": "plugin://plugin.video.adulthideout/?website={}&mode={}".format(owner, mode)}]


with patch.object(core, "get_directory", side_effect=AssertionError("overlapping RPC")) as directory, \
        patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}):
    with patch.object(core, "list_module_directory", side_effect=[child_listing(8), child_listing(2), sample_items]):
        nested = core.run_site_test("example", "quick", fast=True)
        assert nested["status"] == "PASS" and nested["listing"]["followed_folders"] == 2, nested
    for unsupported in (child_listing(9), child_listing(2, "other")):
        with patch.object(core, "list_module_directory", return_value=unsupported) as module:
            assert core.run_site_test("example", "quick", fast=True)["status"] != "PASS"
            assert module.call_count == 1
    directory.assert_not_called()
print("bounded module folders ok")

private_site = Mock()
with patch.dict(core._LOADED_WEBSITES, {"example": private_site}), \
        patch.object(core, "inspect_listing", side_effect=ValueError("test")):
    core.run_site_test("example", "quick")
    private_site.close_diagnostic_resources.assert_not_called()
    core.run_site_test("example", "quick", fast=True)
    private_site.close_diagnostic_resources.assert_called_once_with()
print("worker cleanup on exception ok")

branches = [{"file": "plugin://plugin.video.adulthideout/?mode=2&url={}".format(i),
             "filetype": "directory", "label": "Folder {}".format(i)} for i in range(4)]
with patch.object(core, "get_directory", side_effect=[branches, [], []]) as directory:
    limited = core.run_site_test("folders", "quick")
    assert limited["status"] == "WARNING" and directory.call_count == 3, limited
with patch.object(core, "get_directory", side_effect=[branches, [], [], sample_items]) as directory, \
        patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}):
    detail = core.inspect_listing("folders", deep=True)
    assert detail["videos"] == len(real) and directory.call_count == 4, detail


def expire_on_first_folder(url):
    if "BOOTSTRAP" in url:
        return branches
    core._SITE_BUDGET.deadline = 0
    return []


with patch.object(core.xbmc, "Monitor", return_value=monitor), \
        patch.object(core, "get_directory", side_effect=expire_on_first_folder) as directory, \
        patch.object(core, "run_core_diagnostic") as domain:
    batch, stopped = core.run_parallel(["expires"], "quick")
    assert batch[0]["status"] == "TIMEOUT" and directory.call_count == 2, batch
    domain.assert_not_called()
print("folder limits and expired calls ok")

# Page 2, the search inside a website and short lists: what users had to find by hand (2026-12-21).
def video_items(numbers, image="https://cdn.x/{}.jpg"):
    return [{"file": "plugin://plugin.video.adulthideout/?mode=4&url=https%3A%2F%2Fx%2F{0}&name=v{0}".format(n),
             "filetype": "file", "label": "", "thumbnail": image.format(n)} for n in numbers]


assert core.check_video_count(1)["status"] == "WARNING"  # allpornstream
assert core.check_video_count(7)["status"] == "WARNING"  # heavyfetish
assert core.check_video_count(10)["status"] == "PASS"  # latestleaks really has ten

folder = lambda label, url: {"filetype": "directory", "label": label, "file": url}
assert core.next_page_url([folder("All Tags >>", "tags"), folder("[COLOR blue]Next Page[/COLOR] >>>>", "n")]) == "n"
assert core.next_page_url([folder("Page 2 >>", "p"), folder("Search", "s")]) == "p"
assert core.next_page_url([folder("Search", "s")] + video_items([1])) == ""

first = core.entry_pages(video_items(range(20)))
def page_two(result):
    with patch.object(core, "get_directory", **result) as directory:
        check = core.check_next_page("plugin://next", first)
        directory.assert_called_once_with("plugin://next")
        return check
assert page_two({"return_value": video_items(range(20, 40))})["status"] == "PASS"
assert page_two({"return_value": video_items(range(10, 30))})["status"] == "PASS"  # a repeated featured block
# Same videos under changed titles are still the same videos.
renamed = [dict(item, file=item["file"] + "x") for item in video_items(range(20))]
assert page_two({"return_value": renamed})["status"] == "WARNING"
assert page_two({"return_value": [folder("Search", "s")]})["status"] == "WARNING"
assert page_two({"side_effect": RuntimeError("HTTP 500 at https://x/secret")}) == \
    {"status": "WARNING", "detail": "page 2 failed: HTTP 500 at https://x/<redacted>"}
assert core.check_next_page("", first)["status"] == "SKIPPED"

# Sites that list albums (erome, hentai2w): the folders count, not the one video inside the first of them.
albums = [folder("Album {}".format(n), "plugin://x/?mode=2&url=a{}".format(n)) for n in range(30)]
with patch.object(core, "get_directory", return_value=[folder("Search", "s")] + albums[15:]):
    assert core.check_next_page("n", core.entry_pages(albums[:15]), albums=True)["status"] == "PASS"
    assert core.check_next_page("n", core.entry_pages(albums[15:]), albums=True)["status"] == "WARNING"
    # A site with videos on page 1 and only menus on page 2 is broken.
    assert core.check_next_page("n", first)["status"] == "WARNING"
assert core.check_video_count(3, albums=True)["status"] == "PASS"


class SearchSite:
    """Adds its items the way a module does, one answer per search word."""
    icon = "/addon/resources/logos/x.png"

    def __init__(self, **answers):
        self.answers = answers
        self.asked = []

    def search(self, query):
        self.asked.append(query)
        answer = self.answers.get(query, [])
        if isinstance(answer, Exception):
            raise answer
        for item in answer:
            art = types.SimpleNamespace(getLabel=lambda: "", getArt=lambda _kind, item=item: item["thumbnail"])
            xbmcplugin.addDirectoryItem(handle=-1, url=item["file"], listitem=art, isFolder=False)
        xbmcplugin.endOfDirectory(-1)


def site_search(site, name="example"):
    with patch.object(core, "load_website_instance", return_value=site), \
            patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}):
        return core.check_site_search(name, first, getattr(site, "icon", ""))


xbmcplugin.endOfDirectory = lambda *a, **k: calls.append("end")
core.xbmcplugin.__dict__.pop("_kvat_routed", None)
core._install_routing()
found = site_search(SearchSite(sex=video_items(range(50, 70))))
assert found["status"] == "PASS" and found["detail"].startswith("20 results for 'sex'"), found
# porcore: "sex" gives the start page, another word does not.
second_word = SearchSite(sex=video_items(range(20)), blonde=video_items(range(50, 70)))
assert site_search(second_word)["status"] == "PASS" and second_word.asked == ["sex", "blonde"]
no_images = site_search(SearchSite(sex=video_items(range(50, 70), image=SearchSite.icon)))  # watchpornx, hdporn92
assert no_images["status"] == "WARNING" and "20 of 20 thumbnails" in no_images["detail"], no_images
broken = site_search(SearchSite(sex=ValueError("bad page")))  # mangoporn, pandamovies
assert broken["status"] == "WARNING" and "bad page" in broken["detail"], broken
ignored = site_search(SearchSite(sex=video_items(range(20)), blonde=video_items(range(20))))
assert ignored["status"] == "WARNING" and "start page" in ignored["detail"], ignored
assert site_search(object())["status"] == "SKIPPED"
assert site_search(SearchSite(), "cumlouder")["status"] == site_search(SearchSite(), "pornmz")["status"] == "SKIPPED"

# Slow sites skip the two extra checks instead of running into the time limit.
core._SITE_BUDGET.deadline, core._SITE_BUDGET.stop = core.time.monotonic() + 5, threading.Event()
try:
    with patch.object(core, "get_directory") as directory:
        assert core.check_next_page("plugin://next", first) == {"status": "SKIPPED", "detail": "no time left"}
        directory.assert_not_called()
    late = SearchSite(sex=video_items(range(50, 70)))
    assert site_search(late)["status"] == "SKIPPED" and late.asked == []
    # Time for one word only: no hits yet is not a finding.
    with patch.object(core, "_time_for_extra_checks", side_effect=[True, False]):
        slow = SearchSite()
        assert site_search(slow) == {"status": "SKIPPED", "detail": "no time left"} and slow.asked == ["sex"]
finally:
    del core._SITE_BUDGET.deadline, core._SITE_BUDGET.stop

# An extra check that runs into the limit must not cost the site its result, neither when it
# notices the limit itself nor when it hangs and the watchdog reports the site.
def past_the_limit(*_args):
    core._SITE_BUDGET.deadline = 0
    core._check_budget()


hanging = threading.Event()
for stuck, limit in ((past_the_limit, 90), (lambda *_args: hanging.wait(5) and mk("PASS", "too late"), 0.3)):
    with patch.object(core.xbmc, "Monitor", return_value=monitor), \
            patch.object(core, "get_directory", return_value=sample_items), \
            patch.object(core, "probe_thumbnail", return_value={"status": "loaded"}), \
            patch.object(core, "module_start_url", return_value="https://example.org/"), \
            patch.object(core, "load_website_instance", return_value=None), \
            patch.object(core, "_core_transport", return_value=None), \
            patch.object(core, "resolve_and_probe_stream", return_value={"status": "PASS"}), \
            patch.object(core, "check_core_search", return_value=mk("PASS", "ok")), \
            patch.object(core, "check_next_page", return_value=mk("PASS", "ok")), \
            patch.object(core, "check_site_search", side_effect=stuck), \
            patch.object(core, "SITE_TIMEOUT", limit):
        batch, stopped = core.run_parallel(["example", "other"], "smart")
        if limit < 1:
            hanging.set()
    for kept in batch:
        assert kept["error"] == "buttons: missing: Search (shown: Next)" and not stopped, (kept, stopped)
        assert kept["checks"]["next_page"]["status"] == "PASS", kept
        assert kept["checks"]["site_search"] == {"status": "SKIPPED", "detail": "no time left"}, kept
        assert kept["elapsed_seconds"] is not None and kept["finished_at"], kept
print("page 2, site search and short lists ok")

# The script reads health only once and a quiet check must not open the progress dialog.
app_spec = importlib.util.spec_from_file_location("kvat_app", os.path.join(os.path.dirname(spec.origin), "app.py"))
app = importlib.util.module_from_spec(app_spec)
with patch.dict(sys.modules, {"adulthideout_kvat_core": core}), patch.object(core.xbmc, "Monitor", return_value=monitor):
    app_spec.loader.exec_module(app)
assert app.timeout_for_mode("quick") == app.timeout_for_mode("smart") == core.SITE_TIMEOUT
with patch.object(core.xbmc, "Player", return_value=types.SimpleNamespace(isPlaying=lambda: False)), \
        patch.object(app, "text", side_effect=lambda key, fallback: fallback), \
        patch.object(app, "core_health", return_value=ready) as health, \
        patch.object(app.xbmcgui, "DialogProgress") as dialog, \
        patch.object(app, "run_worker_batch", return_value=([quick], False)) as worker_call, \
        patch.object(app, "save_report", return_value=("report", {})) as save:
    app.run_sites([{"id": "example", "label": "Example"}] * 2, "quick", show_result=False)
    dialog.assert_not_called()
    health.assert_called_once()
    assert worker_call.call_args.args[0] == ["example"] and worker_call.call_args.kwargs["core_ready"]
    assert save.call_args.kwargs["health"] == ready and list(save.call_args.kwargs["requested_sites"]) == ["example"]
print("quiet mode and service check ok")

# Screening can advance for longer than the watchdog timeout without producing
# a final result when all of the first listings need Kodi confirmation.
clock = [0]
updates = []
states = [
    {"state": "running", "parallel": True, "screened": i, "results": [], "current_site": "a"}
    for i in (0, 1, 2, 3)
]
confirmed = [{"site": s, "status": "PASS"} for s in ("a", "b", "c")]
states.append({"state": "complete", "parallel": True, "results": confirmed})
with patch.object(app.xbmc, "getInfoLabel", return_value="21.3"), \
        patch.object(app, "ensure_directories"), patch.object(app, "cleanup_worker_files"), \
        patch.object(app, "write_json"), patch.object(app, "read_json", side_effect=states), \
        patch.object(app, "time", types.SimpleNamespace(monotonic=lambda: clock[0])), \
        patch.object(app.os, "stat", side_effect=lambda *a, **k: types.SimpleNamespace(st_mtime_ns=clock[0], st_size=1)), \
        patch.object(app.MONITOR, "waitForAbort", side_effect=lambda s: clock.__setitem__(0, clock[0] + 100)), \
        patch.object(app, "stop_active_test", side_effect=AssertionError("premature timeout")):
    rows, stopped = app.run_worker_batch(["a", "b", "c"], "quick",
                                         progress_callback=lambda n, site, screened=None: updates.append((n, screened)))
    assert rows == confirmed and not stopped and updates[-2:] == [(0, 3), (3, None)], updates
print("screening progress keeps the watchdog alive ok")

failed = [{"site": "example", "status": "FAILED", "mode": "smart", "error": "video 5 unavailable"}]
with patch.object(app, "run_worker_batch", return_value=([retry], False)) as worker_call, \
        patch.object(app, "text", side_effect=lambda key, fallback: fallback):
    assert not app.retest_failed_results(failed, Mock(), {})
    assert worker_call.call_args.args[1] == "retest" and worker_call.call_args.kwargs["parallel"] == 4
    assert failed[0]["status"] == "WARNING" and failed[0]["mode"] == "smart"
    assert failed[0]["first_attempt"]["error"] == "video 5 unavailable"
print("targeted recovery ok")
