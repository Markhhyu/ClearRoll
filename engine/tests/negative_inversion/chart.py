"""Synthetic ColorChecker exposure bracket through negative capture and printing."""
import json
import struct
import sys
import tempfile
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan


def capture(path, chart, bits):
    # Uncompressed 16-bit containers, with the effective range in WhiteLevel.
    white = (1 << bits) - 1

    def pixel(x, y):
        i = (y // 16 - 1) * 8 + x // 16
        sample = chart["base"] if i < 0 else chart["patches"][i]["raw"]
        return round(sample[(0, 1, 1, 2)[2 * (y % 2) + x % 2]] * white)

    write_dng_without_preview(path, 128, 96, sample=pixel)
    data = path.read_bytes()
    tag = struct.pack("<HHII", 50717, 4, 1, 65535)
    assert data.count(tag) == 1
    path.write_bytes(data.replace(tag, struct.pack("<HHII", 50717, 4, 1, white)))


def peaks(strip):
    # Recompute from the two images' RGB values, independent of the probe's summary.
    delta = [[255 * (a - b) for a, b in zip(p["print_srgb"], p["scan_srgb"])] for p in strip]
    gray = delta[2:]
    return (max(max(abs(r-g), abs(b-g)) for r, g, b in gray),
            max(abs(sum(d)/3) for d in gray),
            max(abs(c) for d in delta[:2] for c in d))


def check(run, folder, film):
    chart = run("--chart", film)
    patches = chart["patches"]
    assert chart["film"] == film and chart["source"] == "synthetic"
    assert len(patches) == 40
    for row in range(5):
        strip = patches[row*8:row*8+8]
        assert [p["kind"] for p in strip] == ["skin"] * 2 + ["gray"] * 6
        assert all(p["ev"] == row - 2 for p in strip)
        levels = [sum(p["scan_srgb"]) for p in strip]
        assert levels[0] < levels[1] and levels[2:] == sorted(levels[2:], reverse=True)
        if row:
            previous = patches[(row-1)*8:row*8]
            assert all(sum(a["raw"]) > sum(b["raw"]) for a, b in zip(previous, strip))
    raw, scan, path = (folder / name for name in ("chart.dng", "print.png", "regions.json"))
    write_scan(scan, [p["scan_srgb"] for p in patches], 16, columns=8)
    regions = {k: chart[k] for k in ("film", "source", "response")}
    regions.update(base_rect=[2, 2, 12, 12], patches=[
        dict(kind=p["kind"], raw_rect=[16*(i%8)+2, 16*(i//8)+18, 12, 12],
             scan_rect=[20*(i%8)+2, 24*(i//8)+2, 16, 20])
        for i, p in enumerate(patches)])
    path.write_text(json.dumps(regions), encoding="utf-8")
    # Loose regression bounds for this synthetic bracket, in 0..255 code values.
    limits = {10: (5, 1, 2.5), 12: (1.5, .3, .5), 14: (.4, .06, .15), 16: (.08, .02, .04)}
    for bits, bounds in limits.items():
        capture(raw, chart, bits)
        report = run("--images", path.name, raw.name, scan.name)
        assert len(report["patches"]) == 40 and report["scan_bits"] == 16
        for actual, expected in zip(report["patches"], patches):
            assert actual["kind"] == expected["kind"]
            for key, depth in (("raw", bits), ("scan_srgb", 16)):
                assert max(abs(a-b) for a, b in zip(actual[key], expected[key])) <= .501/(2**depth-1)
        # Scores are grouped by label, but the reported worst patch uses the
        # original one-based ordering so it points back to the manifest.
        for kind, count in (("skin", 10), ("gray", 30)):
            assert kind + "_delta_e00" in report, "missing perceptual difference summary"
            summary = report[kind + "_delta_e00"]
            scores = [(p["delta_e00"], i) for i, p in enumerate(report["patches"], 1)
                      if p["kind"] == kind]
            assert summary["count"] == len(scores) == count
            assert all(score >= 0 for score, _ in scores)
            assert abs(summary["mean"] - sum(s for s, _ in scores)/count) < 1e-10
            worst, index = max(scores, key=lambda entry: entry[0])
            assert 0 < worst == summary["max"] and index == summary["worst_patch"]
        print(f"{film} {bits} bits DE00 gray={report['gray_delta_e00']['max']:.6f} "
              f"skin={report['skin_delta_e00']['max']:.6f}")
        metrics = [report[key + "_peak_255"] for key in ("gray_axis", "gray_level", "skin_channel")]
        rows = [peaks(report["patches"][i:i+8]) for i in range(0, 40, 8)]
        worst_ev = []
        for value, values, bound in zip(metrics, zip(*rows), bounds):
            assert abs(max(values) - value) < 1e-6
            assert 0 < value < bound, (film, bits, value, bound)
            worst_ev.append(values.index(max(values)) - 2)
        print(f"{film} {bits} bits", *(f"{value:.6f}" for value in metrics), "peak EV", worst_ev)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-chart-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder, stock)
