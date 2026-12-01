#!/usr/bin/env python3
"""VISION3 250D / 200T / 500T: MTF against the published charts.

    python engine/tests/vision3_mtf_checks.py --library PATH [--resources DIR]

The 50D gate (`vision3_50d_checks.py`) already holds the flagship stock to
its TI-2657 MTF. P1b extends the same measurement to the other three
cinema negatives, whose published charts are:

  250D  5207_SS_4pgs.pdf, page 2, Modulation-Transfer Curves
  200T  5213_SS_4pgs.pdf, page 2, Modulation-Transfer Curves
  500T  5219_TI2647.pdf, page 3, Modulation-Transfer Curves

The charts are raster; the targets below were read at 10/20/30/40 cy/mm
with about +-0.05 uncertainty (the 250D/200T scans are 10-15 px per decade;
the 500T vector page is crisper).  The gate tolerance is therefore 0.10, the
same as the 50D gate, not a tighter number the source cannot support.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402
import vision3_50d_checks as v  # noqa: E402

FREQS = [3, 10, 20, 30, 40]
TOL = 0.10
TARGETS = {
    "kodak_vision3_250d": {
        "R": [1.0, 0.963, 0.771, 0.574, 0.410],
        "G": [1.0, 1.000, 0.929, 0.765, 0.617],
        "B": [1.0, 1.000, 1.000, 0.840, 0.728],
    },
    "kodak_vision3_200t": {
        "R": [1.0, 0.975, 0.874, 0.659, 0.455],
        "G": [1.0, 1.000, 1.000, 0.855, 0.666],
        "B": [1.0, 1.000, 1.000, 0.923, 0.784],
    },
    "kodak_vision3_500t": {
        "R": [1.0, 0.980, 0.950, 0.840, 0.700],
        "G": [1.0, 0.970, 0.900, 0.770, 0.630],
        "B": [1.0, 0.950, 0.800, 0.580, 0.440],
    },
}


def mtf(engine, stock: str) -> dict[str, list[float]]:
    chart = v.mtf_chart()
    out = v.di(engine, chart, {"film_stock": stock, "halation_active": True,
                                "dir_couplers_active": True})
    h = out.shape[0]
    band = h // len(FREQS)
    got: dict[str, dict[int, float]] = {"R": {}, "G": {}, "B": {}}
    for i, f in enumerate(FREQS):
        row = out[i * band + 40:(i + 1) * band - 40].mean(axis=0)
        for c, name in enumerate(("R", "G", "B")):
            got[name][f] = v.fundamental(row[:, c], f * 35.0)
    return {name: [got[name][f] / got[name][3] for f in FREQS] for name in ("R", "G", "B")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()
    os.environ.setdefault("SPK_V2_REFERENCE_OPTICAL", "1")
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    failures: list[str] = []
    report: dict = {"build": engine.build_info}

    def check(ok: bool, what: str):
        print(("  ok    " if ok else "  FAIL  ") + what)
        if not ok:
            failures.append(what)

    for stock, target in TARGETS.items():
        got = mtf(engine, stock)
        report[stock] = {ch: [float(x) for x in got[ch]] for ch in got}
        print(stock)
        for ch in ("R", "G", "B"):
            worst = max(abs(got[ch][i] - target[ch][i]) for i in range(1, len(FREQS)))
            check(worst < TOL, f"  {ch}: " + " ".join(
                f"{f}:{got[ch][i]:.3f}/{target[ch][i]:.3f}" for i, f in enumerate(FREQS[1:], 1))
                + f"  (worst {worst:.3f})")
            mono = all(got[ch][i] >= got[ch][i + 1] - 0.02 for i in range(1, len(FREQS) - 1))
            check(mono, f"  {ch}: monotone across 10-40 cy/mm")

    report["failures"] = failures
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\n{len(failures)} failure(s)" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())