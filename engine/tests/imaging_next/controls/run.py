"""B2 control matrix. Run each script in a fresh interpreter, even after a failure."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
TESTS = HERE.parents[1]
PHASE = "phase1_realism_checks.py"
PIN = "minilab_hash_checks.py"
LENS = "lens_aberrations_engine_checks.py"
# Require a completion marker AND a successful exit for the three existing scripts.
ORIGINAL = {
    "phase1": (PHASE, "all Phase 1 realism checks passed", "AssertionError: dichroic heads"),
    "pins": (PIN, "all checks passed", "AssertionError"),
    "lens": (LENS, "all checks passed", "FAIL  green stays put"),
}
SCAN = {"native", "default_pair", "shutdown"} | {
    f"pv{pv}_{tier}_{key}" for pv in (1, 2) for tier in ("live", "full")
    for key in ("scan", "view", "no_double_adaptation")
}
PROBES = {
    "heads_default": {"actual_path", "unshifted_identity", "shifted_response"},
    "heads_optical": {"actual_path", "all_pairs_over_5"},
    "catalog": {"complete_catalog", "lf", "crlf", "changed_content_rejected", "missing_tables_rejected"},
    "lens_spot": {"disabled_exact", "red_moves"},
    "scan_gray": SCAN,
    "scan_chart": SCAN,
}
CASES = (*ORIGINAL, *PROBES)
OPTICAL = {"heads_optical", "lens", "lens_spot"}


def exit_code(rows):
    states = [row["status"] for row in rows]
    if "TIMEOUT" in states:
        return 124
    if [r["id"] for r in rows] != list(CASES) or set(states) - {"PASS", "FAIL"}:
        return 2
    return int("FAIL" in states)


def classify(name, code, text, evidence):
    if name in ORIGINAL:
        _, marker, historical = ORIGINAL[name]
        if code == 0 and marker in text.splitlines() and "FAIL " not in text:
            return "PASS"
        if code == 1 and (historical in text or "AssertionError" in text or "FAIL " in text):
            return "FAIL"
        return "ERROR"
    checks = evidence.get("checks") if isinstance(evidence, dict) else None
    if (isinstance(checks, dict) and checks.keys() == PROBES[name] and evidence.get("id") == name
            and all(isinstance(v, bool) for v in checks.values())):
        ok = all(checks.values())
        if code == int(not ok):
            return "PASS" if ok else "FAIL"
    return "ERROR"


def environment(name, directory):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPK_")}
    env.pop("PYTHONOPTIMIZE", None)
    for key in ("CLEARROLL_SHADER_RELOAD_DIR", "SPEKTRA_MINGW_BIN", "SPEKTRA_TEMP", "SPEKTRA_TEST_RAW"):
        env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    if name in OPTICAL:
        env["SPK_V2_REFERENCE_OPTICAL"] = "1"
    if name.startswith("heads_"):
        env["SPEKTRAFILM_NODE_TIMINGS"] = "1"
    for key in ("APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR", "WEBVIEW2_USER_DATA_FOLDER",
                "TMP", "TEMP", "TMPDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "SPEKTRA_ASSESS_TMP"):
        path = directory / key
        path.mkdir()
        env[key] = str(path)
    return env


def execute(name, args):
    directory = args.output / name
    directory.mkdir()
    log = directory / "combined.log"
    cmd = [sys.executable, "-B", "-X", "utf8", str(HERE / "worker.py"), name,
           str(args.host), str(args.library), str(args.resources)]
    row = {"id": name, "status": "NOT_RUN", "returncode": None, "log": f"{name}/combined.log",
           "reference_optical": name in OPTICAL, "command": cmd}
    required = [args.resources / "minilab/index.json", HERE / "worker.py"]
    if name.startswith("scan_"):
        required.append(args.host)
    elif name not in ("pins", "catalog"):
        required.append(args.library)
    if name in ORIGINAL:
        required.append(TESTS / ORIGINAL[name][0])
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        return {**row, "missing": missing, "log": None}
    start = time.monotonic()
    with log.open("wb") as out, subprocess.Popen(
            cmd, cwd=directory, env=environment(name, directory), stdin=subprocess.PIPE,
            stdout=out, stderr=subprocess.STDOUT) as process:
        try:
            row["returncode"] = process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            row.update(status="TIMEOUT", returncode=process.wait(timeout=10))
        finally:
            row["seconds"] = round(time.monotonic() - start, 3)
    if row["status"] == "TIMEOUT":
        return row
    text = log.read_text(encoding="utf-8", errors="replace")
    data = directory / "evidence.json"
    evidence = json.loads(data.read_text(encoding="utf-8")) if data.is_file() else {}
    row.update(status=classify(name, row["returncode"], text, evidence), evidence=evidence)
    if name in ORIGINAL:
        row["script"] = ORIGINAL[name][0]
        row["failures"] = [line for line in text.splitlines()
                           if "FAIL  " in line or line.startswith("AssertionError")][:12]
    if row["status"] == "ERROR":
        row["tail"] = text[-1200:]
    return row


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        raise ValueError("use a new empty output directory per run")
    files = {"host": args.host, "library": args.library, "index": args.resources / "minilab/index.json"}
    artifacts = {k: {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()
                     if p.is_file() else None} for k, p in files.items()}
    rows = [dict(id=name, status="NOT_RUN", returncode=None) for name in CASES]
    report = {"schema": "imaging-next-b2-v1", "artifacts": artifacts, "checks": rows,
              "timeout_seconds": args.timeout, "python": sys.version.split()[0]}

    def save():
        report["exit_code"] = exit_code(rows)
        temp = args.output / "report.tmp"
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                        encoding="utf-8")
        temp.replace(args.output / "report.json")

    save()
    for index, name in enumerate(CASES):
        try:
            rows[index] = execute(name, args)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            rows[index].update(status="ERROR", reason=str(exc))
        save()
        print(name, rows[index]["status"], flush=True)
    return report["exit_code"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "library", "resources", "output"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--timeout", type=int, default=180, help="seconds per control")
    args = parser.parse_args()
    if args.timeout <= 0 or args.output.is_relative_to(args.resources):
        parser.error("use a positive timeout and keep output outside resources")
    try:
        return run(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
