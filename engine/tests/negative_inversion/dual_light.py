"""Can two backlight levels reveal a uniform but wrong dark subtraction?"""
import json
import sys
import tempfile
from pathlib import Path

from dark_frame import fixture
from image_pairs import runner
from offset import peak


def changes(bright, dim):
    # Each --images result is normalized to its own border. No scanner data.
    assert len(bright["patches"]) == len(dim["patches"]) == 40
    return [max(abs(x-y) for x, y in zip(a["relative_transmission"], b["relative_transmission"]))
            for a, b in zip(bright["patches"], dim["patches"])]


def difference(bright, dim):
    def subtract(high, low):
        assert len(high) == len(low) == 3
        values = [a-b for a, b in zip(high, low)]
        assert all(0 < x < 1 for x in values)
        return values

    # Difference the original linear means, including the border, before
    # dividing. The shared additive residual cancels even without a dark.
    assert bright["base_rect"] == dim["base_rect"]
    assert len(bright["patches"]) == len(dim["patches"]) == 40
    base = subtract(bright["base"], dim["base"])
    patches = []
    for a, b in zip(bright["patches"], dim["patches"]):
        assert a["raw_rect"] == b["raw_rect"] and a["scan_rect"] == b["scan_rect"]
        patches.append(dict(raw=subtract(a["raw"], b["raw"]), kind=a["kind"], scan_srgb=a["scan_srgb"]))
    return dict(base=base, patches=patches)


def check(run, folder, film):
    chart, raw, _, dark, _, write, measure = fixture(run, folder, film)

    def capture(level, shift=16, **kwargs):
        write(raw, level=level, **kwargs)
        write(dark, shift=shift)
        return measure("--dark-frame", dark.name)

    def render(high, low, *, verify=False):
        path = folder / "difference.json"
        data = {k: chart[k] for k in ("source", "film", "response")}
        data.update(difference(high, low))
        if verify:
            # Rounding a 16-bit signal twice costs at most one code in
            # the difference. Check all patch means and the border.
            def means(source):
                return [source["base"]] + [p["raw"] for p in source["patches"]]

            for sample, target in zip(means(data), means(chart)):
                for actual, ideal in zip(sample, target):
                    assert abs(actual - .5 * ideal) <= 1 / (65535 - 512) + 1e-12
        path.write_text(json.dumps(data), encoding="utf-8")
        return run(path.name)

    bright, dim = capture(1), capture(.5)
    matched = capture(1, shift=0)
    control = changes(matched, capture(.5, shift=0))
    scores = changes(bright, dim)
    # Single-frame quadrants and the second border both miss this shift.
    for shot in (bright, dim):
        assert shot["patch_uniformity"]["max_relative_range"] < 1e-10
        assert max(abs(x-1) for x in shot["check_base_relative"]) < 1e-10
    recovered = render(bright, dim, verify=True)
    print(f"{film} matched={max(control):.7f} shifted={max(scores):.7f} "
          f"single={peak(bright):.6f} difference={peak(recovered):.6f}", flush=True)

    # Synthetic separation threshold, in absolute transmission units.
    def selected(values):
        return {i for i, value in enumerate(values, 1) if value > .005}

    displaced = {12, 14, 20, 22}
    assert max(control) < .0001 and selected(scores) == displaced
    assert peak(bright) > 7 and peak(recovered) < .2

    # Independent noise for the two shots. Reuse the same underlying noise
    # draws for both dim levels to isolate the effect of reducing separation.
    noisy = capture(1, noisy=True, seed=1)
    half = capture(.5, noisy=True, seed=2)
    near = capture(.875, noisy=True, seed=2)
    clean_dark = capture(1, shift=0, noisy=True, seed=1)
    aligned_half = capture(.5, shift=0, noisy=True, seed=2)
    assert not selected(changes(clean_dark, aligned_half))
    assert selected(changes(noisy, half)) == displaced
    wide = render(noisy, half)
    narrow = render(noisy, near)
    print(f"{film} matched_noisy={peak(clean_dark):.6f} wide={peak(wide):.6f} "
          f"narrow={peak(narrow):.6f}")
    assert peak(narrow) > 2 * peak(wide)
    assert peak(wide) > peak(recovered)

    # The residual must stay fixed. Changing the illumination pattern
    # can also produce a signal with a perfectly registered dark.
    drift = render(bright, capture(.5, drift=200))
    gain = capture(.5, shift=0, local_gain=.96)
    flagged = selected(changes(matched, gain))
    light = render(matched, gain)
    print(f"{film} drift={peak(drift):.6f} light={peak(light):.6f} flagged={sorted(flagged)}")
    assert flagged and flagged <= {12, 13, 20, 21}
    assert min(peak(drift), peak(light)) > 5


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-dual-light-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder, stock)
