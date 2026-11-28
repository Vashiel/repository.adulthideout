"""Offline regression for the public player source fallback."""
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin.video.adulthideout"))


def stub(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    sys.modules[name] = module


for name in ("xbmc", "xbmcgui", "xbmcplugin"):
    stub(name)
stub("resources.lib.base_website", BaseWebsite=object)
stub("resources.lib.decoders.kvs_decoder", kvs_decode_url=lambda url, _: url)
stub("resources.lib.proxy_utils", PlaybackGuard=object, ProxyController=object)
stub("resources.lib.thumb_proxy", build_thumb_url=lambda url, **_: url)

from resources.lib.kvs_tube import KVSTubeWebsite
from resources.websites.thothub import ThotHub
from resources.websites.whoreshub import WhoresHub


def reply(status, content_type="video/mp4", data=b"v", **headers):
    result = Mock(status_code=status)
    result.headers = requests.structures.CaseInsensitiveDict(headers)
    result.headers["Content-Type"] = content_type
    result.iter_content.return_value = iter((data,))
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    return result


def website(cls, replies):
    site = cls.__new__(cls)
    site.base_url = "https://publisher.example/"
    site.name = "fixture"
    site.logger = Mock()
    site.session = Mock()
    site.session.get.side_effect = replies
    site._headers = lambda referer, accept: {"Referer": referer, "Accept": accept}
    return site


BASE = "https://publisher.example/get_file/demo/"
PRIMARY = BASE + "1080.mp4"
DEFAULT = BASE + "480.mp4"
PAGE = "https://publisher.example/videos/1/demo/"
PLAYER = "video_alt_url2: '{}', video_alt_url: '{}', video_url: '{}'".format(
    PRIMARY, BASE + "720.mp4", DEFAULT
)

for cls in (WhoresHub, ThotHub):
    site = website(cls, [reply(206)])
    assert site._extract_stream_url(PLAYER, PAGE) == PRIMARY
    assert site.session.get.call_count == 1
    request = site.session.get.call_args
    assert request.args == (PRIMARY,) and request.kwargs["headers"]["Range"] == "bytes=0-0"
    assert request.kwargs["timeout"] == (2.0, 2.0)

site = website(WhoresHub, [requests.exceptions.ReadTimeout(), reply(206)])
assert site._extract_stream_url(PLAYER, PAGE) == DEFAULT
assert [call.args[0] for call in site.session.get.call_args_list] == [PRIMARY, DEFAULT]

site = website(ThotHub, [reply(404), reply(206)])
assert site._extract_stream_url(PLAYER, PAGE) == DEFAULT

for denied in (reply(403), reply(429), reply(503, **{"cf-mitigated": "challenge"})):
    site = website(WhoresHub, [denied])
    assert site._extract_stream_url(PLAYER, PAGE) is None
    assert site.session.get.call_count == 1

site = website(WhoresHub, [reply(410), reply(200, content_type="text/html")])
assert site._extract_stream_url(PLAYER, PAGE) is None
assert site.session.get.call_count == 2

site = website(WhoresHub, [requests.exceptions.ReadTimeout(), requests.exceptions.ReadTimeout()])
assert site._extract_stream_url(PLAYER, PAGE) == PRIMARY
assert site.session.get.call_count == 2

for cls, page in (
    (KVSTubeWebsite, PLAYER),
    (ThotHub, "video_url: '{}'".format(PRIMARY)),
    (WhoresHub, "video_alt_url: '{}', video_url: 'https://other.example/get_file/demo/480.mp4'".format(PRIMARY)),
):
    site = website(cls, [])
    assert site._extract_stream_url(page, PAGE) == PRIMARY
    site.session.get.assert_not_called()

thothub = website(ThotHub, [])
thothub.name = "thothub"
thothub.addon = Mock()
assert thothub.diagnostics_use_playback_proxy
for index, path in enumerate(("most-popular", "top-rated", "latest-updates", "most-popular")):
    thothub.addon.getSetting.return_value = str(index)
    assert thothub.get_start_url_and_label()[0] == thothub.base_url + path + "/"
settings = ET.parse(ROOT / "plugin.video.adulthideout" / "resources" / "settings.xml")
setting = settings.find(".//setting[@id='thothub_sort_by']")
assert setting.attrib["values"].split("|") == thothub.sort_options

print("KVS source selection: fast primary, legitimate fallback, access blocks, and single-source pages OK")
