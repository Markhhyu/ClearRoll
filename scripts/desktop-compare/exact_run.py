"""K916. One GPU, one window, one fresh host per condition. No prefetch."""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import shutil
from time import perf_counter as now

import psutil
from drive import ORDERS, sensor, desktop_hz
from exact_host import Exact, START, POST, CROP, check, elapsed
from exact_nav import switch
from motion_probe import cfg_from, sample, count_path
from motion_run import binary_ids, POLICIES
from stream_canvas import Canvas


def schedule(kind):
    for block, arms in enumerate(ORDERS):
        for arm in arms:
            j = (block + 2*"TQR".index(arm)) % 6
            if kind == "nav":
                order = POLICIES[j].translate(str.maketrans("CHL", "EDB"))
            else:
                order = ("HLKX", "LXHK", "XKLH", "KHXL", "HXKL", "LKXH")[j]
            for policy in order:
                yield block, arm, policy


def run(cfg, folder, block, arm, policy, ref, diagnostic):
    folder.mkdir()
    start = now()
    row = dict(block=block, arm=arm, policy=policy)
    with Exact(cfg, folder, policy) as h, Canvas(cfg, arm, folder, h) as c:
        row["ready"] = elapsed(start)
        h.acquire("A", START)
        first = h.view(POST, CROP)
        c.show(first, "start")
        check(c.checks["start"]["expected"] == ref["start"]["whole"], "A initial view")
        if policy in "EDB":
            h.drain()
            task = now()
            row["steps"] = [switch(h, c, photo, policy == "B", ref, diagnostic)
                            for photo in ("BC" if block % 2 == 0 else "CB")]
            row["pair"] = elapsed(task)
        else:
            from exact_drag import gesture
            row["gesture"] = gesture(h, c, ref, folder, diagnostic)
        ending = now()
        idle = h.finish()
        check(not idle["hits"] and not idle["joins"] and not h.fallback, "unexpected hit")
        row["drain"] = elapsed(ending)
        row["peak"] = psutil.Process(h.host.p.pid).memory_info().peak_pagefile / 2**20
        check(c.seq + row.get("gesture", {}).get("anchors", 0) == h.frames+h.blends, "delivery count")
        for k, cp in c.checks.items():
            check(cp["expected"] == ref[k]["whole"], "GPU source " + k)
    lazy = sum("K916 lazy meter" in line for line in h.host.stderr)
    transient = sum("K916 transient" in line for line in h.host.stderr)
    check((lazy > 0) == (policy in "DB") and (transient > 0) == (policy == "X"),
          ("host path", policy, lazy, transient))
    row.update(total=elapsed(start), close=elapsed(ending), sent=c.seq, backend=c.backend,
               trace=dict(lazy=lazy, transient=transient, fast=count_path(h)),
               checks={k: v["maximum"] for k, v in c.checks.items()}, idle=idle)
    return row


def binaries(cfg):
    return dict(binary_ids(cfg), mix=hashlib.sha256(Path(cfg["mix"]).read_bytes()).hexdigest())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("config", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("kind", choices=("nav", "drag"))
    p.add_argument("oracle", type=Path)
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    out = args.out.resolve()
    out.mkdir()
    check(shutil.disk_usage(out).free > 14*2**30, "space budget")
    cfg = cfg_from(args.config)
    ref = json.loads(args.oracle.read_text())
    if args.kind == "nav":
        ref["start"] = ref["auto"][0]
    elif not args.pilot:
        from exact_host import acceptable
        check(acceptable(ref["calibration"][str(ref["n"])]), "no qualified anchor grid")
    hz = desktop_hz()
    check(hz > 1, "no display")
    report = dict(kind=args.kind, pilot=args.pilot, binary=binaries(cfg), hz=hz, rows=[],
                  before=sensor(), loads=[])
    start = now()
    for block, arm, policy in schedule(args.kind):
        if args.pilot and block:
            break
        if block == len(report["loads"]):
            gpu = sensor()
            readings = gpu.split(", ")
            check(float(readings[3]) < 80 and float(readings[4]) < .84*float(readings[5]), "GPU budget")
            report["loads"].append([block, gpu, psutil.cpu_percent(.25)])
        check(now()-start < 1500 and desktop_hz() == hz, "mode or deadline")
        tag = f"{block}-{arm}{policy}"
        row = run(cfg, out/tag, block, arm, policy, ref, args.pilot)
        report["rows"].append(row)
        (out/"partial.json").write_text(json.dumps(report))
        if args.kind == "nav":
            msg = [(r["photo"], round(r["first"]), round(r["live"])) for r in row["steps"]]
        else:
            g = row["gesture"]
            msg = [len(g["frames"]), round(g["feedback"]), round(g["release"]), round(g["prep"])]
        print(tag, msg, round(row["total"]), flush=True)
    check(cfg_from(args.config) == cfg and report["binary"] == binaries(cfg)
          and desktop_hz() == hz and now()-start < 1500, "end verification")
    report.update(after=sensor(), seconds=now()-start)
    (out/"complete.json").write_text(json.dumps(report))
    print("PASS", len(report["rows"]), report["seconds"])


if __name__ == "__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        main()
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
