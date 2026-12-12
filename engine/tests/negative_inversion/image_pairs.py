"""End-to-end sampling checks using disposable DNG and RGB PNG files."""
import hashlib
import json
import math
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host_smoke import write_dng_without_preview


def write_scan(path, samples, bits, columns=3):
    def chunk(name, data):
        return (struct.pack(">I", len(data)) + name + data
                + struct.pack(">I", zlib.crc32(name + data)))

    assert len(samples) % columns == 0
    width, height = 20 * columns, 24 * (len(samples) // columns)
    header = struct.pack(">IIBBBBB", width, height, bits, 2, 0, 0, 0)
    pixels = bytearray()
    maximum = (1 << bits) - 1
    for y in range(height):
        pixels.append(0)
        for x in range(width):
            for channel in samples[(y // 24) * columns + x // 20]:
                pixels.extend(round(channel * maximum).to_bytes(bits // 8, "big"))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def runner(exe, resources, folder):
    def run(*args, error=None):
        result = subprocess.run([exe, resources, *args], cwd=folder, timeout=20,
                                capture_output=True, text=True, encoding="utf-8")
        if error:
            assert result.returncode != 0 and error in result.stderr, result.stderr
            return
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return run


def check(exe, resources, folder):
    run = runner(exe, resources, folder)
    example = run("--example")
    samples = [p["raw"] for p in example["patches"]]
    reference = [p["scan_srgb"] for p in example["patches"]]
    samples.append(example["base"])
    # Keep the target bands in oriented coordinates. Construct sensor values
    # independently using EXIF's eight coordinate maps, not LibRaw flip bits.
    patterns = [(0, 1, 1, 2), (2, 1, 1, 0), (1, 0, 2, 1), (1, 2, 0, 1)]
    orientation, pattern = 6, patterns[0]
    black, white = 512, 65535

    def pixel(x, y, green_offset=115):
        slot = 2 * (y % 2) + x % 2
        band_y = (y, y, 127-y, 127-y, x, x, 127-x, 127-x)[orientation - 1]
        level = samples[band_y // 32][pattern[slot]]
        offset = (1 if slot < 2 else -1) * green_offset if pattern[slot] == 1 else 0
        return black + round(level * (white - black)) + offset

    raw = folder / "翻拍 01.dng"
    scan = folder / "扫描图.png"

    def capture(sample):
        w, h = (96, 128) if orientation <= 4 else (128, 96)
        write_dng_without_preview(raw, w, h, sample=sample, orientation=orientation)
        data = raw.read_bytes()
        for number, kind, count, before, after in (
            (50714, 4, 1, 0, black),
            (50717, 4, 1, 65535, white),
            (33422, 1, 4, int.from_bytes(bytes(patterns[0]), "little"),
             int.from_bytes(bytes(pattern), "little")),
        ):
            tag = struct.pack("<HHII", number, kind, count, before)
            assert data.count(tag) == 1
            data = data.replace(tag, struct.pack("<HHII", number, kind, count, after))
        raw.write_bytes(data)

    capture(pixel)
    manifest = {k: example[k] for k in ("film", "source", "response")}
    manifest.update(base_rect=[12, 100, 20, 18], patches=[
        dict(kind=p["kind"], raw_rect=[7, 32*i + 5, 22, 18],
             scan_rect=[20*i + 2, 1, 15, 20])
        for i, p in enumerate(example["patches"])])
    path = folder / "选区.json"

    def hashes():
        return [hashlib.sha256(f.read_bytes()).digest() for f in (path, raw, scan)]

    def compare(error=None):
        path.write_text(json.dumps(manifest), encoding="utf-8")
        before = hashes()
        result = run("--images", path.name, raw.name, scan.name, error=error)
        assert hashes() == before, "source images or regions changed"
        return result

    for bits in (8, 16):
        write_scan(scan, reference, bits)
        report = compare()
        assert report["source"] == "synthetic"
        assert report["capture_size"] == [96, 128] and report["scan_size"] == [60, 24]
        assert report["scan_bits"] == bits and len(report["patches"]) == 3
        for i, row in enumerate(report["patches"]):
            assert max(abs(a-b) for a, b in zip(row["raw"], samples[i])) < 1/65535
            assert max(abs(a-b) for a, b in zip(row["scan_srgb"], reference[i])) <= .501/(2**bits-1)
        gray, skin = report["gray_axis_peak_255"], report["skin_channel_peak_255"]
        print(f"PNG{bits} gray={gray:.6f} skin={skin:.6f}")
        assert max(gray, skin) < (1.1 if bits == 8 else .08)
    # Test all four asymmetric CFA arrangements with a reduced code range.
    # Different bands alone catch vertical orientation errors. A distinct
    # dark strip on the right additionally detects horizontal mirroring.
    white = 16383
    for orientation in range(1, 9):
        for pattern in patterns:
            def marked(x, y):
                column = (x, 95-x, 95-x, x, y, 95-y, 95-y, y)[orientation - 1]
                return pixel(x, y) if column < 48 else black
            capture(marked)
            report = compare()
            assert report["capture_size"] == [96, 128]
            for expected, actual in zip(samples, [p["raw"] for p in report["patches"]] + [report["base"]]):
                assert math.dist(actual, expected) < 1 / (white - black), (orientation, pattern, actual)
            assert max(report["gray_axis_peak_255"], report["skin_channel_peak_255"]) < .25
            # The two green offsets cancel in the pooled RGB and in each
            # quadrant. Identify their sensor rows independently of EXIF.
            regions = [p["sampling"] for p in report["patches"]] + [report["base_sampling"]]
            for target, stats in zip(samples, regions):
                assert "green_rows" in stats, "missing green row diagnostic"
                rows = stats["green_rows"]
                center = round(target[1] * (white - black))
                delta = 115 if 0 in pattern[:2] else -115
                assert math.isclose(rows["red_row_mean"], (center+delta)/(white-black))
                assert math.isclose(rows["blue_row_mean"], (center-delta)/(white-black))
                assert math.isclose(rows["relative_difference"], 2*delta/center)
                assert math.isclose(rows["variance_fraction"], 1)
                assert stats["quadrant_relative_range"][1] < 1e-12
    print("32/32 orientation and Bayer combinations passed, inputs unchanged")
    orientation, pattern, white = 6, patterns[0], 65535
    # With identical greens there is no variance to decompose.
    capture(lambda x, y: pixel(x, y, green_offset=0))
    rows = compare()["base_sampling"]["green_rows"]
    assert rows["relative_difference"] == 0 and rows["variance_fraction"] is None
    capture(pixel)
    # Neutral brightness errors cancel in both R-G and B-G. Catch those
    # separately while keeping the chromatic and skin controls independent.
    reference[1] = [value + 11/255 for value in reference[1]]
    write_scan(scan, reference, 16)
    report = compare()
    assert report["gray_axis_peak_255"] < .08
    assert abs(report["gray_level_peak_255"] - 11) < .08, report
    print("Gray level offset", report["gray_level_peak_255"])
    reference[0][0] += 7/255
    reference[2][2] += 13/255
    write_scan(scan, reference, 16)
    report = compare()
    assert abs(report["gray_axis_peak_255"] - 7) < .08
    assert abs(report["skin_channel_peak_255"] - 13) < .08
    print("Injected offsets recovered", report["gray_axis_peak_255"], report["skin_channel_peak_255"])
    assert abs(report["gray_level_peak_255"] - 11) < .08
    manifest["patches"][0]["raw_rect"][2] = 21
    compare("even RAW")
    manifest["patches"][0]["raw_rect"][2] = 22
    manifest["base_rect"][0] = 90
    compare("outside image")
    manifest["base_rect"][0] = 12
    manifest["patches"][1]["scan_rect"][2] = 4.5
    compare("integer rectangle")
    manifest["patches"][1]["scan_rect"][2] = 15
    capture(lambda x, y: 65535 if (x, y) == (9, 80) else pixel(x, y))
    compare("patch 1: black or clipped")
    capture(lambda x, y: black if (x, y) == (100, 76) else pixel(x, y))
    compare("black or clipped sensor sample")
    capture(pixel)
    scan.write_bytes(b"not a PNG")
    compare("RGB PNG")
    assert {p.name for p in folder.iterdir()} == {path.name, raw.name, scan.name}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-pairs-") as tmp:
        check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(tmp))
