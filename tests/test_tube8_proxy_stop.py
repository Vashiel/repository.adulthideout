"""Run: python tests/test_tube8_proxy_stop.py

The Tube8 thumbnail proxy must not keep a plugin call alive: it stops when Kodi aborts
and starts again on the next thumbnail.
"""
import importlib.util, os, sys, threading, types, urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
abort = threading.Event()
xbmc = types.ModuleType("xbmc")
xbmc.LOGINFO = xbmc.LOGERROR = 0
xbmc.log = lambda *a, **k: None
xbmc.Monitor = lambda: types.SimpleNamespace(abortRequested=abort.is_set)
sys.modules.update(xbmc=xbmc, xbmcgui=types.ModuleType("xbmcgui"), xbmcplugin=types.ModuleType("xbmcplugin"))
base = types.ModuleType("resources.lib.base_website")
base.BaseWebsite = object
sys.modules["resources.lib.base_website"] = base

path = os.path.join(ROOT, "plugin.video.adulthideout", "resources", "websites", "tube8.py")
spec = importlib.util.spec_from_file_location("tube8_under_test", path)
tube8 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tube8)

port = tube8.start_thumb_proxy(None)
assert tube8.start_thumb_proxy(None) == port
names = {t.name for t in threading.enumerate()}
assert {"Tube8ThumbProxy", "Tube8ThumbProxyStop"} <= names, names

abort.set()
for t in threading.enumerate():
    if t.name.startswith("Tube8ThumbProxy"):
        t.join(5)
assert not any(t.name.startswith("Tube8ThumbProxy") for t in threading.enumerate())
assert tube8._PROXY_INSTANCE is None
try:
    urllib.request.urlopen("http://127.0.0.1:{}/".format(port), timeout=1)
    raise AssertionError("proxy still answers after abort")
except OSError:
    pass

abort.clear()
again = tube8.start_thumb_proxy(None)
assert again and tube8._PROXY_INSTANCE == again
tube8.Tube8.__new__(tube8.Tube8).close_diagnostic_resources()
for t in threading.enumerate():
    if t.name.startswith("Tube8ThumbProxy"):
        t.join(3)
assert not abort.is_set() and tube8._PROXY_INSTANCE is None
assert not any(t.name.startswith("Tube8ThumbProxy") for t in threading.enumerate())
assert tube8.start_thumb_proxy(None)
abort.set()
print("tube8 proxy stop ok")
