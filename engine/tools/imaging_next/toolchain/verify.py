"""Run all offline imaging research tests and emit one JSON environment receipt on stdout."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from cross_build import load, verify_receipt
from freeze import ROOT, command, sha

BASELINE = HERE / "baseline-7c93b26.txt"
BASELINE_SHA256 = "978c9021990cb8e9fe717ceade8ab1788fb9bec99561c0df610f70f5d68f9c1f"
SUITES = ("engine/tests/imaging_next", "engine/tools/imaging_next")


def baseline():
    names = BASELINE.read_text(encoding="utf8").splitlines()
    if sha(BASELINE) != BASELINE_SHA256 or len(set(names)) != 161:
        raise ValueError("changed 7c93b26 inventory")
    return set(names)


def locked_packages(lock):
    packages = {}
    for entry in lock["package"]:
        name = entry["name"]
        if "virtual" in entry["source"] or (name == "colorama" and sys.platform != "win32"):
            continue
        actual = version(name)
        if actual != entry["version"]:
            raise ValueError(f"{name} version mismatch: {actual} != {entry['version']}")
        packages[name] = actual
    return packages


def environment():
    lock = HERE / "uv.lock"
    packages = locked_packages(tomllib.loads(lock.read_text(encoding="utf8")))
    # A matching package version alone does not prove its native modules can load.
    for name in ("numpy", "scipy", "numba"):
        if __import__(name).__version__ != packages[name]:
            raise ValueError(f"{name} import differs from installed distribution")
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "executable_sha256": sha(Path(sys.executable)),
        "platform": sys.platform,
        "machine": platform.machine(),
        "uv": subprocess.check_output(["uv", "--version"], text=True, timeout=15).strip(),
        "lock_sha256": sha(lock),
        "project_sha256": sha(HERE / "pyproject.toml"),
        "packages": packages,
    }


def historical_receipt(manifest, run):
    """Link a prior B0 v2 CTest run without changing its identity or claiming a new build."""
    data = load(manifest)
    identity = data["identity"]
    if identity["format"] != 2:
        raise ValueError("expected a B0 v2 manifest")
    verify_receipt(manifest, run, identity["cases"])
    return {
        "commit": data["commit"],
        "manifest_sha256": sha(manifest),
        "receipt_sha256": sha(run / "verified.json"),
        "production_tree_sha256": identity["production_tree_sha256"],
        "ctest_cases": len(identity["cases"]),
        "toolchain_sha256": hashlib.sha256(
            json.dumps(identity["toolchain"], sort_keys=True).encode()
        ).hexdigest(),
    }


class Coverage:
    def __init__(self):
        self.collected = []
        self.passed = Counter()
        self.skipped = set()
        self.failed = set()

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]

    def pytest_collectreport(self, report):
        # A skipped module never contributes an item or a runtest report.
        if report.skipped:
            self.skipped.add(report.nodeid)
        elif report.failed:
            self.failed.add(report.nodeid)

    def pytest_deselected(self, items):
        self.skipped.update(item.nodeid for item in items)

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.failed.add(report.nodeid)
        elif report.skipped or hasattr(report, "wasxfail"):
            self.skipped.add(report.nodeid)
        elif report.when == "call" and report.passed and not hasattr(report, "context"):
            # A successful unittest subTest is not an additional completed method.
            self.passed[report.nodeid] += 1

    def summarize(self, required, exit_code):
        collected = set(self.collected)
        passed = {name for name, count in self.passed.items() if count == 1} - self.failed - self.skipped
        missing = required - collected
        complete = (
            exit_code == 0
            and bool(collected)
            and len(collected) == len(self.collected)
            and not missing
            and passed == collected
            and not self.skipped
            and not self.failed
        )
        return {
            "complete": complete,
            "pytest_exit": int(exit_code),
            "collected": len(self.collected),
            "passed": len(passed),
            "baseline_passed": len(required & passed),
            "missing": sorted(missing),
            "failed": sorted(self.failed),
            "skipped": sorted(self.skipped),
            "incomplete": sorted(collected - passed - self.failed - self.skipped),
        }


@contextmanager
def isolated_environment(directory):
    # Windows may spell TEMP using a short name or different case. The catalog
    # tool prints resolved paths, and its tests compare the whole line verbatim.
    root = directory.resolve(strict=True)
    with patch.dict(os.environ), patch.object(tempfile, "tempdir", str(root / "TEMP")):
        for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONPATH"):
            os.environ.pop(key, None)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        for key in (
            "APPDATA",
            "LOCALAPPDATA",
            "TEMP",
            "TMP",
            "TMPDIR",
            "CLEARROLL_TEST_DATA_DIR",
            "WEBVIEW2_USER_DATA_FOLDER",
            "NUMBA_CACHE_DIR",
            "MPLCONFIGDIR",
            "SPEKTRA_ASSESS_TMP",
        ):
            folder = root / key
            folder.mkdir()
            os.environ[key] = str(folder)
        yield


def run():
    required = baseline()
    coverage = Coverage()
    with (
        tempfile.TemporaryDirectory(prefix="imaging-next-") as tmp,
        isolated_environment(Path(tmp)),
        redirect_stdout(sys.stderr),
    ):
        code = pytest.main(
            [
                "-c",
                str(HERE / "pyproject.toml"),
                "--rootdir",
                str(ROOT),
                "--disable-plugin-autoload",
                "--tb=short",
                "-q",
                "-rs",
                *(str(ROOT / suite) for suite in SUITES),
            ],
            plugins=[coverage],
        )
    return coverage.summarize(required, code)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--b0", type=Path, nargs=2, metavar=("MANIFEST", "CTEST_DIR"))
    args = parser.parse_args()
    try:
        record = {
            "format": "imaging-research-tests-v1",
            "checkout": command("git", "rev-parse", "HEAD").strip(),
            "baseline": "7c93b26a2ba3a29715628aa6022a7441174cecae",
            "inventory_sha256": BASELINE_SHA256,
            "environment": environment(),
            "historical_b0": historical_receipt(*args.b0) if args.b0 else None,
            "tests": run(),
        }
        print(json.dumps(record, sort_keys=True))
        return 0 if record["tests"]["complete"] else 1
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        ImportError,
        ET.ParseError,
        subprocess.SubprocessError,
    ) as exc:
        parser.exit(2, f"research preflight failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
