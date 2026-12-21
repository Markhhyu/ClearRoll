"""Isolated Windows-only capture. Never print private exceptions or copy driver logs."""

import argparse
import contextlib
import ctypes
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import overlap as plan
import subject_desktop as desk
from overlap_probe import host_overlay, overlay
from raw_checks import Reject, check, decode_tiff

gates, freeze = desk.gates, desk.base.freeze
PEN = {"radius": 0.08, "feather": 0.35, "points": [[0.22, 0.28], [0.26, 0.30]]}


def resources(active=False):
    run = {"timeout": 10, "stderr": subprocess.DEVNULL, "creationflags": subprocess.CREATE_NO_WINDOW}
    # No command lines, titles or paths in the transcript.
    names = subprocess.check_output(["tasklist", "/nh", "/fo", "csv"], **run)
    busy = {
        b"clearroll.exe",
        b"clearroll-host.exe",
        b"ninja.exe",
        b"cargo.exe",
        b"ctest.exe",
        b"clearroll-inpaint-worker.exe",
        b"cc1plus.exe",
        b"rustc.exe",
    }
    seen = [line.split(b'"')[1].lower() for line in names.splitlines() if line.startswith(b'"')]
    if active:
        for name in (b"clearroll.exe", b"clearroll-host.exe"):
            check(seen.count(name) == 1, "desktop contention")
            busy.remove(name)
    conflicts = busy.intersection(seen)
    check(
        not conflicts,
        "device busy",
        builds=len(
            conflicts
            - {b"clearroll.exe", b"clearroll-host.exe", b"clearroll-inpaint-worker.exe", b"ctest.exe"}
        ),
        tests=int(b"ctest.exe" in conflicts),
    )
    values = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ],
        **run,
    )
    temp, load, used, total = map(int, values.split(b","))
    check(used / total <= 0.85 and (active or load < 40) and temp < 85, "device admission")
    return [temp, load, used]


def same(history, key, value):
    check(history.setdefault(key, value) == value, "same target")


def calibration(folder, label, profile, history, sample, synthetic, refs):
    row = desk.read(folder / (label + ".json"))
    m = row["meta"]
    _, metrics = desk.receipt(row, label, False, PEN if label == "R0" else None, synthetic, local=True)
    check((m["native"][1] > m["native"][0]) == bool(sample % 2), "orientation")
    frames, _ = desk.images(folder, label, m, profile)
    for i, frame in enumerate(frames):
        same(history, (sample, label, i), hashlib.sha256(frame.tobytes()).digest())
        if label == "S0":
            metrics[str(i)] = gates.signal(frame, refs["B0"][i], subject=not synthetic)
        elif label == "R0":
            metrics[str(i)] = gates.signal(frame, refs["S0"][i], brush=True, zones=True)
        elif label == "reset":
            gates.equal(frame, refs["S0"][i])
    if label in ("B0", "S0"):
        refs[label] = frames
    if m["maskWidth"]:
        mask = np.fromfile(folder / (label + ".mask"), np.uint8).reshape(-1, m["maskWidth"])
        if label == "S0":
            if not synthetic:
                metrics["mask"] = gates.mask_check(mask)
            refs["mask"] = mask
        if label == "R0":
            gates.refinement(refs["mask"], mask, m["layers"][0]["strokes"][0])
    return row["final"], metrics


def step(folder, arm, iteration, strokes, refs, sample, history, log):
    row = desk.read(folder / "step.json")
    check(row["arm"] == arm and row["iteration"] == iteration, "sequence")
    check(log == row["observed"], "extra inference")
    prev, after, records = row["prev"], row["after"], row["records"]
    gates.fresh(prev, after)
    plan.event_pair(records, prev, after)
    for i, record in enumerate(records):
        key = (sample, arm, i, iteration % 2)
        digest = bytes(record["hash"])
        same(history, key, digest)
        check(history.get((sample, arm, i, 1 - iteration % 2)) != digest, "inactive edit")
        same(history, ("size", sample, i), (record["w"], record["h"]))
    zones = None
    if iteration == -1:
        layer = row["layer"]
        check(
            desk.gpu.neutral([layer])
            and layer["kind"] == "subject"
            and layer["exposure"] == -1
            and not layer.get("invert")
            and layer["feather"] == 0.35,
            "layer",
        )
        wanted = [
            s | ({"erase": True} if (j % 2 == 0) == row["erase"] else {}) for j, s in enumerate(strokes)
        ]
        check(layer["strokes"] == wanted, "points")
        pixels = np.fromfile(folder / "step.rgba", np.uint16).reshape(record["h"], record["w"], 4)
        check(hashlib.sha256(pixels).digest() == digest and np.all(pixels[:, :, 3] == 65535), "payload")
        zones = plan.zones(pixels[:, :, :3], refs["S0"][0], arm)
    return records, zones


def ticks(folder, history, events, limit):
    path = folder / "LOCALAPPDATA/ticks"
    lines = path.read_text().splitlines() if path.exists() else []
    offset = history.get("offset", 0)
    history["offset"] = len(lines)
    matches = {}
    for line in lines[offset:]:
        tag, data = line.split(" ", 1)
        pixels = int(data.split()[0])
        us, meta = plan.tick(data, pixels, limit)
        same(history, "device", meta)
        if tag != "0":
            check(tag not in matches, "duplicate query")
            matches[tag] = (pixels, us)
        else:
            history["aux"] += 1
    result = []
    for record in events:
        tag = record["trace"].removeprefix("view-")
        check(tag in matches, "query count", n=len(matches), aux=history["aux"])
        pixels, us = matches.pop(tag)
        check(
            pixels == record["w"] * record["h"],
            "query pixels",
            n=pixels,
            expected=record["w"] * record["h"],
        )
        result.append(us)
    check(not matches, "stray view")
    return result


def drive(opts, tmp, source, sample, history, arms, reps, calibrate, exports):
    folder = tmp / "session"
    folder.mkdir()
    env = desk.prepare(folder, opts, source, None, None)
    config = folder / "config.json"
    initial = ["B0", "S0"] + (["R0", "reset"] if calibrate else [])
    pairs = [(a, plan.template(a)) for a in arms]
    settings = {"arms": pairs, "reps": reps, "calibrate": calibrate, "exports": exports}
    wire = getattr(opts, "wire", None)
    if wire:
        settings["wire"] = wire.settings
        env["CR_WIRE_RESEARCH"] = "1"
    probe = getattr(opts, "attribution", None)
    if probe:
        probe.device = opts.timed
        probe.begin(folder, env)
        settings["attribution"] = True
        settings["lean"] = getattr(opts, "lean", False)
    labels = initial + ["step", *exports]
    if wire and wire.settings.get("controls"):
        labels.append("controls")
    config.write_text(json.dumps(desk.read(config) | {"overlap": settings, "labels": labels}))
    refs = {}
    history["offset"] = 0
    with desk.job(folder, env, 300) as proc:

        def advance(label):
            proc.stdin.write(b"next\n")
            proc.stdin.flush()
            if proc.stdout.readline().strip() != label.encode():
                failure = folder / "failure.json"
                if opts.synthetic and not getattr(opts, "strict", False) and failure.exists():
                    desk.emit(debug=desk.read(failure).get("debug", "")[:90])
                line = desk.read(failure).get("line", 0) if failure.exists() else 0
                fault = desk.read(failure).get("fault", 0) if failure.exists() else 0
                category = desk.read(failure).get("category", 0) if failure.exists() else 0
                raise Reject(
                    "driver " + label,
                    category=category if type(category) is int and 0 < category < 7 else 0,
                    line=line if type(line) is int and 0 < line < 1000 else 0,
                    fault=fault if type(fault) is int and 1 <= fault <= 20 else 0,
                )

        for label in initial:
            advance(label)
            if wire and wire.settings.get("thumb"):
                wire.viewport(desk.read(folder / (label + ".json"))["meta"], sample, opts.synthetic)
            log, metrics = calibration(folder, label, opts.profile, history, sample, opts.synthetic, refs)
            desk.emit(setup=label, metrics=metrics)
            if wire:
                wire.setup(label, metrics, opts.synthetic)
        if opts.timed:
            if probe:
                probe.flush()
            history["offset"] = len((folder / "LOCALAPPDATA/ticks").read_text().splitlines())
        for arm, strokes in pairs:
            rows = []
            full_queries = []
            history["aux"] = 0
            extra = wire.extra(arm) if wire else 0
            for iteration in range(-1, reps + 2 + extra):
                advance("step")
                events, zones = step(folder, arm, iteration, strokes, refs, sample, history, log)
                times = [r["us"] for r in events]
                if getattr(opts, "strict", False):
                    check(all(t is not None for t in times), "stale")
                if probe and opts.timed:
                    probe.flush()
                if opts.timed:
                    prior_aux = history["aux"]
                    gpu = ticks(folder, history, events, 80000 if wire or not reps else 400000)
                    if probe:
                        check(history["aux"] - prior_aux <= 2, "auxiliary dispatches")
                    if wire:
                        check(history["aux"] - prior_aux <= 2, "wire auxiliary dispatches")
                    full_queries.append(gpu[1])
                    check(all(t is None or g <= t for g, t in zip(gpu, times)), "query window")
                    if wire or not reps:
                        check(times[1] < 2000000, "ramp")
                if iteration == -1:
                    if wire:
                        wire.fit(history, sample, opts.synthetic)
                    desk.emit(
                        load=arm,
                        zones=zones,
                        size=[history["size", sample, i] for i in range(2)],
                        **({"device": history["device"]} if opts.timed else {}),
                    )
                device = gpu if opts.timed else []
                rows.append(times + device + (probe.bind(events, device) if probe else []))
                if wire:
                    wire.record(folder, arm, iteration, reps, events)
            desk.emit(
                arm=arm,
                warm=rows[:3],
                rows=rows[3 : 3 + reps],
                **(wire.finish(arm, rows, reps) if wire else {}),
                aux=history["aux"] if opts.timed else None,
                boundary=resources(active=True) if reps or probe else None,
            )
            if arm in exports:
                # T0 export has about seven times as many pixels as Fit.
                check(
                    opts.timed and len(full_queries) == len(rows) and max(full_queries) < 25000,
                    "export safety",
                )
                advance(arm)
                row = desk.read(folder / (arm + ".json"))
                plan.route(row["path"])
                check(row["observed"] == log, "export inference")
                shape = refs["S0"][1].shape
                frame, icc, _ = decode_tiff(folder / (arm + ".tif"), (shape[1], shape[0]))
                check(icc == opts.profile, "profile")
                same(history, (sample, arm, "export"), hashlib.sha256(frame).digest())
                desk.emit(export=arm, zones=plan.zones(frame, refs["S0"][1], arm))
                if opts.timed:
                    if probe:
                        probe.flush()
                    lines = (folder / "LOCALAPPDATA/ticks").read_text().splitlines()
                    durations = []
                    for line in lines[history["offset"] :]:
                        tag, data = line.split(" ", 1)
                        check(tag == "0", "unexpected view")
                        us, meta = plan.tick(data, int(data.split()[0]), 400000)
                        same(history, "device", meta)
                        durations.append(us)
                    check(durations, "missing export query")
                    history["offset"] = len(lines)
        advance("done")
        check(proc.wait(timeout=20) == 0, "driver exit")
        if wire and wire.settings.get("controls"):
            pairs = desk.read(folder / "controls.json")["pairs"]
            check(type(pairs) is int and pairs == 42, "controls")
            desk.emit(controls=pairs)


def capture(opts, schedule=None):
    root = Path(opts.root_file.read_text(encoding="utf-8-sig").strip())
    check(root.is_absolute() and not root.drive.startswith("\\\\"), "local root")
    root = root.resolve(strict=True)
    check(
        root.is_dir() and not opts.scratch.is_relative_to(root) and not root.is_relative_to(opts.scratch),
        "separation",
    )

    def inventory():
        return {
            (p.name, p.stat(follow_symlinks=False).st_size, p.stat(follow_symlinks=False).st_mtime_ns)
            for p in root.iterdir()
        }

    before = inventory()
    groups = desk.candidates(root)
    photos = [next(groups[i]) for i in (0, 1, 0, 1)]
    keys = [freeze.sha(p) for p in photos]
    check(len(set(keys)) == 4, "sample")
    history = {}
    try:
        modes = {"pilot": ["pilot"], "main": ["plain", "ticks"], "integration": ["pilot", "plain"]}
        batches = (
            schedule
            if schedule is not None
            else (
                (m, b)
                for m in modes[opts.mode]
                for b in range(4 if opts.mode == "integration" else plan.BATCHES.get(m, 4))
            )
        )
        for mode, batch in batches:
            with contextlib.ExitStack() as stack:
                sample = batch % 4
                desk.emit(mode=mode, batch=batch, sample=sample, admission=resources())
                opts.timed = mode in ("pilot", "ticks")
                opts.host = opts.timed_host if opts.timed else opts.plain
                if schedule is not None:
                    opts.exe = opts.apps[int(opts.timed)]
                    opts.attribution = stack.enter_context(opts.factory()) if mode != "plain" else None
                arms = plan.order(batch)
                exports = []
                if mode == "pilot":
                    arms = (
                        ["S1"]
                        + [f"{a}{n}" for n in plan.RAMP[1:] for a in "DO"]
                        + [f"L{n}" for n in plan.RAMP]
                    )
                    exports = ["D128", "O128"]
                if schedule is not None:
                    arms = [
                        a for a in arms if a in ("S1", "D128", "O128") or mode == "pilot" and a[0] != "L"
                    ]
                with tempfile.TemporaryDirectory(dir=opts.scratch) as name:
                    tmp = Path(name)
                    source = tmp / "input.arw"
                    shutil.copyfile(photos[sample], source)
                    source.chmod(0o444)
                    check(freeze.sha(source) == keys[sample], "copy")
                    drive(
                        opts,
                        tmp,
                        source,
                        sample,
                        history,
                        arms,
                        0 if mode == "pilot" else 2 if opts.mode in ("integration", "pilot") else plan.REPS,
                        mode == "pilot",
                        exports,
                    )
                    check(freeze.sha(source) == keys[sample], "source")
                check(before == inventory() and freeze.sha(photos[sample]) == keys[sample], "inventory")
                desk.emit(done=batch)
    finally:
        check(before == inventory() and keys == [freeze.sha(p) for p in photos], "original")
        desk.emit(inventory=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bench", "model", "scratch", "root-file"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("mode", choices=("synthetic", "pilot", "main", "integration"))
    opts = parser.parse_args()
    out = opts.bench.resolve(strict=True)
    opts.scratch = opts.scratch.resolve(strict=True)
    check(
        not opts.scratch.is_relative_to(desk.base.ENGINE.parent) and not any(opts.scratch.iterdir()),
        "scratch",
    )
    opts.synthetic = opts.mode == "synthetic"
    opts.gpu_local, opts.paired = True, False
    opts.plain, opts.timed_host = out / "stage", out / "tagged"
    opts.exe = (out / "cargo/debug/clearroll.exe").resolve(strict=True)
    opts.profile = freeze.sha(opts.plain / "engine/io/sRGB.icc")
    identity = desk.read(out / "manifest.json")["identity"]
    check(identity["toolchain"]["CMAKE_BUILD_TYPE"] == "Release", "Release")
    freeze.check_lock(identity, freeze.build_manifest(out / "build"))
    check(
        freeze.sha(opts.plain / "clearroll-host.exe") == freeze.sha(out / "build" / freeze.ARTIFACTS[0]),
        "plain",
    )
    check((opts.timed_host / "probe.cpp").read_text(encoding="utf8") == overlay(), "probe")
    check((opts.timed_host / "main.cpp").read_text(encoding="utf8") == host_overlay(), "host probe")
    binaries = [opts.exe, opts.timed_host / "clearroll-host.exe", opts.plain / "clearroll-host.exe"]
    pins = [freeze.sha(path) for path in binaries]
    for host in (opts.plain, opts.timed_host):
        assets = host / "engine"
        check(
            {p.relative_to(assets).as_posix(): freeze.sha(p) for p in assets.rglob("*") if p.is_file()}
            == identity["resources"],
            "assets",
        )
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, True, "Local\\ClearRoll-Imaging-Next-GPU")
    check(handle and ctypes.get_last_error() != 183, "mutex")
    try:
        if opts.synthetic:
            resources()
            opts.host, opts.timed = opts.timed_host, True
            with tempfile.TemporaryDirectory(dir=opts.scratch) as name:
                tmp = Path(name)
                source = tmp / "fixture.png"
                desk.base.W, desk.base.H = 1440, 1200
                source.write_bytes(desk.base.fixture())
                drive(opts, tmp, source, 0, {}, ["S1", "D4", "O4"], 2, True, ["O4"])
        else:
            capture(opts)
        freeze.check_lock(identity, freeze.build_manifest(out / "build"))
        check(pins == [freeze.sha(path) for path in binaries], "binary drift")
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        check(not any(opts.scratch.iterdir()), "cleanup")
        desk.emit(empty=True)


if __name__ == "__main__":
    try:
        main()
    except Reject as exc:
        desk.emit(stop=str(exc), **exc.numbers)
        sys.exit(2)
    except Exception:  # noqa: BLE001 - suppress all private paths and third-party messages
        tb = sys.exc_info()[2]
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        desk.emit(stop="private error", line=tb.tb_lineno)
        sys.exit(2)
