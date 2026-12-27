"""Supervise each software host in its own Linux process group. No local hardware fallback."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import host_trial as study
import prepare
from child import parent_guard
from route import LIMIT, MIB, digest, load, need, save

TOTAL = 192 * MIB
SINGLE, OUTER, BATCH = 105, 119, 1800
ENV = {
    "OMP_NUM_THREADS": "2",
    "LP_NUM_THREADS": "2",
    "OPENBLAS_NUM_THREADS": "1",
    "SPEKTRAFILM_VULKAN_API": "1.2",
    "SPEKTRAFILM_VULKAN_PIPELINE_CACHE": "0",
    "MESA_SHADER_CACHE_DISABLE": "true",
    "SPEKTRAFILM_VULKAN_STRICT_LIMITS": "1",
}
REQUIRED = {"processes": 20, "warm": 8, "opens": 32, "outlets": 96, "requests": 472}


def guard(mem, disk, rss, total, largest):
    need(mem > 1024 * MIB, "host memory floor")
    need(disk > 2048 * MIB, "disk floor")
    need(rss < 4096 * MIB, "host RSS ceiling")
    need(total <= TOTAL and largest <= LIMIT, "evidence or stream limit")


def sampled(folder, pid=None):
    total = largest = 0
    for file in folder.rglob("*"):
        if file.is_file():
            need(not file.is_symlink(), "link in evidence")
            size = file.stat().st_size
            total += size
            largest = max(largest, size)
    rss = 0
    if pid is not None:
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            rss = kib(Path(f"/proc/{pid}/status"), "VmRSS", 0)
    return {
        "mem": kib(Path("/proc/meminfo"), "MemAvailable", 0),
        "disk": shutil.disk_usage(folder).free,
        "rss": rss,
        "total": total,
        "largest": largest,
    }


def kib(file, field, default):
    for line in file.read_text(encoding="ascii").splitlines():
        if line.startswith(field + ":"):
            parts = line.split()
            need(parts[2] == "kB", "unexpected memory unit")
            return int(parts[1]) * 1024
    return default


def monitor(evidence, scratch, pid, limits):
    sample = sampled(evidence, pid)
    # Include partial host output on the way to the raw evidence directory.
    for path in scratch.iterdir():
        if path.is_file():
            with contextlib.suppress(FileNotFoundError):
                size = path.stat().st_size
                sample["total"] += size
                sample["largest"] = max(sample["largest"], size)
    for k, value in sample.items():
        choose = min if k in ("mem", "disk") else max
        limits[k] = choose(value, limits.get(k, value))
    limits["samples"] = limits.get("samples", 0) + 1
    guard(**sample)


def environment(scratch):
    files = prepare.icd()["path"]
    env = {
        **ENV,
        "VK_DRIVER_FILES": files,
        "VK_ICD_FILENAMES": files,
        "LANG": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
    }
    for key in ("HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "TMPDIR"):
        directory = scratch / key
        directory.mkdir(mode=0o700)
        env[key] = str(directory)
    return env


def check_build(root, record, arm):
    info = record["arms"][arm]
    lab = root / "lab"
    need(
        prepare.icd() == record["driver"]
        and record["head"] == os.environ["RESEARCH_HEAD"]
        and record["run"] == os.environ["GITHUB_RUN_ID"]
        and record["main"] == study.MAIN
        and record["engine"] == prepare.ENGINE
        and info["setup"] == prepare.EXPECTED[arm],
        "unbound build or job",
    )
    binary = lab / arm / "clearroll-host"
    need(not binary.is_symlink() and digest(binary) == info["host"], "binary changed")
    study.check_fixtures(lab)
    return binary


def worker(root, arm, history, parent):
    import resource

    parent_guard(int(parent))
    need(os.getsid(0) == os.getpid(), "isolated worker required")
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT, LIMIT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    need(arm in study.ARMS and history in study.HISTORIES, "unknown trial")
    lab, evidence = root / "lab", root / "evidence"
    case = evidence / arm / history
    build = load(evidence / "build.json")
    binary = check_build(root, build, arm)
    scratch = lab / f"{arm}-{history}"
    scratch.mkdir()
    env = environment(scratch)
    receipt = {
        "history": history,
        "arm": arm,
        "complete": False,
        "limits": {},
        "host": digest(binary),
        "env": ENV,
    }
    monitor(evidence, scratch, None, receipt["limits"])
    started = time.monotonic()
    mine = os.getpid()
    with (case / "stderr.log").open("xb") as err:
        launch = [
            "/usr/bin/python3",
            "-I",
            "-S",
            "-B",
            str(study.HERE / "child.py"),
            str(mine),
            arm,
            receipt["host"],
        ]
        proc = subprocess.Popen(
            launch, cwd=scratch, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err
        )
        receipt["pid"] = proc.pid
        done = threading.Event()

        def observe():
            try:
                while not done.is_set():
                    need(time.monotonic() - started < SINGLE, "inner host time")
                    monitor(evidence, scratch, proc.pid, receipt["limits"])
                    done.wait(0.25)
            except (OSError, ValueError, IndexError) as exc:
                receipt["stopped"] = str(exc)
                proc.kill()

        watcher = threading.Thread(target=observe)
        watcher.start()
        wire = study.rpc.Wire(proc, case)
        try:
            study.exercise(wire, lab, scratch, evidence, arm, history, receipt)
            proc.stdin.close()
            need(proc.wait(timeout=5) == 0 and not proc.stdout.read(1), "exit or trailing data")
            need(not study.rpc.FAULT.search(wire.stderr.read_bytes()), "diagnostic on exit")
            need(receipt["device"]["backend"]["device_name"] == build["device"], "device changed")
            check_build(root, build, arm)
        finally:
            done.set()
            watcher.join()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
            receipt.update(requests=wire.seq, exit=proc.returncode, seconds=time.monotonic() - started)
            receipt["complete"] = (
                sys.exc_info()[0] is None
                and "stopped" not in receipt
                and receipt["seconds"] < SINGLE
                and proc.returncode == 0
            )
            save(case / "receipt.json", receipt)
        need(receipt["complete"], "incomplete worker")


def retain_partial(scratch, case):
    if not scratch.is_dir():
        return
    for file in scratch.iterdir():
        if file.is_symlink() or not file.is_file():
            continue
        if re.fullmatch(r"[012]\.(?:live|view|tiff|tif)", file.name):
            name = file.name
        elif re.fullmatch(r"\.[012]\.tif\.partial-[0-9]+-[0-9]+", file.name):
            name = file.name[1:]
        else:
            continue
        need(not (case / name).exists(), "duplicate partial evidence")
        file.rename(case / name)


def run_case(root, arm, history, deadline):
    evidence = root / "evidence"
    case = evidence / arm / history
    case.mkdir(parents=True)
    available = min(OUTER, deadline - time.monotonic())
    need(available > 0, "batch time")
    guard(**sampled(evidence))
    command = [
        sys.executable,
        "-B",
        str(Path(__file__).resolve()),
        "--worker",
        arm,
        history,
        str(os.getpid()),
    ]
    proc = subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL)
    try:
        need(proc.wait(timeout=available) == 0, "worker failed")
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=3)
        scratch = root / "lab" / f"{arm}-{history}"
        # Retain partial TIFF/RGB files from an interrupted trial, never caches or arbitrary files.
        retain_partial(scratch, case)
    guard(**sampled(evidence))
    result = load(case / "receipt.json")
    need(
        result["complete"] is True and result["history"] == history and result["arm"] == arm,
        "unconfirmed trial",
    )
    return result


def count(summary, result):
    counts = summary["counts"]
    counts["processes"] += 1
    counts["warm"] += int("warm" in result)
    counts["requests"] += result["requests"]
    for i, frame in enumerate(result["frames"]):
        counts["opens"] += 1
        counts["outlets"] += len(frame["comparisons"])
        for outlet, comparison in frame["comparisons"].items():
            if comparison["to_target"]["elements"]:
                summary["different"].append(
                    {
                        "arm": result["arm"],
                        "history": result["history"],
                        "index": i,
                        "outlet": outlet,
                        **comparison["to_target"],
                    }
                )
    summary["completed"].append([result["arm"], result["history"]])


def atomic(path, data):
    temporary = path.parent / ("." + path.name + ".next")
    with temporary.open("xb") as stream:
        stream.write(data)
    temporary.replace(path)


def encoded(value):
    return json.dumps(value, allow_nan=False, indent=2).encode("utf8")


def checkpoint(evidence, summary):
    # A crash leaves the last independently extant partial result on disk.
    atomic(evidence / "summary.json", encoded({**summary, "complete": False}))


def publish(evidence, summary, begin):
    # Between trials only the supervisor writes here. Charge the two final files
    # before committing success, including a conservative allowance for the old summary.
    path = evidence / "summary.json"
    entries = prepare.inventory(evidence)
    summary["seconds"] = time.monotonic() - begin
    body = encoded(summary)
    entries[path.name] = hashlib.sha256(body).hexdigest()
    manifest = encoded(entries)
    bounds = sampled(evidence)
    bounds["total"] += len(body) + len(manifest)
    bounds["largest"] = max(bounds["largest"], len(body), len(manifest))
    guard(**bounds)
    atomic(evidence / "sha256.json", manifest)
    if summary["complete"]:
        need(time.monotonic() - begin < BATCH, "batch time including evidence")
    atomic(path, body)


def main(root):
    begin = time.monotonic()
    evidence = root / "evidence"
    build = load(evidence / "build.json")
    prepare.validate_build(build["arms"])
    save(
        evidence / "plan.json",
        {
            "arms": study.ARMS,
            "histories": study.HISTORIES,
            "required": REQUIRED,
            "limits": [SINGLE, OUTER, BATCH, LIMIT, TOTAL],
            "environment": ENV,
            "build": digest(evidence / "build.json"),
            "outlets": study.rpc.OUTLETS,
        },
    )
    summary = {"complete": False, "counts": dict.fromkeys(REQUIRED, 0), "completed": [], "different": []}
    try:
        for arm in study.ARMS:
            need(
                prepare.inventory(root / "lab/host/engine") == build["arms"][arm]["resources"],
                "resource drift",
            )
            for history in study.HISTORIES:
                summary["current"] = [arm, history]
                checkpoint(evidence, summary)
                print("Starting", arm, history, flush=True)
                result = run_case(root, arm, history, begin + BATCH)
                count(summary, result)
                checkpoint(evidence, summary)
                print("Verified", arm, history, "requests", result["requests"], flush=True)
            need(
                prepare.inventory(root / "lab/host/engine") == build["arms"][arm]["resources"],
                "resource drift",
            )
        need(summary["counts"] == REQUIRED and time.monotonic() - begin < BATCH, "incomplete run")
        guard(**sampled(evidence))
        summary["complete"] = True
    finally:
        publish(evidence, summary, begin)
    print(summary["counts"], "observed differences", len(summary["different"]), flush=True)


if __name__ == "__main__":
    where = prepare.hosted()
    if len(sys.argv) == 5 and sys.argv[1] == "--worker":
        worker(where, *sys.argv[2:])
    else:
        need(len(sys.argv) == 1, "no arguments allowed")
        main(where)
