#!/usr/bin/env python3
"""Verify the live viewport's PV2 print before Layer 2 or geometry."""

import argparse
from array import array
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from host_proof import good
from host_smoke import Host, write_png


def exercise(host, photo, preview_edge):
    hello, _ = good(host, "hello")
    assert "render_linear_print" in hello["methods"], hello["methods"]
    assert "prepare_linear_view" in hello["methods"], hello["methods"]
    params = {"grain_active": False, "glare_active": False, "halation_active": False, "auto_exposure": False}
    if preview_edge is not None:
        params["preview_long_edge"] = preview_edge
    opened, _ = good(host, "open", {"path": str(photo), "process_version": 2, "params": params})
    session = opened["session"]
    request = {"session": session, "generation": 7}

    def snapshot(extra=None):
        header, payload = good(host, "render_linear_print", {**request, **(extra or {})})
        image = header["image"]
        assert header["generation"] == 7 and header["process_version"] == 2, header
        assert image["format"] == "rgb32f" and image["color_space"] == "ProPhoto RGB" and image["linear"], image
        assert image["row_bytes"] == image["width"] * 12, image
        assert len(payload) == image["height"] * image["row_bytes"] > 0, image
        values = array("f")
        values.frombytes(payload)
        assert all(math.isfinite(v) for v in values) and min(values) != max(values)
        return header, payload

    first, original = snapshot()
    assert not first["print_cached"], first
    image = first["image"]
    plan_params = {
        **request, "print_width": image["width"], "print_height": image["height"],
        "geometry": {"quarterTurns": 1, "flipV": True},
        "adjustments": {"localAdjustments": [{"kind": "linear", "exposure": -0.5}]},
        "display": "display-p3", "long_edge": 96,
    }
    plan, tables = good(host, "prepare_linear_view", plan_params)
    assert plan["generation"] == 7 and plan["height"] == 96 and plan["width"] < 96
    assert plan["geometry"][0]["turns"] == 1 and plan["geometry"][0]["flips"] == 2
    assert plan["geometry"][-1]["height"] == 96 and plan["geometry"][-1]["turns"] == 0
    transform = plan["transform"]
    gamut = transform["gamut_compress"]
    assert transform["target_color_space"] == "Display P3" and transform["target_cctf_mode"] == 0
    assert gamut["algorithm"] == "cam16ucs" and gamut["lightness_compression_active"]
    assert plan["cmax_bytes"] == 4 * gamut["cmax_rows"] * gamut["cmax_cols"]
    assert plan["layer_count"] == 1 and plan["layer_bytes"] == 128 * 4 and plan["mask_bytes"] == 4
    assert len(tables) == plan["cmax_bytes"] + plan["layer_bytes"] + plan["mask_bytes"]
    output, _ = good(host, "render_view", plan_params)
    assert (plan["width"], plan["height"]) == (output["image"]["width"], output["image"]["height"])
    updated, same_print = snapshot({"geometry": {"quarterTurns": 1}, "adjustments": {"exposure": 1.5}})
    assert updated["print_cached"] and updated["image"] == first["image"] and original == same_print

    reprinted, different_print = snapshot({"params": {"print_exposure": 2.0}})
    assert not reprinted["print_cached"] and different_print != original, reprinted
    no_film, decoded = snapshot({"no_film": True})
    assert not no_film["print_cached"] and decoded != different_print, no_film

    for delta in ({"process_version": 1}, {"tier": "full"}, {"no_film": "true"}):
        refused, payload = host.call("render_linear_print", {**request, **delta})
        assert not refused["ok"] and not payload and refused["error"]["code"] == "bad_request", refused
    good(host, "close", {"session": session})
    print(f"PV2 live RGB32F staging passed at {image['width']}x{image['height']} "
          f"from {image['source_width']}x{image['source_height']}")


def optical_canvas(host, photo):
    """The first grid must use the same film canvas as subsequent renders."""
    write_png(str(photo), 320, 214)
    params = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2393", grain_active=False,
                  glare_active=False, halation_active=False, auto_exposure=False, overscan_active=True,
                  overscan_format="135", overscan_frame_seed=7, overscan_camera_seed=3)
    layer = dict(kind="brush", ev=1.5, strokes=[dict(points=[[.22, .28], [.26, .30]],
                                                   radius=.08, feather=.35)])

    def sequence(flips):
        opened, _ = good(host, "open", dict(path=str(photo), process_version=2, params=params))
        sid = opened["session"]
        frames = []
        for i, flip in enumerate(flips):
            request = dict(session=sid, generation=i, geometry=dict(flipH=flip),
                           adjustments=dict(opticalDodgeBurn=[layer]))
            reply, data = good(host, "render_linear_print", request)
            grid = reply["optical_dodge_burn"]
            image = reply["image"]
            w, h = image["source_width"], image["source_height"]
            assert w > 320 and h > 214 and w > h, image
            assert grid["active"] and (grid["width"], grid["height"]) == (320, round(320 * h / w)), grid
            assert grid["uploaded"] == (i == 0), grid
            assert reply["print_cached"] == (i > 0 and flip == flips[i - 1]), reply
            frames.append(data)
        good(host, "close", {"session": sid})
        return frames

    original, repeat, flipped, restored = sequence([False, False, True, False])
    assert original == repeat == restored and flipped != original
    assert flipped == sequence([True])[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--photo", type=Path)
    parser.add_argument("--preview-edge", type=int)
    args = parser.parse_args()
    host = Host([str(args.host), "--resources", str(args.resources)])
    try:
        with TemporaryDirectory(prefix="clearroll-linear-print-") as directory:
            if args.photo:
                photo = args.photo.resolve()
            else:
                photo = Path(directory) / "chart.png"
                write_png(str(photo), 127, 97)
            exercise(host, photo, args.preview_edge)
            optical_canvas(host, Path(directory) / "gate.png")
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
