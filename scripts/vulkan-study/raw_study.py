"""Offline Windows x64 study. Use only approved, anonymous RAW copies and fresh external paths."""

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkdtemp
from threading import Timer
from time import monotonic, perf_counter_ns, sleep

from raw_pairs import DEVICE, SCHEDULE, Reject, check, check_gpu, check_work, delta, summarize

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "engine/tools/imaging_next"))
import raw_replay as replay
from freeze import sha

GPU = "NVIDIA GeForce RTX 4070 Laptop GPU"
BASE = "765e717fffc0ead80822c6b4a694e077c1bf0aa2"
VIEW = {"tier": "full", "long_edge": 1200, "format": "rgba16", "display": "srgb"}
TIMEOUT = 180


def unique_fields(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate counter field")
    return result


def save(path, value):
    with path.open("x", encoding="utf-8") as f:
        # Round rational summaries only at the JSON boundary.
        json.dump(value, f, allow_nan=False, indent=2, default=float)
        f.write("\n")


def binary(build):
    host = build / "engine/host/clearroll-host.exe"
    check(
        host.resolve(strict=True) == host and not list(host.parent.glob("*.dll")),
        "expected isolated static host",
    )
    return sha(host)


def identity(build):
    resources = build / "engine/resources"
    check(resources.resolve(strict=True) == resources, "redirected resources")
    files = {
        p.relative_to(resources).as_posix(): sha(p) for p in sorted(resources.rglob("*")) if p.is_file()
    }
    check(
        all(
            name in files
            for name in (
                "vulkan/spk_tc_b.spv",
                "io/sRGB.icc",
                "profiles/kodak_vision3_50d.json",
                "profiles/kodak_vision3_250d.json",
                "profiles/kodak_2383.json",
            )
        ),
        "missing resources",
    )
    return {
        "host_sha256": binary(build),
        "assets_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
        "scripts": {
            p.name: sha(p)
            for p in (
                Path(__file__),
                HERE / "raw_pairs.py",
                HERE / "raw_overlay.py",
                Path(replay.__file__),
                ROOT / "engine/tests/host_smoke.py",
            )
        },
    }


def preflight(out, deadline):
    check(shutil.disk_usage(out).free >= 5 << 30, "low disk space")
    until = min(deadline, monotonic() + 60)
    while monotonic() < until:
        line = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.free,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        name, free, load, temp = line.strip().split(", ")
        check(name == GPU, "unexpected GPU")
        if int(free) >= 2560 and int(load) < 30 and int(temp) < 85:
            return {"free_mib": int(free), "busy_pct": int(load), "temp_c": int(temp)}
        sleep(2)
    raise Reject("GPU unavailable")


def environment(folder, arm):
    # No parent application flags, credential variables, shared caches or optional layers.
    env = {
        k: os.environ[k]
        for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH")
        if k in os.environ
    }
    for k in (
        "TEMP",
        "TMP",
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "HOME",
        "XDG_CACHE_HOME",
        "CLEARROLL_TEST_DATA_DIR",
        "CLEARROLL_RETOUCH_CACHE_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
        "__GL_SHADER_DISK_CACHE_PATH",
    ):
        env[k] = str(folder)
    return dict(
        env,
        CLEARROLL_RESEARCH_ARM=arm,
        SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off",
        OMP_NUM_THREADS="4",
        __GL_SHADER_DISK_CACHE="0",
    )


def protect(process):
    """Put only our child in a kill-on-close job before sending any file names."""
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [
            ("times", ctypes.c_int64 * 2),
            ("flags", w.DWORD),
            ("minimum", ctypes.c_size_t),
            ("maximum", ctypes.c_size_t),
            ("active", w.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", w.DWORD),
            ("scheduling", w.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = w.HANDLE
    job = w.HANDLE(api.CreateJobObjectW(None, None))
    check(job, "job creation failed")
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (
        api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        and api.AssignProcessToJobObject(job, w.HANDLE(process._handle))
    ):
        api.CloseHandle(job)
        raise Reject("job assignment failed")
    return job


class StudyHost(replay.Host):
    """Reuse the host framing. A synchronous stderr file fences snapshots without reader-thread lag."""

    def __init__(self, build, folder, arm, log, audit=None):
        self.audit = {} if audit is None else audit
        self.log, self.arm = log, arm
        self.resources = build / "engine/resources"
        self.next_id, self.events, self.early, self.stderr = 1, [], {}, []
        self.p = subprocess.Popen(
            [build / "engine/host/clearroll-host.exe", "--resources", self.resources],
            cwd=folder,
            env=environment(folder, arm),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def snapshot(self):
        # Read only the synchronous device_heap_capacity_bytes audit line from this RPC.
        start = os.fstat(self.log.fileno()).st_size
        mem, _ = self.request("memory_report")
        with open(self.log.name, "rb") as f:
            f.seek(start)
            rows = [
                json.loads(line[5:], object_pairs_hook=unique_fields)
                for line in f
                if line.startswith(b"CRVK ")
            ]
        check(len(rows) == 1, "missing or ambiguous counters")
        check_gpu(rows[0], self.arm)
        self.audit["last_gpu"] = rows[0]
        return rows[0], mem

    def request(self, method, args=None, timings=None, key=None):
        if method != "memory_report":
            self.audit["phase"] = key or method
        t = perf_counter_ns()
        response, body = self.call(method, args)
        elapsed = (perf_counter_ns() - t) / 1e6
        check(response.get("ok") is True, method + " failed")
        if timings is not None:
            timings[key] = elapsed
        return response["result"], body


def exercise(host, photo):
    times, stages = {}, {}
    hello, _ = host.request("hello")
    backend = hello["backend"]
    check(
        backend["available"] is True
        and backend["api"] == "vulkan"
        and backend["render_core"] == "native-vulkan"
        and backend["device_name"] == GPU
        and hello["capabilities"]["backend"]["working_precision"] == "float32"
        and hello["capabilities"]["backend"]["vulkan_api_version"] == ("1.2" if host.arm == "C" else "1.4")
        and Path(hello["resources_dir"]).resolve() == host.resources,
        "wrong host",
    )
    math = backend["math_mode"]
    check(math.startswith("Vulkan probe passed"), "math probe failed")
    initial, _ = host.snapshot()
    probe, _ = host.request("probe", {"path": str(photo)})
    size = (probe["width"], probe["height"])
    check(probe["kind"] == "raw" and min(size) > 0 and max(size) >= 1200, "expected camera RAW")
    opened, _ = host.request(
        "open", {"path": str(photo), "params": replay.RECIPE, "process_version": 2}, times, "open"
    )
    check(
        opened["kind"] == "raw"
        and (opened["width"], opened["height"]) == size
        and opened["process_version"] == 2
        and opened["full_resolution"] is True,
        "decode mismatch",
    )
    session = {"session": opened["session"]}

    def params(film):
        reply, _ = host.request("get_params", session)
        effective = reply["params"]
        check(
            all(effective[k] == v for k, v in dict(replay.RECIPE, film_stock=film).items()), "wrong recipe"
        )
        return effective

    def view(label, film, generation):
        params(film)
        before, _ = host.snapshot()
        args = dict(VIEW, **session, generation=generation, trace_id=label)
        frame, pixels = host.request("render_view", args, times, label)
        after, _ = host.snapshot()
        calls = delta(before, after, host.arm)
        check(frame["generation"] == generation and frame["trace_id"] == label, "stale frame")
        dims = replay.validate_preview(frame, pixels, label == "hit", size)
        if label == "switch":
            stages[label] = (before, after, calls)
            times["render"] = frame["timings_ms"]["render"]
            trace = frame["trace_stages_ms"]
            for k in ("film", "print", "view", "pack", "readback"):
                times[k] = trace[k]
            check(
                trace["film"] > 0 and trace["print"] > 0 and trace["readback"] > 0,
                "incomplete image stages",
            )
        return dims, hashlib.sha256(pixels).digest()

    first = view("warm", replay.FILM, 1)
    check(view("hit", replay.FILM, 2) == first, "cached frame changed")
    host.request("set_params", dict(session, delta={"film_stock": replay.ALTERNATE}), times, "set")
    switched = view("switch", replay.ALTERNATE, 3)
    check(switched[0] == first[0] and switched[1] != first[1], "switch did not change pixels")
    host.request("set_params", dict(session, delta={"film_stock": replay.FILM}))
    check(view("restore", replay.FILM, 4) == first, "restore changed pixels")
    target = photo.with_suffix(".tif")
    args = dict(
        session,
        path=str(target),
        params=params(replay.FILM),
        process_version=2,
        format="tiff16",
        color_space="sRGB",
        source_path=str(photo),
        long_edge=0,
    )
    before, _ = host.snapshot()
    saved, payload = host.request("export_frame", args, times, "export")
    after, mem = host.snapshot()
    stages["export"] = (before, after, delta(before, after, host.arm))
    check(
        not payload
        and (saved["width"], saved["height"]) == size
        and saved["color_space"] == "sRGB"
        and saved["bytes"] == target.stat().st_size,
        "bad export",
    )
    rgb, profile = replay.rgb_digest(target, *size)
    check(profile == sha(host.resources / "io/sRGB.icc"), "wrong ICC")
    check(saved["print_cached"] is True, "unexpected export cache state")
    times["encode_write"] = saved["timings_ms"]["encode_write"]
    times["rss_mib"] = mem["process_peak_rss_bytes"] / 2**20
    times["heap_mib"] = mem["peak_vram_bytes"] / 2**20
    host.request("close", session)
    host.request("shutdown")
    check(host.p.wait(timeout=15) == 0, "bad shutdown")
    from ctypes import wintypes as w

    ticks = [ctypes.c_ulonglong() for _ in range(4)]
    check(
        ctypes.windll.kernel32.GetProcessTimes(w.HANDLE(host.p._handle), *(ctypes.byref(t) for t in ticks)),
        "CPU timing failed",
    )
    times["cpu_ms"] = (ticks[2].value + ticks[3].value) / 10000
    check(all(initial[k] == after[k] for k in DEVICE), "device drift")
    return (
        {"metrics": times, "gpu": after, "export_cached": True, **stages},
        (size, first, switched, rgb, profile),
        math,
    )


@contextmanager
def scratch(out):
    folder = Path(mkdtemp(dir=out))
    try:
        yield folder
    finally:
        # A driver can hold a short-lived cache lock after the process exits.
        # Remove the private outputs first. Retry only inside our own fresh directory.
        for attempt in range(11):
            check(
                folder.resolve().parent == out and not folder.is_symlink() and not folder.is_junction(),
                "scratch directory changed",
            )
            try:
                for name in ("frame.arw", "frame.tif", "host.log"):
                    (folder / name).unlink(missing_ok=True)
                shutil.rmtree(folder)
                break
            except PermissionError:
                if attempt == 10:
                    raise
                sleep(0.25)


def run_arm(build, source, digest, out, arm, deadline, audit):
    audit["phase"] = "copy"
    with scratch(out) as folder:
        photo = folder / "frame.arw"
        shutil.copyfile(source, photo)
        check(sha(photo) == digest, "copy changed")
        with (folder / "host.log").open("xb") as log:
            audit["phase"] = "launch"
            host = StudyHost(build, folder, arm, log, audit)
            seconds = min(TIMEOUT, deadline - monotonic())

            def expire():
                audit["timeout"] = True
                host.p.kill()

            timer = Timer(seconds, expire)
            job = None
            try:
                timer.start()
                job = protect(host.p)
                result = exercise(host, photo)
            finally:
                timer.cancel()
                timer.join()
                try:
                    # Allow the host to publish a device-loss exit after its error reply.
                    if host.p.poll() is None:
                        try:
                            host.p.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            host.p.kill()
                            host.p.wait(timeout=15)
                    audit["exit_code"] = host.p.returncode
                finally:
                    if job:
                        ctypes.windll.kernel32.CloseHandle(job)
                    host.p.stdin.close()
                    host.p.stdout.close()
            check(not audit.get("timeout"), "host timeout")
        audit["phase"] = "integrity"
        check(sha(photo) == digest == sha(source), "source changed")
        return result


def paths(args):
    build, copies = (p.resolve(strict=True) for p in (args.build, args.copies))
    out = args.out.resolve()
    for p in (out, build, copies):
        check(not p.is_relative_to(ROOT), "external paths required")
    for a, b in ((build, copies), (copies, out), (build, out)):
        check(not a.is_relative_to(b) and not b.is_relative_to(a), "overlapping directories")
    files = sorted(copies.glob("*.ARW"))
    check(
        len(files) == 8 and all(p.is_file() and p.resolve().parent == copies for p in files),
        "expected eight private copies",
    )
    return build, files, out


def run(args):
    build, files, out = paths(args)
    out.mkdir(exist_ok=False)
    deadline = monotonic() + 45 * 60
    rows = []
    audit = {"phase": "freeze"}
    try:
        inputs = [sha(p) for p in files]
        check(len(set(inputs)) == 8, "duplicate RAW")
        frozen = identity(build)
        save(
            out / "plan.json",
            {
                "base": BASE,
                "schedule": SCHEDULE,
                "recipe": replay.RECIPE,
                "alternate": replay.ALTERNATE,
                "view": VIEW,
                "pv": 2,
                "gpu": GPU,
                "timeout_s": TIMEOUT,
                **frozen,
            },
        )
        references, work = {}, {}
        for group, order, arm in SCHEDULE:
            audit = {"phase": "preflight", "group": group, "order": order, "arm": arm, "exit_code": None}
            state = preflight(out, deadline)
            check(monotonic() < deadline, "batch timeout")
            check(binary(build) == frozen["host_sha256"], "host changed")
            row, pixels, math = run_arm(
                build, files[group - 1], inputs[group - 1], out, arm, deadline, audit
            )
            audit["phase"] = "compare"
            check_gpu(row["gpu"], arm)
            audit["last_gpu"] = row["gpu"]
            check(references.setdefault(group, pixels) == pixels, "cross-run pixel mismatch")
            if not rows:
                math_mode = math
                device = row["gpu"]
            check(
                all(device[k] == row["gpu"][k] for k in DEVICE)
                and (arm == "C" or device["limit"] == row["gpu"]["limit"]),
                "device drift",
            )
            check(math == math_mode, "math mode changed")
            row.update(group=group, order=order, arm=arm, matched=True, preflight=state)
            check_work(row, work)
            rows.append(row)
            save(out / f"run-{len(rows):02}.json", row)
            if len(rows) % 8 == 0:
                print(f"Completed {len(rows)} processes", flush=True)
        audit = {"phase": "summarize"}
        check(identity(build) == frozen and inputs == [sha(p) for p in files], "identity drift")
        report = summarize(rows)
        save(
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
        # Never echo exception strings from the OS, the host, a file or JSON.
        reason = str(error) if isinstance(error, (Reject, replay.ReplayError)) else type(error).__name__
        if audit.get("exit_code") == 3:
            reason = "device lost"
        elif audit.get("timeout"):
            reason = "host timeout"
        save(out / "failure.json", {"status": "failed", "completed": len(rows), "reason": reason, **audit})
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "copies", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    try:
        run(parser.parse_args())
    except Exception as exc:  # noqa: BLE001 - never print a private file name or host stderr
        raise SystemExit(
            "RAW study failed: "
            + (str(exc) if isinstance(exc, (Reject, replay.ReplayError)) else type(exc).__name__)
        ) from None
