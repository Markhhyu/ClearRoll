"""Recheck two independent B0 receipts and B1 captures, without relaxing same-build checks."""

import argparse
import json
from pathlib import Path
import sys

from freeze import ROOT, audit_junit, check_lock, sha, validate_cases

sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/baseline"))
import capture

APIS = ("1.2", "1.0")


def load(path):
    return json.loads(path.read_bytes())


def verify_receipt(lock, run, cases):
    validate_cases(cases)
    xml = run / "ctest.xml"
    audit_junit(xml, cases)
    expected = {"manifest_sha256": sha(lock), "junit_sha256": sha(xml),
                "log_sha256": sha(run / "ctest.log"), "passed": len(cases)}
    capture.check(load(run / "verified.json") == expected, "incorrect CTest receipt")


def compatible(a, b):
    # Only the binary digests are allowed to differ. Both sets are verified against disk below.
    def common(identity):
        return {**identity, "binaries": sorted(identity["binaries"])}
    check_lock(common(a), common(b))


def verify_build(build, lock, run, probe, api12, api10):
    identity = load(lock)["identity"]
    capture.check(identity["format"] == 2, "incorrect manifest format")
    verify_receipt(lock, run, identity["cases"])
    for key, digest in identity["binaries"].items():
        capture.check(sha(build / key) == digest, "binary differs from manifest")
    resources = build / "engine/resources"
    assets = {p.relative_to(resources).as_posix(): sha(p) for p in resources.rglob("*") if p.is_file()}
    capture.check(assets == identity["resources"], "asset drift")
    expected = {"library_sha256": identity["binaries"]["engine/spektrafilm_engine.dll"],
                "input_assets_sha256": capture.inputs_digest(resources), "probe_sha256": sha(probe)}
    modes = {}
    for api, folder in zip(APIS, (api12, api10)):
        report = load(folder / "report.json")
        capture.verify_coverage(report)
        capture.check(report["status"] == "captured", "standalone capture required")
        capture.check(all(report[k] == v for k, v in expected.items()), "wrong build or probe")
        for name, mode in report["modes"].items():
            capture.check(mode["backend"]["vulkan_api_version"] == api, "wrong API")
            capture.check(mode["files"] == capture.summarize(folder / name), "evidence drift")
            capture.check(sha(folder / name / "packed.u16") == mode["files"]["50d_2383.u16"]["sha256"],
                          "invalid packed output")
        modes[api] = report["modes"]
    return identity, modes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for side in ("left", "right"):
        parser.add_argument("--" + side, type=Path, required=True, nargs=6,
                            metavar=("BUILD", "MANIFEST", "CTEST_DIR", "PROBE", "VULKAN12", "VULKAN10"))
    args = parser.parse_args()
    try:
        for left, right in zip(args.left, args.right):
            capture.check(not left.samefile(right), "shared evidence path")
        a, left_modes = verify_build(*args.left)
        b, right_modes = verify_build(*args.right)
        compatible(a, b)
        for api in APIS:
            for mode in capture.MODES:
                capture.check(left_modes[api][mode] == right_modes[api][mode], f"drift: {api} {mode}")
        print(json.dumps({"cases_per_build": len(a["cases"]), "arrays_per_api": len(capture.MODES)
                          * len(capture.FILES), "apis": APIS, "distinct_binary_hashes": sum(
                              digest != b["binaries"][k] for k, digest in a["binaries"].items())}))
    except (KeyError, OSError, ValueError) as error:
        sys.exit(f"Cross-build audit failed: {error}")


if __name__ == "__main__":
    main()
