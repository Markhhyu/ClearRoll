#!/usr/bin/env python3
"""Measure the existing view crop as a bounded 100% region of a cached full print."""

import argparse
import json
import math
import os
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np

from host_proof import good
from host_smoke import Host


def crop_for_region(full_width, full_height, x, y, width, height, turned):
    turns = 1 if turned else 0
    if turned:
        x, y, width, height = y, full_width - x - width, height, width
        full_width, full_height = full_height, full_width
    return {
        "quarterTurns": turns,
        "crop": {"x": x / full_width, "y": y / full_height,
                 "width": width / full_width, "height": height / full_height},
    }


def check(host, photo, process_version, optical, rotated, runs, edge):
    params = {
        "grain_active": optical, "grain_seed": 121, "halation_active": optical, "glare_active": optical,
        **({"antihalation_removed": True, "halation_amount": 4.0, "striped": True} if optical else {}),
    }
    opened, _ = good(host, "open", {"path": str(photo), "params": params, "process_version": process_version})
    session = opened["session"]
    base = {"session": session, "tier": "full", "format": "rgba16", "display": "srgb",
            "geometry": {"quarterTurns": 1 if rotated else 0}}
    try:
        full, _ = good(host, "render_view", base)
        film_blur = None
        if optical:
            progress, _ = good(host, "progress", {"session": session})
            film_blur = next(stage for segment in progress["strip_segments"] for stage in segment["stages"]
                             if stage["name"] == "film_blurs")
            assert not film_blur["band_able"], film_blur
        height, width = full["image"]["height"], full["image"]["width"]
        assert min(width, height) >= edge
        rw, rh = edge, edge * 2 // 3
        regions = [
            (0, 0), (width - rw, 0), (0, height - rh), (width - rw, height - rh),
            (width // 2 - rw // 2, height // 2 - rh // 2),
        ]
        times = {"full": [], "roi": []}

        def render(name, request):
            start = perf_counter()
            header, payload = good(host, "render_view", request)
            times[name].append(1000 * (perf_counter() - start))
            assert header["print_cached"], header
            image = header["image"]
            return np.frombuffer(payload, dtype="<u2").reshape(image["height"], image["width"], 4)

        bounds = [0] * len(regions)
        seam = 0
        for run in range(runs):
            whole = render("full", base)
            for i, (x, y) in enumerate(regions):
                request = {**base, "geometry": crop_for_region(width, height, x, y, rw, rh, rotated)}
                roi = render("roi", request)
                expected = whole[y:y + rh, x:x + rw, :].astype(np.int32)
                difference = np.abs(roi.astype(np.int32) - expected)
                bounds[i] = max(bounds[i], int(difference.max()))
                if run == 0 and i == 4:
                    # Separate neighbouring crop requests must agree where the
                    # rectangles overlap, including on the final output columns.
                    ax = x + rw - 16
                    an = {**base, "geometry": crop_for_region(width, height, ax, y, rw, rh, rotated)}
                    start, payload = good(host, "render_view", an)
                    assert start["print_cached"]
                    adjacent = np.frombuffer(payload, dtype="<u2").reshape(rh, rw, 4)
                    seam = int(np.abs(roi[:, -16:].astype(np.int32) - adjacent[:, :16]).max())

        p95 = {key: sorted(values)[math.ceil(len(values) * 0.95) - 1] for key, values in times.items()}
        max_code = max(bounds)
        estimate = 1 - p95["roi"] / p95["full"]
        return {
            "process_version": process_version, "optical_effects": optical, "rotated": rotated,
            "film_blur_resolution": film_blur["resolution"] if film_blur else None,
            "full_size": [width, height], "roi_size": [rw, rh], "samples": runs,
            "roi_max_code_delta_by_region": bounds, "overlap_max_code_delta": seam,
            "roi_max_abs": max_code / 65535, "cached_full_p95_ms": p95["full"], "roi_p95_ms": p95["roi"],
            "fraction_saved": estimate, "pixel_gate_passed": max(max_code, seam) / 65535 < 1e-4,
            "speed_gate_passed": estimate >= 0.30,
        }
    finally:
        good(host, "close", {"session": session})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, type=Path)
    parser.add_argument("--resources", required=True, type=Path)
    parser.add_argument("--photo", required=True, type=Path)
    parser.add_argument("--vulkan-api", required=True, choices=("1.0", "1.2"))
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--edge", type=int, default=1280)
    args = parser.parse_args()
    if args.runs < 1 or args.edge < 128:
        parser.error("expected positive runs and an edge of at least 128")
    with patch.dict(os.environ, {"SPEKTRAFILM_VULKAN_API": args.vulkan_api}):
        host = Host([str(args.host), "--resources", str(args.resources)])
    try:
        hello, _ = good(host, "hello")
        api = hello["capabilities"]["backend"]["vulkan_api_version"]
        assert api == args.vulkan_api, (api, args.vulkan_api)
        for process_version in (1, 2):
            for optical, rotated in ((False, False), (True, False), (True, True)):
                result = check(host, args.photo.resolve(), process_version, optical, rotated, args.runs, args.edge)
                print(json.dumps({"vulkan_api": api, **result}), flush=True)
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
