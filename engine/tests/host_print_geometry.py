#!/usr/bin/env python3
"""A mapped PV2 print belongs to one visible-frame transform (P-39)."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from host_edit_evidence import EditEvidence
from host_proof import good, tiff_pixels
from host_smoke import Host, write_png


PARAMS = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2393",
              scan_film=False, auto_exposure=False, grain_seed=12403,
              grain_active=False, glare_active=False, print_grain_amount=0,
              halation_active=False, contrast_mask_active=False,
              # Keep the blank on the same separate exposure/curves path.
              enlarger_lens_blur=1, scanner_unsharp_amount=0, scanner_lens_blur=0,
              overscan_active=False, date_imprint_active=False, preview_long_edge=1600)
BRUSH = dict(kind="brush", enabled=True, invert=False, ev=1.5, strokes=[
    dict(points=[[.22, .28], [.26, .30]], radius=.08, feather=.35, erase=False)])
CROP = dict(x=.1, y=.15, width=.6, height=.6)
BASE = dict(crop=CROP, flipH=False)
TARGETS = dict(flip=dict(BASE, flipH=True), shift=dict(BASE, crop=dict(CROP, x=.3, y=.25)))


def request(sid, generation, geometry, brush, export_path=None):
    args = dict(session=sid, generation=generation, process_version=2, params=PARAMS,
                source_geometry={}, geometry=geometry, display="srgb", long_edge=0,
                adjustments=dict(opticalDodgeBurn=[BRUSH] if brush else []))
    if export_path is not None:
        args.update(tier="full", format="tiff16", path=str(export_path), overwrite=False,
                    color_space="sRGB", tiff_compression="none")
    else:
        args.update(tier="live", format="rgba16", export_intent=False)
    return args


def series(command, source, export, steps, evidence):
    # Each reference starts in its own process. Reusing a session, including
    # across preview and export, could make a stale image its own reference.
    host = Host(command)
    frames, hits, uploads = [], [], []
    try:
        evidence.observe(host)
        opened, _ = good(host, "open", dict(path=str(source), params=PARAMS, process_version=2))
        sid = opened["session"]
        assert opened["process_version"] == 2
        assert {k: opened["params"][k] for k in PARAMS} == PARAMS
        for n, (geometry, brush) in enumerate(steps, 1):
            path = source.with_name(f"frame-{n}.tif") if export else None
            args = request(sid, n, geometry, brush, path)
            result, data = good(host, "export_frame" if export else "render_view", args)
            assert result["generation"] == n
            assert good(host, "get_params", dict(session=sid))[0]["params"] == opened["params"]
            optical = result["optical_dodge_burn"]
            assert optical["active"] is brush
            if brush:
                assert (optical["width"], optical["height"], optical["bytes"]) == (320, 240, 320 * 240 * 4)
            hits.append(result["print_cached"])
            uploads.append(optical["uploaded"])
            if export:
                assert not data and result["bytes"] == path.stat().st_size
                rgb = tiff_pixels(path)
                path.unlink()
                assert len(rgb) == 192 * 144 * 6
                image = result
            else:
                assert (result["tier"], result["process_version"]) == ("live", 2)
                image = result["image"]
                assert image["geometry"] == geometry and image["format"] == "rgba16"
                assert len(data) == 192 * 144 * 8 and data[6::8] == data[7::8] == b"\xff" * (192 * 144)
                rgb = b"".join(data[i:i+6] for i in range(0, len(data), 8))
            assert (image["width"], image["height"], image["color_space"]) == (192, 144, "sRGB")
            frames.append(rgb)
        good(host, "close", dict(session=sid))
        return frames, hits, uploads
    finally:
        evidence.shutdown(host)


def check(command, source, export, name, target, evidence):
    (cold, blank), hits, uploads = series(command, source, export, [(target, True), (target, False)], evidence)
    assert hits[0] is False and uploads[0] is True and cold != blank
    (initial, repeat, hot, back), hits, uploads = series(
        command, source, export, [(g, True) for g in (BASE, BASE, target, BASE)], evidence)
    assert initial == repeat == back and initial != cold
    assert uploads == [True, False, False, False], uploads
    changed = sum(hot[i:i+6] != cold[i:i+6] for i in range(0, len(hot), 6))
    print("TIFF16" if export else "live", name, "changed pixels", changed, "print hits", hits, flush=True)
    return changed == 0 and hits == [False, True, False, False]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("host protocol checks require Python without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="clearroll-geometry-") as tmp:
        source = Path(tmp) / "gradient.png"
        write_png(source, 320, 240)
        command = [args.host, "--resources", args.resources]
        evidence = EditEvidence()
        results = {("TIFF16" if export else "live") + "_" + name:
                   check(command, source, export, name, target, evidence)
                   for export in (False, True) for name, target in TARGETS.items()}
        assert len(results) == 4 and all(results.values()), results
        evidence.report(list(results))
