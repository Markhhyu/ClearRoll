"""Windows, one approved study at a time. No private inputs and no product writes."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import time

from route import LIMIT, MIB, RUNS, load, local, need, prepare, save

HERE = Path(__file__).resolve().parent
TESTS = HERE.parents[2] / "tests/imaging_next"
sys.path[:0] = [str(TESTS / "raw01_monitor"), str(TESTS / "controls/material_cache")]
from guard import attach_private_job, clear_of_known_jobs
from resource_watch import Watch, Stop

BUDGET = 2560
CASE_BYTES = 10 * MIB


def occupied(folder):
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())


@contextmanager
def exclusive(out):
    """This lock protects only the study. A coordinator reserves the device separately."""
    import msvcrt
    lock = local(out.parent / "white-open.lock")
    with lock.open("a+b") as stream:
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def faults(start):
    age = int((time.monotonic() - start + 1) * 1000)
    query = ("*[System[TimeCreated[timediff(@SystemTime) <= " + str(age) + "] and "
             "(Provider[@Name='Display'] or Provider[@Name='nvlddmkm'] or "
             "Provider[@Name='Microsoft-Windows-WHEA-Logger']) and (Level=1 or Level=2 or Level=3)]]")
    found = subprocess.check_output(["wevtutil", "qe", "System", "/c:1", "/q:" + query],
                                    timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
    need(not found.strip(b"\x00\r\n\t "), "system device event")


def idle(watch, seconds, count):
    if not clear_of_known_jobs():
        raise Stop("concurrent job")
    rows = watch.admit(BUDGET, exclusive=True, clear=True)
    while len(rows) < count or rows[-1]["elapsed_s"] < seconds:
        time.sleep(.06)
        rows.append(watch.tick("idle", budget_mib=BUDGET))
    values = [r["vram_used_mib"] for r in rows]
    need(max(values) - min(values) <= 96, "idle span")
    watch.ceiling = min(min(values) + BUDGET, watch.ceiling)
    return {"samples": len(rows), "seconds": rows[-1]["elapsed_s"], "min": min(values),
            "peak": max(values), "ceiling": watch.ceiling}


def child_env(case):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("SPK_", "SPEKTRA", "CLEARROLL_", "VK_", "NVIDIA_"))}
    env.update(WHITE_OPEN_PARENT=str(os.getpid()), SPEKTRAFILM_PIPELINE_CACHE="0",
               SPEKTRAFILM_VULKAN_API="1.2", OMP_NUM_THREADS="4", PYTHONDONTWRITEBYTECODE="1")
    for name in ("TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR",
                 "WEBVIEW2_USER_DATA_FOLDER", "XDG_CACHE_HOME"):
        (case / name).mkdir()
        env[name] = str(case / name)
    return env


def follow(case, watch, history):
    def stage():
        if occupied(case) > CASE_BYTES:
            raise Stop("case output limit")
        for name in ("stdin.bin", "stdout.bin", "stderr.log", "worker.log"):
            item = case / name
            if item.exists() and item.stat().st_size > LIMIT:
                raise Stop("stream limit")
        return "preview"

    command = [sys.executable, "-B", "-c",
               "import sys; from pathlib import Path; from capture import run; "
               "run(Path(sys.argv[1]),sys.argv[2])", str(case.parent), history]
    with (case / "worker.log").open("xb") as out:
        proc = subprocess.Popen(command, cwd=HERE, env=child_env(case), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=out, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            watch.follow(proc, stage, 119)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
    good = 0
    start = watch.clock()
    while watch.clock() - start < 5:
        time.sleep(.1)
        after = watch.tick("drain")
        good = good+1 if after["vram_used_mib"] <= watch.ceiling - BUDGET + 128 else 0
        if good == 2:
            break
    need(good == 2 and watch.clock()-start < 5, "drain")
    watch.ceiling -= BUDGET - 128
    watch.finish()


def campaign(folder, plan):
    start = time.monotonic()
    faults(start)
    rows = {}
    with Watch(folder / "idle.jsonl", "host") as watch:
        admission = idle(watch, 30, 120)
        watch.finish()
    for history in RUNS:
        need(time.monotonic()-start < 1800-130, "batch deadline")
        case = folder / history
        case.mkdir()
        with Watch(case / "samples.jsonl", "host") as watch:
            window = idle(watch, 5, 20)
            need(max(admission["peak"], window["peak"]) -
                 min(admission["min"], window["min"]) <= 96, "baseline drift")
            watch.ceiling = min(watch.ceiling, admission["ceiling"])
            follow(case, watch, history)
        need(clear_of_known_jobs(), "drain occupancy")
        faults(start)
        receipt = load(case / "receipt.json")
        need(receipt["complete"] is True and receipt["exit"] == 0 and
             receipt["history"] == history and receipt["identity"] == plan["identity"] and
             len(receipt["frames"]) == len(history), "incomplete")
        rows[history] = {"window": window, "pid": receipt["pid"], "frames": receipt["frames"]}
        need(occupied(case) <= CASE_BYTES and occupied(folder) < 191*MIB, "output bound")
        print(history, "complete", flush=True)
    need(time.monotonic()-start < 1800, "batch timeout")
    save(folder / "observations.json", {"baseline": admission, "runs": rows,
                                      "real_desktop": False, "cause_isolated": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "front", "back", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    for key in ("exe-sha", "resources-sha", "front-sha", "back-sha"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--capture", action="store_true", help="only in an approved exclusive time slot")
    args = parser.parse_args()
    need(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64 required")
    out = local(args.out)
    need(out.parent.is_dir() and not any((p / ".git").exists() for p in out.parents),
         "isolated output")
    with exclusive(out):
        if args.capture:
            attach_private_job()
        folder, plan = prepare(args)
        used = occupied(folder)
        need(used + len(RUNS)*CASE_BYTES + 4*MIB <= 191*MIB, "insufficient evidence budget")
        save(folder / "allocation.json", {"prepared": used, "per_case": CASE_BYTES,
                                         "total": 191*MIB, "reserved": 4*MIB})
        if args.capture:
            campaign(folder, plan)
        else:
            print("Input identities verified and isolated. No device run.")


if __name__ == "__main__":
    main()
