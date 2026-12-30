"""Windows quality-only CPU study. One direct measure-gate child, no retries."""
import argparse
import ctypes
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from cell import Stop, check, digest
from cpu_pulse import Meter, ORDER, Pulse, exposure, idle_summary
from cpu_trial import fixture
from cross_cell import PRODUCT, load, readings, save, signature
from cross_run import device
from guarded import (BUDGET_MIB, HERE, TOOLS, QualityWatch, attach_private_job,
                     clear_of_known_jobs, owns_gate, with_memory)
from print_study import SHA
from resource_watch import Stop as GuardStop, sample_gpu


def alone(job, active):
    if not owns_gate(active) or not clear_of_known_jobs():
        return False
    accounting = ctypes.create_string_buffer(48)
    if not ctypes.windll.kernel32.QueryInformationJobObject(job, 1, accounting, 48, None):
        raise OSError("private_job")
    return ctypes.c_uint32.from_buffer(accounting, 40).value == 1


class Quality(with_memory(QualityWatch)):
    """Only this study uses RAW-02B's CPU observational setting."""
    def __init__(self, path, active, total, tag, pulse=None):
        super().__init__(path, "host", read=self.sensor)
        self.total = total
        self.active, self.tag, self.pulse = active, tag, pulse
        self.exit_seen = self.sample_start = self.sample_end = None

    def sensor(self):
        if self.pulse and self.seq == 1:
            self.pulse.fire()
        self.sample_start = self.clock()
        data = sample_gpu()
        self.sample_end = self.clock()
        return data

    def _record(self, stage, flags, **fields):
        if not owns_gate(self.active):
            flags.append("owner")
        if stage == "idle" and self.total and "vram_used_mib" in fields:
            if (fields["vram_used_mib"] + BUDGET_MIB + math.ceil(self.total * .05)
                    >= math.floor(self.total * .78)):
                flags.append("headroom_rounded")
        if self.exit_seen is None and fields.get("exit_code") is not None:
            self.exit_seen = self.clock()
        if self.exit_seen is not None and self.clock() - self.exit_seen >= 5:
            flags.append("drain_time")
        return super()._record(stage, flags, tag=self.tag, sensor_start=self.sample_start,
                               sensor_end=self.sample_end, **fields)


def identity(lab):
    files = {name: digest(lab / name) for name in
             ("bin/clearroll-host.exe", "driver/host_smoke.py", "CMakeCache.txt")}
    files["input"] = digest(lab / "synthetic.dng")
    for folder, pattern, prefix in ((lab / "resources", "**/*", "assets"), (HERE, "*.py", "script"),
                                    (TOOLS / "raw01_monitor", "*.py", "watch"),
                                    (TOOLS / "raw01d_probe", "*.py", "recipe")):
        for p in folder.glob(pattern):
            if p.is_file():
                files[prefix + "/" + p.relative_to(folder).as_posix()] = digest(p)
    files["fixture"] = digest(TOOLS.parent / "wp3i_fixtures.py")
    check(all(files["assets/" + k] == v for k, v in SHA.items()), "stock")
    # The selection contains only public build inputs, never a previous batch's photos.
    check({k: v for k, v in files.items() if k.startswith("assets/") or k in
           ("bin/clearroll-host.exe", "driver/host_smoke.py", "CMakeCache.txt")}
          == load(lab / "runtime.json"), "build")
    return files


def observe(out, active, total, tag):
    with Meter() as meter, Quality(out / (tag + ".jsonl"), active, total, tag) as w:
        start = w.tick("idle", budget_mib=BUDGET_MIB)["ts_mono_s"]
        while True:
            time.sleep(.4)
            last = w.clock() - start >= 30
            w.tick("idle", budget_mib=BUDGET_MIB, complete=last)
            if last:
                break
    save(out / (tag + ".json"), meter.rows)
    stats = idle_summary(readings(out / (tag + ".jsonl")), meter.rows)
    save(out / (tag + "-summary.json"), stats)
    return w.total


def one(lab, active, job, i, manifest):
    out = lab / "batch"
    folder = out / str(i)
    folder.mkdir()
    marker = folder / "stage"
    marker.write_text("startup", encoding="ascii")
    cmd = [sys.executable, "-B", str(HERE / "cpu_trial.py"), str(lab), str(i)]
    pulse = Pulse() if ORDER[i] == "B" else None
    time.sleep(3)

    def empty():
        return alone(job, active)

    check(empty(), "occupancy")
    with (folder / "worker.log").open("xb") as log, Quality(
            folder / "samples.jsonl", active, manifest["capacity"], str(i), pulse) as w:
        with Meter() as meter:
            rows = w.admit(BUDGET_MIB, exclusive=owns_gate(active), clear=True)
            work = pulse.finish() if pulse else []
        admission = dict(meter=meter.rows, work=work)
        if pulse:
            admission["exposure"] = exposure(work, meter.rows,
                                             [rows[0]["sensor_start"], rows[-1]["sensor_end"]])
        save(folder / "admission.json", admission)
        check(time.monotonic() + 130 < manifest["start"] + 585, "reserve")
        deadline = rows[-1]["ts_mono_s"] + 119
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                env=dict(os.environ, RAW01_STAGE=str(marker)))
        try:
            w.follow(proc, lambda: marker.read_text(encoding="ascii"), deadline - w.clock())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
        w.drain(empty)
        w.finish(empty)
        check(w.exit_seen < deadline and w.last - w.exit_seen < 5, "watchdog")
    r = load(folder / "result.json")
    check(r["manifest"] == signature(manifest) and r["index"] == i and r["arm"] == ORDER[i], "batch")
    if i:
        first = load(out / "0/result.json")
        check(all(r[k] == first[k] for k in ("math", "device", "params")), "session")


def campaign(lab, active, start):
    job = attach_private_job()
    check(alone(job, active) and shutil.disk_usage(lab).free > 8 * 1024**3, "occupancy_or_disk")
    out = lab / "batch"
    out.mkdir()
    files, adapter = identity(lab), device()
    time.sleep(3)
    capacity = None
    for n in (1, 2):
        check(alone(job, active), "occupied")
        capacity = observe(out, active, capacity, f"idle{n}")
    manifest = dict(start=start, files=files, order=ORDER, product=PRODUCT, device=adapter,
                    capacity=capacity, run=load(active)["run"])
    save(out / "manifest.json", manifest)
    for i in range(len(ORDER)):
        check(time.monotonic() + 140 < start + 600, "reserve")
        check(files == identity(lab) and adapter == device(), "before")
        one(lab, active, job, i, manifest)
        check(files == identity(lab) and adapter == device(), "after")
    check(alone(job, active), "cleanup")
    save(out / "end.json", dict(end=time.monotonic(), manifest=signature(manifest), clear=True))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lab", type=Path)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--active", type=Path)
    args = p.parse_args()
    lab = args.lab.resolve(strict=True)
    check(not lab.is_relative_to(HERE.parents[1]) and not (lab / "batch").exists()
          and not (lab / ".git").exists(), "isolation")
    if args.prepare:
        fixture(lab / "synthetic.dng")
        save(lab / "baseline.json", identity(lab))
        return
    active = args.active.resolve(strict=True)
    check(owns_gate(active), "gate")
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(load(active)["started"])).total_seconds()
    check(0 <= elapsed < 30, "time")
    start = time.monotonic() - elapsed
    timer = threading.Timer(585 - elapsed, lambda: os._exit(72))
    timer.start()
    try:
        check(identity(lab) == load(lab / "baseline.json"), "freeze")
        campaign(lab, active, start)
    finally:
        timer.cancel()
        timer.join()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, (Stop, GuardStop)) else type(exc).__name__)
        sys.exit(2)
