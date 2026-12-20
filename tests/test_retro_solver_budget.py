"""Run: python tests/test_retro_solver_budget.py

Checks the interactive first-request budget and progress dialog of the
RetroStreamNetwork challenge flow without touching Kodi or the network.
"""
import os
import sys
import types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs"):
    stub = types.ModuleType(name)
    stub.__getattr__ = lambda attr: (lambda *a, **k: "")
    sys.modules[name] = stub
sys.modules["xbmc"].LOGINFO = sys.modules["xbmc"].LOGWARNING = 0
sys.modules["xbmcvfs"].translatePath = lambda path: path
sys.modules["xbmcvfs"].exists = lambda path: True
addon_path = os.path.join(ROOT, "plugin.video.adulthideout")
sys.modules["xbmcaddon"].Addon = lambda *a: type(
    "A", (), {"getAddonInfo": lambda s, k: addon_path if k == "path" else ""}
)()

progress_events = []


class FakeProgress:
    def create(self, heading, message):
        progress_events.append(("create", heading, message))

    def close(self):
        progress_events.append(("close",))


sys.modules["xbmcgui"].DialogProgressBG = FakeProgress

sys.path.insert(0, addon_path)
from resources.lib import retro_stream_network as rsn  # noqa: E402


class Logger:
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


class Response:
    status_code = 200
    headers = {"content-type": "text/html"}
    text = "<html><body>ok</body></html>"


class Session:
    def __init__(self):
        self.cookies = []
        self.timeouts = []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.timeouts.append(timeout)
        return Response()


def make_site(fresh, background=False):
    site = object.__new__(rsn.RetroStreamNetworkWebsite)
    site.name = "test"
    site.label = "Test"
    site.headers = {"User-Agent": "test"}
    site.logger = Logger()
    site.session = Session()
    site.adult_hideout_background_harvest = background
    site._fresh = fresh
    site._load_cached_cookies = lambda: setattr(site, "_clearance_fresh", site._fresh)
    site._get_cached_page = lambda url, ttl=1800: None
    site._persist_session_clearance = lambda url: None
    site._save_cached_page = lambda url, content: None
    return site


# Interactive, no fresh clearance: first request waits for the browser solver and
# the user gets a progress dialog.
progress_events.clear()
site = make_site(fresh=False)
assert site.make_request("https://example.test/") == Response.text
assert abs(site.session.timeouts[0] - 25.0) < 0.1, site.session.timeouts
assert [event[0] for event in progress_events] == ["create", "close"], progress_events
assert "Cloudflare protection" in progress_events[0][2], progress_events

# Fresh clearance: same first-request budget, but no progress dialog.
progress_events.clear()
site = make_site(fresh=True)
assert site.make_request("https://example.test/") == Response.text
assert abs(site.session.timeouts[0] - 25.0) < 0.1, site.session.timeouts
assert progress_events == [], progress_events

# Background harvest: short budget, no dialog.
progress_events.clear()
site = make_site(fresh=False, background=True)
assert site.make_request("https://example.test/") == Response.text
assert abs(site.session.timeouts[0] - 6.0) < 0.1, site.session.timeouts
assert progress_events == [], progress_events

print("retro challenge budget ok")
