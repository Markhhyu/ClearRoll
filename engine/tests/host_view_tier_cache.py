#!/usr/bin/env python3
"""Verify live resolution and recipe edits invalidate only their owned print tiers."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from host_proof import good
from host_smoke import Host, write_png


def exercise(host, photo, api, runs, expect_rebuild, versions):
    hello, _ = good(host, "hello")
    actual_api = hello["capabilities"]["backend"]["vulkan_api_version"]
    assert not api or api == actual_api, (api, actual_api)
    params = {
        "preview_long_edge": 800, "grain_active": False, "glare_active": False,
        "halation_active": False, "auto_exposure": False,
    }
    for process_version in versions:
        opened, _ = good(host, "open", {
            "path": str(photo), "params": params, "process_version": process_version,
        })
        session = opened["session"]
        metrics = []

        def frame(tier):
            args = {"session": session, "tier": tier, "format": "rgba16"}
            if tier == "full":
                args["long_edge"] = 1200
            return good(host, "render_view", args)

        full, reference = frame("full")
        assert not full["print_cached"]
        live, _ = frame("live")
        assert not live["print_cached"]
        assert max(live["image"]["width"], live["image"]["height"]) == 800
        for i in range(runs):
            edge = 960 if i % 2 == 0 else 800
            good(host, "set_params", {"session": session, "delta": {"preview_long_edge": edge}})
            # Exercise the implicit host tier switch used when the user changes
            # preview quality during editing, then returns to original detail.
            resized, _ = frame("live")
            assert not resized["print_cached"]
            assert max(resized["image"]["width"], resized["image"]["height"]) == edge
            started = perf_counter()
            confirm, output = frame("full")
            metrics.append(1000 * (perf_counter() - started))
            assert output == reference, "preview tier setting changed the full output"
            assert confirm["print_cached"] == (not expect_rebuild), "live-only setting invalidated the full print"

        memory, _ = good(host, "memory_report")
        print(json.dumps({
            "vulkan_api": actual_api, "process_version": process_version, "samples": runs,
            "full_print_cache_hits": 0 if expect_rebuild else runs,
            "full_after_live_resize_p95_ms": sorted(metrics)[math.ceil(len(metrics) * 0.95) - 1],
            "host_peak_rss_bytes": memory.get("process_peak_rss_bytes"),
            "gpu_pool_high_water_bytes": memory.get("pool", {}).get("frame_high_water_bytes"),
            "pixel_sha256": hashlib.sha256(reference).hexdigest(),
        }))
        for delta in (
            {"print_exposure": 1.5},
            {"exposure_compensation_ev": -0.5, "preview_long_edge": 960},
        ):
            good(host, "set_params", {"session": session, "delta": delta})
            changed, pixels = frame("full")
            assert not changed["print_cached"] and pixels != reference, delta
            again, repeated = frame("full")
            assert again["print_cached"] and repeated == pixels, delta
            reference = pixels
        if not expect_rebuild:
            assert "trim_idle_memory" in hello["methods"]
            trimmed, payload = good(host, "trim_idle_memory")
            assert not payload and trimmed["freed_bytes"] >= 0
            report, _ = good(host, "memory_report")
            assert report["pool"]["free_bytes"] == 0
            cached, pixels = frame("full")
            assert cached["print_cached"] and pixels == reference, "trim invalidated full print"
        good(host, "close", {"session": session})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--photo", type=Path)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--process-version", type=int, choices=(1, 2))
    parser.add_argument("--vulkan-api", choices=("1.0", "1.2"))
    parser.add_argument("--expect-rebuild", action="store_true", help="Run the same benchmark on the unfixed host")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    env = {"SPEKTRAFILM_VULKAN_API": args.vulkan_api} if args.vulkan_api else {}
    with patch.dict(os.environ, env):
        host = Host([str(args.host), "--resources", str(args.resources)])
    try:
        with TemporaryDirectory(prefix="clearroll-view-tier-") as directory:
            photo = args.photo.resolve() if args.photo else Path(directory) / "fixture.png"
            if args.photo is None:
                write_png(str(photo), 1200, 802)
            versions = (args.process_version,) if args.process_version else (1, 2)
            exercise(host, photo, args.vulkan_api, args.runs, args.expect_rebuild, versions)
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
