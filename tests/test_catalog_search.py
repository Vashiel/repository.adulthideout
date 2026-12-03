"""Offline coverage for published catalog navigation and bounded title search."""

import sys
from pathlib import Path
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools" / "headless" / "kodi_stubs"), str(ROOT / "plugin.video.adulthideout")]

from resources.lib.catalog_search import CATALOG_SEARCH_MORE, add_catalog_continuation, resume_catalog_search, search_catalog
from resources.websites.yourdailypornvideos import YourDailyPornVideos


def test_catalog_search():
    base = "https://publisher.example/"
    video = {"url": base + "video", "title": "Afternoon Walk &amp; Talk"}
    pages = {
        base: ([video, {"url": base + "other", "title": "Afternoon Walkaway"}], base + "2/"),
        base + "2/": ([video], "https://unrelated.example/3/"),
    }
    read_page = Mock(side_effect=pages.__getitem__)
    args = ("walk afternoon", base, read_page, lambda item: item["title"])
    assert search_catalog(*args, base_url=base) == ([video], 2, None)
    assert read_page.call_count == 2
    read_page.reset_mock()
    assert search_catalog(*args, base_url=base, max_pages=1) == ([video], 1, base + "2/")
    read_page.assert_called_once_with(base)

    site = Mock(icons={"search": "search.png"})
    add_catalog_continuation(site, "walk & talk", base + "2/?type=new")
    assert site.add_dir.call_args.kwargs["action"] == CATALOG_SEARCH_MORE
    resume_catalog_search(site, site.add_dir.call_args.args[1])
    site.search.assert_called_once_with("walk & talk", catalog_url=base + "2/?type=new")


def test_sitemap_catalog():
    base = "https://publisher.example/"
    first_map = base + "post-sitemap.xml"
    latest_map = base + "post-sitemap10.xml"
    namespace = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
    documents = {
        base + "sitemap_index.xml": f'''\n<?xml version="1.0"?>
            <sitemapindex {namespace}>
                <sitemap><loc>{first_map}</loc><lastmod>2026-11-28</lastmod></sitemap>
                <sitemap><loc>{latest_map}</loc><lastmod>2026-11-27</lastmod></sitemap>
                <sitemap><loc>https://unrelated.example/post-sitemap20.xml</loc></sitemap>
            </sitemapindex>''',
        first_map: f'''<urlset {namespace}>
            <url><loc>{base}walk-video/</loc><lastmod>2026-11-25</lastmod></url>
        </urlset>''',
        latest_map: f'''<urlset {namespace}>
            <url><loc>{base}older-video/</loc><lastmod>2026-11-26</lastmod></url>
            <url><loc>{base}newest-video/</loc><lastmod>2026-11-27</lastmod></url>
            <url><loc>https://unrelated.example/video/</loc></url>
        </urlset>''',
    }

    def response(url, **kwargs):
        reply = Mock(status_code=200, headers={}, iter_content=Mock(return_value=[documents[url].encode()]))
        context = Mock()
        context.__enter__ = Mock(return_value=reply)
        context.__exit__ = Mock(return_value=False)
        return context

    site = YourDailyPornVideos.__new__(YourDailyPornVideos)
    site.base_url = base
    site.sitemap_page_size = 1
    site.ua = "test"
    site.icon = "icon.png"
    site.icons = {}
    site.fanart = "fanart.jpg"
    site.session = Mock()
    site.session.get.side_effect = response
    for name in ("_context_menu", "add_dir", "add_link", "end_directory", "notify_error"):
        setattr(site, name, Mock())

    site.process_content("BOOTSTRAP")
    assert site.add_link.call_args.args[:3] == ("newest video", base + "newest-video/", 4)
    assert site.add_dir.call_args.args[:3] == ("Next Page", latest_map, 2)
    assert site.add_dir.call_args.kwargs["page"] == 2

    site.process_content(latest_map, page=2)
    assert site.add_link.call_args.args[:3] == ("older video", base + "older-video/", 4)
    assert site.add_dir.call_args.args[:3] == ("Next Page", first_map, 2)
    assert site.add_dir.call_args.kwargs["page"] == 1

    site.add_link.reset_mock()
    site.process_content(base + "?s=walk")
    site.add_link.assert_called_once()
    assert site.add_link.call_args.args[:3] == ("walk video", base + "walk-video/", 4)
    site.notify_error.assert_not_called()


if __name__ == "__main__":
    test_catalog_search()
    test_sitemap_catalog()
    print("Catalog title search and WordPress sitemap navigation OK")
