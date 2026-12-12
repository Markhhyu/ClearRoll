"""Measure a spatially varying pedestal separately in each Bayer plane."""
import json
import sys
import tempfile
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan
from offset import peak


def oriented(x, y, w, h):
    # 192 x 160 sensor with EXIF orientation 6.
    return [160 - y - h, x, h, w]


def check(run, folder, film):
    raw, flat, scan, spec = (folder / name for name in
                             ("capture.dng", "flat.dng", "print.png", "regions.json"))
    chart = run("--chart", film)
    patches = chart["patches"]
    write_scan(scan, [p["scan_srgb"] for p in patches], 16, columns=8)
    manifest = {k: chart[k] for k in ("source", "film", "response")}
    manifest.update(base_rect=oriented(32, 32, 16, 16), check_base_rect=oriented(144, 128, 16, 16),
                    patches=[dict(kind=p["kind"], raw_rect=oriented(32+16*(i%8), 48+16*(i//8), 16, 16),
                                  scan_rect=[20*(i%8)+2, 24*(i//8)+2, 16, 20])
                             for i, p in enumerate(patches)])
    # Order in display coordinates. Odd origins and unequal widths exercise
    # the different centres of the actual sites in each of the four slots.
    corners = [(1, 142, 14, 14), (1, 1, 14, 16), (174, 142, 16, 14), (174, 1, 16, 16)]
    light_corners = [(2, 143, 16, 12), (2, 2, 16, 14), (175, 143, 14, 12), (175, 2, 14, 14)]
    references = [oriented(*rect) for rect in corners]
    flat_references = [oriented(*rect) for rect in light_corners]

    dark = folder / "hotspot-dark.dng"

    def write(path, uniform=False, hot=False):
        def pixel(x, y):
            slot = 2*(y % 2) + x % 2
            u, v = x/191, y/159
            # Deliberately different, non-separable fields on the two frames.
            if path != flat:
                offset = 150 + (730, 150, 480, 240)[slot]*u + 180*v + 230*u*v
            else:
                offset = 380 + (310, 3300, 1000, 690)[slot]*v + 800*u*(1-v)
            if (x < 20 or x >= 172) and (y < 20 or y >= 140):
                return round(offset)
            c = (0, 1, 1, 2)[slot]
            signal = chart["base"][c]
            if 32 <= x < 160 and 48 <= y < 128:
                signal = patches[8*(y//16 - 3) + x//16 - 2]["raw"][c]
            field = 1 if uniform else (.98 - .25*u - .1*v) * (1, .74, 1, .87)[slot]
            if hot and 80 <= x < 112 and 64 <= y < 96:
                offset += 400
            if path == dark:
                return round(offset)
            return round(offset + 65535 * field * (signal if path == raw else .85))

        write_dng_without_preview(path, 192, 160, sample=pixel, orientation=6)
        if path == dark:
            return
        means = []
        for x, y, w, h in (corners if path == raw else light_corners):
            values = [[], [], [], []]
            for j in range(y, y+h):
                for i in range(x, x+w):
                    values[2*(j % 2) + i % 2].append(pixel(i, j))
            means.append([sum(v)/len(v)/65535 for v in values])
        return means

    def measure(with_flat=False, error=None, with_dark=False, **options):
        spec.write_text(json.dumps({**manifest, **options}), encoding="utf-8")
        args = ["--images", spec.name, raw.name, scan.name]
        if with_flat:
            args.extend(["--flat-field", flat.name])
        if with_dark:
            args.extend(["--dark-frame", dark.name])
        return run(*args, error=error)

    def verify(report, expected, key="opaque"):
        targets = references if key == "opaque" else flat_references
        assert report.get(key + "_grid") == targets, "missing spatial reference report"
        measured = report[key + "_offsets"]
        assert len(measured) == 4
        for row, truth in zip(measured, expected):
            assert len(row) == 4 and max(abs(a-b) for a, b in zip(row, truth)) < 1e-12

    def verify_print(report):
        assert max(abs(x-1) for x in report["check_base_relative"]) < .0001
        assert len(report["patches"]) == 40
        for actual, patch in zip(report["patches"], patches):
            target = [a/b for a, b in zip(patch["raw"], chart["base"])]
            assert max(abs(a-b) for a, b in zip(actual["relative_transmission"], target)) < .00003
        assert peak(report) < .15, peak(report)

    expected = write(raw, uniform=True)
    direct = measure(opaque_grid=references)
    verify(direct, expected)
    verify_print(direct)
    single = measure(opaque_rect=references[1])
    assert peak(single) > 1
    expected = write(raw)
    light = write(flat)
    both = dict(opaque_grid=references, flat_opaque_grid=flat_references)
    corrected = measure(True, **both)
    verify(corrected, expected)
    verify(corrected, light, "flat_opaque")
    verify_print(corrected)
    mixed = measure(True, opaque_grid=references, flat_opaque_rect=flat_references[1])
    assert peak(mixed) > 1
    write(raw, hot=True)
    hotspot = measure(True, **both)
    assert peak(hotspot) > 1
    assert hotspot["check_base_relative"] == corrected["check_base_relative"]
    # Same hot capture and same flat grid. Only the capture correction changes.
    write(dark, hot=True)
    matched = measure(True, with_dark=True, flat_opaque_grid=flat_references)
    verify_print(matched)
    assert matched["dark_frame"] and not matched.get("flat_dark_frame")
    assert matched["base"] == hotspot["base"]
    print(f"{film} single={peak(single):.6f} grid={peak(direct):.6f} "
          f"mixed={peak(mixed):.6f} both={peak(corrected):.6f} hotspot={peak(hotspot):.6f} "
          f"matched={peak(matched):.6f}")

    if film == "kodak_portra_400":
        measure(error="requires --flat-field", flat_opaque_grid=references)
        measure(error="choose one", opaque_grid=references, opaque_rect=references[0])
        measure(True, "four", flat_opaque_grid=references[:3])
        measure(True, "choose one", flat_opaque_rect=flat_references[1], **both)
        measure(error="aligned", opaque_grid=references[::-1])
        measure(error="aligned", opaque_grid=[references[0]] * 4)
        measure(error="even RAW", opaque_grid=[[4, 1, 13, 14], *references[1:]])
        manifest["base_rect"] = references[0]
        measure(error="overlap", opaque_grid=references)
        manifest["base_rect"] = oriented(0, 32, 4, 4)
        measure(error="outside opaque grid", opaque_grid=references)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-grid-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder, stock)
