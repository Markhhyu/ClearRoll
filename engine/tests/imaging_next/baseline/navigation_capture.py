"""SUP-01..04 supplementary controls only. No path, PID, fingerprint or wall-clock timestamp leaves the owner."""

import json
import shutil
import threading
import time

import exercise_capture as ex
import navigation_build as original
import wire_capture as wire
from raw_checks import check

ORDERS = ("OAB", "BAO", "ABO", "OBA", "BOA", "AOB")
ARMS = ("S1", "D128", "O128")


def arm_order(index):
    i = index // 2
    return ARMS[i:] + ARMS[:i]


def one(opts, tmp, files):
    samples = []
    seen = set()
    try:
        capture(opts, tmp, files, samples, seen)
    except Exception:
        # The job context has already terminated the application. Never
        # publish PIDs, and never replace the original failure on lookup error.
        count = None
        if seen:
            try:
                count = sum(bool(ex.system.tree(pid)) for pid in seen)
            except Exception:  # noqa: BLE001
                count = None
        ex.emit(interrupted=samples, surviving_roots=count)
        raise


def capture(opts, tmp, files, samples, seen):
    desk = ex.desk
    folder = tmp / "app"
    folder.mkdir()
    env = desk.prepare(folder, opts, files[0], None, None)
    file = folder / "config.json"
    file.write_text(
        json.dumps(
            desk.read(file)
            | {
                "files": list(map(str, files)),
                "arms": {key: ex.overlap.template(key) for key in ARMS},
                "nav": {"mode": opts.mode, "order": arm_order(opts.block)},
            }
        ),
        encoding="utf8",
    )
    stopped = threading.Event()
    errors = []

    def sample():
        tick = time.monotonic()
        while not stopped.is_set():
            try:
                m = monitor.sample(time.monotonic() - monitor.start > 15)
                m["wall_s"] = max(0, m["wall_s"] + offset)
                m["through"] = time.monotonic() - monitor.start + offset
                samples.append(m)
            except Exception as e:  # noqa: BLE001 - propagate privately to the owner
                if isinstance(e, ex.Reject) and ("failed_sample" in e.numbers or "partial_sample" in e.numbers):
                    row = e.numbers.get("failed_sample") or e.numbers["partial_sample"]
                    row["wall_s"] = max(0, row["wall_s"] + offset)
                    row["through"] += offset
                errors.append(e)
                if not stopped.is_set():
                    proc.kill()
                return
            tick += 1
            stopped.wait(max(0.2, tick - time.monotonic()))

    with desk.job(folder, env, 560) as proc:

        def receive(expected):
            proc.stdin.write(b"next\n")
            proc.stdin.flush()
            key = proc.stdout.readline().strip()
            if errors:
                raise errors[0]
            check(key in (expected, b"failure"), "control driver")
            d = desk.read(folder / "event.json")
            if key == b"failure":
                raise ex.Reject("control", **ex.numeric(d["data"]))
            return d["pid"], d["data"]

        pid, data = receive(b"start")
        monitor = ex.system.Monitor(pid)
        monitor.seen = seen
        offset = (time.time() - data["epoch"] / 1000) - (
            time.monotonic() - monitor.start
        )
        check(abs(offset) < 1, "start clock")
        thread = threading.Thread(target=sample, daemon=True)
        thread.start()
        try:
            end_pid, result = receive(b"end")
            check(pid == end_pid, "continuity")
        finally:
            stopped.set()
            thread.join(10)
            # A broken driver pipe during shutdown must not mask a sampled stop.
            if errors:
                raise errors[0]
        check(not thread.is_alive(), "monitor")
        check(
            abs(time.monotonic() - monitor.start + offset - result["stopTime"] / 1000)
            < 1,
            "end clock",
        )
        proc.stdin.write(b"next\n")
        proc.stdin.flush()
        check(
            proc.stdout.readline().strip() == b"done" and proc.wait(timeout=20) == 0,
            "driver exit",
        )
    check(not any(ex.system.tree(p) for p in monitor.seen), "orphan")
    witnesses = result.pop("local")
    check(
        len(witnesses) == 10
        and all(
            len(pair) == 2 and all(len(bytes(h)) == 32 for h in pair)
            for pair in witnesses
        ),
        "witness",
    )
    check(opts.ref.setdefault(opts.block, witnesses) == witnesses, "control pixels")
    return_value = ex.numeric(result)
    check(
        set(result)
        == {"rows", "rests", "mode", "order", "audit", "stopTime", "series"},
        "fields",
    )
    check(len(samples) >= 240 and len(result["rows"]) == 82, "control length")
    import navigation_summary

    data = {"report": return_value, "samples": samples, "equal": True, "exit_code": 0}
    navigation_summary.process(data, opts.mode, opts.block)
    ex.emit(**data)


def run(opts, out):
    old = ex.desk.read(out / "original-pins.json")
    current = wire.verify(out, ex.build, "pipe-pins.json")
    root = ex.HERE.relative_to(ex.build.ROOT)
    scripts = {
        name: ex.build.sha(ex.HERE / name)
        for name in ("exercise_driver.mjs", "navigation_page.mjs")
    }

    def verify():
        check(
            old == original.identity(out)
            and current == wire.verify(out, ex.build, "pipe-pins.json"),
            "control pins",
        )
        check(
            all(
                ex.build.sha(ex.desk.DRIVER.with_name(name)) == key
                for name, key in scripts.items()
            ),
            "driver",
        )

    for block, order in enumerate(ORDERS[:1] if opts.phase == "dry" else ORDERS):
        opts.ref = {}
        opts.block = block
        for mode in order:
            opts.mode = mode
            legacy = mode == "O"
            opts.exe = (
                out / ("original-target" if legacy else "cargo") / "debug/clearroll.exe"
            )
            tree = out / ("original" if legacy else "desktop-base")
            dest = tree / root
            dest.mkdir(exist_ok=True, parents=True)
            for script in scripts:
                shutil.copyfile(ex.HERE / script, dest / script)
            ex.desk.DRIVER = dest / "exercise_driver.mjs"
            time.sleep(3)
            verify()
            ex.emit(block=block, mode=mode, admission=ex.capture.resources())
            ex.sources(opts, out, one)
            verify()
            ex.emit(done=block)
