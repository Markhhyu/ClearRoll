"""Closed-loop Windows canvas probe; read back only the synthetic GPU render."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import statistics as stats
import subprocess
import time

import numpy as np
import psutil

from fixture import isolated

clock = time.perf_counter
WIDTH, HEIGHT = 960, 640
ARMS = {"T": "tauri", "R": "rust", "Q": "qt"}
ORDERS = ("TQR", "QRT", "RTQ", "RQT", "QTR", "TRQ")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def desktop_hz():
    user, gdi = c.windll.user32, c.windll.gdi32
    user.GetDC.restype = w.HDC
    dc = user.GetDC(None)
    try:
        return gdi.GetDeviceCaps(w.HDC(dc), 116)
    finally:
        user.ReleaseDC(None, w.HDC(dc))


def completed(file, n):
    try:
        return file.read_bytes().strip() == str(n).encode("ascii")
    except (FileNotFoundError, PermissionError):
        return False


def validate_image(run_dir, source, n, proc):
    p = run_dir / f"pixels-{n}.rgba"
    until = clock()+4
    while not p.is_file():
        require(proc.poll() is None and clock()<until, f"missing image {n}")
        time.sleep(.002)
    pixels = np.fromfile(p, dtype=np.uint8).reshape(HEIGHT, WIDTH, 4)
    require(pixels[:, :, 3].min() == 255, "alpha")
    require(np.all(pixels[:32, :32, :3] == (n, 255-n, 85)), "stale marker")
    expected = reference(source, n)
    delta = np.abs(pixels[:, :, :3].astype(np.int16) - expected)
    maximum = int(delta.max())
    errors = int(np.count_nonzero(delta.max(axis=-1)>1))
    require(errors==0, f"step {n}, max {maximum}, pixels >1 {errors}")
    return dict(step=n, maximum=maximum, above_one=errors,
                differing_pixels=int(np.count_nonzero(delta.max(axis=-1))))


def reference(source, n):
    x = (np.arange(WIDTH) * 2 + n * 13) % 1920
    y = (np.arange(HEIGHT) * 2 + n * 7) % 1280
    pixels = source[y[:, None], x, :3].astype(np.float32)
    target = np.rint(np.clip((pixels-127.5)*(.75+(n % 9)/16)+127.5, 0, 255)).astype(np.int16)
    target[:32, :32] = (n, 255-n, 85)
    return target


def signal(path, n):
    deadline = clock() + 0.5
    while True:
        try:
            path.write_bytes(str(n).encode("ascii"))
            return
        except PermissionError:
            if clock() >= deadline:
                raise


def memory(pid):
    root = psutil.Process(pid)
    group = [root, *root.children(recursive=True)]
    total = private = 0
    for proc in group:
        with proc.oneshot():
            info = proc.memory_info()
            total += info.rss
            private += info.private
    return dict(processes=len(group), rss_mib=round(total / 2**20, 1),
                private_mib=round(private / 2**20, 1))


def sensor():
    raw = subprocess.check_output(["nvidia-smi",
        "--query-gpu=name,driver_version,utilization.gpu,temperature.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits"], timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
    return raw.decode().strip()


def millis(start):
    return round((clock()-start) * 1000, 3)


def validate_backend(arm, mode, folder, log):
    count = 1 if mode == "resident" else 53
    if arm == "T":
        data = json.loads((folder / "web.json").read_text())
        require(data.get("count") == 53 and data.get("last") == 52 and data.get("writes") == count
                and not data.get("error") and data.get("loads") == (53 if mode == "transfer" else 1)
                and data.get("vendor") == "nvidia" and not data.get("fallback"), str(data))
        return data
    lines = [s for s in log.splitlines() if any(t in s for t in
             ("adapter=", "frames=", "textures ", "QRhiDriverInfo", "QRhi::finish successes", "deviceName", "Vulkan device"))]
    require("NVIDIA" in log and "Vulkan" in log, "unexpected native adapter")
    if arm == "Q":
        require(any("Qt" in line and "Vulkan" in line and "NVIDIA" in line and "upload" in line
                    for line in log.splitlines()), "Qt did not confirm selected NVIDIA device")
        require(f"updates 52 textures {count}" in log and "QRhi::finish successes 53" in log,
                "Qt upload / fence count")
    else:
        require("frames=53" in log and f"mode={mode}" in log and f"uploads={count}" in log, "Rust frame count or mode")
    return lines


def run(hz, config, run_dir, source, arm, mode, block, variant=None):
    run_dir.mkdir()
    env = isolated(run_dir)
    program = Path(config[arm])
    if arm == "Q":
        qt = Path(config["qt_sdk"])
        env["PATH"] = str(qt / "bin") + os.pathsep + env["PATH"]
        env["QT_PLUGIN_PATH"] = str(qt / "plugins")
        env["QML_IMPORT_PATH"] = str(qt / "qml")
        env["QT_FORCE_STDERR_LOGGING"] = "1"
    path = run_dir / "step.txt"
    signal(path, 0)
    (run_dir / "input.rgba").write_bytes(source.tobytes())
    if mode != "resident":
        (run_dir / "upload.flag").touch()
    if mode == "transfer":
        (run_dir / "transport.flag").touch()
    if variant:
        (run_dir / "paired.flag").touch()
        if variant == "B":
            (run_dir / "shared.flag").touch()
    times, checks = [], []
    (run_dir / "fence.flag").touch()
    done = run_dir / "done.txt"
    log = run_dir / "native.log"
    warm = []
    with log.open("xb") as stream:
        began = clock()
        proc = subprocess.Popen([str(program), str(run_dir)], env=env, cwd=run_dir,
                                stdout=stream, stderr=stream, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            while not completed(done, 0):
                require(proc.poll() is None, f"unexpected early exit {proc.returncode}")
                require(clock()-began < 15, "first GPU completion timeout")
                time.sleep(.001)
            first = millis(began)
            require(not completed(done, 1), "wrong response to stale control")
            checks.append(validate_image(run_dir, source, 0, proc))
            for n in range(1, 53):
                require(clock()-began < 40, "application deadline")
                require(completed(done, n-1), "previous frame missing")
                start = clock()
                signal(path, n)
                while not completed(done, n):
                    require(clock()-start < 2, f"GPU completion timeout step {n}")
                    time.sleep(.001)
                elapsed = millis(start)
                (times if n > 4 else warm).append(elapsed)
                if n in (1, 4, 52):
                    checks.append(validate_image(run_dir, source, n, proc))
            usage = memory(proc.pid)
            signal(path, 255)
            require(proc.wait(timeout=8) == 0, f"app failed {proc.returncode}")
            total = millis(began)
        finally:
            if proc.poll() is None:
                try:
                    signal(path, 255)
                    proc.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    proc.kill()
                    proc.wait(timeout=5)
    backend = validate_backend(arm, mode, run_dir, log.read_text(errors="replace"))
    if variant:
        require(backend.get("paired") is True and backend.get("shared") is (variant == "B")
                and backend.get("stamps") == 52 and backend.get("released") == (52 if variant == "B" else 0),
                "bad transport count")
    return dict(arm=arm, mode=mode, block=block, hz=hz, endpoint="fence", variant=variant,
                first=first, total=total, timing=times, warm=warm, checks=checks, usage=usage,
                backend=backend, p50=stats.median(times), p95=sorted(times)[45],
                peak=max(times), stalls=sum(t > 50 for t in times))


def execute():
    p = argparse.ArgumentParser()
    p.add_argument("config", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--pilot", choices=("T", "Q", "R", "all"))
    p.add_argument("--bridge", action="store_true")
    args = p.parse_args()
    require(not args.bridge or args.pilot in (None, "all"), "bridge pilot requires all")
    cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
    base = args.out.resolve()
    base.mkdir(parents=True)
    source = np.fromfile(Path(cfg["chart"]) / "input.rgba", dtype=np.uint8).reshape(1280, 1920, 4)
    require(np.all(source[:, :, 3] == 255), "source has alpha")
    digest = hashlib.sha256(source.tobytes()).hexdigest()
    require(digest == json.loads((Path(cfg["chart"]) / "fixture.json").read_text())["digest"],
            "wrong source")
    hz = desktop_hz()
    require(hz > 1, "refresh rate unavailable")
    print("primary Hz", hz, flush=True)
    before = sensor()
    start = clock()
    orders = ORDERS if not args.pilot else (("TQR" if args.pilot == "all" else args.pilot),)
    report = {"before": before, "digest": digest, "pilot": args.pilot, "rows": [], "loads": []}
    if args.bridge:
        orders = ("AB",) if args.pilot else ("AB", "BA", "BA", "AB", "AB", "BA")
    for mode in (("transfer",) if args.bridge else ("resident", "upload", "transfer")):
        for block, order in enumerate(orders):
            gpu = sensor()
            cpu = psutil.cpu_percent(interval=.25)
            report["loads"].append([mode, block, gpu, cpu])
            readings = gpu.split(", ")
            require(float(readings[3]) < 80 and float(readings[4]) < float(readings[5])*.84,
                    "device budget exceeded")
            for symbol in order:
                variant = symbol if args.bridge else None
                arm = "T" if variant else symbol
                if mode == "transfer" and arm != "T":
                    continue
                require(clock()-start < 900, "batch time limit")
                label = f"{mode}-{block}-{symbol}"
                print(label, flush=True)
                require(desktop_hz() == hz, 'display mode changed')
                row = run(hz, cfg, base / label, source, arm, mode, block, variant)
                print("start, median, p95, peak:", row["first"], row["p50"], row["p95"], row["peak"], flush=True)
                report["rows"].append(row)
                (base / "partial.json").write_text(json.dumps(report), encoding="utf8")
    report.update(after=sensor(), seconds=clock()-start)
    (base / "complete.json").write_text(json.dumps(report), encoding="utf8")


if __name__ == "__main__":
    c.windll.winmm.timeBeginPeriod(1)
    try:
        execute()
    finally:
        c.windll.winmm.timeEndPeriod(1)
