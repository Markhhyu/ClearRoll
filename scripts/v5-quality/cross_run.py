"""One Windows R-05 campaign. The gate must launch this process directly."""

import argparse
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time

from cell import Stop, check, digest
from cross_cell import PLAN, PRODUCT, QUIET, describe, load, save, signature
from cross_review import monitor, pair, preflight, readings, startup_breach, verify_process, window
from guarded import (BUDGET_MIB, HERE, TOOLS, QualityWatch, alone, attach_private_job,
                     owns_gate, with_memory)
from print_study import SHA
from resource_watch import Stop as GuardStop, sample_gpu
from vram_meter import Accounts, ISNET, Scope, cuda, process_key


class Guard(with_memory(QualityWatch)):
    """Observe CPU for image comparisons only. Retain every resource and timing guard."""

    def __init__(self, path, tag, active, capacity):
        super().__init__(path, "host")
        self.tag = tag
        self.active = active
        self.total = capacity
        self.exit_seen = None

    def _record(self, stage, flags, **fields):
        if not owns_gate(self.active):
            flags.append("ownership")
        if stage == "idle" and "vram_used_mib" in fields:
            if (fields["vram_used_mib"] + BUDGET_MIB + math.ceil(.05 * self.total)
                    >= math.floor(.78 * self.total)):
                flags.append("headroom_rounded")
        if self.exit_seen is None and fields.get("exit_code") is not None:
            self.exit_seen = self.clock()
        if self.exit_seen is not None and self.clock() - self.exit_seen >= 5:
            flags.append("drain_time")
        return super()._record(stage, flags, tag=self.tag, **fields)


class Study(Guard):
    """The existing quality watch owns the clock. PDH follows the same GPU read."""

    def __init__(self, folder, tag, active, total, accounts, desc=None):
        super().__init__(folder / "samples.jsonl", tag, active, total)
        self.scope = Scope(accounts, folder)
        self.read = lambda: self.scope.read(sample_gpu)
        self.desc = desc

    def _record(self, stage, flags, **fields):
        if "vram_used_mib" in fields:
            fields["accounts"] = self.scope.row
            if self.desc is not None:
                fields["binding"] = signature([self.desc, self.scope.accounts.luid,
                                               self.scope.worker, self.scope.target])
        return super()._record(stage, flags, **fields)


def observe(args, tag, previous, capacity):
    path = args.out / (tag + ".jsonl")
    check(alone(args.job, args.active), "occupancy")
    return idle_window(Guard(path, tag, args.active, capacity), path, tag, previous, capacity)


def idle_window(guard, path, tag, previous, capacity):
    with guard as watch:
        first = watch.tick("idle", budget_mib=BUDGET_MIB)["ts_mono_s"]
        while True:
            time.sleep(.4)
            last = watch.clock() - first >= 30
            watch.tick("idle", budget_mib=BUDGET_MIB, complete=last)
            if last:
                break
    return window(readings(path), previous, capacity, tag, observe_cpu=True)


def identity(args):
    files = {"source": digest(args.source), "plain": digest(args.plain), "probe": digest(args.probe),
             "host_smoke": digest(args.product / "engine/tests/host_smoke.py"),
             "cache": digest(args.cache)}
    check(files["plain"] != files["probe"], "same_host")
    for name in ("state/tools/meter.py", "decay/diagnostics/observe.py"):
        files[name] = digest(ISNET / name)
    for key, folder, pattern in (("assets", args.resources, "**/*"), ("capture", HERE, "*.py"),
                                 ("watch", TOOLS / "raw01_monitor", "*.py"),
                                 ("probe_tools", TOOLS / "raw01d_probe", "*.py")):
        for path in folder.glob(pattern):
            if path.is_file():
                files[key + "/" + path.relative_to(folder).as_posix()] = digest(path)
    for name in SHA:
        check(files["assets/" + name] == SHA[name], "material")
    check("assets/io/sRGB.icc" in files and
          all("assets/vulkan/" + name + ".spv" in files
              for name in ("spk_cam16ucs_compress", "spk_minilab_image", "spk_minilab",
                           "spk_view_pack", "spk_cctf_decode_matmul3")), "assets")
    return files


def launch(args, desc, capacity, previous, frozen, idle):
    here = args.out / desc["tag"]
    here.mkdir()
    save(here / "expected.json", frozen)
    marker = here / "stage"
    marker.write_text("startup", encoding="ascii")
    host = args.plain if desc["index"] < 2 else args.probe
    cmd = [sys.executable, "-B", str(HERE / "cross_cell.py"), "--index", str(desc["index"]),
           "--host", str(host)]
    for key in ("product", "out", "source", "resources"):
        cmd.extend(("--" + key, str(getattr(args, key))))

    guarded_process(args, here, desc, capacity, cmd, marker, idle=idle)
    return monitor(here, previous, capacity, desc, observe_cpu=True, luid=args.accounts.luid)


def guarded_process(args, here, desc, capacity, cmd, marker, watch_type=Study, *, idle=None):
    """One full tracked admission, worker and drain. No warning or restart path."""
    scans = []

    def empty():
        clear = alone(args.job, args.active)
        scans.append([time.monotonic(), clear])
        return clear

    time.sleep(3)
    clear = empty()
    with watch_type(here, desc["tag"], args.active, capacity, args.accounts, desc) as watch, \
            (here / "worker.log").open("xb") as log:
        rows = watch.admit(BUDGET_MIB, exclusive=owns_gate(args.active), clear=clear)
        if idle is not None and startup_breach(idle, rows):
            save(here / "scans.json", scans)
            watch._record("idle", ["startup_span"])
        deadline = rows[-1]["ts_mono_s"] + 119
        proc = subprocess.Popen(cmd, env=dict(os.environ, RAW01_STAGE=str(marker)),
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            watch.scope.worker = dict(pid=proc.pid, birth=process_key(proc._handle))
            save(here / "worker.json", watch.scope.worker)
            watch.follow(proc, lambda: marker.read_text(encoding="ascii"), deadline - watch.clock())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
        try:
            watch.drain(empty)
            # Separate the last two process scans with a fresh sample at the final ceiling.
            check(watch.tick("drain")["vram_used_mib"] <= watch.idle_peak + 128, "residual")
            watch.finish(empty)
        finally:
            save(here / "scans.json", scans)


def device():
    info = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,driver_version,uuid", "--format=csv,noheader"],
        stderr=subprocess.DEVNULL, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW).decode().strip()
    check(len(info.splitlines()) == 1 and len(info.split(",")) == 3, "single_device")
    return info


def campaign(args, start):
    card = device()
    _, _, luid = cuda(card)
    args.accounts = Accounts(luid)
    try:
        capture(args, start, card, luid)
    finally:
        args.accounts.close()


def capture(args, start, card, luid):
    owner = load(args.active)
    manifest = dict(batch=secrets.token_hex(12), run=owner["run"], start=start, product=PRODUCT,
                    admission=QUIET, acquired_utc=owner["started"], gate_pid=owner["pid"],
                    files=identity(args), device=card, luid=luid)
    preflight(args.out, manifest)
    save(args.out / "manifest.json", manifest)
    print("manifest frozen", flush=True)
    previous, capacity = start, None
    idle = []
    for n in (1, 2):
        print("idle", n, flush=True)
        tag = f"{manifest['batch']}_idle{n}"
        previous, capacity = observe(args, tag, previous, capacity)
        idle.extend(readings(args.out / (tag + ".jsonl")))
    check(not startup_breach(idle), "idle_span")
    frozen, pids, pairs = {}, set(), []
    for i, (step, side, _) in enumerate(PLAN):
        print(step, side, flush=True)
        check(identity(args) == manifest["files"] and device() == card
              and cuda(card)[2] == luid, "before")
        check(time.monotonic() + 150 < start + 1800, "time_reserve")
        desc = describe(manifest, i)
        previous, capacity = launch(args, desc, capacity, previous, frozen, idle if i == 0 else None)
        check(identity(args) == manifest["files"] and device() == card and cuda(card)[2] == luid
              and load(args.out / "manifest.json") == manifest, "after")
        verify_process(args.out, manifest, i, frozen, pids)
        if i % 2:
            pairs.append(pair(args.out, manifest, i))
            print(step, pairs[-1], flush=True)
            if i == 1 and pairs[0]["changed"] == 0:
                break
    check(alone(args.job, args.active), "end")
    save(args.out / "complete.json", dict(end=time.monotonic(), manifest=signature(manifest),
                                         pairs=pairs, processes=len(pids)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("active", "product", "plain", "probe", "resources", "cache", "source", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    for k, p in vars(args).items():
        check(p.is_absolute(), "absolute")
        setattr(args, k, p.resolve(strict=k != "out"))
    check(owns_gate(args.active), "ownership")
    acquired = datetime.fromisoformat(load(args.active)["started"])
    elapsed = (datetime.now(timezone.utc) - acquired).total_seconds()
    check(0 <= elapsed < 30, "gate_start")
    start = time.monotonic() - elapsed
    check(args.source.suffix.lower() == ".arw" and not any(args.out.is_relative_to(p) for p in
          (HERE.parents[1], args.product, args.resources, args.source.parent, args.plain.parent,
           args.probe.parent, args.cache.parent)), "paths")
    args.out.mkdir()
    args.job = attach_private_job()
    check(shutil.disk_usage(args.out).free > 8 * 1024**3, "disk")
    # The shared gate owns the outer job. Leave at least 15 s for job teardown and lock release.
    timer = threading.Timer(1785 - elapsed, lambda: os._exit(72))
    timer.start()
    try:
        campaign(args, start)
    finally:
        timer.cancel()
        timer.join()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, (Stop, GuardStop)) else type(exc).__name__)
        sys.exit(2)
