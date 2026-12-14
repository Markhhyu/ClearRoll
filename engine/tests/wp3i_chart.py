"""WP-3I S-1/S-2. Compare one private DNG against measured 24-patch Lab D50 values."""
import argparse
import json
import math
import mmap
import os
from pathlib import Path
import shutil
import struct
import tempfile
import threading

import wp3i_verify as verify


def validate(plan):
    reference = plan["lab_d50"]
    centers = plan["centers"]
    if plan["light"] not in ("daylight", "warm") or not isinstance(plan["reference"], str) or not plan["reference"].strip():
        raise ValueError("specify daylight or warm and the reference source")
    if not isinstance(centers, list) or not isinstance(reference, list) or len(centers) != 24 or len(reference) != 24:
        raise ValueError("expected 24 centers and Lab D50 values in matching order")
    for index, (point, lab) in enumerate(zip(centers, reference)):
        if not isinstance(point, list) or len(point) != 2 or not all(type(v) is int for v in point):
            raise ValueError("centers must be integer [x,y] pixels")
        if any(abs(x - point[0]) < 9 and abs(y - point[1]) < 9 for x, y in centers[:index]):
            raise ValueError("overlapping patch samples")
        if (not isinstance(lab, list) or len(lab) != 3 or not all(type(v) in (int, float) and math.isfinite(v) for v in lab)
                or not 0 <= lab[0] <= 100 or max(map(abs, lab[1:])) > 200):
            raise ValueError("invalid Lab D50 reference")


def linear(code):
    # Match engine/host/output.cpp including the linear ProPhoto toe.
    value = code / 65535
    return value / 16 if value < 16 / 512 else value ** 1.8


def patches(path, centers):
    with path.open("rb") as src, mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ) as data:
        width, height, order, rows, offsets, _ = verify.tiff16_layout(data)
        rgb = struct.Struct(order + "HHH")
        result = []
        for x, y in centers:
            if not (4 <= x < width - 4 and 4 <= y < height - 4):
                raise ValueError(f"9x9 sample at {(x, y)} outside {width}x{height}")
            samples = []
            for row in range(y - 4, y + 5):
                start = offsets[row // rows] + (row % rows * width + x - 4) * 6
                samples.extend(rgb.iter_unpack(data[start:start + 9 * 6]))
            mean = [math.fsum(map(linear, channel)) / 81 for channel in zip(*samples)]
            result.append({"lab": verify.to_lab_prophoto(mean),
                           "clipped_channels": sum(v in (0, 65535) for pixel in samples for v in pixel)})
        return [width, height], result


def scores(samples, reference):
    errors = [verify.delta_e00(s["lab"], ref) for s, ref in zip(samples, reference, strict=True)]
    return {"median": verify.percentile(errors, 50), "p95": verify.percentile(errors, 95),
            "patches": [dict(s, delta_e00=e) for s, e in zip(samples, errors)]}


def compare(plan, pair):
    default, dual = pair["decoder"], pair["dng-dual"]
    if default["size"] != dual["size"]:
        raise ValueError("render dimensions changed")
    limits = (2.0, 4.0) if plan["light"] == "daylight" else (2.5, 5.0)
    metrics = ("median", "p95")
    return {"light": plan["light"], "reference": plan["reference"], "results": pair,
            "centers": plan["centers"], "lab_d50": plan["lab_d50"],
            "both_lower": all(dual[k] < default[k] for k in metrics),
            "reduction_percent": {k: 100 * (1 - dual[k] / default[k]) if default[k] else None for k in metrics},
            "estimated_limits": dict(zip(metrics, limits)),
            "within_estimated_limits": all(dual[k] <= limit for k, limit in zip(metrics, limits))}


def measure(host, photo, plan, directory):
    pair = {}
    for mode in ("decoder", "dng-dual"):
        decode = {} if mode == "decoder" else {"color_calibration": mode}
        opened = verify.open_session(host, photo, decode=decode)
        if not opened.ok:
            raise RuntimeError(opened.message)
        session = opened.result["session"]
        try:
            meta = opened.result["metadata"]["color_calibration"]
            matrices = [meta.get(key) for key in ("gain", "camera_to_output")]
            applied = (meta.get("matrices_from") == "camera_to_output"
                       and all(m and len(m) == 9 and all(map(math.isfinite, m)) for m in matrices))
            if (not meta.get("available") or meta["requested"] != mode or applied != (mode == "dng-dual")
                    or (mode == "decoder" and any(m is not None for m in matrices))):
                raise RuntimeError(f"unexpected calibration report: {meta}")
            output = directory / "render.tiff"
            saved = verify.export_prophoto16(host, session, output)
            if not saved.ok:
                raise RuntimeError(saved.message)
            size, samples = patches(output, plan["centers"])
            pair[mode] = {"size": size, "applied": applied, **scores(samples, plan["lab_d50"])}
        finally:
            verify.close(host, session)
    return compare(plan, pair)


def run(args, plan):
    validate(plan)
    with tempfile.TemporaryDirectory(prefix="clearroll-chart-") as tmp:
        directory = Path(tmp)
        photo = directory / "chart.dng"
        shutil.copyfile(args.dng, photo)
        host = verify.Host([str(args.host), "--resources", str(args.resources)],
                           # Both samples must use the same demosaicer to isolate the color matrix.
                           env={**os.environ, "LOCALAPPDATA": tmp, "APPDATA": tmp, "XDG_CACHE_HOME": tmp,
                                "SPEKTRAFILM_GPU_DEMOSAIC": "0"})
        deadline = threading.Timer(300, host.p.kill)
        deadline.start()
        try:
            hello = verify.call(host, "hello")
            if not hello.ok or hello.result["backend"]["render_core"] != "native-vulkan":
                raise RuntimeError("expected the native Vulkan host")
            result = measure(host, photo, plan, directory)
            verify.call(host, "shutdown")
            if host.p.wait(timeout=10):
                raise RuntimeError("host exited with an error")
            return result
        finally:
            deadline.cancel()
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("host", "resources", "dng", "plan"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    report = run(args, json.loads(args.plan.read_text(encoding="utf-8-sig")))
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["both_lower"] else 3)
