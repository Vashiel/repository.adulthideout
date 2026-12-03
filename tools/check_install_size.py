"""Check the 30 MB budget for packaged add-on files and the per-platform Core."""

import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from addons_xml_generator import package_files


LIMIT_BYTES = 30_000_000


def main():
    addon_bytes = sum(
        os.path.getsize(path)
        for addon in ("plugin.video.adulthideout", "service.adulthideout.core")
        for path, _ in package_files(ROOT / addon)
    )
    binaries = ROOT / "core-binaries"
    manifest = json.loads((binaries / "manifest.json").read_text(encoding="utf-8"))
    version_bytes = len(manifest["version"].encode("utf-8"))
    over_budget = False
    print("AdultHideout and Core service packages: {:,} bytes".format(addon_bytes))
    for platform, files in sorted(manifest["platforms"].items()):
        core_bytes = sum((binaries / platform / file["name"]).stat().st_size for file in files)
        if platform.startswith("android-"):
            # The service stages a second copy of the native library to load it.
            core_bytes += (binaries / platform / "libadulthideout_core.so").stat().st_size
        total = addon_bytes + core_bytes + version_bytes
        over_budget |= total > LIMIT_BYTES
        print("{:<21} {:>10,} bytes  {:>5.2f} MB  {}".format(
            platform, total, total / 1_000_000, "OVER BUDGET" if total > LIMIT_BYTES else "OK"
        ))
    return int(over_budget)


if __name__ == "__main__":
    sys.exit(main())
