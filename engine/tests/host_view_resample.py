"""Check phase rejection and exact file-size proofing on the Vulkan host."""
import argparse
from pathlib import Path
import struct
import tempfile
import zlib

from host_proof import good, tiff_pixels
from host_smoke import Host


def stripe_png(path, phase):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    width = height = 128
    row = b"\0" + bytes(level for x in range(width)
                        for level in [80 if x % 4 == phase else 192] * 3)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
                     chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))


def inner(samples, channels):
    return [samples[(y * 32 + x) * channels] for y in range(4, 28) for x in range(4, 28)]


def exercise(host, root):
    preview_phases, export_phases = [], []
    for phase in (0, 1):
        path = root / f"stripes-{phase}.png"
        stripe_png(path, phase)
        opened, _ = good(host, "open", {"path": str(path)})
        sid = opened["session"]
        common = {"session": sid, "no_film": True, "long_edge": 32}
        # Full-sized views must still carry individual source stripes.
        full, raster = good(host, "render_view", {**common, "long_edge": 0, "format": "rgba8"})
        assert (full["image"]["width"], full["image"]["height"]) == (128, 128)
        assert len(set(raster[:16:4])) == 2
        preview, rgba = good(host, "render_view", {**common, "format": "rgba8"})
        assert (preview["image"]["width"], preview["image"]["height"]) == (32, 32)
        preview_phases.append(inner(rgba, 4))
        target = root / f"stripes-{phase}.tif"
        file = {**common, "color_space": "sRGB", "format": "tiff16"}
        written, _ = good(host, "export_frame", {**file, "path": str(target)})
        assert (written["width"], written["height"]) == (32, 32)
        rgb16 = [value[0] for value in struct.iter_unpack("<H", tiff_pixels(target))]
        export_phases.append(inner(rgb16, 3))
        proof, proof_pixels = good(host, "render_proof", {**file, "proof_long_edge": 32})
        assert (proof["file_width"], proof["file_height"]) == (32, 32)
        assert max(abs((v + 128) // 257 - g) for v, g in zip(rgb16[::3], proof_pixels[::4], strict=True)) <= 1
        if phase == 0:
            live = {**common, "tier": "live", "process_version": 2, "generation": 1}
            captured, _ = good(host, "render_linear_print", live)
            plan, _ = good(host, "prepare_linear_view", {
                **live, "print_width": captured["image"]["width"], "print_height": captured["image"]["height"],
            })
            assert plan["geometry"][-1]["resize_filter"] == "mitchell"
            assert (plan["width"], plan["height"]) == (32, 32)
        good(host, "close", {"session": sid})

    delta_preview = max(abs(a - b) for a, b in zip(*preview_phases, strict=True))
    delta_export = max(abs(a - b) for a, b in zip(*export_phases, strict=True))
    print(f"4x stripe phase difference: preview={delta_preview}/255, export={delta_export}/65535")
    assert delta_preview <= 2, "preview aliases source stripe phase"
    assert delta_export <= 384, "export aliases source stripe phase"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    host = Host([args.host, "--resources", args.resources])
    try:
        with tempfile.TemporaryDirectory(prefix="clearroll-resample-") as tmp:
            exercise(host, Path(tmp))
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
