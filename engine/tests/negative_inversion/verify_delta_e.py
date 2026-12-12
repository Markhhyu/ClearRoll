"""Optional numeric cross-check against the repository NumPy reference."""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

from image_pairs import runner
from parity_metal_vulkan import ciede2000, srgb_u16_to_lab


def lab(rgb):
    # The reference takes values on the 16-bit scale. Preserve fractions.
    return srgb_u16_to_lab(np.asarray(rgb) * 65535.)


def check(run, path, film, rng):
    source = run("--chart", film)
    # Stress the metric independently of capture accuracy. Random scan
    # colours intentionally bear no relation to the original print.
    patches = [dict(p, scan_srgb=rng.random(3).tolist()) for p in source["patches"] * 100]
    source["patches"] = patches
    path.write_text(json.dumps(source), encoding="utf-8")
    out = run(path.name)
    rows = out["patches"]
    assert len(rows) == len(patches) == 4000
    values = np.array([row["delta_e00"] for row in rows])
    expected = ciede2000(lab([row["print_srgb"] for row in rows]),
                         lab([p["scan_srgb"] for p in patches]))
    error = np.max(abs(values - expected))
    print(film, len(values), "max absolute difference", error)
    assert error < 1e-8
    for kind in ("gray", "skin"):
        mask = np.array([p["kind"] == kind for p in patches])
        summary = out[kind + "_delta_e00"]
        assert summary["count"] == mask.sum()
        assert abs(expected[mask].mean() - summary["mean"]) < 1e-8
        assert abs(expected[mask].max() - summary["max"]) < 1e-8
        assert np.where(mask, expected, -1).argmax() + 1 == summary["worst_patch"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    with tempfile.TemporaryDirectory(prefix="negative-de-") as tmp:
        folder = Path(tmp)
        run = runner(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), folder)
        rng = np.random.default_rng(773)
        for stock in ("kodak_portra_400", "kodak_gold_200", "fujifilm_c200"):
            check(run, folder / "pairs.json", stock, rng)
