<p align="center">
  <img src="repository.adulthideout/resources/fanart.jpg" alt="AdultHideout" width="100%">
</p>

<h1 align="center">AdultHideout</h1>
<p align="center">
  <strong>Adult-oriented video discovery, playback, search, collections and downloads for Kodi.</strong>
</p>

AdultHideout began in **January 2016** as a small personal Kodi addon for a single website. Over a decade of continuous development, it has grown into a cross-platform media browser uniting more than **300 third-party sources** inside one cohesive Kodi interface.

AdultHideout does not host videos. It organizes publicly available listings and hands playback to Kodi while providing the tools a massive catalog requires: Global Search, Mega Shuffle, Vault, Smart Streams, Star Finder, managed downloads, website filters, resolver preferences, diagnostics and skin integration.

---

## After the Anniversary Year

2026 was AdultHideout's 10th anniversary year, and with Lighthouse that year comes to a close. A lot has changed since the big **1.0.0** rewrite in August 2025:

- **From fewer than 25 to more than 300 websites**, across 28 releases.
- **AdultHideout Core**, a native engine for Windows, macOS, Android and Linux that handles page fetches, Global Search and stream relaying.
- **Global Search, Mega Shuffle, Vault, Smart Streams, Star Finder** and managed downloads, built on top of the 1.0.0 foundation.
- **AdultHideout Diagnostics**, which tests every single website before a release.

To mark the end of the anniversary year, AdultHideout gets a new fanart: the AdultHideout club, now without the anniversary cake, as a lasting home for everything that comes next.

---

## Current Release: AdultHideout 1.0.31 "Landfall"

**Released December 10, 2026**

Landfall expands managed downloads across all 314 VOD websites (everything except live cams), adds an optional pre-download confirmation dialog showing file size and free disk space, and pairs with the native AdultHideout Core 1.0.7 engine (fixing the Linux/LibreELEC zombie process leak from #84). It also adds ClassicAdultCinema and brings streaming, cookie, and HLS proxy fixes for SxyPrn, PornHoarder, PerfectGirls, and disguised-segment HLS streams.

### Universal VOD Downloads

- **All 314 VOD websites enabled:** Sites without a custom download resolver now use a thread-safe playback stream capture fallback covering direct MP4, HLS and DASH streams, headers/cookies, proxy unwrapping, and explicit overrides for CamCaps, FreeOMovie, Hanime, JavHDPorn, MissAV, PerfectGirls, Rule34Video and X24Video. Live cam sites (Chaturbate, Stripchat) remain excluded.
- **Pre-download confirmation & size check:** Before starting a download, AdultHideout shows the filename, exact file size (for direct MP4) or estimated size (for HLS), and available free disk space on local storage. Can be turned off anytime in Download settings.
- **Hardened HLS & redirect handling:** Preserves site cookies across subdomain redirects (e.g., Neporn), automatically hands disguised HLS playlists served behind `.mp4` URLs (e.g., OK.xxx, PornHat, PerfectGirls) to FFmpeg, routes disguised HLS segment extensions (`.webp`, `.png`, `.js`, `.woff`, `.woff2`, `.jpg` fMP4) through the local HLS proxy, and carries local resolver proxies (`Perverzija`, `PervTube`, LoadVid, PornFlicks, XtremeStream) cleanly into the background worker.

### New Website & Playback

- **New website — ClassicAdultCinema:** Full catalog sorting (Latest, Most Viewed, Top Rated, All Catalog), pagination, search, CBC player decryption, and Global Search / Smart Streams integration.
- **HLS Proxy & LuluStream:** Streams disguised `.woff`/`.woff2` MPEG-TS and `#EXT-X-MAP` fMP4 segments immediately without buffering stalls (fixing 30 s timeouts on `vidara.so`), normalizes unsolicited `HTTP 206` responses, and adds `/e/<id>` fallback in LuluStream.
- **SxyPrn & PornHoarder:** SxyPrn automatically falls back between `sxyprn.net` and `sxyprn.com` and resolves hoster mirrors through the local HLS proxy; PornHoarder fixes premature HLS proxy timeouts, bypasses Core on HLS segments, and persists verified session cookies (24 h TTL) so the player CAPTCHA is not repeated on every video.
- **More repairs:** Added missing download context menu entries on DrTuber and MissAV, fixed `\u0026` JSON-LD unescaping on Fuqster, cleaned pipe headers on Heavy-R, and updated RetroPornGallery Core search (`?keywords={}`).
- **AdultHideout Core 1.0.7 (`service.adulthideout.core` 1.0.8):** Native in-process BoringSSL TLS/HTTP2 impersonation and bundled root certificates across all 9 platforms, eliminating the Linux/LibreELEC zombie process leak (#84), Windows taskbar popups, and external DLL dependencies.

Full notes: [Landfall 1.0.31](docs/releases/1.0.31-landfall.md) · [changelog.txt](plugin.video.adulthideout/changelog.txt)

---

## What AdultHideout Can Do

- Browse **300+ supported websites** through one consistent Kodi interface.
- Search across selected sources—or all 300+ sites at once—with **Global Search** and **Mega Shuffle**.
- Save videos to **Vault**, organize collections, rate entries and build a personal Vault TV channel.
- Download supported streams through the managed **Download Center** to local, SMB or NFS storage.
- Play completed downloads through **Offline videos**.
- Sort and filter the website catalog by name, age and content category.
- Choose preferred resolvers and skip mirrors that do not work well on a device.
- Create optional website collections for custom Kodi home screens and compatible skins.
- Run privacy-safe tests with the optional **AdultHideout Diagnostics** companion.
- Explore performers and known full-length titles through **Star Finder (Beta)**.
- Build continuously refilled personal channels with **Smart Streams (Beta)**.

## Supported Platforms

AdultHideout targets **Kodi 19 or newer** and uses Kodi's Python 3 runtime alongside the native **AdultHideout Core** engine:

- **Windows** (`x86_64`)
- **macOS** (Apple Silicon `M1/M2/M3/M4` & Intel `x86_64`)
- **Android, Google TV & Amazon Fire TV** (`arm64-v8a` & `armeabi-v7a`)
- **Linux, LibreELEC, CoreELEC & Raspberry Pi** (`x86_64`, `aarch64` & `armv7`)

Individual websites can behave differently across platforms because their servers, CDNs and delivery systems change independently of AdultHideout. Diagnostics can test the addon directly on the affected device.

## Languages

The AdultHideout interface, including the Global Search presets, Mega Shuffle controls and setup dialogs, is fully localized in:

- English (`en_GB`)
- German (`de_DE`)
- French (`fr_FR`)
- Spanish (`es_ES`)
- Italian (`it_IT`)

Website titles and metadata remain in the language supplied by each source.

## Installation

Install the **AdultHideout Repository** first so Kodi can receive AdultHideout, the Core service, and future updates automatically.

- **Kodi File Manager (recommended):** Add `https://vashiel.github.io/repository.adulthideout/` as a source, install `repository.adulthideout-1.0.5.zip`, then install AdultHideout from the new repository.
- **Direct ZIP:** Download [repository.adulthideout-1.0.5.zip](https://github.com/Vashiel/repository.adulthideout/raw/master/repository.adulthideout-1.0.5.zip), open **Add-ons → Install from zip file**, and select it.
- **Fire TV / Android TV:** Open Downloader and enter shortcode **`9480267`** (or `aftv.news/9480267`), then install the downloaded repository ZIP in Kodi.

Kodi may require **Unknown sources** to be enabled before installing the repository. The illustrated steps, update instructions and troubleshooting are available in the **[complete Installation guide](https://github.com/Vashiel/repository.adulthideout/wiki/Installation)**.

After adding the repository, install **AdultHideout** from **Video add-ons**. Kodi automatically includes **AdultHideout Core Service**, which downloads the native engine (~10 MB) matched to your device and starts it instantly. The optional **AdultHideout Diagnostics** companion is available under **Program add-ons**.

## Help And Documentation

The official **[AdultHideout Wiki](https://github.com/Vashiel/repository.adulthideout/wiki)** is the user handbook for installation, website discovery, Global Search, Vault, downloads, Diagnostics, issue reports and optional skin integration.

- **Homepage:** [vashiel.github.io/repository.adulthideout](https://vashiel.github.io/repository.adulthideout/)
- **Wiki:** [Features, guides and support](https://github.com/Vashiel/repository.adulthideout/wiki)
- **Issues:** [Bug reports and feature requests](https://github.com/Vashiel/repository.adulthideout/issues)
- **Discussions:** [Announcements and community discussion](https://github.com/Vashiel/repository.adulthideout/discussions)
- **Changelog:** [Complete release history](plugin.video.adulthideout/changelog.txt)
- **Release notes:** [Landfall 1.0.31](docs/releases/1.0.31-landfall.md) · [Breakwater 1.0.30](docs/releases/1.0.30-breakwater.md) · [Compass 1.0.29](docs/releases/1.0.29-compass.md) · [Lighthouse 1.0.28](docs/releases/1.0.28-lighthouse.md) · [Quicksilver 1.0.27](docs/releases/1.0.27-quicksilver.md) · [Core Horizon 1.0.26](docs/releases/1.0.26-core-horizon.md)

## Disclaimer

AdultHideout is intended for adults only. It does not host third-party videos and is not affiliated with supported websites. Content, streams and metadata are provided by their respective third-party operators.
