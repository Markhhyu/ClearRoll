"""Build the unmodified C++20 study targets and verify their B1 captures."""

import argparse
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/imaging-next"))
import native


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--headers", required=True, type=Path)
    parser.add_argument("--glslang", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    args.headers = args.headers.resolve(strict=True)
    args.glslang = args.glslang.resolve(strict=True)
    root = args.out.resolve()
    native.check(not root.is_relative_to(ROOT) and args.jobs > 0, "use a new external directory")
    root.mkdir(parents=True)
    for key in list(os.environ):
        if key.upper().startswith(("SPK_", "SPEKTRAFILM_")):
            del os.environ[key]
    for k in (
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CACHE_HOME",
        "CLEARROLL_TEST_DATA_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
    ):
        path = root / k
        path.mkdir()
        os.environ[k] = str(path)
    build = root / "baseline"
    record = native.configure(build, "gcc", 20, args)
    proof, _ = native.collect(build, set())
    record.update(proof)
    # This CTest injects the loss latch, never a real driver timeout.
    native.run(["cmake", "--build", build, "--target", "spk_vulkan_device_lost"], build)
    native.run(
        [
            "ctest",
            "--no-tests=error",
            "-R",
            "^spk_vulkan_device_lost$",
            "--timeout",
            "120",
            "--output-on-failure",
            "--output-junit",
            "loss.xml",
        ],
        build,
    )
    [case] = ET.parse(build / "loss.xml").findall("testcase")
    native.check(
        case.get("name") == "spk_vulkan_device_lost"
        and case.get("status") == "run"
        and not any(case.find(tag) is not None for tag in ("failure", "error", "skipped")),
        "loss test",
    )
    record["loss_latch"] = "injected"
    record["checkout"] = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=15
    ).strip()
    (root / "baseline.json").write_text(json.dumps(record, indent=2), encoding="utf8")
    print("B1", json.dumps(record))


if __name__ == "__main__":
    main()
