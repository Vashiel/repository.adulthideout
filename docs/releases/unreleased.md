# Unreleased Notes for AdultHideout 1.0.31

> Fold these items into `plugin.video.adulthideout/addon.xml` (`<news>`), `plugin.video.adulthideout/changelog.txt`, and `docs/releases/1.0.31-<codename>.md` when cutting the next release.

---

### New Website

- **ClassicAdultCinema (`catalog_id: 333`):** Added `classicadultcinema.py` and logo (`classicadultcinema.png`) with Latest, Most Viewed, Top Rated and All Catalog sorting, pagination, search (`/all-catalog?q={}`), and CBC player decryption. Integrated into `default.py` label overrides, `settings.xml` (`classicadultcinema_sort_by`), `website_catalog.json`, `core_search_sources.json`, `global_search.py` (`BROAD_RELIABLE_SOURCES` and `vintage` preset), and `smart_playlists.py` (`retro` pool).

---

### Websites & Playback

- **SxyPrn (`sxyprn.py`):**
  - Automatic fallback between `sxyprn.net` and `sxyprn.com` on page fetch and `data-vnfo` CDN URL decoding (`cdn_ver` 5 / 8).
  - Probes direct MP4 streams (`_probe_direct_video`) and resolves external hoster mirrors from `post_text` via the unified resolver (`_extract_external_links` + `resolver.resolve_first_working`, with HLS proxy / InputStream Adaptive on Android), falling back to a short direct clip only when no mirror works.
  - Cleaned up `FULL HD` title suffix stripping and duration parsing via `convert_duration`.
- **PornHoarder (`pornhoarder.py`):**
  - **HLS proxy stability:** Added `last_activity` and `is_active()` tracking (including in-flight request tracking) to `_PornHoarderHlsProxy` so `PlaybackGuard` no longer stops the local proxy after 12 seconds during slow stream startup, and wrapped proxy requests in `core_transport.bypass()` so extensionless or obfuscated HLS segments are never routed through the Core page fetcher (preventing 20-second startup stalls and upstream HTTP 522 warnings).
  - **CAPTCHA session persistence:** Persisted verified `pornhoarder.net` / `pornhoarder.tv` session cookies in the add-on profile (`pornhoarder_cookies.json`, 24 h TTL for session cookies) so users do not have to re-solve the `player.php` image CAPTCHA on every video.
  - Added unit test `tests/test_pornhoarder_proxy_and_cookies.py`.
- **Core Search (`core_search_sources.json`):** Updated `retroporngallery` search URL from `?s={}` to `?keywords={}`.
