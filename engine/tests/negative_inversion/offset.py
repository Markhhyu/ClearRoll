"""Synthetic additive offsets in a capture and an independent flat-field RAW."""
import json
import struct
import sys
import tempfile
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan


def oriented(x, y, w, h):
    # EXIF 6: 128 x 112 sensor, 112 x 128 displayed.
    return [112 - y - h, x, h, w]


def peak(report):
    return max(report[name + "_peak_255"] for name in ("gray_axis", "gray_level", "skin_channel"))


def check(run, folder, film):
    chart = run("--chart", film)
    patches = chart["patches"]
    raw, flat, scan, spec = (folder / name for name in
                             ("capture.dng", "flat.dng", "print.png", "regions.json"))
    write_scan(scan, [p["scan_srgb"] for p in patches], 16, columns=8)
    manifest = {k: chart[k] for k in ("source", "film", "response")}
    manifest.update(base_rect=oriented(0, 0, 16, 16), check_base_rect=oriented(112, 0, 16, 16),
                    patches=[dict(kind=p["kind"], raw_rect=oriented(16*(i%8), 16*(1+i//8), 16, 16),
                                  scan_rect=[20*(i%8)+2, 24*(i//8)+2, 16, 20])
                             for i, p in enumerate(patches)])
    opaque = oriented(1, 97, 14, 14)
    flat_opaque = oriented(97, 97, 14, 14)
    offsets = (510, 145, 435, 305)
    flat_offsets = (2900, 750, 3100, 600)
    black, span = 512, 65535 - 512

    def write(path, pedestal, gradient, fault=None):
        def pixel(x, y):
            slot = 2*(y % 2) + x % 2
            if fault and fault[:2] == (x, y):
                return fault[2]
            if y >= 96:
                # A different opaque target in each image. Alternate the
                # reference codes around their known mean over 7 x 7 cells.
                target = x < 16 if path == raw else x >= 96
                jitter = 2 * ((x % 16 - 1)//2 - 3)
                return black + pedestal[slot] + jitter if target and pedestal[slot] else black + 5000
            c = (0, 1, 1, 2)[slot]
            value = chart["base"] if y < 16 else patches[8*(y//16 - 1) + x//16]["raw"]
            # The two green sites see different illumination, making the
            # order of pedestal subtraction and flat division observable.
            field = (.95 - .35*x/127) * (1, .72, 1, .9)[slot] if gradient else 1
            signal = value[c] if path == raw else .85
            return black + pedestal[slot] + round(signal * field * span)

        write_dng_without_preview(path, 128, 112, sample=pixel, orientation=6)
        data = path.read_bytes()
        tag = struct.pack("<HHII", 50714, 4, 1, 0)
        assert data.count(tag) == 1
        path.write_bytes(data.replace(tag, struct.pack("<HHII", 50714, 4, 1, black)))

    def measure(with_flat=False, error=None, **options):
        spec.write_text(json.dumps({**manifest, **options}), encoding="utf-8")
        args = ["--images", spec.name, raw.name, scan.name]
        if with_flat:
            args.extend(["--flat-field", flat.name])
        return run(*args, error=error)

    def verify(report, with_flat):
        assert report.get("opaque_rect") == opaque, "missing capture offset measurement"
        assert bool(report.get("flat_field")) == with_flat
        for key, expected in (("opaque_offset", offsets), ("flat_opaque_offset", flat_offsets)):
            if key == "flat_opaque_offset" and not with_flat:
                assert key not in report
                continue
            assert len(report[key]) == 4
            assert max(abs(a*span - b) for a, b in zip(report[key], expected)) < 1e-7
        assert max(abs(v-1) for v in report["check_base_relative"]) < .0001
        assert len(report["patches"]) == len(patches)
        for row, original in zip(report["patches"], patches):
            ratios = row["relative_transmission"]
            assert max(abs(a - b/c) for a, b, c in zip(ratios, original["raw"], chart["base"])) < .0001
        assert peak(report) < .1, peak(report)

    write(raw, offsets, False)
    baseline = measure()
    direct = measure(opaque_rect=opaque)
    verify(direct, False)
    assert peak(baseline) > 1
    assert direct["base"] == baseline["base"]
    for before, after in zip(baseline["patches"], direct["patches"]):
        assert before["raw"] == after["raw"]

    write(raw, offsets, True)
    write(flat, flat_offsets, True)
    both = dict(opaque_rect=opaque, flat_opaque_rect=flat_opaque)
    corrected = measure(True, **both)
    verify(corrected, True)
    assert corrected["flat_opaque_rect"] == flat_opaque
    partial = measure(True, opaque_rect=opaque)
    assert peak(partial) > 1
    print(f"{film} uncorrected={peak(baseline):.6f} corrected={peak(direct):.6f} "
          f"flat bias left={peak(partial):.6f} both corrected={peak(corrected):.6f}")

    if film != "kodak_portra_400":
        return
    write(raw, (0, 0, 0, 0), True)
    only_flat = measure(True, flat_opaque_rect=flat_opaque)
    assert "opaque_offset" not in only_flat and peak(only_flat) < .1
    write(raw, offsets, True)
    measure(error="requires --flat-field", flat_opaque_rect=flat_opaque)
    measure(error="overlap", opaque_rect=manifest["base_rect"])
    measure(error="overlap", opaque_rect=manifest["check_base_rect"])
    measure(True, error="overlap", flat_opaque_rect=manifest["patches"][0]["raw_rect"])
    measure(error="even RAW", opaque_rect=oriented(1, 97, 13, 14))
    write(raw, offsets, True, (2, 98, black))
    measure(True, "black or clipped", **both)
    write(raw, offsets, True, (2, 18, black + offsets[0]))
    measure(True, "non-positive capture", **both)
    write(raw, offsets, True)
    write(flat, flat_offsets, True, (2, 18, black + flat_offsets[0] - 1))
    measure(True, "non-positive flat", **both)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-offset-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder, stock)
