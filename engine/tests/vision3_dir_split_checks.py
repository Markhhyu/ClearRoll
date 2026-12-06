#!/usr/bin/env python3
"""VISION3 DIR / scatter decomposition — P1c diagnostic.

    python engine/tests/vision3_dir_split_checks.py --library PATH [--resources DIR]

The published data sheets give only the **total** MTF.  They do not publish a
scatter-only curve or a per-stock DIR gain, so a total-MTF fit cannot uniquely
separate the two.  This harness measures both arms on the model -- DIR on and
DIR off -- and holds the properties that are observable without inventing a
split:

  total       still matches the published 10/20/30/40 points (+-0.10)
  scatter     the DIR-off curve is monotone and is not above the total
  gain        total - scatter is non-negative; its 40 cy/mm value does not
              exceed the 10 cy/mm value by more than 0.10 (a gross inversion
              gate, not a physical decay law)
  bound       the model's total MTF stays at or below 1.10 (the 50D R target
              itself is 1.014, so 1.00 is not a defensible hard cap)

The real split needs the edge-scan protocol in VISION3-DIR-SPLIT-P1C.md;
until then this is a diagnostic, not a per-stock DIR calibration.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402
import vision3_50d_checks as v50  # noqa: E402
import vision3_mtf_checks as vmtf  # noqa: E402

FREQS = [3, 10, 20, 30, 40]
TOL = 0.10
STOCKS = {
    "kodak_vision3_50d": "R",
    "kodak_vision3_250d": "R",
    "kodak_vision3_200t": "R",
    "kodak_vision3_500t": "R",
}


def targets(stock: str) -> dict[str, list[float]]:
    if stock == "kodak_vision3_50d":
        return {ch: [1.0] + [v50.TARGET[ch][f] for f in FREQS[1:]] for ch in ("R", "G", "B")}
    # `vision3_mtf_checks.TARGETS` already includes the 3 cy/mm = 1.0 anchor.
    target = vmtf.TARGETS[stock]
    return {ch: list(target[ch]) for ch in ("R", "G", "B")}


def mtf(engine, stock: str, dir_on: bool) -> dict[str, list[float]]:
    chart = v50.mtf_chart()
    out = v50.di(engine, chart, {"film_stock": stock, "halation_active": True,
                                 "dir_couplers_active": dir_on})
    band = out.shape[0] // len(FREQS)
    got: dict[str, dict[int, float]] = {"R": {}, "G": {}, "B": {}}
    for i, f in enumerate(FREQS):
        row = out[i * band + 40:(i + 1) * band - 40].mean(axis=0)
        for c, name in enumerate(("R", "G", "B")):
            got[name][f] = v50.fundamental(row[:, c], f * 35.0)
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

    for stock in STOCKS:
        target = targets(stock)
        total = mtf(engine, stock, True)
        scatter = mtf(engine, stock, False)
        report[stock] = {"total": total, "scatter": scatter}
        print(stock)
        for ch in ("R", "G", "B"):
            gain = [total[ch][i] - scatter[ch][i] for i in range(len(FREQS))]
            worst = max(abs(total[ch][i] - target[ch][i]) for i in range(1, len(FREQS)))
            check(worst < TOL, f"  {ch} total worst {worst:.3f} "
                  + " ".join(f"{f}:{total[ch][i]:.3f}/{target[ch][i]:.3f}"
                              for i, f in enumerate(FREQS[1:], 1)))
            mono = all(scatter[ch][i] >= scatter[ch][i + 1] - 0.02 for i in range(1, len(FREQS) - 1))
            check(mono, f"  {ch} scatter-only monotone")
            check(min(gain) >= -0.01, f"  {ch} DIR gain non-negative (min {min(gain):+.3f})")
            check(gain[-1] <= gain[1] + 0.04,
                  f"  {ch} gain 40 {gain[-1]:+.3f} vs 10 {gain[1]:+.3f} (gross-inversion bound)")
            check(max(total[ch]) <= 1.10, f"  {ch} total <= 1.10 (max {max(total[ch]):.3f})")
            print(f"    {ch} scatter {[round(x,3) for x in scatter[ch][1:]]}  "
                  f"gain {[round(x,3) for x in gain[1:]]}")

    report["failures"] = failures
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\n{len(failures)} failure(s)" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())