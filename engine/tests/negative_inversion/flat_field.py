"""Synthetic spatial calibration test. No camera or light parameters are inferred."""
import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan


def check(run, folder):
    fixture = run("--example")
    manifest = {k: fixture[k] for k in ("film", "response", "source")}
    raw, flat, scan, spec = (folder / name for name in
                             ("翻拍.dng", "空载平场.dng", "扫描.png", "选区.json"))
    colors = [p["raw"] for p in fixture["patches"]]
    write_scan(scan, [p["scan_srgb"] for p in fixture["patches"]], 16)
    # The RAW is stored sideways (EXIF 6). A clear 8 px strip spans each
    # end. Sample 120 disjoint 8x8 windows across the entire exposed area.
    regions = []
    for j in range(10):
        for i in range(12):
            regions.append(dict(kind=fixture["patches"][i//4]["kind"],
                                raw_rect=[8*i, 8*j + 8, 8, 8],
                                scan_rect=[5*i, 2*j + 2, 5, 2]))
    manifest["patches"] = regions
    corners = ([0, 0, 8, 8], [88, 88, 8, 8])

    def signal(x, y, negative=True):
        col, row = 95-y, x
        u, v = col/95, row/95
        c = (0, 1, 1, 2)[2*(y % 2) + x % 2]
        patch = colors[col//32] if 8 <= row < 88 else fixture["base"]
        # Synthetic multiplicative roll-off plus distinct channel gradients.
        # These dimensionless stress inputs do not describe a particular rig.
        field = .96 - .12*(u + v) - .13*((u-.5)**2 + (v-.5)**2)
        field *= (1 - .06*v, 1 - .02*u, 1 - .07*u)[c]
        return (patch[c] if negative else .85) * field

    def write(path, sample, orientation=6, width=128):
        write_dng_without_preview(path, w=width, h=96, orientation=orientation,
                                  sample=lambda x, y: round(sample(x, y)*65535))

    def measure(corner, calibration=None, error=None, check=True):
        manifest["base_rect"] = corner
        if check:
            manifest["check_base_rect"] = corners[1] if corner == corners[0] else corners[0]
        else:
            manifest.pop("check_base_rect", None)
        spec.write_text(json.dumps(manifest), encoding="utf-8")
        args = ["--images", spec.name, raw.name, scan.name]
        if calibration:
            args.extend(["--flat-field", calibration.name])

        def digests():
            return {p.name: hashlib.sha256(p.read_bytes()).digest() for p in folder.iterdir()}

        before = digests()
        result = run(*args, error=error)
        assert digests() == before
        return result

    metrics = ("gray_axis_peak_255", "gray_level_peak_255", "skin_channel_peak_255")

    def peak(report):
        assert len(report["patches"]) == 120
        return max(report[name] for name in metrics)

    def shift(a, b):
        return 255 * max(abs(u-v) for p, q in zip(a["patches"], b["patches"])
                         for u, v in zip(p["print_srgb"], q["print_srgb"]))

    write(raw, signal)
    uncorrected = [measure(c) for c in corners]
    print("Uncorrected peaks", [peak(r) for r in uncorrected],
          "corner shift", shift(*uncorrected), flush=True)
    assert min(peak(r) for r in uncorrected) > 5 and shift(*uncorrected) > 5

    def lamp(x, y):
        return signal(x, y, negative=False)

    write(flat, lamp)
    corrected = [measure(c, flat) for c in corners]
    for original, report in zip(uncorrected, corrected):
        assert report["flat_field"] is True and report["base"] == original["base"]
        assert peak(report) < .08
        for index, (old, patch) in enumerate(zip(original["patches"], report["patches"])):
            assert patch["raw"] == old["raw"]
            known = colors[index % 12 // 4]
            want = [x / b for x, b in zip(known, fixture["base"])]
            assert math.dist(want, patch["relative_transmission"]) < 1e-4
    assert shift(*corrected) < .08
    print("Corrected peaks", [peak(r) for r in corrected], "corner shift", shift(*corrected))

    no_check = measure(corners[0], flat, check=False)
    assert "check_base_relative" not in no_check and shift(no_check, corrected[0]) == 0
    measure([2, 2, 6, 6], flat, "must not overlap")
    write(flat, lambda x, y: lamp(x, y) / 2)
    half = measure(corners[0], flat)
    assert peak(half) < .08
    print("Half exposure peak", peak(half))
    write(flat, lambda x, y: lamp(127-x, 95-y))
    wrong = measure(corners[0], flat)
    print("Reversed field peak", peak(wrong))
    assert peak(wrong) > 5

    # A second, held-out piece of clear film is independent of the scan.
    # A wrong but geometrically compatible calibration should be visible here.
    def edge(report):
        return max(abs(x - 1.) for x in report["check_base_relative"])

    print("Held-out edge deviations", edge(uncorrected[0]), edge(corrected[0]), edge(wrong))
    assert edge(uncorrected[0]) > .1 and edge(corrected[0]) < 1e-4 and edge(wrong) > .1

    write(flat, lambda x, y: .5)
    constant = measure(corners[0], flat)
    assert shift(uncorrected[0], constant) < .001
    measure(corners[0], raw, "different files")
    write(flat, lamp, width=124)
    measure(corners[0], flat, "sensor layout")
    write(flat, lamp, orientation=1)
    measure(corners[0], flat, "sensor layout")
    for value in (0, 1):
        write(flat, lambda x, y: value if (x, y) == (8, 95) else lamp(x, y))
        measure(corners[0], flat, "flat-field sample")
    # Alternate the lamp and the transmission together within every patch.
    # Per-site division recovers the known mean. Dividing two means would
    # overweight the bright half by (0.9*1.2 + 0.3*0.8)/1.2 - 1 = 10%.
    def stripes(x, y):
        return .9 if x % 4 < 2 else .3

    def textured(x, y):
        if x < 8 or x >= 88:
            return stripes(x, y) * fixture["base"][(0, 1, 1, 2)[2*(y%2) + x%2]]
        c = (0, 1, 1, 2)[2*(y%2) + x%2]
        return stripes(x, y) * colors[(95-y)//32][c] * (1.2 if x%4 < 2 else .8)

    write(raw, textured)
    write(flat, stripes)
    order = measure(corners[0], flat)
    assert peak(order) < .08
    naive = order["patches"][0]["raw"][0] / order["base"][0]
    correct = order["patches"][0]["relative_transmission"][0]
    assert abs(naive/correct - 1.1) < .001
    print("Ratio of means bias", naive/correct - 1, "per-site peak", peak(order))
    print("Constant field, mismatched geometry, same-file and clipping guards passed")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-flat-") as tmp:
        folder = Path(tmp)
        check(runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder), folder)
