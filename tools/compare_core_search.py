# -*- coding: utf-8 -*-
"""Compares a site's Core search with its Python module, to decide whether a site profile is good.

Usage (Core running on 127.0.0.1:8191):
    py tools/compare_core_search.py missav sextb --query milf
    py tools/compare_core_search.py --python-only            # every measured Python-only site

For each site the module's search and the Core's search run with the same query. "match" is
the share of the module's videos the Core finds too, "thumbs" the share of Core results
with a thumbnail; a profile is good when both reach 90 %. Profiles
under test come from tools/profile_candidates.json ({site: {"profile": {...}}}) and are not
saved into site_profiles.json by this tool.
"""

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PROBE = os.path.join(HERE, "headless", "probe.py")
CANDIDATES = os.path.join(HERE, "profile_candidates.json")
CORE = "http://127.0.0.1:8191"
GOOD = 0.9


def norm(url):
    """Same video, same key: JSON payloads by video id, language hosts and paths (de., /de/) folded."""
    text = str(url or "").strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            return "id:{}".format(payload.get("video_id") or payload.get("id") or text)
        except ValueError:
            pass
    parts = urllib.parse.urlsplit(text.lower())
    host = re.sub(r"^(?:www|[a-z]{2})\.(?=[^.]+\.[^.]+$)", "", parts.netloc)
    path = re.sub(r"^/[a-z]{2}(?=/)", "", parts.path).rstrip("/")
    return host + path + ("?" + parts.query if parts.query else "")


def module_search(site, query):
    """Video page URLs the module lists for the query, in a process of their own."""
    run = subprocess.run(
        [sys.executable, "-W", "ignore", PROBE, site, "search", query, "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, cwd=REPO)
    start = run.stdout.find("{")
    try:
        data = json.loads(run.stdout[start:]) if start >= 0 else {}
    except ValueError:
        data = {}
    return [v["url"] for v in data.get("videos") or [] if v.get("url")], data.get("error")


def core_search(entry, query):
    payload = json.dumps({
        "query": query, "sources": [entry], "concurrency": 1,
        "timeout_ms": 15000, "max_results_per_site": 80,
    }).encode("utf-8")
    request = urllib.request.Request(CORE + "/search", data=payload, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=60) as handle:
        data = json.loads(handle.read().decode("utf-8"))
    reasons = data.get("failed_reasons") or {}
    found = [r for r in data.get("results") or [] if r.get("page_url")]
    return [r["page_url"] for r in found], reasons, sum(1 for r in found if r.get("thumb"))


def compare(site, entry, query):
    module_urls, module_error = module_search(site, query)
    try:
        core_urls, reasons, thumbs = core_search(entry, query) if entry else ([], {"_": "no Core entry"}, 0)
    except Exception as exc:
        core_urls, reasons, thumbs = [], {"_": str(exc)}, 0
    found = {norm(u) for u in core_urls}
    # The Core returns at most 80 per site; more module videos would count as misses.
    wanted = [norm(u) for u in module_urls][:80]
    hits = sum(1 for u in wanted if u in found)
    return {
        "site": site,
        "module": len(wanted),
        "core": len(core_urls),
        "thumbs": round(thumbs / len(core_urls), 2) if core_urls else None,
        "match": round(hits / len(wanted), 2) if wanted else None,
        "module_error": (module_error or "")[:120],
        "core_reason": "; ".join(str(v) for v in reasons.values())[:120],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sites", nargs="*")
    parser.add_argument("--query", default="milf")
    parser.add_argument("--python-only", action="store_true", help="all measured Python-only sites without a profile")
    parser.add_argument("--parallel", type=int, default=6)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    sys.path.insert(0, HERE)
    import generate_core_sources as generator

    extra = {}
    if os.path.exists(CANDIDATES):
        with open(CANDIDATES, encoding="utf-8") as handle:
            extra = {k: v for k, v in json.load(handle).items() if not k.startswith("_")}
    sites = list(args.sites)
    if args.python_only:
        measured = sorted(generator.PYTHON_ONLY)
        sites += [s for s in measured if s not in sites]
    # Every requested site gets a Core entry here, Python-only or not, so it can be measured.
    entries, skipped = generator.build_sources(python_only=set(), extra_profiles=extra)
    by_id = {e["id"]: e for e in entries}

    with concurrent.futures.ThreadPoolExecutor(args.parallel) as pool:
        rows = list(pool.map(lambda s: compare(s, by_id.get(s), args.query), sites))
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    for row in sorted(rows, key=lambda r: (r["match"] is None, -(r["match"] or 0))):
        mark = "GOOD" if (row["match"] or 0) >= GOOD and (row["thumbs"] or 0) >= GOOD else "    "
        print("{:4} {:20} match {:>5}  module {:3}  core {:3}  thumbs {:>5}  {}{}".format(
            mark, row["site"], "-" if row["match"] is None else "{:.0%}".format(row["match"]),
            row["module"], row["core"], "-" if row["thumbs"] is None else "{:.0%}".format(row["thumbs"]),
            row["core_reason"],
            ("  module: " + row["module_error"]) if row["module_error"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
