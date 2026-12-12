"""Synthetic matched and displaced additive reference frames in Bayer coordinates."""
import hashlib
import json
import struct
import sys
import tempfile
from pathlib import Path

from image_pairs import runner, write_dng_without_preview, write_scan
from offset import peak
from spatial_offset import oriented


def check(run, folder, film):
    raw, flat, dark, flat_dark, scan, spec = (folder / name for name in
        ("capture.dng", "flat.dng", "翻拍 暗场.dng", "flat-dark.dng", "print.png", "regions.json"))
    chart = run("--chart", film)
    patches = chart["patches"]
    write_scan(scan, [p["scan_srgb"] for p in patches], 16, columns=8)
    manifest = {k: chart[k] for k in ("source", "film", "response")}
    manifest.update(base_rect=oriented(32, 32, 16, 16), check_base_rect=oriented(144, 128, 16, 16),
                    patches=[dict(kind=p["kind"], raw_rect=oriented(32+16*(i%8), 48+16*(i//8), 16, 16),
                                  scan_rect=[20*(i%8)+2, 24*(i//8)+2, 16, 20])
                             for i, p in enumerate(patches)])

    def write(path, *, gradient=False, shift=0, orientation=6, bad=None):
        light = path in (flat, flat_dark)
        blocked = path in (dark, flat_dark)
        # Deliberately different metadata. Residual offsets may straddle
        # metadata black, including one green site with a negative residual.
        black, white = (256, 32767) if blocked else (512, 65535)

        def pixel(x, y):
            if bad is not None and (x, y) == (82, 66):
                return bad
            slot = 2*(y % 2) + x % 2
            offset = (32, -65, 125, 0)[slot]
            if light:
                offset += 2600 if 48 <= x < 96 and 80 <= y < 128 else 0
            elif 80+shift <= x < 112+shift and 64 <= y < 96:
                offset += 400
            signal = 0
            if not blocked:
                c = (0, 1, 1, 2)[slot]
                signal = chart["base"][c]
                if 32 <= x < 160 and 48 <= y < 128:
                    signal = patches[8*(y//16 - 3) + x//16 - 2]["raw"][c]
                if light:
                    signal = .85
                if gradient:
                    signal *= (.98 - .25*x/191 - .1*y/159) * (1, .74, 1, .87)[slot]
            return black + round((signal + offset/65535) * (white - black))

        write_dng_without_preview(path, 192, 160, sample=pixel, orientation=orientation)
        data = path.read_bytes()
        for tag, old, new in ((50714, 0, black), (50717, 65535, white)):
            key = struct.pack("<HHII", tag, 4, 1, old)
            assert data.count(key) == 1
            data = data.replace(key, struct.pack("<HHII", tag, 4, 1, new))
        path.write_bytes(data)

    def measure(*options, error=None, **fields):
        spec.write_text(json.dumps({**manifest, **fields}), encoding="utf-8")

        def digests():
            return {f.name: hashlib.sha256(f.read_bytes()).digest() for f in folder.iterdir()}

        before = digests()
        result = run("--images", spec.name, raw.name, scan.name, *options, error=error)
        assert digests() == before
        return result

    def verify(result, baseline, with_flat):
        assert result["dark_frame"] is True
        assert bool(result.get("flat_dark_frame")) == with_flat
        assert result["base"] == baseline["base"]
        assert max(abs(x-1) for x in result["check_base_relative"]) < .0001
        assert len(result["patches"]) == 40
        for row, before, patch in zip(result["patches"], baseline["patches"], patches):
            assert row["raw"] == before["raw"]
            target = [a/b for a, b in zip(patch["raw"], chart["base"])]
            assert max(abs(a-b) for a, b in zip(row["relative_transmission"], target)) < .00006
        assert peak(result) < .15, peak(result)

    capture_ref = ("--dark-frame", dark.name)
    field = ("--flat-field", flat.name)
    light_ref = ("--flat-dark-frame", flat_dark.name)
    write(raw)
    write(dark)
    baseline = measure(dark_frame=True, flat_dark_frame=True)
    assert not baseline.get("dark_frame") and not baseline.get("flat_dark_frame")
    direct = measure(*capture_ref)
    verify(direct, baseline, False)
    write(raw, gradient=True)
    write(flat, gradient=True)
    write(flat_dark)
    partial = measure(*capture_ref, *field)
    corrected = measure(*light_ref, *field, *capture_ref)
    verify(corrected, partial, True)
    assert not partial.get("flat_dark_frame")
    assert partial["dark_frame"] and partial["flat_field"]
    write(dark, shift=8)
    shifted = measure(*field, *capture_ref, *light_ref)
    assert shifted["check_base_relative"] == corrected["check_base_relative"]
    assert min(peak(baseline), peak(partial), peak(shifted)) > 1
    print(f"{film} baseline={peak(baseline):.6f} direct={peak(direct):.6f} "
          f"partial={peak(partial):.6f} corrected={peak(corrected):.6f} shifted={peak(shifted):.6f}")

    if film == "kodak_portra_400":
        measure(*light_ref, error="requires --flat-field")
        only_light = measure(*field, *light_ref)
        assert only_light["flat_dark_frame"] and not only_light.get("dark_frame")
        measure(*capture_ref, *capture_ref, error="duplicate")
        measure("--dark-frame", error="expected")
        measure("--bad-option", dark.name, error="unknown image option")
        measure("--dark-frame", raw.name, error="different files")
        measure(*field, "--flat-dark-frame", raw.name, error="different files")
        measure(*capture_ref, opaque_rect=oriented(0, 0, 4, 4), error="opaque")
        measure(*field, *light_ref, flat_opaque_grid=[], error="opaque")
        write(dark, orientation=1)
        measure(*capture_ref, error="sensor layout")
        for value in (0, 32767):
            write(dark, bad=value)
            measure(*capture_ref, error="clipped dark")
        write(dark, bad=32000)
        measure(*capture_ref, error="non-positive capture")
        write(flat_dark, bad=32000)
        measure(*light_ref, *field, error="non-positive flat")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-dark-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder, stock)
