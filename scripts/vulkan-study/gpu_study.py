"""Offline Windows experiment. Pass eight authorized anonymous copies, never a photo library."""

import argparse
import ctypes
import hashlib
import json
import math
import os
import shutil
import subprocess
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from statistics import median
from threading import Timer
from time import monotonic, sleep

import gpu_timeline
import raw_study as raw
from raw_pairs import (
    CALLS,
    DEVICE,
    GROUPS,
    SCHEDULE,
    Reject,
    check,
    check_gpu,
    delta,
    describe,
    group_interval,
)

BASE = "3b8fc0ab9e08047fb6621e52121fd17aa8484ff8"
ARMS = ("plain", "trace", "counts")
PHASES = (
    "initial",
    "open",
    "warm",
    "hit",
    "set",
    "switch",
    "reset",
    "restore",
    "export",
    "photo_open",
    "photo_first",
)
VIEWS = ("warm", "hit", "switch", "restore", "photo_first")
STAGES = ("film", "print", "pack", "view", "readback")
replay = raw.replay
sha = raw.sha


class PrivateCLI(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid study arguments. See --help.\n")


def markers(data, arm):
    def records(prefix):
        return [
            json.loads(line[len(prefix) :], object_pairs_hook=raw.unique_fields)
            for line in data.splitlines()
            if line.startswith(prefix)
        ]

    counters, events = records(b"CRVK "), records(b"CRGPU ")
    check(len(counters) == int(arm != "A") and bool(events) == (arm == "B"), "wrong capture mode")
    if counters:
        check_gpu(counters[0], "C")  # #336 C is the unmodified 1.2 descriptor route.
    return counters[0] if counters else None, events


def capture_env(folder, arm):
    env = raw.environment(folder, "C")
    if arm == "A":
        del env["CLEARROLL_RESEARCH_ARM"]
        env["SPEKTRAFILM_VULKAN_API"] = "1.2"
    elif arm == "B":
        env["CLEARROLL_GPU_TRACE"] = "1"
    else:
        check(arm == "C", "unknown arm")
    return env


class Host(raw.StudyHost):
    def __init__(self, build, folder, arm, log, audit):
        self.audit, self.arm, self.log = audit, arm, log
        self.resources = build / "engine/resources"
        self.next_id, self.events, self.early, self.stderr = 1, [], {}, []
        self.last = None
        self.timeline = gpu_timeline.Timeline()
        self.log_offset = 0
        self.peak = {}
        self.work, self.traces, self.metrics = {}, {}, {}
        self.p = subprocess.Popen(
            [build / "engine/host/clearroll-host.exe", "--resources", self.resources],
            cwd=folder,
            env=capture_env(folder, arm),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def snapshot(self, phase):
        # Only the memory_report response may emit diagnostic records. The file is
        # synchronous, and the read, validation and all hashing are outside timing.
        self.audit["phase"] = phase
        start = os.fstat(self.log.fileno()).st_size
        mem, _ = self.request("memory_report")
        for key, field in (("rss_mib", "process_peak_rss_bytes"), ("heap_mib", "peak_vram_bytes")):
            self.peak[key] = max(self.peak.get(key, 0), mem[field] / 2**20)
        with open(self.log.name, "rb") as f:
            check(self.log_offset <= start <= 16 << 20, "unexpected log size")
            f.seek(self.log_offset)
            check(
                not any(
                    line.startswith((b"CRVK ", b"CRGPU ", b"CRCLK ", b"CRREAD "))
                    for line in f.read(start - self.log_offset).splitlines()
                ),
                "hot path logging",
            )
            data = f.read(4 << 20)
            self.log_offset = f.tell()
            check(not f.read(1), "oversized snapshot")
        counters, events = markers(data, self.arm)
        clocks = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"CRCLK ")]
        reads = [json.loads(line[7:]) for line in data.splitlines() if line.startswith(b"CRREAD ")]
        check(
            len(clocks) == int(self.arm == "B") and (not reads or self.arm == "B"),
            "unexpected clock sample",
        )
        if self.arm == "B":
            key = {"photo_open": "open", "photo_first": "warm"}.get(phase, phase)
            self.traces[phase] = self.timeline.read(events, counters, self.last, key, clocks[0], reads)
        if counters:
            if self.last:
                check(all(counters[k] == self.last[k] for k in DEVICE), "changed device")
                diff = {k: counters[k] - self.last[k] for k in CALLS}
                check(min(diff.values()) >= 0, "backward counters")
                if phase in (*VIEWS, "export"):
                    check(delta(self.last, counters, "C") == diff, "invalid render work")
                self.work[phase] = diff
            self.last = counters
            self.audit["last_calls"] = {k: counters[k] for k in CALLS}


@contextmanager
def process(build, folder, arm, deadline, audit, factory=Host):
    with (folder / "host.log").open("xb") as log:
        seconds = min(raw.TIMEOUT, deadline - monotonic())
        check(seconds > 0, "batch timeout")
        host = factory(build, folder, arm, log, audit)

        def expire():
            audit["timeout"] = True
            host.p.kill()

        timer = Timer(seconds, expire)
        job = None
        try:
            timer.start()
            job = raw.protect(host.p)
            yield host
            host.request("shutdown")
            check(host.p.wait(timeout=15) == 0, "bad shutdown")
            if hasattr(host, "finish"):
                host.finish()
            from ctypes import wintypes as w

            times = [ctypes.c_ulonglong() for _ in range(4)]
            check(
                ctypes.windll.kernel32.GetProcessTimes(
                    w.HANDLE(host.p._handle), *(ctypes.byref(t) for t in times)
                ),
                "CPU timing failed",
            )
            host.metrics["cpu_ms"] = (times[2].value + times[3].value) / 10000
        finally:
            timer.cancel()
            timer.join()
            try:
                try:
                    host.p.wait(timeout=1 if factory is Host else 5)
                except subprocess.TimeoutExpired:
                    audit["forced"] = True
                    host.p.kill()
                    host.p.wait(timeout=15)
                audit["exit_code"] = host.p.returncode
            finally:
                if job:
                    ctypes.windll.kernel32.CloseHandle(job)
                host.p.stdin.close()
                host.p.stdout.close()
        check(not audit.get("timeout"), "host timeout")


def verify_frame(frame, pixels, phase, generation, size):
    check(
        type(frame["generation"]) is int
        and frame["generation"] == generation
        and frame["trace_id"] == phase,
        "stale frame",
    )
    dims = replay.validate_preview(frame, pixels, phase == "hit", size)
    return dims, hashlib.sha256(pixels).digest()


def exercise(host, photos, *, export=True, fresh=False, same=False):
    check(len(photos) == (1 if fresh else 2), "wrong input count")
    check(not same if fresh else (photos[0] == photos[1]) == same, "wrong photo path")
    times = host.metrics
    hello, _ = host.request("hello")
    backend, capabilities = hello["backend"], hello["capabilities"]["backend"]
    check(
        backend["available"] is True
        and backend["api"] == "vulkan"
        and backend["render_core"] == "native-vulkan"
        and backend["device_name"] == raw.GPU
        and backend["math_mode"].startswith("Vulkan probe passed")
        and capabilities["working_precision"] == "float32"
        and capabilities["vulkan_api_version"] == "1.2"
        and Path(hello["resources_dir"]).resolve() == host.resources,
        "wrong host",
    )
    host.snapshot("initial")

    def open_photo(path, label):
        probe, _ = host.request("probe", {"path": str(path)})
        size = probe["width"], probe["height"]
        check(probe["kind"] == "raw" and min(size) > 0 and max(size) >= 1200, "expected full RAW")
        opened, _ = host.request(
            "open", {"path": str(path), "params": replay.RECIPE, "process_version": 2}, times, label
        )
        check(
            opened["kind"] == "raw"
            and (opened["width"], opened["height"]) == size
            and opened["process_version"] == 2
            and opened["full_resolution"] is True,
            "decode mismatch",
        )
        host.snapshot(label)
        return {"session": opened["session"]}, size

    def params(film):
        reply, _ = host.request("get_params", session)
        effective = reply["params"]
        check(
            all(effective[k] == v for k, v in dict(replay.RECIPE, film_stock=film).items()), "wrong recipe"
        )
        return effective

    def view(label, film, generation):
        params(film)
        args = dict(raw.VIEW, **session, generation=generation, trace_id=label)
        frame, pixels = host.request("render_view", args, times, label)
        host.snapshot(label)
        result = verify_frame(frame, pixels, label, generation, size)
        if label == "switch":
            times["render"] = frame["timings_ms"]["render"]
            times.update({k: frame["trace_stages_ms"][k] for k in STAGES})
        return result

    def change(film, label):
        host.request("set_params", dict(session, delta={"film_stock": film}), times, label)
        host.snapshot(label)

    session, size = open_photo(photos[0], "open")
    first = view("warm", replay.FILM, 1)
    check(view("hit", replay.FILM, 2) == first, "cached frame changed")
    change(replay.ALTERNATE, "set")
    switched = view("switch", replay.ALTERNATE, 3)
    check(switched[0] == first[0] and switched[1] != first[1], "unchanged switch")
    change(replay.FILM, "reset")
    check(view("restore", replay.FILM, 4) == first, "restore changed pixels")
    rgb, profile = None, None
    if export:
        rgb, profile = export_photo(host, photos[0], session, params(replay.FILM), size)
    host.request("close", session)
    other = None
    if not fresh:
        session, size = open_photo(photos[1], "photo_open")
        other = view("photo_first", replay.FILM, 5)
        check((other == first) == same, "wrong photograph")
        host.request("close", session)
    times.update(host.peak)
    return (first, switched, rgb, profile), other, backend["math_mode"]


def export_photo(host, photo, session, effective, size):
    times = host.metrics
    target = photo.with_suffix(".tif")
    saved, payload = host.request(
        "export_frame",
        dict(
            session,
            path=str(target),
            params=effective,
            process_version=2,
            format="tiff16",
            color_space="sRGB",
            source_path=str(photo),
            long_edge=0,
        ),
        times,
        "export",
    )
    host.snapshot("export")
    check(
        not payload
        and saved["print_cached"] is True
        and (saved["width"], saved["height"]) == size
        and saved["color_space"] == "sRGB"
        and saved["bytes"] == target.stat().st_size,
        "invalid export",
    )
    rgb, profile = replay.rgb_digest(target, *size)
    check(profile == sha(host.resources / "io/sRGB.icc"), "wrong ICC")
    times["encode_write"] = saved["timings_ms"]["encode_write"]
    return rgb, profile


METRICS = (*PHASES[1:], *STAGES, "render", "encode_write", "rss_mib", "heap_mib", "cpu_ms")


def compare_work(known, row):
    arm, work, counters = row["arm"], row["work"], row["counters"]
    if arm == "A":
        check(not work and counters is None, "instrumented baseline")
        return
    check_gpu(counters, "C")
    check(tuple(work) == PHASES[1:], "missing phase")
    for phase, calls in work.items():
        check(
            set(calls) == set(CALLS) and all(type(n) is int and n >= 0 for n in calls.values()),
            "invalid work",
        )
        n = calls["dispatches"]
        check(
            calls["allocs"] == calls["updates"] == calls["binds"] == n and calls["pushes"] == 0,
            "wrong descriptor route",
        )
        if phase in (*VIEWS, "export"):
            check(n > 0 and calls["submits"] > 0, "empty phase")
    check(work["hit"]["dispatches"] < work["switch"]["dispatches"], "missing film work")
    fields = (*CALLS, "layouts", "max_bindings", "resets")
    signature = (work, tuple(counters[k] for k in fields))
    check(known.setdefault(row["group"], signature) == signature, "work mismatch")


def paired(rows, key):
    by_pair = {(r["group"], r["order"], r["arm"]): Fraction(r["metrics"][key]) for r in rows}
    changes = {}
    for i in GROUPS:
        for order in ("AB", "BA"):
            a, b = (by_pair[i, order, arm] for arm in "AB")
            changes[i, order] = (b - a, 100 * (b - a) / a)
    result = {}
    for k, unit in enumerate(("ms", "pct")):
        grouped = [median(changes[i, o][k] for o in ("AB", "BA")) for i in GROUPS]
        result[unit] = {
            "equal_group_median": median(grouped),
            "worst_group": max(grouped),
            "orders": {o: describe([changes[i, o][k] for i in GROUPS]) for o in ("AB", "BA")},
            "pairs": describe([v[k] for v in changes.values()]),
        }
        if unit == "pct":
            result[unit]["interval"] = group_interval(grouped)
    return result


def summarize(rows):
    check([(r["group"], r["order"], r["arm"]) for r in rows] == SCHEDULE, "incomplete or reordered")
    known = {}
    device = None
    for r in rows:
        check(type(r["group"]) is int and r["matched"] is True and r["exit_code"] == 0, "unverified run")
        check(
            set(r["metrics"]) == set(METRICS)
            and all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in r["metrics"].values()),
            "invalid timing",
        )
        compare_work(known, r)
        if r["arm"] != "A":
            current = tuple(r["counters"][k] for k in DEVICE)
            if device is None:
                device = current
            check(current == device, "device drift")
    report = {}
    for arm in "ABC":
        runs = [r for r in rows if r["arm"] == arm]
        report[arm] = {
            "processes": len(runs),
            "metrics": {k: describe([r["metrics"][k] for r in runs]) for k in METRICS},
        }
        if arm != "A":
            report[arm]["calls"] = {
                phase: {
                    k: sum((r["counters"] if phase == "total" else r["work"][phase])[k] for r in runs)
                    for k in CALLS
                }
                for phase in ("total", *PHASES[1:])
            }
    report["preflight"] = {
        k: describe([r["state"][k] for r in rows]) for k in ("busy_pct", "temp_c", "free_mib")
    }
    report["overhead"] = {
        k: paired(rows, k) for k in ("switch", "render", "export", "hit", "warm", "photo_first")
    }
    return report


def paths(args):
    check(
        all(not p.is_symlink() and not p.is_junction() for p in (args.out, *args.out.absolute().parents)),
        "redirected output",
    )
    builds = {
        k: p.resolve(strict=True) for k, p in zip("ABC", (getattr(args, n) for n in ARMS), strict=True)
    }
    copies = args.copies.resolve(strict=True)
    out = args.out.resolve()
    check(not args.out.exists() and not args.out.is_symlink() and not args.out.is_junction(), "used output")
    dirs = [raw.ROOT, copies, out, *builds.values()]
    for i, p in enumerate(dirs):
        for other in dirs[:i]:
            check(not p.is_relative_to(other) and not other.is_relative_to(p), "overlapping paths")
    files = sorted(p for p in copies.iterdir() if p.suffix.upper() == ".ARW")
    check(
        len(files) == 8 and all(p.is_file() and p.resolve() == p and not p.is_symlink() for p in files),
        "expected eight private copies",
    )
    return builds, files, out


@contextmanager
def scratch(out):
    # Remove the second input before raw.scratch retries any locked cache files.
    with raw.scratch(out) as folder:
        try:
            yield folder
        finally:
            for attempt in range(11):
                check(
                    folder.resolve() == folder
                    and not folder.is_symlink()
                    and not folder.is_junction()
                    and folder.parent == out,
                    "scratch directory changed",
                )
                try:
                    (folder / "other.arw").unlink(missing_ok=True)
                    break
                except PermissionError:
                    if attempt == 10:
                        raise
                    sleep(0.25)


def identity(builds):
    frozen = {k: raw.identity(b) for k, b in builds.items()}
    check(len({f["assets_sha256"] for f in frozen.values()}) == 1, "different assets")
    check(len({f["host_sha256"] for f in frozen.values()}) == 3, "duplicate host")
    return {
        "builds": frozen,
        "diagnostics": {p.name: sha(p) for p in raw.HERE.glob("gpu_*") if p.is_file()},
    }


def run(args):
    builds, files, out = paths(args)
    out.mkdir()
    deadline = monotonic() + 45 * 60
    rows, refs, frames, known = [], {}, {}, {}
    traces = []
    audit = {"phase": "freeze"}
    try:
        hashes = [sha(p) for p in files]
        check(len(set(hashes)) == 8, "duplicate RAW")
        frozen = identity(builds)
        raw.save(
            out / "plan.json",
            {
                "base": BASE,
                "schedule": SCHEDULE,
                "arms": dict(zip("ABC", ARMS, strict=True)),
                "recipe": replay.RECIPE,
                "alternate": replay.ALTERNATE,
                "pv": 2,
                "view": raw.VIEW,
                "gpu": raw.GPU,
                "phases": PHASES,
                "timeout_s": raw.TIMEOUT,
                "batch_s": 2700,
                **frozen,
            },
        )
        for group, order, arm in SCHEDULE:
            build = builds[arm]
            audit = {"phase": "preflight", "arm": arm, "exit_code": None}
            state = raw.preflight(out, deadline)
            check(raw.binary(build) == frozen["builds"][arm]["host_sha256"], "host changed")
            with scratch(out) as folder:
                audit["phase"] = "copy"
                photos = [folder / "frame.arw", folder / "other.arw"]
                indices = (group - 1, group % 8)
                for photo, i in zip(photos, indices, strict=True):
                    shutil.copyfile(files[i], photo)
                    check(sha(photo) == hashes[i], "copy changed")
                audit["phase"] = "launch"
                with process(build, folder, arm, deadline, audit) as host:
                    result, other, math_mode = exercise(host, photos)
                audit["phase"] = "compare"
                for photo, i in zip(photos, indices, strict=True):
                    check(sha(photo) == sha(files[i]) == hashes[i], "input drift")
                check(refs.setdefault(group, result) == result, "pixel mismatch")
                for i, value in zip(indices, (result[0], other), strict=True):
                    check(frames.setdefault(i, value) == value, "different photo pixels")
                if not rows:
                    expected_math = math_mode
                check(expected_math == math_mode, "math mode changed")
                row = {
                    "group": group,
                    "order": order,
                    "arm": arm,
                    "state": state,
                    "exit_code": audit["exit_code"],
                    "metrics": host.metrics,
                    "work": host.work,
                    "counters": host.last,
                    "matched": True,
                }
                compare_work(known, row)
                if arm == "B":
                    check(tuple(host.traces) == PHASES, "missing GPU phase")
                    traces.append(host.traces)
                    raw.save(out / f"trace-{len(rows) + 1:02}.json", host.traces)
                raw.save(out / f"run-{len(rows) + 1:02}.json", row)
                rows.append(row)
            if len(rows) % 8 == 0:
                print(f"Completed {len(rows)} processes", flush=True)
        audit = {"phase": "summarize"}
        check(identity(builds) == frozen and hashes == [sha(p) for p in files], "identity drift")
        report = summarize(rows)
        report["timeline"] = gpu_timeline.report(traces)
        check(report["timeline"]["capability"]["supported"], "required compute timestamps unavailable")
        check(monotonic() < deadline, "batch timeout")
        raw.save(
            out / "report.json",
            {
                "status": "measured",
                "diagnostic_only": True,
                "product_eligible": False,
                "plan_sha256": sha(out / "plan.json"),
                "processes": len(rows),
                **report,
            },
        )
    except BaseException as error:
        reason = str(error) if isinstance(error, (Reject, replay.ReplayError)) else type(error).__name__
        if audit.get("exit_code") == 3:
            reason = "device lost"
        elif audit.get("timeout"):
            reason = "host timeout"
        raw.save(
            out / "failure.json", {"status": "failed", "completed": len(rows), "reason": reason, **audit}
        )
        raise


if __name__ == "__main__":
    parser = PrivateCLI(description=__doc__)
    for arg in (*ARMS, "copies", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    try:
        run(parser.parse_args())
    except Exception:  # noqa: BLE001 - never echo an input path or a host diagnostic
        raise SystemExit("GPU study failed. Inspect the local failure record.") from None
