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

# Thumbnails: evaluate the whole list and probe a spread of at most five URLs.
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
assert core.check_core_search("cumlouder", "core generic")["status"] == "PASS"
assert core.check_core_search("pervclips", "core generic")["status"] == "PASS"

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
