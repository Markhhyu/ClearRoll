#!/usr/bin/env python3
"""A cold optical stroke must be rasterised against this shot's film canvas."""

import argparse
from array import array
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from host_edit_evidence import EditEvidence
from host_proof import good, tiff_pixels
from host_smoke import Host, write_png


PARAMS = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2393",
              grain_active=False, glare_active=False, halation_active=False, auto_exposure=False,
              overscan_active=True, overscan_format="135", overscan_frame_seed=7, overscan_camera_seed=3)
BRUSH = dict(kind="brush", ev=1.5, strokes=[dict(points=[[.22, .28], [.26, .30]],
                                                radius=.08, feather=.35)])


def sequence(host, photo, method, turn, warm, scaled=False):
    params = dict(PARAMS, preview_long_edge=800 if scaled else 1600)
    opened, _ = good(host, "open", dict(path=str(photo), params=params, process_version=2))
    sid = opened["session"]
    assert opened["process_version"] == 2 and all(opened["params"][k] == v for k, v in params.items())
    frames = []
    # Never render before the first stroke in the cold session. The other
    # session deliberately establishes the overscan layout without a stroke.
    for n, brush in enumerate(([False, True] if warm else [True, True, True]), 1):
        args = dict(session=sid, generation=n, process_version=2, source_geometry=dict(quarterTurns=turn),
                    adjustments=dict(opticalDodgeBurn=[BRUSH] if brush else []))
        if method == "export_frame":
            path = photo.with_suffix(".tiff")
            args.update(tier="full", format="tiff16", color_space="sRGB", tiff_compression="none",
                        path=str(path), overwrite=False)
        elif method == "render_view":
            args.update(tier="preview", format="rgba16", display="srgb")
        reply, data = good(host, method, args)
        assert reply["generation"] == n
        current = good(host, "get_params", dict(session=sid))[0]["params"]
        assert all(current[k] == v for k, v in params.items())
        image = reply.get("image", reply)
        w, h = image["width"], image["height"]
        if method == "export_frame":
            assert not data and path.stat().st_size == reply["bytes"]
            data = tiff_pixels(path)
            path.unlink()
            assert len(data) == w * h * 6
        elif method == "render_linear_print":
            assert reply["process_version"] == 2
            assert image["linear"] and image["format"] == "rgb32f" and image["color_space"] == "ProPhoto RGB"
            rgb = array("f", data)
            assert len(rgb) == w * h * 3 and all(map(math.isfinite, rgb)) and min(rgb) < max(rgb)
        else:
            assert reply["process_version"] == 2 and reply["tier"] == "preview"
            assert image["format"] == "rgba16" and len(data) == w * h * 8
            assert all(a == 65535 for a in array("H", data)[3::4])
        # These requests do not resize the output. Compute the grid from
        # this tier's actual raster, independent of the engine layout query.
        if scaled:
            assert (w, h) == (836, 772), (w, h)
            # Border rounding before a downscale gives a different row count.
            assert round(800 * image["source_height"] / image["source_width"]) != round(800 * h / w)
        else:
            assert (w, h) == ((309, 334) if turn else (334, 309)), (w, h)
        grid = reply["optical_dodge_burn"]
        assert grid["active"] is brush
        if brush:
            edge = 800 if scaled else 320
            gw, gh = (round(edge * side / max(w, h)) for side in (w, h))
            assert (grid["width"], grid["height"], grid["bytes"]) == (gw, gh, 4 * gw * gh), grid
            assert grid["uploaded"] == (warm or n == 1), grid
        else:
            assert not grid["uploaded"] and grid["width"] == grid["height"] == grid["bytes"] == 0
        assert reply["print_cached"] == (not warm and n > 1)
        frames.append(data)
    good(host, "close", dict(session=sid))
    return frames


def check_tier_switch(host, photo, live_reference):
    # The first full print after a live frame must not use the live border.
    # This fixture rounds to 830 rows at full and would yield 831 from live.
    params = dict(PARAMS, preview_long_edge=800)
    results = []
    for prewarm in (True, False):
        opened, _ = good(host, "open", dict(path=str(photo), params=params, process_version=2))
        sid = opened["session"]
        if prewarm:
            good(host, "render_view", dict(session=sid, tier="full", generation=1, process_version=2))
        else:
            _, live = good(host, "render_linear_print", dict(session=sid, generation=1, process_version=2,
                                                            adjustments=dict(opticalDodgeBurn=[BRUSH])))
            assert live == live_reference
        for n in (2, 3):
            reply, pixels = good(host, "render_view", dict(session=sid, tier="full", format="rgba16",
                                  process_version=2, generation=n, adjustments=dict(opticalDodgeBurn=[BRUSH])))
            assert reply["tier"] == "full" and reply["generation"] == n and reply["process_version"] == 2
            image, grid = reply["image"], reply["optical_dodge_burn"]
            assert (image["width"], image["height"], len(pixels)) == (942, 869, 942 * 869 * 8)
            assert (grid["width"], grid["height"]) == (900, 830), grid
            assert grid["uploaded"] == (n == 2) and reply["print_cached"] == (n == 3)
            results.append(pixels)
        good(host, "close", dict(session=sid))
    assert len(results) == 4 and all(frame == results[0] for frame in results)


def check_eviction(host, photo, reference):
    # Both preview sizes exceed this image. The host key stays identical,
    # but the engine discarded the tier (including its exposure map).
    checked = set()
    for operation in ("set_params", "snapshot", "retouch_sync"):
        opened, _ = good(host, "open", dict(path=str(photo), params=dict(PARAMS, preview_long_edge=1600),
                                           process_version=2))
        sid = opened["session"]
        for n in range(1, 4):
            args = dict(session=sid, generation=n, process_version=2,
                        adjustments=dict(opticalDodgeBurn=[BRUSH]))
            if n == 2:
                if operation == "retouch_sync":
                    good(host, operation, dict(session=sid, ops=[]))
                elif operation == "set_params":
                    good(host, operation, dict(session=sid, delta=dict(preview_long_edge=800)))
                else:
                    args["params"] = dict(preview_long_edge=800)
            reply, data = good(host, "render_linear_print", args)
            assert reply["generation"] == n and reply["process_version"] == 2
            current = good(host, "get_params", dict(session=sid))[0]["params"]
            assert current["preview_long_edge"] == (1600 if n == 1 or operation == "retouch_sync" else 800)
            grid = reply["optical_dodge_burn"]
            assert grid["active"] and grid["bytes"] == 320 * 296 * 4
            memory, _ = good(host, "memory_report")
            assert memory["persistent"]["print_exposure_map_bytes"] >= grid["bytes"]
            assert grid["uploaded"] == (n != 3) and reply["print_cached"] == (n == 3), (operation, n)
            assert data == reference, (operation, n)
            checked.add((operation, n))
        good(host, "close", dict(session=sid))
    assert len(checked) == 9


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("host protocol checks require Python without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    host = Host([args.host, "--resources", args.resources])
    evidence, cases = EditEvidence(), []
    try:
        evidence.observe(host)
        with TemporaryDirectory(prefix="clearroll-grid-") as tmp:
            source = Path(tmp) / "chart.png"
            write_png(str(source), 320, 214)
            for method, turn in (("render_linear_print", 0), ("render_view", 1), ("export_frame", 0)):
                first, second, third = sequence(host, source, method, turn, False)
                blank, reference = sequence(host, source, method, turn, True)
                assert first == second == third == reference and first != blank, method
                if method == "render_linear_print":
                    check_eviction(host, source, reference)
                    cases.append("eviction")
                cases.append(method)
                print(method, "first optical print matches stable and prewarmed results", flush=True)
            scaled = Path(tmp) / "scaled.png"
            write_png(str(scaled), 900, 600)
            first, second, third = sequence(host, scaled, "render_linear_print", 0, False, scaled=True)
            blank, reference = sequence(host, scaled, "render_linear_print", 0, True, scaled=True)
            assert first == second == third == reference and first != blank
            check_tier_switch(host, scaled, reference)
            cases.append("tier_switch")
            print("tier border rounding, live-to-full and same-size map recovery passed", flush=True)
    finally:
        evidence.shutdown(host)
    evidence.report(cases)
