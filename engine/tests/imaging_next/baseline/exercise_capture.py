"""Offline owner only. Production desktop interaction and long-run instrumentation."""

import argparse
import ctypes as c
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import exercise_system as system
import overlap
import overlap_capture as capture
import subject_desktop as desk
import thumb_build as build
import wire_capture
from raw_checks import Reject, check

HERE = Path(__file__).resolve().parent


def numeric(value):
    if type(value) in (bool, int, float) or value is None:
        return value
    if type(value) is list:
        return [numeric(x) for x in value]
    if type(value) is dict and all(
        k.isascii() and k.replace("_", "").isalnum() and len(k) < 36 for k in value
    ):
        return {k: numeric(v) for k, v in value.items()}
    raise Reject("unexpected data")


def emit(**fields):
    print(json.dumps(fields, allow_nan=False, separators=(",", ":")), flush=True)


def drive(opts, tmp, files):
    folder = tmp / "run"
    folder.mkdir()
    env = desk.prepare(folder, opts, files[0], None, None)
    config = folder / "config.json"
    config.write_text(
        json.dumps(
            desk.read(config)
            | {
                "files": list(map(str, files)),
                "arms": {key: overlap.template(key) for key in ("S1", "D128", "O128")},
                "soak": opts.phase in ("soak", "sync"),
                "sync": opts.phase == "sync",
            }
        ),
        encoding="utf8",
    )
    monitor = sampler = None
    stop = threading.Event()
    errors = []
    lock = threading.Lock()
    start = time.monotonic()

    def sample():
        while not stop.wait(1.65):
            try:
                with lock:
                    data = monitor.sample()
                    emit(sample=data)
            except Exception as exc:  # noqa: BLE001 - surface sampling failures at the next barrier
                errors.append(exc)
                if not stop.is_set():
                    # End the blocked local driver immediately. Exiting the
                    # enclosing Win32 job also terminates its descendants.
                    proc.kill()
                return

    with desk.job(folder, env, 5400 if opts.phase in ("soak", "sync") else 600) as proc:
        stage = points = 0
        try:
            while True:
                proc.stdin.write(b"next\n")
                proc.stdin.flush()
                key = proc.stdout.readline().strip()
                if errors:
                    raise errors[0]
                if key == b"done":
                    check(stage == 3 and proc.wait(timeout=20) == 0, "driver exit")
                    break
                check(
                    key
                    in (b"pointer", b"start", b"point", b"cycle", b"end", b"failure"),
                    "driver",
                )
                event = desk.read(folder / "event.json")
                data = numeric(event["data"])
                if key == b"failure":
                    raise Reject("exercise", **data)
                if key == b"start":
                    check(stage == 0, "start")
                    monitor = system.Monitor(event["pid"])
                    emit(initial=monitor.sample(True))
                    sampler = threading.Thread(target=sample, daemon=True)
                    sampler.start()
                    stage = 1
                    continue
                check(monitor and event["pid"] == monitor.app, "owner")
                if key == b"pointer":
                    system.pointer(dict(data, pid=monitor.app))
                elif key == b"cycle":
                    check(stage == 1, "cycle")
                    emit(calibration=data)
                    stage = 2
                elif key == b"point":
                    check(stage == 2, "checkpoint")
                    with lock:
                        emit(point=data | monitor.sample(True))
                    points += 1
                elif key == b"end":
                    check(
                        stage == 2
                        and points == (13 if opts.phase in ("soak", "sync") else 2),
                        "end",
                    )
                    stop.set()
                    sampler.join(10)
                    if errors:
                        raise errors[0]
                    check(not sampler.is_alive(), "monitor")
                    emit(end=data)
                    stage = 3
        finally:
            stop.set()
            if sampler:
                sampler.join(10)
            if errors:
                # A stopped sampler may have closed the driver's stdin first.
                raise errors[0]
    # Job handle was closed by desk.job. Check all previously observed children.
    check(not any(system.tree(pid) for pid in monitor.seen), "orphan")
    emit(finished=round(time.monotonic() - start, 3), exit_code=0, orphan_processes=0)


def collect(opts, out):
    capture.resources()
    pinned = wire_capture.prepare(out, build, True)
    for filename in ("exercise_driver.mjs", "exercise_page.mjs"):
        source = HERE / filename
        dst = desk.DRIVER.with_name(filename)
        shutil.copyfile(source, dst)
        check(build.sha(source) == build.sha(dst), "observer")
    desk.DRIVER = desk.DRIVER.with_name("exercise_driver.mjs")
    opts.model = out / "public-model"
    opts.exe = out / "cargo/debug/clearroll.exe"
    opts.host = out / "stage"
    opts.gpu_local = True
    opts.paired = False
    if opts.phase in ("control", "dry"):
        import navigation_capture

        navigation_capture.run(opts, out)
    else:
        sources(opts, out, drive)
    check(pinned == wire_capture.verify(out, build, "pipe-pins.json"), "binaries")


def sources(opts, out, visitor):
    opts.synthetic = opts.phase in ("synthetic", "dry")
    if not opts.synthetic:
        raw = Path(opts.root_file.read_text(encoding="utf-8-sig").strip())
        check(raw.is_absolute() and not raw.drive.startswith("\\\\"), "local")
        root = raw.resolve(strict=True)
        check(
            root.is_dir()
            and not root.is_relative_to(out)
            and not out.is_relative_to(root),
            "roots",
        )

        def inventory():
            return {
                (f.name, s.st_size, s.st_mtime_ns)
                for f in root.iterdir()
                for s in [f.stat(follow_symlinks=False)]
            }

        prior = inventory()
        groups = desk.candidates(root)
        selected = [next(groups[i]) for i in (0, 1, 0, 1)]
        hashes = list(map(build.sha, selected))
        check(len(set(hashes)) == 4, "sources")
        if hasattr(opts, "fixed"):
            check(opts.fixed == hashes, "four sources drift")
        opts.fixed = hashes
    try:
        with tempfile.TemporaryDirectory(dir=opts.scratch) as dirname:
            tmp = Path(dirname)
            images = tmp / "inputs"
            images.mkdir()
            # The catalog includes repeat copies of these same four sources.
            # Never create a hardlink or symlink to an original.
            ext = ".png" if opts.synthetic else ".arw"
            files = [images / f"frame{i:03}{ext}" for i in range(48)]
            for i, path in enumerate(files):
                if i >= 4:
                    shutil.copyfile(files[i % 4], path)
                elif opts.synthetic:
                    desk.base.W, desk.base.H = (1200, 1440) if i % 2 else (1440, 1200)
                    path.write_bytes(desk.base.fixture())
                else:
                    shutil.copyfile(selected[i], path)
                    check(build.sha(path) == hashes[i], "source copy")
                path.chmod(0o444)
            visitor(opts, tmp, files)
            if not opts.synthetic:
                check(list(map(build.sha, files[:4])) == hashes, "input drift")

    finally:
        if not opts.synthetic:
            check(
                prior == inventory() and list(map(build.sha, selected)) == hashes,
                "inventory",
            )
            emit(inventory=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "phase", choices=["synthetic", "pilot", "soak", "sync", "dry", "control"]
    )
    for key in ("bench", "scratch", "root-file"):
        parser.add_argument("--" + key, type=Path, required=True)
    opts = parser.parse_args()
    out = opts.bench.resolve(strict=True)
    opts.scratch = opts.scratch.resolve(strict=True)
    check(
        not out.is_relative_to(build.ROOT)
        and opts.scratch.parent == out
        and not any(opts.scratch.iterdir()),
        "scratch",
    )
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = c.c_void_p
    handle = kernel.CreateMutexW(None, True, "Local\\ClearRoll-Imaging-Next-GPU")
    check(handle and c.get_last_error() != 183, "mutex")
    try:
        collect(opts, out)
    finally:
        kernel.CloseHandle(c.c_void_p(handle))
        check(not any(opts.scratch.iterdir()), "cleanup")
        emit(empty=True)


if __name__ == "__main__":
    try:
        main()
    except Reject as exc:
        emit(stop=str(exc), **exc.numbers)
        sys.exit(2)
    except Exception:  # noqa: BLE001 - local data never crosses this boundary
        tb = sys.exc_info()[2]
        modules = (
            "exercise_capture.py",
            "exercise_system.py",
            "navigation_capture.py",
            "navigation_summary.py",
            "exercise_replay.py",
        )
        while (
            tb.tb_next and Path(tb.tb_next.tb_frame.f_code.co_filename).name in modules
        ):
            tb = tb.tb_next
        emit(
            stop="private error",
            line=tb.tb_lineno,
            stage=modules.index(Path(tb.tb_frame.f_code.co_filename).name),
        )
        sys.exit(2)
