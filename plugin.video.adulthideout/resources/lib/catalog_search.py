"""Search a bounded set of ordinary listing pages when site search is unavailable."""

import html
import re
from urllib.parse import parse_qs, urlencode, urlsplit


CATALOG_SEARCH_MORE = "catalog_search_more"


def search_catalog(query, start_url, read_page, title, *, base_url, max_pages=3):
    from resources.lib.smart_playlists import is_query_relevance_match

    if not re.search(r"\w", query):
        return [], 0, None

    origin = urlsplit(base_url).netloc
    pages = set()
    matches = {}
    url = start_url

    def is_new_listing(url):
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.netloc == origin and url not in pages

    while url and is_new_listing(url) and len(pages) < max_pages:
        videos, next_url = read_page(url)
        if not videos:
            url = None
            break
        pages.add(url)
        for video in videos:
            matched, _ = is_query_relevance_match(query, html.unescape(title(video)), "all_words")
            if matched:
                matches.setdefault(video["url"], video)
        url = next_url
    continuation = url if url and is_new_listing(url) else None
    return list(matches.values()), len(pages), continuation


def add_catalog_continuation(site, query, url):
    if url:
        cursor = urlencode({"query": query, "page": url})
        site.add_dir("Search more catalog pages", cursor, 6, site.icons["search"], action=CATALOG_SEARCH_MORE)


def resume_catalog_search(site, cursor):
    fields = parse_qs(cursor or "")
    query = fields.get("query", [""])[0]
    page = fields.get("page", [""])[0]
    if query.strip() and page:
        return site.search(query, catalog_url=page)
    return site.end_directory()
