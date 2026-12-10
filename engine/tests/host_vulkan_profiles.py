#!/usr/bin/env python3
"""Compare both Vulkan profiles on a real RAW and verify the modern kernels ran."""

import argparse
import json
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np

from host_proof import good
from host_smoke import Host


def render(executable, resources, raw, api, optical, long_edge):
    with patch.dict(os.environ, {
        "SPEKTRAFILM_VULKAN_API": api,
        "SPEKTRAFILM_VULKAN_STAGING_BYTES": "4194304",
        "SPEKTRAFILM_VULKAN_PIPELINE_CACHE": "off",
        "SPEKTRAFILM_TRANSFER_TIMINGS": "1",
    }):
        os.environ.pop("SPK_V2_REFERENCE_OPTICAL", None)
        if optical:
            os.environ["SPK_V2_REFERENCE_OPTICAL"] = "1"
        host = Host([str(executable), "--resources", str(resources)])

    try:
        hello, _ = good(host, "hello")
        assert hello["backend"]["available"], hello["backend"]
        negotiated = hello["capabilities"]["backend"].get("vulkan_api_version")
        if api != "auto":
            assert negotiated == api, (api, negotiated)
        opened, _ = good(host, "open", {
            "path": str(raw),
            "params": {
                "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura",
                "auto_exposure": False, "grain_active": False, "glare_active": False,
            },
        })
        assert opened["width"] * opened["height"] >= 32_000_000, opened
        frame, pixels = good(host, "render_view", {
            "session": opened["session"], "tier": "full", "format": "rgba16",
            "display": "srgb", "long_edge": long_edge, "generation": 1,
            "trace_id": "vulkan-profile-comparison", "adjustments": {"exposure": 0.25},
        })
        image = frame["image"]
        assert len(pixels) == image["width"] * image["height"] * 8, image
        expected_edge = max(opened["width"], opened["height"])
        if long_edge:
            expected_edge = min(long_edge, expected_edge)
        assert max(image["width"], image["height"]) == expected_edge, image
        good(host, "close", {"session": opened["session"]})
        good(host, "shutdown")
        assert host.p.wait(timeout=20) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=20)

    log = "\n".join(host.stderr)
    if api == "1.2":
        assert '"vulkan_transfer_ring":"upload"' in log, "upload ring did not run"
        assert '"vulkan_transfer_ring":"read"' in log, "readback ring did not run"
        assert '"vulkan_pipeline":"spk_view_grade_push"' in log or \
               '"vulkan_pipeline":"spk_view_grade_compact"' in log, "push constants did not run"
        assert any(f'"vulkan_pipeline":"{kernel}_image' in log for kernel in (
            "spk_lut2d_cubic", "spk_upsample_expose")), "2D texture LUT did not run"
        if not optical:
            assert '"vulkan_pipeline":"spk_minilab_image' in log, "3D texture LUT did not run"
    elif api == "1.0":
        assert '"vulkan_transfer_ring"' not in log and '_push"' not in log and '_image"' not in log, log
    return image, np.frombuffer(pixels, dtype="<u2"), frame["timings_ms"]["total"]


def compare(a, b):
    image_a, frame_a, time_a = a
    image_b, frame_b, time_b = b
    assert image_a == image_b, (image_a, image_b)
    max_codes = different_channels = channels_over_one_code = 0
    for start in range(0, frame_a.size, 1_048_576):
        span = slice(start, start + 1_048_576)
        delta = np.abs(frame_a[span].astype(np.int32) - frame_b[span])
        max_codes = max(max_codes, int(delta.max()))
        different_channels += int(np.count_nonzero(delta))
        channels_over_one_code += int(np.count_nonzero(delta > 1))
    return {
        "max_codes": max_codes, "different_channels": different_channels,
        "channels_over_one_code": channels_over_one_code, "channels": int(frame_a.size),
        "a_host_ms": time_a, "b_host_ms": time_b, "width": image_b["width"], "height": image_b["height"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("--host", "--resources", "--raw"):
        parser.add_argument(option, type=Path, required=True)
    parser.add_argument("--baseline-host", type=Path)
    parser.add_argument("--baseline-resources", type=Path)
    parser.add_argument("--long-edge", type=int, default=2560, help="0 for native output size")
    args = parser.parse_args()
    if bool(args.baseline_host) != bool(args.baseline_resources):
        parser.error("--baseline-host and --baseline-resources must be supplied together")
    failed = False
    for optical in (True, False):
        label = "optical" if optical else "minilab"
        legacy = render(args.host, args.resources, args.raw, "1.0", optical, args.long_edge)
        modern = render(args.host, args.resources, args.raw, "1.2", optical, args.long_edge)
        result = compare(legacy, modern)
        print(json.dumps({"path": label, "comparison": "1.0 vs 1.2", **result}), flush=True)
        failed |= result["max_codes"] > 1
        if args.baseline_host:
            baseline = render(args.baseline_host, args.baseline_resources, args.raw, "auto", optical, args.long_edge)
            result = compare(baseline, legacy)
            print(json.dumps({"path": label, "comparison": "baseline vs 1.0", **result}), flush=True)
            failed |= result["max_codes"] != 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
