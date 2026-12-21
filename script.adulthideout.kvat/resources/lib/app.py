import os
import re
import sys
import time
import urllib.parse
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from adulthideout_kvat_core import (
    ADDON,
    ADDON_ID,
    JOBS_PATH,
    REPORTS_PATH,
    TARGET_ADDON_ID,
    CHECK_ORDER,
    build_report,
    cleanup_old_reports,
    core_health,
    ensure_directories,
    list_websites,
    now_iso,
    read_json,
    report_summary,
    SITE_TIMEOUT,
    run_parallel,
    run_site_test,
    sanitize_text,
    website_label,
    write_json,
)


ADDON_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
WORKER_PATH = os.path.join(ADDON_PATH, "resources", "lib", "worker.py")
MONITOR = xbmc.Monitor()


def text(label_id, fallback):
    return ADDON.getLocalizedString(label_id) or fallback


def parse_arguments(arguments):
    params = {}
    for argument in arguments:
        value = str(argument or "").lstrip("?")
        if "&" not in value and value.count("=") > 1:
            value = "&".join(value.split())
        params.update(dict(urllib.parse.parse_qsl(value)))
        if "=" in value and "&" not in value:
            key, item = value.split("=", 1)
            params[key] = item
    return params


def timeout_for_mode(mode):
    return 95 if mode == "full" else SITE_TIMEOUT


def stop_worker():
    xbmc.executebuiltin('StopScript("{}")'.format(WORKER_PATH))
    MONITOR.waitForAbort(0.5)


def stop_active_test(mode):
    if mode != "full":
        stop_worker()
        return
    try:
        xbmc.executebuiltin("PlayerControl(Stop)")
    except Exception:
        pass
    try:
        target_path = xbmcvfs.translatePath(
            xbmcaddon.Addon(TARGET_ADDON_ID).getAddonInfo("path")
        )
        xbmc.executebuiltin(
            'StopScript("{}")'.format(os.path.join(target_path, "default.py"))
        )
    except Exception:
        pass
    stop_worker()
    MONITOR.waitForAbort(1.0)


def cleanup_worker_files(*paths):
    for path in paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def cleanup_stale_worker_files(max_age_seconds=600):
    ensure_directories()
    cutoff = time.time() - max_age_seconds
    for name in os.listdir(JOBS_PATH):
        if not name.startswith(("job-", "result-")):
            continue
        path = os.path.join(JOBS_PATH, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def timeout_result(site, mode):
    return {
        "site": site,
        "label": website_label(site),
        "status": "TIMEOUT",
        "error": "website test exceeded {} seconds".format(timeout_for_mode(mode)),
        "mode": mode,
    }


def run_worker_batch(sites, mode, progress_callback=None, cancelled_callback=None, parallel=None, core_ready=True):
    ensure_directories()
    if "tactile" in xbmc.getInfoLabel("System.BuildVersion").lower():
        # Tactile has no RunScript, so the sites are tested here, many at once.
        return run_parallel(list(sites or []), mode, progress_callback, cancelled_callback,
                            workers=parallel, core_ready=core_ready)
    pending = list(sites or [])
    completed = []
    cancelled = False
    while pending and not cancelled and not MONITOR.abortRequested():
        token = uuid.uuid4().hex
        job_path = os.path.join(JOBS_PATH, "job-{}.json".format(token))
        result_path = os.path.join(JOBS_PATH, "result-{}.json".format(token))
        write_json(job_path, {"sites": pending, "mode": mode, "parallel": parallel, "core_ready": core_ready})
        command = 'RunScript("{}","{}","{}")'.format(WORKER_PATH, job_path, result_path)
        xbmc.executebuiltin(command)

        segment_results = []
        current_site = pending[0]
        # A parallel worker reports every finished site and ends hung ones itself after SITE_TIMEOUT.
        # Give the worker time to publish its own TIMEOUT before stopping the script.
        grace = 60 if len(pending) > 1 else 5
        deadline = time.monotonic() + timeout_for_mode(mode) + grace
        segment_complete = False
        last_snapshot = None
        last_screened = 0
        try:
            while not MONITOR.abortRequested():
                try:
                    stat = os.stat(result_path)
                    signature = (stat.st_mtime_ns, stat.st_size)
                except OSError:
                    signature = None
                state = read_json(result_path) if signature and signature != last_snapshot else None
                if isinstance(state, dict):
                    last_snapshot = signature
                    screened = state.get("screened") if mode == "quick" else None
                    snapshot = state.get("results")
                    if isinstance(snapshot, list):
                        # A screening warning is still work completed. It is not a final
                        # site result until Kodi has checked the directory separately.
                        if state.get("parallel") and (len(snapshot) > len(segment_results)
                                                      or (screened or 0) > last_screened):
                            deadline = time.monotonic() + SITE_TIMEOUT + 30
                            last_screened = max(last_screened, screened or 0)
                        segment_results = snapshot
                    reported_site = str(state.get("current_site") or "")
                    if state.get("parallel"):
                        current_site = reported_site or current_site
                    elif reported_site and reported_site != current_site:
                        current_site = reported_site
                        batch_running = len(pending) > 1 and len(segment_results) == 0
                        deadline = time.monotonic() + (120 if batch_running else timeout_for_mode(mode))
                    if progress_callback:
                        done = len(completed) + len(segment_results)
                        if screened is not None and screened > len(segment_results):
                            progress_callback(done, current_site, screened=len(completed) + screened)
                        else:
                            progress_callback(done, current_site)
                    if state.get("state") == "complete":
                        completed.extend(segment_results)
                        cancelled = bool(state.get("cancelled")) or len(segment_results) != len(pending)
                        pending = []
                        segment_complete = True
                        break

                if cancelled_callback and cancelled_callback():
                    cancelled = True
                    stop_active_test(mode)
                    completed.extend(segment_results)
                    break
                if time.monotonic() >= deadline:
                    stop_active_test(mode)
                    completed.extend(segment_results)
                    done = {item.get("site") for item in segment_results}
                    remaining = [site for site in pending if site not in done]
                    hung_site = current_site if current_site in remaining else (remaining or [current_site])[0]
                    completed.append(timeout_result(hung_site, mode))
                    pending = [site for site in remaining if site != hung_site]
                    break
                MONITOR.waitForAbort(0.2)
        finally:
            cleanup_worker_files(job_path, job_path + ".tmp", result_path, result_path + ".tmp")

        if segment_complete:
            break
    return completed, cancelled or MONITOR.abortRequested()


def report_filename():
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    return os.path.join(REPORTS_PATH, "adult-hideout-diagnostics-{}-{}.json".format(stamp, suffix))


def save_report(mode, results, started_at, cancelled=False, requested_sites=None, health=None):
    report = build_report(mode, results, started_at, cancelled=cancelled,
                          requested_sites=requested_sites, health=health)
    path = report_filename()
    write_json(path, report)
    cleanup_old_reports()
    return path, report


def summary_message(summary):
    return (
        "{}: {}\n{}: {}\n{}: {}\n{}: {}\n{}: {}\n{}: {}"
        .format(
            text(30020, "Total"), summary.get("total", 0),
            text(30021, "Passed"), summary.get("PASS", 0),
            text(30022, "Warnings"), summary.get("WARNING", 0),
            text(30023, "Failed"), summary.get("FAILED", 0),
            text(30024, "Timeouts"), summary.get("TIMEOUT", 0),
            text(30041, "Known external outages"), summary.get("IGNORED", 0),
        )
    )


# Plain reason for the repair list, by the first failing check.
REPAIR_REASONS = (
    ("reachable", 30049, "website not reachable"),
    ("videos", 30047, "no videos listed"),
    ("playback", 30048, "playback broken"),
)


def repair_lines(sites):
    """One line per website that needs a repair, then one per website with hints only."""
    repairs, hints = [], []
    for item in sites:
        status = item.get("status")
        label = item.get("label") or item.get("site")
        checks = item.get("checks") or {}
        if status in ("FAILED", "TIMEOUT"):
            reason, detail = "", ""
            if status == "TIMEOUT":
                reason = text(30050, "test timed out")
            for name, label_id, fallback in REPAIR_REASONS:
                entry = checks.get(name) or {}
                if not reason and entry.get("status") == "FAILED":
                    reason, detail = text(label_id, fallback), sanitize_text(entry.get("detail"))
            if not reason:
                detail = sanitize_text(item.get("error") or "; ".join((item.get("listing") or {}).get("messages") or []))
                reason = text(30048, "playback broken") if "stream" in detail.lower() else text(30047, "no videos listed")
            repairs.append("{}  -  {}{}".format(label, reason, ": " + detail[:90] if detail else ""))
        elif status == "WARNING":
            names = [name for name in CHECK_ORDER if name != "core" and (checks.get(name) or {}).get("status") not in (None, "PASS", "SKIPPED")]
            if item.get("first_attempt"):
                names.insert(0, text(30052, "failed on the first attempt, recovered on retest"))
            hints.append("{}  -  {}".format(label, ", ".join(names) or sanitize_text(item.get("error"))[:90]))
    return repairs, hints


# Failed websites are tested a second time, few at once: under the load of 16 parallel tests
# some streams answer with an error page or time out although the website works.
RETEST_PARALLEL = 4


def retest_failed_results(results, progress, labels, core_ready=True):
    """Second pass for FAILED/TIMEOUT sites; a site that passes alone becomes a hint. Returns cancelled."""
    failed = [item.get("site") for item in results if item.get("status") in ("FAILED", "TIMEOUT") and item.get("site")]
    if not failed:
        return False

    def update(done, current_site):
        progress.update(
            int((done * 100) / max(len(failed), 1)),
            "{}: {} ({}/{})".format(
                text(30053, "Retesting failed websites"),
                labels.get(current_site, website_label(current_site)),
                min(done, len(failed)), len(failed),
            ),
        )

    retested, cancelled = run_worker_batch(
        failed, "retest", progress_callback=update, cancelled_callback=progress.iscanceled,
        parallel=RETEST_PARALLEL, core_ready=core_ready)
    by_site = {item.get("site"): index for index, item in enumerate(results)}
    for again in retested:
        index = by_site.get(again.get("site"))
        if index is None:
            continue
        first = results[index]
        if again.get("status") not in ("PASS", "WARNING"):
            first["retest"] = {"status": again.get("status"), "error": again.get("error")}
            continue
        again["mode"] = first.get("mode", "smart")
        again["status"] = "WARNING"
        again["first_attempt"] = {"status": first.get("status"), "error": first.get("error")}
        again["error"] = "; ".join(filter(None, [
            text(30052, "failed on the first attempt, recovered on retest"), again.get("error")]))
        results[index] = again
    return cancelled


def show_report(report, path=""):
    summary = report.get("summary") or report_summary(report.get("sites") or [])
    run = report.get("run") or {}
    health = (report.get("environment") or {}).get("core") or {}
    lines = []
    if run.get("cancelled") or run.get("complete") is False:
        lines.append(text(30054, "Incomplete check"))
    if "requested" in run:
        lines.append("{}/{}  ({})".format(run["completed"], run["requested"], run.get("mode", "")))
    if health:
        lines.append("Core: {}".format(health.get("version") or text(30055, "Unavailable")))
    lines.extend([summary_message(summary), ""])
    repairs, hints = repair_lines(report.get("sites") or [])
    if repairs:
        lines.extend(["{} ({})".format(text(30045, "Needs repair"), len(repairs))] + repairs + [""])
    if hints:
        lines.extend(["{} ({})".format(text(30046, "Hints"), len(hints))] + hints + [""])
    lines.extend([text(30051, "Details"), ""])
    problem_sites = [
        item for item in report.get("sites") or []
        if item.get("status") not in ("PASS", "IGNORED")
    ]
    checked = [item.get("checks") or {} for item in report.get("sites") or [] if item.get("checks")]
    if checked:
        for name in CHECK_ORDER:
            counts = {}
            for checks in checked:
                status = (checks.get(name) or {}).get("status")
                if status:
                    counts[status] = counts.get(status, 0) + 1
            lines.append("{:<11} {}".format(name, "  ".join(
                "{} {}".format(status, counts[status]) for status in ("PASS", "WARNING", "FAILED", "SKIPPED") if status in counts
            )))
        lines.append("")
    if problem_sites:
        lines.append(text(30025, "Problems"))
        for item in problem_sites:
            checks = item.get("checks") or {}
            if checks:
                lines.append("{}  {}".format(item.get("status", "FAILED"), item.get("label") or item.get("site")))
                for name in CHECK_ORDER:
                    entry = checks.get(name) or {}
                    if entry.get("status") not in (None, "PASS", "SKIPPED"):
                        lines.append("    {} {}: {}".format(entry["status"], name, sanitize_text(entry.get("detail"))))
                continue
            detail = item.get("error")
            if not detail:
                detail = "; ".join((item.get("listing") or {}).get("messages") or [])
            lines.append("{}  {}  {}".format(
                item.get("status", "FAILED"),
                item.get("label") or item.get("site"),
                sanitize_text(detail),
            ).rstrip())
    ignored_sites = [
        item for item in report.get("sites") or []
        if item.get("status") == "IGNORED"
    ]
    if ignored_sites:
        lines.extend(["", text(30041, "Known external outages")])
        for item in ignored_sites:
            lines.append("{}  {}".format(
                item.get("label") or item.get("site"),
                item.get("external_issue") or "",
            ).rstrip())
    if path:
        lines.extend(["", text(30026, "Report"), path])
    xbmcgui.Dialog().textviewer(text(30000, "AdultHideout Diagnostics"), "\n".join(lines))


class _QuietProgress:
    def update(self, *args):
        pass

    def iscanceled(self):
        return MONITOR.abortRequested()


def run_sites(sites, mode, show_result=True):
    if not sites:
        xbmcgui.Dialog().notification(
            text(30000, "AdultHideout Diagnostics"),
            text(30027, "No websites selected"),
            xbmcgui.NOTIFICATION_WARNING,
            3000,
        )
        return
    if xbmc.Player().isPlaying():
        xbmcgui.Dialog().ok(
            text(30000, "AdultHideout Diagnostics"),
            text(30028, "Stop current playback before starting diagnostics."),
        )
        return

    started_at = now_iso()
    health = core_health()
    core_ready = health["status"] == "ready"
    progress = _QuietProgress()
    if show_result:
        progress = xbmcgui.DialogProgress()
        title = text(30000, "AdultHideout Diagnostics")
        version = health.get("version") or text(30055, "Unavailable")
        progress.create("{} | Core: {}".format(title, version), text(30029, "Preparing tests..."))
    results = []
    cancelled = False
    try:
        labels = {site["id"]: site["label"] for site in sites}
        total = len(labels)

        def update_progress(done, current_site, screened=None):
            line = labels.get(current_site, website_label(current_site))
            if screened is not None:
                line = "{} {}/{} | {}".format(text(30042, "Fast screening..."), screened, total, line)
            progress.update(
                int((done * 100) / max(total, 1)),
                "{} ({}/{})".format(
                    line,
                    min(done, total),
                    total,
                ),
            )

        results, cancelled = run_worker_batch(
            list(labels),
            mode,
            progress_callback=update_progress,
            cancelled_callback=progress.iscanceled,
            parallel=RETEST_PARALLEL if mode == "detail" else None,
            core_ready=core_ready,
        )
        if mode == "smart" and total > 1 and not cancelled:
            cancelled = retest_failed_results(results, progress, labels, core_ready=core_ready)
        progress.update(100, text(30030, "Writing report..."))
    finally:
        if show_result:
            progress.close()

    path, report = save_report(mode, results, started_at, cancelled=cancelled, requested_sites=labels, health=health)
    if show_result:
        show_report(report, path)


def run_smart_scan(sites, show_result=True):
    if not sites:
        return
    if xbmc.Player().isPlaying():
        xbmcgui.Dialog().ok(
            text(30000, "AdultHideout Diagnostics"),
            text(30028, "Stop current playback before starting diagnostics."),
        )
        return

    started_at = now_iso()
    progress = xbmcgui.DialogProgress()
    progress.create(text(30000, "AdultHideout Diagnostics"), text(30042, "Fast screening..."))
    results = []
    cancelled = False
    try:
        total = len(sites)
        labels = {site["id"]: site["label"] for site in sites}

        def update_screening(done, current_site, screened=None):
            progress.update(
                int((done * 70) / max(total, 1)),
                "{} ({}/{})".format(
                    labels.get(current_site, website_label(current_site)),
                    min(screened if screened is not None else done + 1, total),
                    total,
                ),
            )

        results, cancelled = run_worker_batch(
            [site["id"] for site in sites],
            "quick",
            progress_callback=update_screening,
            cancelled_callback=progress.iscanceled,
        )

        candidates = []
        for item in results:
            listing = item.get("listing") or {}
            needs_detail = (
                item.get("status") in ("FAILED", "TIMEOUT")
                or int(listing.get("videos") or 0) == 0
                or bool(listing.get("folder_errors"))
            )
            if needs_detail:
                candidates.append(item)
        by_site = {item.get("site"): index for index, item in enumerate(results)}
        candidate_total = len(candidates)
        candidate_ids = [item.get("site") for item in candidates if item.get("site")]

        def update_detail(done, current_site):
            progress.update(
                70 + int((done * 29) / max(candidate_total, 1)),
                "{}: {} ({}/{})".format(
                    text(30043, "Detailed check"),
                    labels.get(current_site, website_label(current_site)),
                    min(done + 1, candidate_total),
                    candidate_total,
                ),
            )

        detailed_results, detail_cancelled = ([], False)
        if candidate_ids and not cancelled:
            detailed_results, detail_cancelled = run_worker_batch(
                candidate_ids,
                "detail",
                progress_callback=update_detail,
                cancelled_callback=progress.iscanceled,
            )
        cancelled = cancelled or detail_cancelled
        for detailed in detailed_results:
            site_id = detailed.get("site")
            if site_id not in by_site:
                continue
            screening = results[by_site[site_id]]
            detailed["screening"] = {
                "status": screening.get("status"),
                "elapsed_seconds": screening.get("elapsed_seconds"),
                "messages": (screening.get("listing") or {}).get("messages") or [],
            }
            results[by_site[site_id]] = detailed
        progress.update(100, text(30030, "Writing report..."))
    finally:
        progress.close()

    path, report = save_report("smart", results, started_at, cancelled=cancelled)
    if show_result:
        show_report(report, path)


def latest_report_path():
    ensure_directories()
    reports = sorted(
        (os.path.join(REPORTS_PATH, name) for name in os.listdir(REPORTS_PATH) if name.endswith(".json")),
        key=lambda path: os.path.getmtime(path),
        reverse=True,
    )
    return reports[0] if reports else ""


def show_previous_reports():
    ensure_directories()
    reports = sorted(
        (os.path.join(REPORTS_PATH, name) for name in os.listdir(REPORTS_PATH) if name.endswith(".json")),
        key=lambda path: os.path.getmtime(path),
        reverse=True,
    )
    if not reports:
        xbmcgui.Dialog().notification(
            text(30000, "AdultHideout Diagnostics"),
            text(30031, "No reports available"),
            xbmcgui.NOTIFICATION_INFO,
            2500,
        )
        return
    selected = xbmcgui.Dialog().select(
        text(30005, "Previous reports"),
        [os.path.basename(path) for path in reports],
    )
    if selected >= 0:
        report = read_json(reports[selected], {}) or {}
        show_report(report, reports[selected])


def export_latest_report():
    source = latest_report_path()
    if not source:
        xbmcgui.Dialog().notification(
            text(30000, "AdultHideout Diagnostics"),
            text(30031, "No reports available"),
            xbmcgui.NOTIFICATION_INFO,
            2500,
        )
        return
    destination = xbmcgui.Dialog().browseSingle(
        0,
        text(30032, "Choose export folder"),
        "files",
        "",
        False,
        True,
        "special://home/",
    )
    if not destination:
        return
    if "://" in destination:
        target = destination.rstrip("/\\") + "/" + os.path.basename(source)
    else:
        target = os.path.join(xbmcvfs.translatePath(destination), os.path.basename(source))
    if xbmcvfs.copy(source, target):
        xbmcgui.Dialog().ok(
            text(30000, "AdultHideout Diagnostics"),
            "{}\n{}".format(text(30033, "Report exported"), target),
        )
    else:
        xbmcgui.Dialog().ok(
            text(30000, "AdultHideout Diagnostics"),
            text(30034, "The report could not be exported."),
        )


def retest_failed():
    path = latest_report_path()
    report = read_json(path, {}) if path else {}
    failed_ids = {
        item.get("site") for item in report.get("sites") or []
        if item.get("status") in ("WARNING", "FAILED", "TIMEOUT") and item.get("site")
    }
    if not failed_ids:
        xbmcgui.Dialog().notification(
            text(30000, "AdultHideout Diagnostics"),
            text(30035, "The latest report has no failed websites."),
            xbmcgui.NOTIFICATION_INFO,
            3000,
        )
        return
    sites = [site for site in list_websites() if site["id"] in failed_ids]
    mode = str((report.get("run") or {}).get("mode") or "smart")
    if mode in ("quick", "smart"):
        mode = "detail"
    run_sites(sites, mode)


def select_websites():
    sites = list_websites()
    selected = xbmcgui.Dialog().multiselect(
        text(30003, "Select websites"),
        [site["label"] for site in sites],
    )
    if not selected:
        return
    test_mode = xbmcgui.Dialog().select(
        text(30036, "Test mode"),
        [
            text(30001, "Standard check (Websites, listings & stream test)"),
            text(30007, "Express check (listings & thumbnails)"),
            text(30002, "Kodi player test (visible playback)"),
        ],
    )
    if test_mode < 0:
        return
    modes = ("smart", "quick", "full")
    run_sites([sites[index] for index in selected], modes[test_mode])


def confirm_all(mode, count):
    if mode == "smart":
        message = text(
            30044,
            "Checks listings, up to nine thumbnails, a sample stream and supported Core searches without starting playback.",
        )
    elif mode == "full":
        message = text(
            30037,
            "This test visibly plays and seeks one video per website and may take several hours.",
        )
    else:
        message = text(
            30038,
            "Checks video listings and up to five thumbnails per website without starting playback.",
        )
    return xbmcgui.Dialog().yesno(
        text(30000, "AdultHideout Diagnostics"),
        "{}\n\n{}: {}".format(message, text(30020, "Total"), count),
    )


def show_main_menu():
    options = [
        text(30001, "Standard check all websites (listings & streams)"),
        text(30007, "Express check (listings & thumbnails)"),
        text(30003, "Select websites"),
        text(30004, "Retest failed"),
        text(30005, "Previous reports"),
        text(30006, "Export latest report"),
    ]
    selected = xbmcgui.Dialog().select(text(30000, "AdultHideout Diagnostics"), options)
    if selected == 0:
        sites = list_websites()
        if confirm_all("smart", len(sites)):
            run_sites(sites, "smart")
    elif selected == 1:
        sites = list_websites()
        if confirm_all("quick", len(sites)):
            run_sites(sites, "quick")
    elif selected == 2:
        select_websites()
    elif selected == 3:
        retest_failed()
    elif selected == 4:
        show_previous_reports()
    elif selected == 5:
        export_latest_report()


def main(arguments=None):
    ensure_directories()
    cleanup_stale_worker_files()
    try:
        xbmcaddon.Addon(TARGET_ADDON_ID)
    except Exception:
        xbmcgui.Dialog().ok(
            text(30000, "AdultHideout Diagnostics"),
            text(30039, "AdultHideout is not installed."),
        )
        return
    params = parse_arguments(arguments or sys.argv[1:])
    if params.get("all") == "1":
        run_sites(
            list_websites(),
            params.get("mode", "smart"),
            show_result=params.get("quiet") != "1",
        )
        return
    requested_sites = [
        item.strip()
        for item in re.split(r"[;,]", params.get("sites", ""))
        if item.strip()
    ]
    if requested_sites:
        available = {item["id"]: item for item in list_websites()}
        selected = [available[site] for site in requested_sites if site in available]
        run_sites(
            selected,
            params.get("mode", "smart"),
            show_result=params.get("quiet") != "1",
        )
        return
    site = params.get("site")
    if site:
        available = {item["id"]: item for item in list_websites()}
        if site not in available:
            xbmcgui.Dialog().ok(
                text(30000, "AdultHideout Diagnostics"),
                "{}: {}".format(text(30040, "Unknown website"), site),
            )
            return
        run_sites(
            [available[site]],
            params.get("mode", "quick"),
            show_result=params.get("quiet") != "1",
        )
        return
    show_main_menu()
