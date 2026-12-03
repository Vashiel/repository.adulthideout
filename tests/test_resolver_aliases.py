"""Verify that site extractors follow the central resolver registry."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "headless"))
import kvat_run

kvat_run._bootstrap()

from resources.lib.resolvers import resolver
from resources.websites.freeomovie import freeomovie
from resources.websites.latestpornvideo import LatestPornVideo
from resources.websites.pornhoarder import PornhoarderWebsite
from resources.websites.speedporn import SpeedpornWebsite


def test_registry_alias_reaches_site_extractors():
    alias = "https://new-example.invalid/e/sample"
    decoy = "https://unrelated.invalid/?next=https://lplaygo.com/e/sample"
    dood = "https://doodstream.com/e/sample"
    entry = next(item for item in resolver.RESOLVERS if item["key"] == "lulustream")
    markup = f'<iframe src="{decoy}"></iframe><iframe src="{dood}"></iframe><iframe src="{alias}"></iframe>'
    assert resolver.resolver_key_for_embed(decoy) == ""
    assert resolver.resolver_key_for_embed("https://lplaygo.com/e/sample") == "lulustream"
    with patch.dict(entry, hosts=entry["hosts"] + ("new-example.invalid",)):
        assert PornhoarderWebsite.__new__(PornhoarderWebsite)._extract_host_links(markup) == [alias, dood]
        assert SpeedpornWebsite.__new__(SpeedpornWebsite)._extract_host_links(markup) == [alias, dood]
        assert freeomovie.__new__(freeomovie)._extract_iframes(markup) == [dood, alias]
        site = LatestPornVideo.__new__(LatestPornVideo)
        site.base_url = "https://publisher.invalid/"
        site._get = Mock(return_value=markup)
        site._headers = Mock(return_value={})
        with patch.object(resolver, "resolve", return_value=("https://cdn.invalid/video.mp4", {})) as resolve:
            assert site.resolve_recording_stream(site.base_url)["extension"] == "mp4"
            assert resolve.call_args.args[0] == alias


if __name__ == "__main__":
    test_registry_alias_reaches_site_extractors()
    print("Central resolver aliases: four site extractors passed")
