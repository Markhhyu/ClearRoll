"""Serial real-window acceptance. No source paths, metadata or pixels in the result."""
import ctypes
import json
from pathlib import Path
import shutil
from time import perf_counter as now
import psutil

from drive import ORDERS, desktop_hz, sensor
from exact_run import binaries
from instant_host import Photo, config, guarded, check
from instant_nav import visit, traces
from stream_canvas import Canvas
from stream_host import elapsed
from summarize import sensor_identity


def schedule(kind, pilot):
    policies = "HPIK" if kind == "drag" else "DBNT"
    # Williams design for the first four blocks, then a reversed pair.
    for b, arms in enumerate(ORDERS):
        if pilot and b:
            break
        for a in arms:
            for j in ("0132", "1203", "2310", "3021", "0213", "3120")[(b+2*"TQR".index(a))%6]:
                yield b, a, policies[int(j)]


def run(cfg, directory, b, a, p, ref, pilot):
    directory.mkdir()
    start = now()
    row = dict(block=b, arm=a, policy=p)
    drag = p in "HPKI"
    photo = "ABCCBA"[b] if drag else "A"
    with Photo(cfg, directory, p) as h, Canvas(cfg, a, directory, h) as c:
        h.acquire(photo)
        first = h.frame()
        saved = now()
        seed = h.snapshot(first["slot"]) if p in "KI" else None
        if drag:
            row["seed_ms"] = elapsed(saved) if seed is not None else 0.
        c.show(first, "start")
        check(c.checks["start"]["expected"] == ref[photo]["start"]["whole"], "starting pixels")
        if drag:
            from instant_drag import gesture
            row.update(photo=photo, gesture=gesture(h, c, ref[photo], directory, seed, pilot))
            del seed
        else:
            row["steps"] = [visit(h, c, k, ref, pilot) for k in ("BC" if b%2 == 0 else "CB")]
        begin = now()
        idle = h.finish()
        check(not idle["hits"] and not idle["joins"] and not h.fallback and not h.held, "unclaimed")
        row["settle"] = elapsed(begin)
        row["peak"] = psutil.Process(h.host.p.pid).memory_info().peak_pagefile/2**20
        check(h.n == h.frames+h.blends and c.seq == h.n-row.get("gesture",{}).get("internal",0),
              "receipt mismatch")
    row.update(total=elapsed(start), drain=elapsed(begin), count=c.seq,
               checks=len(c.checks), maximum=max(cp["maximum"] for cp in c.checks.values()))
    if drag:
        count = h.host.stderr.count("P527 print constants")
        mini = h.host.stderr.count("P527 minilab constants")
        check(count == (h.frames-2 if p != "H" else 0) and mini in (0,count), "reuse coverage")
        manual = h.host.stderr.count("A610 live EV")
        check(manual == h.frames-2, "manual path")
        row.update(reuse=count, minilab=mini, manual=manual)
    else:
        row["trace"] = traces(h, row["steps"])
    return row


def batch(config_path, out, oracle, mode):
    kind, _, option = mode.name.partition("-")
    check(kind in ("drag", "nav") and option in ("", "pilot"), "mode")
    pilot = bool(option)
    cfg = config(config_path)
    ref = json.loads(oracle.read_text())
    out.mkdir()
    check(shutil.disk_usage(out).free > 16*2**30, "space")
    hz = desktop_hz()
    base = sensor_identity(sensor(), gated=True)
    ids = binaries(cfg)
    check(hz == 165, "display")
    report = dict(kind=kind, pilot=pilot, hz=hz, rows=[], loads=[])
    start = now()
    for b, a, p in schedule(kind, pilot):
        if b == len(report["loads"]):
            check(sensor_identity(sensor(), gated=True) == base, "device")
            report["loads"].append(psutil.cpu_percent(.25))
        check(now()-start < 1500 and desktop_hz() == hz, "clock")
        tag = f"{b}-{a}{p}"
        print("run", tag, flush=True)
        row = run(cfg, out/tag, b, a, p, ref, pilot)
        report["rows"].append(row)
        (out/"partial.json").write_text(json.dumps(report))
    check(hz == desktop_hz() and sensor_identity(sensor()) == base and
          ids == binaries(cfg) and config(config_path) == cfg, "setup drift")
    report.update(seconds=now()-start)
    (out/"complete.json").write_text(json.dumps(report,allow_nan=False))
    (out/"local.json").write_text(json.dumps([base,ids]))
    print("PASS", kind, len(report["rows"]), round(report["seconds"]), flush=True)


if __name__ == "__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        guarded(batch)
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
