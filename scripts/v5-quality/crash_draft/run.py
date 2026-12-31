"""One isolated Windows trial. Invoke through the shared device gate."""
import argparse
import csv
import ctypes as c
from ctypes import wintypes as w
from filecmp import cmp
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import time

CASES = ("control", "instant", "before", "after", "ack", "published", "rival", "source", "restore", "newer")
STREAMS = tuple(f"{policy}_{speed}_{stop}" for policy in ("each", "merge")
                for speed in ("normal", "slow") for stop in (0, 100))
REFRESH = tuple(f"refresh_{arm}_{test}" for arm in ("base", "eager")
                for test in ("time", "pixels", "zoom", "cancel"))
DECISIONS = REFRESH + tuple(f"decision_{edit}_{point}" for edit in ("up", "undo", "cancel")
                  for point in ("send", "commit", "reply", "ack", "fail", "next")) + (
                      "decision_up_locked", "decision_run_live", "decision_run_plain")
GESTURES = ("base_move", "temp_move", "base_up", "temp_up", "temp_full", "temp_undo",
            "temp_gap", "temp_rival", "temp_cancel", "temp_escape", "temp_lost", "temp_same", "temp_switch")
SLIDES = tuple(f"slide_{view}_{order}" for view in ("fit", "zoom", "paced") for order in ("ab", "ba"))


def monitor(home, label, limit=160):
    start = time.monotonic()
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    nv = c.WinDLL(os.path.join(os.environ["SystemRoot"], "System32", "nvml.dll"))
    assert nv.nvmlInit_v2() == 0
    dev = c.c_void_p()
    count = c.c_uint()
    assert nv.nvmlDeviceGetCount_v2(c.byref(count)) == 0 and count.value == 1
    assert nv.nvmlDeviceGetHandleByIndex_v2(0, c.byref(dev)) == 0
    timing = (c.c_ulonglong * 3)()

    def cpu():
        assert kernel.GetSystemTimes(c.byref(timing, 0), c.byref(timing, 8), c.byref(timing, 16))
        return timing[0], timing[1] + timing[2]

    last = cpu()
    rows = []
    with (home / ("activity-" + label + ".csv")).open("x", newline="") as stream:
        log = csv.writer(stream)
        log.writerow(["phase", "s", "free", "used", "gpu", "cpu", "temp"])

        def point(phase):
            nonlocal last
            mem = (c.c_ulonglong * 3)()
            util = (c.c_uint * 2)()
            temp = c.c_uint()
            assert nv.nvmlDeviceGetMemoryInfo(dev, mem) == 0
            assert nv.nvmlDeviceGetUtilizationRates(dev, util) == 0
            assert nv.nvmlDeviceGetTemperature(dev, 0, c.byref(temp)) == 0
            t = cpu()
            busy = 100 * (1 - (t[0] - last[0]) / max(t[1] - last[1], 1))
            last = t
            row = [phase, round(time.monotonic() - start, 3), mem[1] // 1048576, mem[2] // 1048576,
                   util[0], round(busy, 2), temp.value]
            log.writerow(row)
            stream.flush()
            rows.append(row)
            if row[1] >= limit or row[2] < 512 or row[6] >= 85:
                raise RuntimeError("safety")

        for _ in range(24):
            time.sleep(.25)
            point("start")
        free = [r[2] for r in rows]
        peak = max(r[4] for r in rows)
        print("preflight", min(free), max(free), peak, flush=True)
        if label.split("-", 1)[1] in STREAMS + SLIDES + GESTURES + DECISIONS and not all(0 <= r[5] < 40 for r in rows):
            raise RuntimeError("CPU busy before timing")
        if min(free) < (5400 if label.startswith("raw") else 4096) or max(free)-min(free) > 128 or peak >= 40:
            raise RuntimeError("busy")
        job = w.HANDLE(kernel.CreateJobObjectW(None, None))
        if not job:
            raise c.WinError(c.get_last_error())
        try:
            # Kill only the dedicated process tree on timeout or controller error.
            limits = c.create_string_buffer(144)
            c.c_uint32.from_buffer(limits, 16).value = 0x2000
            if not kernel.SetInformationJobObject(job, 9, limits, c.sizeof(limits)):
                raise c.WinError(c.get_last_error())
            with (home / "private.log").open("xb") as private:
                proc = sp.Popen(["node", str(home / "controller.cjs"), label],
                                stdin=sp.PIPE, stdout=private, stderr=sp.STDOUT)
                if not kernel.AssignProcessToJobObject(job, w.HANDLE(proc._handle)):
                    proc.terminate()
                    raise c.WinError(c.get_last_error())
                proc.stdin.write(b"go\n")
                proc.stdin.close()
                while proc.poll() is None:
                    point("live")
                    time.sleep(.3)
                for _ in range(20):
                    point("exit")
                    time.sleep(.25)
                acc = c.create_string_buffer(48)
                if not kernel.QueryInformationJobObject(job, 1, acc, c.sizeof(acc), None):
                    raise c.WinError(c.get_last_error())
                active = c.c_uint32.from_buffer(acc, 40).value
                print("exit", proc.returncode, "active", active, "min_free", min(v[2] for v in rows),
                      "recovered", rows[-1][2], flush=True)
                if active or proc.returncode:
                    raise RuntimeError("trial or cleanup failed")
        finally:
            kernel.CloseHandle(job)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("lab", type=Path)
    parser.add_argument("case", choices=CASES + STREAMS + SLIDES + GESTURES + DECISIONS)
    parser.add_argument("seed", type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("--gap", choices=("full","reuse"))
    parser.add_argument("--profile", choices=("debug","release"))
    parser.add_argument("--window", choices=("attached","detached"))
    parser.add_argument("--race", choices=("early","late","retry"))
    parser.add_argument("--drag", choices=("watch","loss","plain","hold"))
    parser.add_argument("--raw-return", choices=("watch","edit","remaining-watch","remaining-edit"))
    parser.add_argument("--switch", choices=tuple(a+"-"+b for a in ("prior","fence")
                                                for b in ("next","fail","back","readback")))
    args = parser.parse_args()
    if os.name != "nt" or c.sizeof(c.c_void_p) != 8 or not __debug__:
        raise RuntimeError("Windows x64 with assertions required")
    lab = args.lab.resolve(strict=True)
    if any((p / ".git").exists() for p in [lab, *lab.parents]):
        raise ValueError("use a separate lab outside checkouts")
    raw = args.image.suffix.lower() == ".arw"
    if args.drag and (args.profile != "release" or args.gap != "full" or args.window
                      or (not raw and not args.race) or (args.drag == "loss" and raw)):
        raise ValueError("drag tracing requires isolated Release full delivery")
    if args.raw_return and (not raw or args.switch not in ("fence-fail","fence-back","fence-readback")):
        raise ValueError("expected a fenced RAW return")
    if args.switch and ((raw and not args.raw_return) or args.case != "temp_switch" or args.profile != "release" or args.gap):
        raise ValueError("switch requires isolated Release temp_switch, RAW also requires --raw-return")
    if args.profile and not (args.gap or args.switch):
        raise ValueError("profile requires --gap")
    if args.window and (args.profile != "release" or args.case != "refresh_eager_time"):
        raise ValueError("window requires the release timing driver")
    if args.race and (raw or args.window or args.profile != "release" or args.gap != "full"):
        raise ValueError("race requires the isolated Release PNG full-transfer driver")
    if args.gap and (not (raw or args.race) or args.case not in ("refresh_eager_time","refresh_eager_pixels")):
        raise ValueError("gap requires the isolated eager refresh driver")
    if (raw and args.case == "source") or (not raw and args.image.suffix.lower() != ".png"):
        raise ValueError("expected approved ARW or synthetic PNG")
    label = ("raw-" if raw else "win-") + args.case
    home = Path(tempfile.mkdtemp(prefix=label + "-", dir=lab))
    print(home.name, flush=True)
    photo = home / ("target.arw" if raw else "reference.png")
    shutil.copyfile(args.image, photo)
    shutil.copyfile(args.seed, home / "seed.json")
    shutil.copyfile(Path(__file__).with_name("controller.cjs"), home / "controller.cjs")
    if args.case in STREAMS + SLIDES + GESTURES + DECISIONS:
        shutil.copyfile(Path(__file__).with_name("stream.cjs"), home / "stream.cjs")
    if args.case in SLIDES + GESTURES + DECISIONS:
        shutil.copyfile(Path(__file__).with_name("slide.cjs"), home / "slide.cjs")
    if args.case in GESTURES:
        shutil.copyfile(Path(__file__).with_name("gesture.cjs"), home / "gesture.cjs")
        if args.switch:
            for name in ("switch.cjs","hold.cjs"):
                shutil.copyfile(Path(__file__).with_name(name),home/name)
            (home/"switch-mode").write_text(args.switch,encoding="ascii")
            (home/"profile").write_text(args.profile,encoding="ascii")
            if args.raw_return:
                from raw_return import install
                install(home,args.raw_return)
    if args.case in REFRESH:
        shutil.copyfile(Path(__file__).with_name("refresh.cjs"), home / "refresh.cjs")
        if args.gap:
            shutil.copyfile(Path(__file__).with_name("gap.cjs"), home / "gap.cjs")
            (home/"gap-mode").write_text(args.gap,encoding="ascii")
            if args.profile:
                (home/"profile").write_text(args.profile,encoding="ascii")
            if args.race:
                (home/"race").write_text(args.race,encoding="ascii")
                shutil.copyfile(Path(__file__).with_name("register.cjs"),home/"register.cjs")
            if args.drag:
                (home/"drag").write_text(args.drag,encoding="ascii")
                shutil.copyfile(Path(__file__).with_name("drag.cjs"),home/"drag.cjs")
                if args.drag in ("plain","hold"):
                    shutil.copyfile(Path(__file__).with_name("hold.cjs"),home/"hold.cjs")
            if args.window:
                (home/"window-mode").write_text(args.window,encoding="ascii")
                for name in ("window.cjs","window_drag.py"):
                    shutil.copyfile(Path(__file__).with_name(name),home/name)
    if args.case in DECISIONS:
        shutil.copyfile(Path(__file__).with_name("decision.cjs"), home / "decision.cjs")
    env = home / "tmp"
    env.mkdir()
    os.environ.update(TEMP=str(env), TMP=str(env))
    try:
        monitor(home, label)
        if args.case in STREAMS + SLIDES + GESTURES + DECISIONS:
            log = (home / "app.log").read_text(encoding="utf8", errors="replace")
            required = 2 if args.case == "temp_rival" else 3
            if log.count('"core":"native-vulkan"') < required:
                raise RuntimeError("missing native opens")
    finally:
        if not cmp(args.image, photo, shallow=False):
            raise RuntimeError("input changed")
    print((home / "steps.jsonl").read_text(encoding="utf8"))


if __name__ == "__main__":
    main()
