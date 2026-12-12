"""Check PNG colour precedence and transfer before reference patch averaging."""
import json
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan


def check(run, folder, resources):
    example = run("--example")
    raw, scan, spec = (folder / name for name in ("capture.dng", "scan.png", "regions.json"))
    bands = [p["raw"] for p in example["patches"]] + [example["base"]]

    def pixel(x, y):
        return round(65535 * bands[y // 32][(0, 1, 1, 2)[2*(y % 2) + x % 2]])

    write_dng_without_preview(raw, 96, 128, sample=pixel, orientation=1)
    manifest = {k: example[k] for k in ("film", "source", "response")}
    manifest.update(base_rect=[0, 100, 16, 16], patches=[
        dict(kind=p["kind"], raw_rect=[0, 32*i, 16, 16], scan_rect=[x, 0, 20, 20])
        for i, (p, x) in enumerate(zip(example["patches"], (0, 10, 40)))])
    spec.write_text(json.dumps(manifest), encoding="utf-8")
    samples = [[0, .002, .18], [1, .5, .8], [.25, .75, .004]]

    def measure(tags, bits=16, error=None):
        write_scan(scan, samples, bits, tags=tags)
        before = scan.read_bytes()
        report = run("--images", spec.name, raw.name, scan.name, error=error)
        assert scan.read_bytes() == before
        return report

    primaries = (b"cHRM", struct.pack(">8I", 31270, 32900, 64000, 33000, 30000, 60000, 15000, 6000))
    linear = (b"gAMA", struct.pack(">I", 100000))
    srgb = (b"sRGB", bytes(1))
    cicp = (b"cICP", bytes((1, 13, 0, 1)))
    hdr = (b"cICP", bytes((9, 16, 0, 1)))
    icc = (b"iCCP", b"scan\0\0" + zlib.compress((resources / "io" / "sRGB.icc").read_bytes()))
    measure([hdr], error="unsupported PNG cICP")

    def encode(v):
        return v * 12.92 if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055

    for bits in (8, 16):
        levels = (1 << bits) - 1
        expected = [[encode(round(v * levels) / levels) for v in row] for row in samples]
        # The second rectangle straddles the first two bands in equal proportions.
        expected[1] = [(a+b)/2 for a, b in zip(expected[0], expected[1])]
        for tags in ([linear, primaries], [(b"cICP", bytes((1, 8, 0, 1))), srgb]):
            report = measure(tags, bits)
            assert report["scan_color"] == "linear-srgb-to-srgb"
            peak = max(abs(v-ref)*255 for patch, row in zip(report["patches"], expected)
                       for v, ref in zip(patch["scan_srgb"], row))
            print(f"{tags[0][0].decode()} PNG{bits} quantized analytic peak={peak:.6f}")
            assert peak <= .501 * 255 / 65535

    baseline = measure([])
    for tags, mode in [
        ([primaries, (b"gAMA", struct.pack(">I", 45455))], "assumed-srgb"),
        ([linear, srgb], "srgb"), ([icc, cicp], "srgb"), ([cicp, linear], "srgb"),
    ]:
        report = measure(tags)
        assert report["scan_color"] == mode and report["patches"] == baseline["patches"]
    if "--icc" in sys.argv:
        assert measure([linear, icc])["scan_color"] == "icc-to-srgb"
    for tags, error in [
        ([icc, hdr], "unsupported PNG cICP"), ([hdr, srgb], "unsupported PNG cICP"),
        ([(b"cICP", bytes((1, 13, 0, 0)))], "unsupported PNG cICP"),
        ([(b"cHRM", struct.pack(">8I", 31270, 32900, 68000, 32000, 26500, 69000, 15000, 6000))],
         "unsupported PNG cHRM"),
        ([linear], "requires sRGB primaries"),
        ([(b"gAMA", struct.pack(">I", 55556))], "unsupported PNG gAMA"),
    ]:
        measure(tags, error=error)
    measure([(b"gAMA", bytes(4))], error="invalid PNG gAMA")
    write_scan(scan, samples, 16, tags=[cicp])
    data = scan.read_bytes()
    start = data.index(b"cICP") - 4
    end = start + 16
    scan.write_bytes(data[:end-1] + bytes([data[end-1] ^ 1]) + data[end:])
    run("--images", spec.name, raw.name, scan.name, error="colour chunk checksum")
    # Move the complete tag after IDAT and before IEND, keeping its CRC intact.
    scan.write_bytes(data[:start] + data[end:-12] + data[start:end] + data[-12:])
    run("--images", spec.name, raw.name, scan.name, error="late PNG colour chunk")
    for tag in (linear, primaries, cicp):
        measure([tag, tag], error="conflicting PNG")
        measure([(tag[0], tag[1][:-1])], error="invalid PNG")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        check(runner(sys.argv[1], sys.argv[2], folder), folder, Path(sys.argv[2]))
