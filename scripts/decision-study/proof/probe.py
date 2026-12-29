"""One local PV2 diagnostic. Run behind experiment_gate.py --kind measure."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import numpy as np
import psutil
import tifffile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/baseline"))
import composition as r4
from host_smoke import Host

DECODE = dict(raw_mode="headroom", half_size=False, white_balance={"mode": "as_shot"})
EDIT = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2383",
            auto_exposure=True, auto_exposure_method="protect_highlights",
            grain_active=False, halation_active=False, glare_active=False,
            preview_long_edge=2400, exposure_compensation_ev=0,
            print_exposure=1.12, exposure_baseline_ev=.25)
INVALID = dict(auto_exposure=False, scene_latitude_active=True,
               scene_latitude_highlight_room=1., scene_latitude_shadow_room=1.,
               scene_latitude_highlight_knee=0., scene_latitude_shadow_knee=1.)


class Stop(Exception):
    """Messages must be fixed labels, never service replies."""


def check(ok, label):
    if not ok:
        raise Stop(label)


def admission():
    battery = psutil.sensors_battery()
    check(battery is None or battery.power_plugged is True, "power")
    check(psutil.virtual_memory().available >= 6 * 1024**3, "free_memory")
    check(psutil.cpu_percent(interval=.25) < 75, "cpu")
    busy = {"clearroll.exe", "clearroll-host.exe", "clearroll-inpaint-worker.exe"}
    check(not any((p.info["name"] or "").lower() in busy
                  for p in psutil.process_iter(["name"])), "other_host")


@contextmanager
def session(cfg, params):
    admission()
    time_left = cfg.deadline - time.monotonic()
    check(time_left > 0, "budget")
    with tempfile.TemporaryDirectory(dir=cfg.out) as directory:
        folder = Path(directory)
        env = r4.isolated(folder)
        for key in ("SPEKTRAFILM_VULKAN_API", "SPEKTRALAB_LOCAL_THREADS", "OMP_NUM_THREADS"):
            env.pop(key, None)  # Use installed defaults, not Linux research overrides.
        env["SPEKTRAFILM_VULKAN_PIPELINE_CACHE"] = "off"
        host = Host([str(cfg.host), "--resources", str(cfg.resources)], env=env)
        timer = threading.Timer(min(time_left, 90), host.p.kill)
        timer.start()

        def call(op, **args):
            header, data = host.call(op, args)
            check(header.get("ok") is True and (op == "render_view" or not data), op)
            return header["result"], data

        try:
            hello, _ = call("hello")
            gpu = hello["backend"]
            check(gpu["available"] and gpu["api"] == "vulkan"
                  and gpu["render_core"] == "native-vulkan"
                  and hello["host_version"] == "0.1.0+v4.1.0"
                  and Path(hello["resources_dir"]).resolve() == cfg.resources
                  and "optical_dodge_burn" in hello["view_options"]
                  and {"render_view", "export_frame", "get_params", "set_params"} <= set(hello["methods"]),
                  "host_contract")
            if cfg.backend is None:
                cfg.backend = gpu
            check(gpu == cfg.backend, "backend_changed")
            opened, _ = call("open", path=str(cfg.source), decode=DECODE, process_version=2, params=params)
            check(opened["kind"] == "raw" and opened["full_resolution"]
                  and opened["process_version"] == 2 and not opened["timings_ms"]["prefetch_hit"]
                  and all(opened["params"].get(k) == v for k, v in params.items()), "open_contract")
            sid = opened["session"]

            def read():
                return call("get_params", session=sid)[0]["params"]

            check(read() == opened["params"], "open_readback")
            yield host, folder, sid, call, read
            call("close", session=sid)
            call("shutdown")
            check(host.p.wait(timeout=8) == 0 and not host.early and not host.p.stdout.read(1), "drain")
        finally:
            timer.cancel()
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=8)
            timer.join()


def preview(reply, data, args):
    im = reply["image"]
    h, w = im["height"], im["width"]
    check(reply["process_version"] == 2 and reply["tier"] == "live"
          and reply["generation"] == args["generation"] and im["geometry"] == args["geometry"]
          and im["color_space"] == "sRGB" and im["format"] == args["format"]
          and im["row_bytes"] == w * (8 if args["format"] == "rgba16" else 4), "preview_header")
    px = np.frombuffer(data, "<u2" if args["format"] == "rgba16" else "u1").reshape(h, w, 4)
    check(np.all(px[:, :, 3] == np.iinfo(px.dtype).max) and np.ptp(px[:, :, :3]) > 0, "preview_pixels")
    return px[:, :, :3]


def exported(reply, dest):
    check(reply["bytes"] == dest.stat().st_size and reply["color_space"] == "sRGB"
          and Path(reply["path"]).resolve() == dest, "export_header")
    with tifffile.TiffFile(dest) as tiff:
        page = tiff.pages[0]
        check(len(tiff.pages) == 1 and page.compression == 1 and page.photometric == 2
              and page.tags[34675].value[36:40] == b"acsp", "tiff_encoding")
        px = page.asarray()
    check(px.shape == (reply["height"], reply["width"], 3) and px.dtype == np.uint16
          and np.ptp(px) > 0, "tiff_pixels")
    dest.unlink()
    return px


def diff(a, b):
    check(a.shape == b.shape and a.dtype == b.dtype, "layout")
    pixels = components = peak = 0
    for i in range(0, len(a), 128):
        d = np.abs(a[i:i+128].astype(np.int32) - b[i:i+128])
        pixels += int(np.count_nonzero(d.any(axis=2)))
        components += int(np.count_nonzero(d))
        peak = max(peak, int(d.max()))
    return dict(pixels=pixels, components=components, max=peak)


def series(cfg, surface, steps):
    frames, records = [], []
    with session(cfg, r4.PARAMS) as (_, folder, sid, call, read):
        before = read()
        r4.check_params(before)
        for n, (state, arm) in enumerate(steps, 1):
            req = dict(r4.request(surface, arm, state), session=sid, generation=n)
            dest = folder / f"{n}.tif"
            if surface == "tiff16":
                req.update(path=str(dest), overwrite=False)
            reply, data = call(r4.METHOD[surface], **req)
            grid = reply["optical_dodge_burn"]
            hit = reply["print_cached"]
            check(reply["generation"] == n and type(hit) is bool and read() == before, "frame_state")
            check(grid["active"] is (arm == "brush") and type(grid["uploaded"]) is bool
                  and grid["bytes"] == 4 * grid["width"] * grid["height"]
                  and bool(grid["bytes"]) == grid["active"], "grid")
            if n == 1:
                check(not hit and grid["uploaded"], "not_cold")
            records.append(dict(hit=hit, uploaded=grid["uploaded"], grid=[grid["width"], grid["height"]]))
            frames.append(preview(reply, data, req) if surface == "preview" else exported(reply, dest))
    return frames, records


def geometry(cfg, surface, target):
    # Each series starts in its own process. The blank follows the cold target.
    (cold, blank), cr = series(cfg, surface, [(target, "brush"), (target, "blank")])
    states = [0, 0, target, 0] if surface == "preview" else [0, target]
    warm, wr = series(cfg, surface, [(s, "brush") for s in states])
    hot = warm[2 if surface == "preview" else 1]
    check(cr[0]["grid"] == wr[0]["grid"] and all(r["grid"] == wr[0]["grid"] for r in wr),
          "unstable_grid")
    check(diff(cold, blank)["pixels"] > 0 and diff(warm[0], cold)["pixels"] > 0, "no_effect")
    result = dict(size=list(cold.shape[1::-1]), cold=cr, warm=wr, hot_vs_cold=diff(hot, cold))
    if surface == "preview":
        check(wr[1]["hit"] and np.array_equal(warm[0], warm[1]) and np.array_equal(warm[0], warm[3]),
              "repeat_or_return")
        result.update(cold_stroke=r4.stroke(cold, blank), hot_stroke=r4.stroke(hot, blank))
    return result


def attempt(cfg, reject):
    with session(cfg, EDIT) as (host, _, sid, call, read):
        def render(n):
            args = dict(session=sid, tier="live", process_version=2, generation=n,
                        display="srgb", format="rgba8", long_edge=1920,
                        geometry=dict(crop=dict(x=.0625, y=.125, width=.8, height=.8), flipH=True),
                        adjustments=dict(enabled=True, exposure=.375))
            return preview(*call("render_view", **args), args)

        first = render(1)
        before = read()
        if reject:
            bad, data = host.call("set_params", dict(session=sid, delta=INVALID))
            check(bad.get("ok") is False and not data and "knee" in bad["error"]["message"], "knee")
        after = read()
        reply, data = host.call("set_params", dict(session=sid, delta=dict(exposure_baseline_ev=1.)))
        check(not data and type(reply.get("ok")) is bool, "next_reply")
        current = read()
        if reply["ok"]:
            check(reply["result"]["params"] == current, "next_readback")
        last = render(2) if reply["ok"] else None
    return first, before, after, current, last


def rejection(cfg):
    a, start, unchanged, expected, b = attempt(cfg, False)
    # The baseline changes in the readback but AE still uses its meter.
    check(start == unchanged and expected["auto_exposure"] and expected["exposure_baseline_ev"] == 1
          and b is not None and np.array_equal(a, b), "clean_control")
    c, before, after, current, d = attempt(cfg, True)
    check(start == before and np.array_equal(a, c), "different_initial_state")
    return dict(knee_rejected=True, rollback=before == after, changed_keys=sorted(
        key for key in INVALID if before.get(key) != after.get(key)),
        next_accepted=d is not None, next_ae=current["auto_exposure"],
        next_ev=current["exposure_baseline_ev"], next_params_match=current == expected,
        clean_change=diff(a, b), next_vs_clean=diff(d, b) if d is not None else None)


def main():
    parser = argparse.ArgumentParser()
    for name in ("host", "resources", "source", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    cfg = parser.parse_args()
    for key, path in vars(cfg).items():
        check(path.is_absolute(), "absolute_paths")
        setattr(cfg, key, path.resolve(strict=key != "out"))
    check(not cfg.out.is_relative_to(ROOT) and not cfg.out.is_relative_to(cfg.source.parent)
          and not cfg.out.is_relative_to(cfg.host.parent), "output_location")
    cfg.out.mkdir()
    cfg.backend = None
    cfg.deadline = time.monotonic() + 240
    report = dict(complete=False)
    try:
        report["rejection"] = rejection(cfg)
        for surface in ("preview", "tiff16"):
            report[surface] = {}
            for name, target in (("flip", 1), ("pan", 2)):
                report[surface][name] = geometry(cfg, surface, target)
        report["complete"] = True
    finally:
        (cfg.out / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = exc.__traceback__
        frames = []
        while tb:
            frames.append((tb.tb_frame.f_code.co_name, tb.tb_lineno))
            tb = tb.tb_next
        print("STOP", str(exc) if isinstance(exc, Stop) else type(exc).__name__, frames[-5:])
        sys.exit(2)
