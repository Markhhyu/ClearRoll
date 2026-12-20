"""Offline B1 Tauri probe. Windows only. Run from the repository root."""

import argparse
import ctypes
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import composition as base
import numpy as np
import subject_checks as gates
import subject_gpu as gpu
from raw_checks import Blind, Reject, check, crop, decode_tiff
from raw_composition import candidates, emit

MODEL = "app.spektralab.model.isnet-general-use"
VERSION = "1.0.0"
DRIVER = Path(__file__).with_name("subject_driver.mjs").resolve()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def prepare(folder, options, source, cold, stroke):
    # Copy only the selected public model version and minimum registry record.
    manifest = read(base.ENGINE.parent / "desktop/src-tauri/src/packs/isnet-v1.fixture.json")
    check(manifest["id"] == MODEL and manifest["version"] == VERSION, "model version")
    data = folder / secrets.token_hex(24)
    dst = data / "data/Packs"
    selected = options.model.resolve(strict=True)
    check(read(selected / "manifest.json") == manifest, "pinned ISNet manifest")
    target = dst / MODEL / VERSION
    (target / "files").mkdir(parents=True)
    shutil.copyfile(selected / "manifest.json", target / "manifest.json")
    for entry in manifest["files"]:
        name = entry["path"]
        shutil.copyfile(selected / name, target / name)
        check(base.freeze.sha(target / name) == entry["sha256"], "pinned ISNet files")
    record = {"version": VERSION}
    index = {"schemaVersion": 1, "packs": {MODEL: {"active": VERSION, "installed": [record]}}}
    (dst / "index.json").write_text(json.dumps(index), encoding="utf8")
    config = dict(
        exe=str(options.exe),
        source=str(source),
        cold=cold,
        stroke=stroke,
        synthetic=options.synthetic,
        paired=options.paired,
        gpu=options.gpu_local,
        labels=gates.STEPS,
    )
    (folder / "config.json").write_text(json.dumps(config), encoding="utf8")
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "PATHEXT",
            "WINDIR",
            "SYSTEMROOT",
            "SYSTEMDRIVE",
            "COMSPEC",
            "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PROGRAMW6432",
            "PROGRAMDATA",
        }
    }
    for key in (
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "WEBVIEW2_USER_DATA_FOLDER",
        "USERPROFILE",
        "HOME",
    ):
        (folder / key).mkdir()
        env[key] = str(folder / key)
    env.update(
        CLEARROLL_TEST_DATA_DIR=str(data),
        CLEARROLL_TEST_BRIDGE="1",
        CLEARROLL_HOST_DIR=str(options.host),
        NO_PROXY="127.0.0.1,localhost",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
        WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=(
            "--disable-background-networking --disable-component-update "
            "--disable-sync --proxy-server=http://127.0.0.1:1"
        ),
    )
    return env


@contextmanager
def job(folder, env, limit):
    # Node waits on stdin before spawning anything. Kill the entire job on
    # deadline, exceptions or controller exit, including WebView2 and hosts.
    from ctypes import wintypes as win

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = win.HANDLE
    handle = kernel.CreateJobObjectW(None, None)
    check(handle and ctypes.sizeof(win.HANDLE) == 8, "Win64 job")
    h = win.HANDLE(handle)
    info = (win.DWORD * 36)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Win64
    info[4] = 0x2000
    proc = timer = None
    try:
        check(kernel.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)), "job limits")
        with (folder / "stderr").open("wb") as log:
            proc = subprocess.Popen(
                ["node", str(DRIVER)],
                cwd=folder,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            check(kernel.AssignProcessToJobObject(h, win.HANDLE(proc._handle)), "job assignment")
            timer = threading.Timer(limit, lambda: kernel.TerminateJobObject(h, 1))
            timer.start()
            yield proc
    finally:
        if timer:
            timer.cancel()
            timer.join()
        kernel.TerminateJobObject(h, 1)
        kernel.CloseHandle(h)
        if proc:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
            proc.stdin.close()
            proc.stdout.close()
            time.sleep(0.5)


def images(folder, label, m, profile):
    dtype = {"rgba8": np.uint8, "rgba16": np.uint16}[m["format"]]
    pixels = np.fromfile(folder / (label + ".rgba"), dtype).reshape(m["h"], m["w"], 4)
    check(np.all(pixels[:, :, 3] == np.iinfo(dtype).max) and m["srgb"], "preview format")
    rgb, icc, strips = decode_tiff(folder / (label + ".tif"), crop(m["native"]))
    check(profile == icc, "ICC")
    return (pixels[:, :, :3], rgb), strips


def receipt(row, label, cold, saved, synthetic, *, local=False):
    a, b = row["prev"], row["after"]
    m = row["meta"]
    gates.fresh(a, b)
    check(row["end"]["version"] == b["version"] and not row["end"]["errors"], "export stability")
    check(m["params"] and m["geometry"], "readback", params=int(m["params"]), geometry=int(m["geometry"]))
    events = m["events"]
    check(
        len(events) == b["count"] - a["count"] and events[-1] == [b["tier"], "presented", b["hit"]], "trace"
    )
    if not synthetic or local:
        check(b["tier"] == "full", "intermediate")
    if local:
        gpu.path(label, gpu.evidence(m), hit=b["hit"])
        check(m["format"] == "rgba16", "GPU display precision")
    pen = gates.layers(label, m["layers"], saved, gpu=local)
    if label == "O0" and not cold:
        check(min(m["trusted"]) >= 1, "pointer events")
    before, obs, final = row["before"], row["observed"], row["final"]
    check(not any(log["fallback"] for log in (before, obs, final)), "fallback")
    stats = dict(
        version=b["version"] - a["version"],
        draws=b["draws"] - a["draws"],
        renders=len(events),
        stale=b["dropped"] - a["dropped"],
        hit=b["hit"],
        inference=obs["inference"],
        cache=obs["cache"],
    )
    if m["maskWidth"] or any(l["kind"] == "subject" for l in m["layers"]):
        stats["provider"] = gates.model(obs, cold)
        check(gates.model(final, cold) == stats["provider"], "provider change")
    if local:
        check(final == obs, "additional export inference")
        check(stats.get("provider", "CPU") == "CPU", "ISNet CPU")
        gates.non_subject(label, final, before)
    gates.non_subject(label, obs, before)
    (gpu.cache if local else gates.cache)(label, cold, b["hit"], obs["inference"] - before["inference"])
    return pen, stats


def paint(data):
    """Target only the render child of our own test app. Never move the system cursor."""
    from ctypes import wintypes as win

    ui = ctypes.WinDLL("user32", use_last_error=True)
    ui.SetThreadDpiAwarenessContext(win.HANDLE(-4))
    targets = []
    callback = ctypes.WINFUNCTYPE(win.BOOL, win.HWND, win.LPARAM)

    @callback
    def child(hwnd, _):
        name = ctypes.create_unicode_buffer(128)
        ui.GetClassNameW(win.HWND(hwnd), name, 128)
        if name.value == "Chrome_RenderWidgetHostHWND" and ui.IsWindowVisible(win.HWND(hwnd)):
            targets.append(hwnd)
        return True

    @callback
    def top(hwnd, _):
        pid = win.DWORD()
        ui.GetWindowThreadProcessId(win.HWND(hwnd), ctypes.byref(pid))
        if pid.value == data["pid"]:
            ui.EnumChildWindows(win.HWND(hwnd), child, 0)
        return True

    ui.EnumWindows(top, 0)
    check(len(targets) == 1, "render child", count=len(targets))
    target = win.HWND(targets[0])
    area = win.RECT()
    check(ui.GetClientRect(target, ctypes.byref(area)), "client")
    r = data["rect"]
    for i in range(9):
        t = max(0, min(1, (i - 1) / 6))
        x = round((r["x"] + r["width"] * (0.22 + 0.04 * t)) * area.right / data["width"])
        y = round((r["y"] + r["height"] * (0.28 + 0.02 * t)) * area.bottom / data["height"])
        check(0 < x < area.right and 0 < y < area.bottom, "pointer bounds")
        msg = {1: 0x201, 8: 0x202}.get(i, 0x200)
        check(ui.PostMessageW(target, msg, int(0 < i < 8), x | (y << 16)), "mouse")
        time.sleep(0.04)


def drive(options, tmp, source, sample, wanted, cold, history, pen):
    folder = tmp / (cold or "warm")
    folder.mkdir()
    env = prepare(folder, options, source, cold, pen if cold and cold[0] != "B" else None)
    steps = [cold] if cold else gates.steps(options.paired)
    with job(folder, env, 180 if cold else 1500) as proc:
        for expected in [*steps, "done"]:
            proc.stdin.write(b"next\n")
            proc.stdin.flush()
            line = proc.stdout.readline().strip()
            if line == b"paint" and expected == "O0":
                paint(read(folder / "paint.json"))
                proc.stdin.write(b"next\n")
                proc.stdin.flush()
                line = proc.stdout.readline().strip()
            if line != expected.encode():
                failed = folder / "failure.json"
                info = read(failed) if failed.exists() else {}
                last = read(folder / "last.json") if (folder / "last.json").exists() else {}
                emit(
                    interrupted=expected,
                    driver_line=info.get("line", 0),
                    **{k: last[k] for k in ("errors", "full", "presented", "busy") if k in last},
                )
                raise Reject("driver incomplete")
            if expected == "done":
                check(proc.wait(timeout=20) == 0, "driver exit")
                break
            label = expected
            row = read(folder / (label + ".json"))
            m = row["meta"]
            check(
                (m["native"][1] > m["native"][0]) == bool(wanted) and m["native"][0] != m["native"][1],
                "orientation",
            )
            if options.synthetic:
                emit(pilot=label, hit=row["after"]["hit"], events=m["events"], log=row["observed"])
                try:
                    receipt(row, label, bool(cold), pen, True, local=options.gpu_local)
                    images(folder, label, m, options.profile)
                except Reject as error:
                    emit(pilot_gate=str(error))
                    if options.gpu_local:
                        raise
                if label == "O0":
                    pen = m["layers"][0]["strokes"][0]
                continue
            emit(
                start=label,
                cold=bool(cold),
                sample=sample,
                receipt=dict(
                    params=m["params"],
                    geometry=m["geometry"],
                    fresh=row["after"]["version"] > row["prev"]["version"],
                    draws=row["after"]["draws"] - row["prev"]["draws"],
                    presented=row["after"]["presented"],
                    full=row["after"]["tier"] == "full",
                    hit=row["after"]["hit"],
                    errors=row["after"]["errors"],
                    readback=len(m["layers"]),
                    srgb=m["srgb"],
                    rgba16=m["format"] == "rgba16",
                    log=row["observed"],
                    **({"gpu": gpu.evidence(m)} if options.gpu_local else {}),
                ),
            )
            pen, metrics = receipt(row, label, bool(cold), pen, False, local=options.gpu_local)
            if m["maskWidth"]:
                mask = np.fromfile(folder / (label + ".mask"), np.uint8).reshape(-1, m["maskWidth"])
                metrics["mask"] = gates.mask_check(mask)
                if label == "S0":
                    history["base_mask"] = mask
                elif label == "R0":
                    metrics["refinement"] = gates.refinement(
                        history["base_mask"], mask, m["layers"][0]["strokes"][0]
                    )
                elif label == "C0":
                    check(np.array_equal(history["base_mask"], mask), "subject restoration")
            frames, metrics["strips"] = images(folder, label, m, options.profile)
            if label == "R0":
                # Report both already-captured surfaces before stopping on the first failed gate.
                diagnostic = dict(
                    refinement=metrics["refinement"],
                    **({"mask": metrics["mask"]} if options.gpu_local else {}),
                    **{
                        name: gates.local_stats(rgb, history[name]["S0"], zones=options.gpu_local)
                        for name, rgb in zip(("display", "tiff"), frames)
                    },
                )
                emit(**diagnostic)
                if options.gpu_local:
                    for key in ("display", "tiff"):
                        result = diagnostic[key]
                        if "failure" in result:
                            raise Reject(
                                result["failure"], **{k: v for k, v in result.items() if k != "failure"}
                            )
                    gpu.zones(diagnostic, failed=False)
            for name, rgb in zip(("display", "tiff"), frames):
                metrics[name] = gates.surface(history[name], label, rgb, bool(cold))
                if not cold and (
                    label
                    in ("B0", "B1", "B2", "S0", "S1", "S2", "O0", "O1", "O2", "C0", "C1", "C2", "edit")
                ):
                    history[name][label] = rgb
            emit(step=label, cold=bool(cold), sample=sample, **metrics)
    return pen


def run(options):
    scratch = options.scratch.resolve(strict=True)
    check(
        not scratch.is_relative_to(base.ENGINE.parent) and not any(scratch.iterdir()),
        "private empty scratch",
    )
    options.exe = options.exe.resolve(strict=True)
    options.host = options.host.resolve(strict=True)
    options.profile = base.freeze.sha(options.host / "engine/io/sRGB.icc")
    if options.synthetic:
        source = scratch / "fixture.png"
        base.W, base.H = 1440, 1200
        source.write_bytes(base.fixture())
        drive(options, scratch, source, 0, 0, None, {}, None)
        return
    build = options.build.resolve(strict=True)
    identity = read(options.manifest)["identity"]
    check(identity["toolchain"]["CMAKE_BUILD_TYPE"] == "Release", "Release")
    base.freeze.check_lock(identity, base.freeze.build_manifest(build))
    assets = options.host / "engine"
    check(
        {p.relative_to(assets).as_posix(): base.freeze.sha(p) for p in assets.rglob("*") if p.is_file()}
        == identity["resources"],
        "staged assets",
    )
    check(
        base.freeze.sha(options.host / "clearroll-host.exe")
        == base.freeze.sha(build / base.freeze.ARTIFACTS[0]),
        "host",
    )
    location = Path(options.root_file.read_text(encoding="utf-8-sig").strip())
    check(location.is_absolute() and not location.drive.startswith("\\\\"), "local root")
    root = location.resolve(strict=True)
    check(
        root.is_dir() and not scratch.is_relative_to(root) and not root.is_relative_to(scratch),
        "separation",
    )

    def inventory():
        return {
            (p.name, p.stat(follow_symlinks=False).st_mtime_ns, p.stat(follow_symlinks=False).st_size)
            for p in root.iterdir()
        }

    before = inventory()
    emit(
        scope="additive" if options.paired else "including refinement",
        model="ISNet",
        version=VERSION,
        **({"route": "local-pv2"} if options.gpu_local else {}),
    )
    groups = candidates(root)
    seen = set()
    completed = [0, 0]
    for wanted in (0, 1, 0, 1):
        while True:
            original = next(groups[wanted], None)
            check(original is not None, "insufficient")
            key = base.freeze.sha(original)
            if key in seen:
                check(not options.gpu_local, "duplicate fixed sample")
                continue
            seen.add(key)
            sample = len(seen)
            with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                path = Path(tmp)
                source = path / "input.arw"
                shutil.copyfile(original, source)
                source.chmod(0o444)
                check(base.freeze.sha(source) == key, "copy")
                history = {"display": {}, "tiff": {}}
                pen = None
                try:
                    for cold in (None, *gates.COLD):
                        pen = drive(options, path, source, sample, wanted, cold, history, pen)
                except Blind as exc:
                    emit(blind=sample, **exc.numbers)
                    check(not options.gpu_local, "blind fixed sample")
                    continue
                finally:
                    check(base.freeze.sha(original) == key and before == inventory(), "original changed")
                completed[wanted] += 1
                break
    base.freeze.check_lock(identity, base.freeze.build_manifest(build))
    emit(completed=completed, blind=len(seen) - 4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("exe", "host", "model", "scratch", "build", "manifest", "root-file"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument(
        "--paired",
        action="store_true",
        help="Separate additive arms only. Does not test or clear the refinement failure.",
    )
    parser.add_argument(
        "--gpu-local", action="store_true", help="PV2 Layer 2 exposure instead of optical EV"
    )
    parser.add_argument("--synthetic", action="store_true")
    options = parser.parse_args()
    try:
        run(options)
    except Reject as exc:
        emit(stop=str(exc), **exc.numbers)
        return 2
    except Exception:
        tb = sys.exc_info()[2]
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        emit(stop="private error", line=tb.tb_lineno)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
