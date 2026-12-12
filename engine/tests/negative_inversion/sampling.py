"""Check Bayer sampling diagnostics against independently measured DNG codes."""
import json
import math
import random
import statistics
import sys
import tempfile
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan


def channel(x, y):
    return (0, 1, 1, 2)[2*(y % 2) + x % 2]


def verify(stats, rect, capture, flat=None):
    left, top, w, h = rect
    samples = [[], [], []]
    for y in range(top, top + h):
        for x in range(left, left + w):
            value = capture[y][x] / (flat[y][x] if flat else 65535)
            samples[channel(x, y)].append(value)
    assert stats["sites"] == [len(values) for values in samples]
    assert len(stats["relative_sem"]) == 3
    for c, values in enumerate(samples):
        actual = stats["relative_sem"][c]
        if len(values) < 2:
            assert actual is None
        else:
            expected = statistics.stdev(values) / (math.sqrt(len(values)) * statistics.mean(values))
            assert math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-13), (actual, expected)


def check(run, folder, film):
    chart = run("--chart", film)
    patches = chart["patches"]
    raw, scan, path, light = (folder / name for name in
                              ("capture.dng", "reference.png", "regions.json", "flat.dng"))
    write_scan(scan, [p["scan_srgb"] for p in patches], 16, columns=8)
    manifest = {k: chart[k] for k in ("film", "source", "response")}
    manifest.update(base_rect=[0, 0, 64, 16], check_base_rect=[65, 1, 2, 2])
    repeats = 8
    width, height = 128, 16 * (1 + 5 * repeats)

    def make_capture(bias):
        # Synthetic signal-dependent and constant perturbations, not sensor specs.
        rng = random.Random(314159)

        def pixel(x, y):
            i = ((y // 16 - 1) % 5) * 8 + x // 16
            c = channel(x, y)
            value = (chart["base"] if y < 16 else patches[i]["raw"])[c]
            noisy = value + rng.gauss(0, math.sqrt(value) / 256) + rng.gauss(0, 3 / 65535)
            if c == 0 and y >= 16:
                noisy *= 1 - bias
            code = round(noisy * 65535)
            assert 0 < code < 65535
            return code

        plane = [[pixel(x, y) for x in range(width)] for y in range(height)]
        write_dng_without_preview(raw, width, height, sample=lambda x, y: plane[y][x])
        return plane

    def measure(size, capture, flat=None):
        pad = (16 - size) // 2
        manifest["patches"] = [
            dict(kind=p["kind"],
                 raw_rect=[16*(i%8)+pad, 16*(1+i//8)+pad, size, size],
                 scan_rect=[20*(i%8)+2, 24*((i//8)%5)+2, 16, 20])
            for i, p in enumerate(patches * repeats)]
        path.write_text(json.dumps(manifest), encoding="utf-8")
        args = ["--images", path.name, raw.name, scan.name]
        if flat:
            args.extend(["--flat-field", light.name])
        report = run(*args)
        assert "base_sampling" in report, "the report must quantify border sampling"
        verify(report["base_sampling"], manifest["base_rect"], capture, flat)
        verify(report["check_base_sampling"], manifest["check_base_rect"], capture, flat)
        rows = report["patches"]
        assert len(rows) == 40 * repeats
        for row, region in zip(rows, manifest["patches"]):
            verify(row["sampling"], region["raw_rect"], capture, flat)
        return rows

    capture = make_capture(0)
    small = measure(4, capture)
    large = measure(16, capture)
    flat = [[48000 + 80 * (x % 16) for x in range(width)] for _ in range(height)]
    write_dng_without_preview(light, width, height, sample=lambda x, y: flat[y][x])
    measure(16, capture, flat)
    biased = measure(16, make_capture(.02))

    def summarize(rows):
        sem = statistics.median(v for row in rows for v in row["sampling"]["relative_sem"])
        rms = [math.sqrt(statistics.mean(v*v for row in rows if row["kind"] == kind
                                         for v in row["delta_rgb_255"])) for kind in ("gray", "skin")]
        return sem, *rms

    a, b, drift = map(summarize, (small, large, biased))
    for label, metrics in (("4x4", a), ("16x16", b), ("16x16 biased", drift)):
        sem, gray, skin = metrics
        print(f"{film} {label}: median SEM={sem:.6%} gray RMS={gray:.6f} skin RMS={skin:.6f}")
    # More independent sites reduce random error but cannot remove a common gain error.
    assert all(2 < s/l < 6 for s, l in zip(a, b))
    assert max(b[1:]) < .5 and min(drift[1:]) > 3
    assert .99 < drift[0]/b[0] < 1.01
    assert all(d > 2*l for d, l in zip(drift[1:], b[1:]))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-sampling-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder, stock)
