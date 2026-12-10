#!/usr/bin/env python3
"""Compare PV2 preview, soft proof, and TIFF delivery through the host."""

import argparse
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from unittest.mock import patch

from host_cineon import directory as tiff_directory, pixels as tiff_pixels
from host_proof import good
from host_smoke import Host, write_png


def rgb_bytes(pixels, channel_bytes):
    stride = 4 * channel_bytes
    assert len(pixels) % stride == 0
    rgb_stride = 3 * channel_bytes
    rgb = bytearray(len(pixels) // stride * rgb_stride)
    for byte in range(rgb_stride):
        rgb[byte::rgb_stride] = pixels[byte::stride]
    return rgb


def exercise(host, photo, out, long_edge, vulkan_api, subject_mask):
    hello, _ = good(host, "hello")
    actual_api = hello["capabilities"]["backend"]["vulkan_api_version"]
    assert vulkan_api is None or actual_api == vulkan_api, hello
    assert hello["process_versions"] == [1, 2], hello["process_versions"]
    open_args = {
        "path": str(photo),
        "params": {
            "auto_exposure": False, "grain_active": False, "glare_active": False, "halation_active": False,
        },
    }
    opened, _ = good(host, "open", {**open_args, "process_version": 2})
    assert opened["process_version"] == 2
    session = opened["session"]
    recipe = {
        "session": session, "long_edge": long_edge, "tier": "full", "generation": 1,
        "adjustments": {
            "enabled": True, "exposure": -0.5, "saturation": 20,
            "localAdjustments": [
                {"kind": "linear", "x0": 0.25, "y0": 0.5, "x1": 0.75, "y1": 0.5,
                 "feather": 0.6, "exposure": 0.75},
                {"kind": "radial", "cx": 0.54, "cy": 0.52, "radius": 0.3,
                 "exposure": -0.65, "saturation": 20},
                {"kind": "brush", "exposure": 0.5,
                 "strokes": [{"points": [[0.3, 0.5], [0.63, 0.75]], "radius": 0.12}]},
            ],
        },
    }
    if subject_mask:
        recipe["adjustments"]["localAdjustments"].append({"kind": "subject", "feather": 0.35, "exposure": 0.5})
    for display in ("srgb", "display-p3"):
        view = {**recipe, "display": display}
        auto_header, automatic = good(host, "render_view", {**view, "format": "rgba16"})
        _, explicit = good(host, "render_view", {**view, "format": "rgba16", "process_version": 2})
        legacy_header, legacy = good(host, "render_view", {**view, "format": "rgba16", "process_version": 1})
        assert auto_header["process_version"] == 2 and legacy_header["process_version"] == 1
        assert automatic == explicit and explicit != legacy, "session did not retain its selected process version"
        header, displayed = good(host, "render_view", {**view, "format": "rgba8"})
        assert displayed != b"", header
        if subject_mask:
            adjustments = recipe["adjustments"]
            without_subject = {**adjustments, "localAdjustments": adjustments["localAdjustments"][:-1]}
            _, unmasked = good(host, "render_view", {**view, "format": "rgba8", "adjustments": without_subject})
            assert unmasked != displayed, "subject mask did not affect the preview"
        for depth, reference in ((8, displayed), (16, explicit)):
            recipe_at_depth = {**view, "color_space": display, "format": f"tiff{depth}"}
            path = out / f"{display}-{depth}.tif"
            written, _ = good(host, "export_frame", {**recipe_at_depth, "path": str(path)})
            data = path.read_bytes()
            assert data[:4] == b"II*\x00"
            fields, next_ifd = tiff_directory(data, struct.unpack_from("<I", data, 4)[0])
            assert fields[259][2] == 1 and next_ifd == 0
            saved = tiff_pixels(data, fields)
            assert saved == rgb_bytes(reference, depth // 8), (display, depth, written)
        image = header["image"]
        proof_edge = max(image["width"], image["height"])
        proof_equal = None
        if proof_edge <= 4096:
            proof_args = {**view, "color_space": display, "format": "tiff8", "proof_long_edge": proof_edge}
            _, proof = good(host, "render_proof", proof_args)
            assert proof == displayed, "preview and same-size proof differ"
            proof_equal = True
        print(json.dumps({"api": actual_api, "display": display, "size": [image["width"], image["height"]],
                          "preview_proof_equal": proof_equal, "preview_tiff8_equal": True,
                          "preview_tiff16_equal": True, "subject_mask_checked": subject_mask}))
    good(host, "close", {"session": session})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--photo", type=Path)
    parser.add_argument("--long-edge", type=int, default=640)
    parser.add_argument("--vulkan-api", choices=("1.0", "1.2"))
    parser.add_argument("--subject-mask", action="store_true", help="Exercise the real-image subject mask as well")
    args = parser.parse_args()
    env = {"SPEKTRAFILM_VULKAN_API": args.vulkan_api} if args.vulkan_api else {}
    with patch.dict(os.environ, env):
        host = Host([str(args.host), "--resources", str(args.resources)])
    try:
        with TemporaryDirectory(prefix="clearroll-pv2-") as temporary:
            root = Path(temporary)
            photo = args.photo.resolve() if args.photo else root / "synthetic.png"
            if args.photo is None:
                write_png(str(photo), 97, 71)
            exercise(host, photo, root, args.long_edge, args.vulkan_api, args.subject_mask or args.photo is None)
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
