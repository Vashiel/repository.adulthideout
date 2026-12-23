# AdultHideout Diagnostics

Open **AdultHideout settings > Diagnostics** to install or launch the optional
companion. It runs on the same device as the add-on. Kodi uses its normal
`Files.GetDirectory` route except for the first pass of a batch Express check
with a healthy Core. Tactile calls the installed site modules directly.
The interface is available in English, German, French, Spanish and Italian.

## Which check to run

- **Express** is the fastest catalog check. It looks for video entries, follows
  useful folders on menu-only pages, checks the entire list for missing or
  repeated artwork URLs and samples up to five thumbnails across the list.
  With the Core available, Kodi screens up to eight installed site modules
  at once in the Diagnostics worker. This includes up to two same-site
  video or category folders when the start page is a menu. Other navigation
  is left to Kodi. After that pass, it checks warnings and
  failures again through Kodi's normal directory route, two at a time.
  The screening counter includes sites awaiting confirmation. Only final
  results count towards completion. A timeout stays a timeout. Single-site
  checks in Kodi always open the regular add-on directory.
  A pass does not imply that a video will start.
- **Standard** samples up to nine thumbnails and also checks navigation,
  language, supported Core searches and a sample stream (usually video 5).
  It checks for media bytes or a playlist, not decoding or seeking. It warns
  when the start page lists fewer than eight videos, when the Next button
  leads to an empty page or the same videos again (`next_page`), and when the
  search inside the website finds nothing, only repeats the start page or
  shows no pictures (`site_search`). These two run last and are skipped when
  too little of the site's time is left. A second
  domain request is only needed when the add-on fails to list videos.
  Failed and timed-out sites in a multi-site run are retried with fewer
  parallel requests and a different video link when available. Recovery is
  recorded as a warning, with the original error kept in the report.
- **Retest failed** selects warnings, failures and timeouts from the latest
  report. After Express, this runs the detailed checks only on those sites.
- **Select websites** limits the test to a group. The optional **Kodi player
  test** starts visible playback and tests seeking, one website at a time.
  Express and Standard never ask Kodi to start playback.

Express checks up to two useful folders on menu-only pages; Standard checks
up to eight. Use **Retest failed** for inconclusive listings. Standard tests
up to 16 sites concurrently, detailed retests up to four. Each attempt has
a 90-second budget, starting when work begins. Kodi cannot interrupt a
directory request already in progress. A cancelled batch is marked incomplete.
A list of search links, categories or other menu folders alone cannot pass.
Image samples verify file signatures and compare complete small images for
duplicates; they do not prove that the active skin renders every image.

## Reading a report

Open **Previous reports** or **Export latest report**. JSON reports live in
the companion's profile under `reports/`. `environment.core` records the
engine's actual local health response at the start of the run, separately
from the installed service version. It does not imply that every site used
the Core. When the service is unavailable, the listing checks still run.
Unsupported or untested searches are marked `SKIPPED`, not passed.

`run.completed` counts unique reported sites. `run.complete` requires exactly
one result per requested site and no cancellation. Completion is not a pass:
check the failure, timeout and warning counts separately. `coverage` separates
listings, sampled images, stream probes and actual player tests. For a
confirmed result, `screening_status`, `screening_reason` and `screening_seconds`
describe the earlier attempt. The final listing records its own route and
duration. Raw menu, thumbnail and playback URLs are not needed in a report.
