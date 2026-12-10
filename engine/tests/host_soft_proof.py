#!/usr/bin/env python3
"""Real host live soft-proof parity test (WP-1F).

Verifies that on a saturated colour patch with default film:
  render_view(export_intent=True) == render_proof(tiff8) == export_frame(tiff8)
within <= 1 code value across every pixel, and that proof_stats + all 5 target
colour spaces behave consistently. Standard library only.
"""
import argparse
import os
from pathlib import Path
import struct
import sys
import tempfile
import zlib

from host_proof import good, tiff_pixels
from host_smoke import Host


def write_saturated_patch_png(path: str, width: int = 96, height: int = 64) -> None:
    """Write an 8-bit RGB PNG with vivid saturated colour patches + gradients."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            quad_x = x * 3 // width
            quad_y = y * 2 // height
            if quad_x == 0 and quad_y == 0:
                r, g, b = 255, 16, 16
            elif quad_x == 1 and quad_y == 0:
                r, g, b = 16, 255, 24
            elif quad_x == 2 and quad_y == 0:
                r, g, b = 20, 32, 255
            elif quad_x == 0 and quad_y == 1:
                r, g, b = 255, 240, 10
            elif quad_x == 1 and quad_y == 1:
                r, g, b = 255, 12, 220
            else:
                r = int(255 * x / max(1, width - 1))
                g = int(255 * y / max(1, height - 1))
                b = 200
            rows.extend((r, g, b))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def rgba_to_rgb(rgba: bytes) -> bytes:
    return bytes(v for i, v in enumerate(rgba) if i % 4 != 3)


def max_abs_diff(a: bytes, b: bytes) -> int:
    assert len(a) == len(b), (len(a), len(b))
    return max((abs(x - y) for x, y in zip(a, b)), default=0)


def exercise(host: Host, directory: Path) -> None:
    hello, _ = good(host, "hello")
    assert "export_intent" in hello.get("view_options", []), hello.get("view_options")

    source = directory / "saturated.png"
    write_saturated_patch_png(str(source), 96, 64)

    # Default film stock (Kodak Portra 400 + Endura), deterministic (Trap 1).
    params = {
        "auto_exposure": False,
        "grain_active": False,
        "halation_active": False,
        "glare_active": False,
    }
    opened, _ = good(host, "open", {"path": str(source), "params": params})
    sid = opened["session"]

    adjustments = {"enabled": True, "saturation": 35, "exposure": 0.3}
    geometry = {"crop": {"x": 0, "y": 0, "width": 1, "height": 1}, "angle": 0, "quarterTurns": 0, "flipH": False, "flipV": False}

    # Baseline non-soft-proof render_view should stay unchanged after soft-proofing.
    _, normal_before = good(host, "render_view", {
        "session": sid, "tier": "full", "display": "srgb", "format": "rgba8",
        "adjustments": adjustments, "geometry": geometry, "generation": 1,
    })

    for idx, space in enumerate(("sRGB", "display-p3", "adobe-rgb", "prophoto", "rec2020"), start=10):
        view_res, view_rgba = good(host, "render_view", {
            "session": sid,
            "tier": "full",
            "display": "srgb",
            "format": "rgba16",  # host must force rgba8 for soft-proof mode
            "export_intent": True,
            "color_space": space,
            "adjustments": adjustments,
            "geometry": geometry,
            "generation": idx,
        })
        assert view_res["image"]["format"] == "rgba8", view_res["image"]
        assert view_res["image"]["color_space"] == "sRGB", view_res["image"]
        assert view_res["proof_color_space"], view_res
        stats = view_res["proof_stats"]
        assert stats["pixels"] == 96 * 64, stats
        for key in ("moved_fraction", "outside_fraction", "clipped_fraction"):
            assert 0.0 <= stats[key] <= 1.0, (space, key, stats)

        proof_res, proof_rgba = good(host, "render_proof", {
            "session": sid,
            "source_path": str(source),
            "params": params,
            "adjustments": adjustments,
            "geometry": geometry,
            "format": "tiff8",
            "color_space": space,
            "display": "srgb",
            "long_edge": 0,
            "proof_long_edge": 96,
            "generation": idx + 100,
        })
        assert stats == proof_res["stats"], (space, stats, proof_res["stats"])
        diff_view_proof = max_abs_diff(rgba_to_rgb(view_rgba), rgba_to_rgb(proof_rgba))
        assert diff_view_proof <= 1, f"{space}: render_view(export_intent) vs render_proof diff={diff_view_proof}"

        if space == "sRGB":
            tiff_path = directory / "soft-proof-srgb.tif"
            good(host, "export_frame", {
                "session": sid,
                "source_path": str(source),
                "params": params,
                "adjustments": adjustments,
                "geometry": geometry,
                "format": "tiff8",
                "color_space": "sRGB",
                "long_edge": 0,
                "path": str(tiff_path),
                "overwrite": True,
            })
            tiff_rgb = tiff_pixels(tiff_path)
            diff_view_tiff = max_abs_diff(rgba_to_rgb(view_rgba), tiff_rgb)
            diff_proof_tiff = max_abs_diff(rgba_to_rgb(proof_rgba), tiff_rgb)
            assert diff_view_tiff <= 1, f"sRGB render_view(export_intent) vs TIFF8 diff={diff_view_tiff}"
            assert diff_proof_tiff <= 1, f"sRGB render_proof vs TIFF8 diff={diff_proof_tiff}"
            print(
                f"sRGB parity OK: view-vs-proof={diff_view_proof}, "
                f"view-vs-tiff8={diff_view_tiff}, proof-vs-tiff8={diff_proof_tiff}, "
                f"stats={stats}"
            )

    # Normal render_view after soft-proofing must match baseline byte-for-byte.
    traced, normal_after = good(host, "render_view", {
        "session": sid, "tier": "full", "display": "srgb", "format": "rgba8",
        "adjustments": adjustments, "geometry": geometry, "generation": 99, "trace_id": "soft-proof-99",
    })
    assert normal_before == normal_after, "soft-proof render_view mutated session state"
    assert traced["trace_id"] == "soft-proof-99" and traced["generation"] == 99
    stages = traced["trace_stages_ms"]
    assert set(stages) == {"film", "print", "view", "pack", "readback"}, stages
    assert all(0 <= duration <= traced["timings_ms"]["total"] for duration in stages.values()), stages
    assert stages["readback"] > 0, stages
    memory, _ = good(host, "memory_report")
    assert memory["peak_vram_bytes"] > 0, memory
    if sys.platform.startswith(("win", "linux")):
        assert memory["process_peak_rss_bytes"] >= memory["process_rss_bytes"] > 0, memory

    # Bad requests are rejected cleanly.
    for bad in ({"export_intent": "yes"}, {"export_intent": True, "color_space": "invalid-space"}):
        header, payload = host.call("render_view", {
            "session": sid, "tier": "live", "display": "srgb", "generation": 100, **bad,
        })
        assert not header.get("ok") and not payload, (bad, header)

    good(host, "close", {"session": sid})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="clearroll-soft-proof-") as tmp:
        os.environ["SPEKTRALAB_RESOURCES"] = args.resources
        host = Host([args.host, "--resources", args.resources])
        try:
            exercise(host, Path(tmp))
        finally:
            if host.p.poll() is None:
                try:
                    good(host, "shutdown")
                finally:
                    host.p.wait(timeout=20)
    print("host_soft_proof: PASS")


if __name__ == "__main__":
    main()
