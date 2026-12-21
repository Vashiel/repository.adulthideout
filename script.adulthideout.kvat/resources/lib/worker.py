import importlib.util
import os
import sys
import time

import xbmc


LIB_DIR = os.path.abspath(os.path.dirname(__file__))
CORE_PATH = os.path.join(LIB_DIR, "core.py")
CORE_MODULE = "adulthideout_kvat_core"
spec = importlib.util.spec_from_file_location(CORE_MODULE, CORE_PATH)
core = importlib.util.module_from_spec(spec)
sys.modules[CORE_MODULE] = core
spec.loader.exec_module(core)

now_iso = core.now_iso
read_json = core.read_json
run_site_test = core.run_site_test
sanitize_text = core.sanitize_text
write_json = core.write_json


def main(args):
    if len(args) < 2:
        return
    job_path, result_path = args[0], args[1]
    job = read_json(job_path, {}) or {}
    sites = [str(site) for site in (job.get("sites") or []) if str(site)]
    if not sites:
        site = str(job.get("site") or "")
        sites = [site] if site else []
    mode = str(job.get("mode") or "quick")
    if not sites:
        write_json(result_path, {
            "state": "complete",
            "current_site": "",
            "error": "worker received no website id",
            "results": [],
        })
        return

    monitor = xbmc.Monitor()
    results = []
    core_ready = job.get("core_ready", True)
    cancelled = False
    last_progress = None
    last_write = 0.0

    def snapshot(done, current_site, screened=None):
        nonlocal last_progress, last_write
        now = time.monotonic()
        if (done, screened, current_site) == last_progress:
            return
        # Coalesce simultaneous completions instead of rewriting a growing report per site.
        if last_progress and now - last_write < 0.75 and screened != len(sites):
            return
        last_progress = done, screened, current_site
        last_write = now
        write_json(result_path, {
            "state": "running",
            "mode": mode,
            "parallel": True,
            "current_index": done,
            "screened": screened,
            "current_site": current_site,
            "results": partial,
            "updated_at": now_iso(),
        }, compact=True)

    if mode != "full":
        # Both listing modes use the actual add-on. Visible playback remains sequential.
        partial = []
        snapshot(0, sites[0])
        results, cancelled = core.run_parallel(
            sites, mode, progress_callback=snapshot, cancelled_callback=monitor.abortRequested,
            screening_callback=lambda checked, current: snapshot(len(partial), current, checked),
            collected=partial, workers=job.get("parallel"), core_ready=core_ready)
    else:
        for index, site in enumerate(sites):
            if monitor.abortRequested():
                cancelled = True
                break
            write_json(result_path, {
                "state": "running",
                "mode": mode,
                "current_index": index,
                "current_site": site,
                "results": results,
                "updated_at": now_iso(),
            })
            try:
                result = run_site_test(site, mode=mode, core_ready=core_ready)
            except Exception as exc:
                result = {
                    "site": site,
                    "label": site,
                    "status": "FAILED",
                    "mode": mode,
                    "error": sanitize_text(exc),
                }
            results.append(result)

    write_json(result_path, {
        "state": "complete",
        "cancelled": cancelled,
        "mode": mode,
        "current_index": len(results),
        "current_site": "",
        "results": results,
        "updated_at": now_iso(),
    }, compact=True)


if __name__ == "__main__":
    main(sys.argv[1:])
