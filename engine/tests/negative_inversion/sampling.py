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
    greens = [[], []]
    tiles = [[[] for _ in range(3)] for _ in range(4)]
    for y in range(top, top + h):
        for x in range(left, left + w):
            value = capture[y][x] / (flat[y][x] if flat else 65535)
            c = channel(x, y)
            samples[c].append(value)
            if c == 1:
                greens[y % 2].append(value)  # RGGB sensor, even when the rectangle starts on an odd row
            # Right/bottom halves receive any extra 2x2 cell.
            tile = 2*((y-top)//2 >= h//4) + ((x-left)//2 >= w//4)
            tiles[tile][c].append(value)
    assert stats["sites"] == [len(values) for values in samples]
    assert len(stats["relative_sem"]) == 3
    assert "green_rows" in stats, "missing green row diagnostic"
    rows = stats["green_rows"]
    red, blue = map(statistics.mean, greens)
    assert math.isclose(rows["red_row_mean"], red)
    assert math.isclose(rows["blue_row_mean"], blue)
    pooled = statistics.mean(samples[1])
    assert math.isclose(rows["relative_difference"], (red-blue)/pooled, abs_tol=1e-12)
    total_green = sum((v-pooled)**2 for v in samples[1])
    if len(greens[0]) == 1 or total_green == 0:
        assert rows["variance_fraction"] is None
    else:
        within_green = sum((v-m)**2 for group, m in zip(greens, (red, blue)) for v in group)
        assert math.isclose(rows["variance_fraction"], 1 - within_green/total_green, abs_tol=1e-9)
    assert "quadrant_relative_range" in stats, "missing within-patch ranges"
    spread = stats["quadrant_relative_range"]
    assert "quadrant_variance_fraction" in stats, "missing between-quadrant variance"
    fraction = stats["quadrant_variance_fraction"]
    if min(w, h) < 4:
        assert spread is None and fraction is None
    else:
        for c in range(3):
            means = [sum(tile[c])/len(tile[c]) for tile in tiles]
            mean = statistics.mean(samples[c])
            expected = (max(means)-min(means)) / mean
            # Independent check via the within-quadrant residuals.
            total = sum((x-mean)**2 for x in samples[c])
            within = sum((x-m)**2 for tile, m in zip(tiles, means) for x in tile[c])
            if total == 0:
                assert fraction[c] is None
            else:
                assert math.isclose(fraction[c], 1 - within/total, abs_tol=1e-9)
            assert math.isclose(spread[c], expected, rel_tol=1e-9, abs_tol=1e-13)
    for c, values in enumerate(samples):
        actual = stats["relative_sem"][c]
        if len(values) < 2:
            assert actual is None
        else:
            expected = statistics.stdev(values) / (math.sqrt(len(values)) * statistics.mean(values))
            assert math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-13), (actual, expected)


def verify_ratio(stats, base):
    # Each individual SEM was checked against the DNG codes by verify().
    assert "transmission_relative_sem" in stats, "missing transmission uncertainty"
    errors = stats["transmission_relative_sem"]
    shares = stats["base_variance_fraction"]
    assert len(errors) == len(shares) == 3
    for c, (error, share) in enumerate(zip(errors, shares)):
        numerator, border = stats["relative_sem"][c], base["relative_sem"][c]
        if numerator is None or border is None:
            assert error is None and share is None
        else:
            assert math.isclose(error, math.hypot(numerator, border))
            if error == 0:
                assert share is None
            else:
                assert math.isclose(share * error**2, border**2)


def check_shared_border(rows):
    # Enumerate all eight equally likely sign combinations for two patch
    # perturbations and one shared border. Divide before measuring covariance.
    a, b = [row["sampling"] for row in rows[:2]]
    for c in range(3):
        ea, eb = a["relative_sem"][c], b["relative_sem"][c]
        shared = a["base_variance_fraction"][c] * a["transmission_relative_sem"][c]**2
        border = math.sqrt(shared)
        pairs = [((1 + x*ea)/(1 + z*border), (1 + y*eb)/(1 + z*border))
                 for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        u, v = zip(*pairs)
        mu, mv = statistics.mean(u), statistics.mean(v)
        covariance = statistics.mean((x-mu)*(y-mv) for x, y in pairs)
        assert math.isclose(covariance, shared, rel_tol=.001)
        assert math.isclose(statistics.pstdev(u), a["transmission_relative_sem"][c], rel_tol=.001)
        assert math.isclose(statistics.pstdev(v), b["transmission_relative_sem"][c], rel_tol=.001)


def spatial_step(row):
    # A separation check for these 16x16 synthetic fixtures only.
    stats = row["sampling"]
    return any(r > .002 and f is not None and f > .5 for r, f in
               zip(stats["quadrant_relative_range"], stats["quadrant_variance_fraction"]))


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
        if size == 6:
            # Unequal cell counts, odd origins and a mix of eligible/ineligible regions.
            manifest["patches"][0]["raw_rect"][2:] = [2, 6]
            manifest["patches"][1]["raw_rect"][2:] = [10, 6]
        path.write_text(json.dumps(manifest), encoding="utf-8")
        args = ["--images", path.name, raw.name, scan.name]
        if flat:
            args.extend(["--flat-field", light.name])
        report = run(*args)
        assert "base_sampling" in report, "the report must quantify border sampling"
        verify(report["base_sampling"], manifest["base_rect"], capture, flat)
        verify(report["check_base_sampling"], manifest["check_base_rect"], capture, flat)
        verify_ratio(report["check_base_sampling"], report["base_sampling"])
        assert "transmission_relative_sem" not in report["base_sampling"]
        rows = report["patches"]
        assert len(rows) == 40 * repeats
        for row, region in zip(rows, manifest["patches"]):
            verify(row["sampling"], region["raw_rect"], capture, flat)
            verify_ratio(row["sampling"], report["base_sampling"])
        summary = report["patch_uniformity"]
        if size == 2:
            assert summary == dict(eligible=0, max_relative_range=None, worst_patch=None)
        else:
            ranked = [(i, max(row["sampling"]["quadrant_relative_range"]))
                      for i, row in enumerate(rows, 1) if row["sampling"]["quadrant_relative_range"]]
            assert summary["eligible"] == len(ranked) == len(rows) - int(size == 6)
            worst = max(ranked, key=lambda pair: pair[1])
            assert (summary["worst_patch"], summary["max_relative_range"]) == worst
        return rows

    capture = make_capture(0)
    small = measure(4, capture)
    large = measure(16, capture)
    manifest["base_rect"] = [0, 0, 4, 4]
    tiny_border = measure(16, capture)
    medians = []
    for rows, label in ((tiny_border, "4x4"), (large, "64x16")):
        check_shared_border(rows)
        errors = [v for row in rows for v in row["sampling"]["transmission_relative_sem"]]
        shares = [v for row in rows for v in row["sampling"]["base_variance_fraction"]]
        error, share = statistics.median(errors), statistics.median(shares)
        medians.append((error, share))
        print(f"{film} border={label} median transmission SEM={error:.6%} median shared fraction={share:.6%}")
    # Regression for this fixed, uniform border and noise seed only.
    assert all(small_area > large_area for small_area, large_area in zip(*medians))
    assert all(a["sampling"]["relative_sem"] == b["sampling"]["relative_sem"]
               for a, b in zip(tiny_border, large))
    if film == "kodak_portra_400":
        manifest["base_rect"] = [0, 0, 2, 2]
        measure(16, capture)
        # A patch sharing pixels with the border breaks the independence model.
        manifest["base_rect"] = [0, 0, 8, 18]
        path.write_text(json.dumps(manifest), encoding="utf-8")
        overlap = run("--images", path.name, raw.name, scan.name)["patches"]
        for key in ("transmission_relative_sem", "base_variance_fraction"):
            assert overlap[0]["sampling"][key] == [None, None, None]
            assert all(v is not None for v in overlap[1]["sampling"][key])
    manifest["base_rect"] = [0, 0, 64, 16]
    # No displaced reference here. Quantify how often the clean synthetic
    # chart's separation threshold would also pick up ordinary noise.
    scores = [max(row["sampling"]["quadrant_relative_range"]) for row in large]
    above = sum(score > .002 for score in scores)
    print(f"{film} noisy median_range={statistics.median(scores):.6%} above_0.2%={above}/{len(scores)}")
    assert above > 0
    combined = sum(spatial_step(row) for row in large)
    print(f"{film} random noise, combined={combined}/{len(large)}")
    assert combined == 0
    flat = [[48000 + 80 * (x % 16) for x in range(width)] for _ in range(height)]
    write_dng_without_preview(light, width, height, sample=lambda x, y: flat[y][x])
    if film == "kodak_portra_400":
        measure(2, capture)
        measure(6, capture, flat)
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
