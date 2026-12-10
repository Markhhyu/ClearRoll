#!/usr/bin/env python3
"""Lock legacy global and local grades to a known-good host before changing Layer 2."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from unittest.mock import patch

from host_cineon import directory as tiff_directory, pixels as tiff_pixels
from host_proof import good
from host_smoke import Host


def legacy_output(host, resources, photo, directory, vulkan_api, explicit=False):
    with patch.dict(os.environ, {
        "SPEKTRAFILM_VULKAN_API": vulkan_api,
        "SPEKTRAFILM_VULKAN_PIPELINE_CACHE": "off",
    }):
        host = Host([str(host), "--resources", str(resources)])

    try:
        hello, _ = good(host, "hello")
        actual_api = hello["capabilities"]["backend"]["vulkan_api_version"]
        assert actual_api == vulkan_api, f"expected Vulkan {vulkan_api}, host reported {actual_api}"
        version = {"process_version": 1} if explicit else {}
        opened, _ = good(host, "open", {
            **version,
            "path": str(photo),
            "params": {
                "auto_exposure": False, "grain_active": False,
                "glare_active": False, "halation_active": False,
            },
        })
        # These three weights cover analytical masks and the brushed grid.
        request = {
            **version,
            "session": opened["session"],
            "adjustments": {
                "exposure": 0.4, "saturation": 17,
                "localAdjustments": [
                    {"kind": "linear", "x0": 0.25, "y0": 0.5, "x1": 0.65, "y1": 0.5,
                     "feather": 0.6, "exposure": 0.37},
                    {"kind": "radial", "cx": 0.54, "cy": 0.52, "radius": 0.3,
                     "exposure": -0.65, "saturation": 20},
                    {"kind": "brush", "exposure": 0.5,
                     "strokes": [{"points": [[0.3, 0.5], [0.63, 0.75]], "radius": 0.12}]},
                ],
            },
            "tier": "full", "long_edge": 640, "generation": 1,
        }
        view = []
        for display in ("srgb", "display-p3"):
            header, pixels = good(host, "render_view", {**request, "display": display, "format": "rgba16"})
            image = header["image"]
            assert len(pixels) == image["width"] * image["height"] * 8, image
            assert max(image["width"], image["height"]) == 640, image
            view.append(pixels)
        neutral = {**request, "adjustments": {"exposure": 0.4, "saturation": 17}}
        _, global_only = good(host, "render_view", {**neutral, "display": "srgb", "format": "rgba16"})
        assert view[0] != global_only, "the legacy masks had no effect"

        proof_request = {
            **request, "display": "srgb", "color_space": "display-p3",
            "format": "tiff16", "proof_long_edge": 640,
        }
        proof_header, proof = good(host, "render_proof", proof_request)
        assert len(proof) == proof_header["image"]["width"] * proof_header["image"]["height"] * 4
        target = directory / "legacy.tiff"
        written, _ = good(host, "export_frame", {**proof_request, "path": str(target), "overwrite": True})
        data = target.read_bytes()
        assert data[:4] == b"II*\x00"
        fields, next_ifd = tiff_directory(data, struct.unpack_from("<I", data, 4)[0])
        assert fields[259][2] == 1 and next_ifd == 0
        exported = tiff_pixels(data, fields)
        assert len(exported) == written["width"] * written["height"] * 6
        good(host, "close", {"session": opened["session"]})
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
        return dict(zip(("srgb_view_rgba16", "p3_view_rgba16", "p3_soft_proof", "p3_export_tiff16"),
                        (*view, proof, exported)))
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("baseline-host", "baseline-resources", "host", "resources", "photo"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--explicit-version", action="store_true", help="Send process_version 1 to the candidate")
    env_api = os.environ.get("SPEKTRAFILM_VULKAN_API")
    parser.add_argument("--vulkan-api", choices=("1.0", "1.2"),
                        default=env_api if env_api in ("1.0", "1.2") else "1.2",
                        help="Vulkan API required from both the baseline and the candidate host")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="clearroll-layer2-legacy-") as temporary:
        directory = Path(temporary)
        baseline = legacy_output(args.baseline_host, args.baseline_resources, args.photo, directory, args.vulkan_api)
        candidate = legacy_output(args.host, args.resources, args.photo, directory, args.vulkan_api,
                                  explicit=args.explicit_version)
    for name, pixels in candidate.items():
        expected = baseline[name]
        assert pixels == expected, f"legacy Layer 2 pixels changed for {name}"
        print(json.dumps({"vulkan_api": args.vulkan_api, "output": name, "bytes": len(pixels), "different_bytes": 0,
                          "sha256": hashlib.sha256(pixels).hexdigest()}))


if __name__ == "__main__":
    main()
