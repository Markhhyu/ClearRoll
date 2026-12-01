#!/usr/bin/env python3
"""Colour grain structure for Fujifilm Pro 400H (BlueNeg).

    python engine/tests/grain_color_checks.py --library PATH [--resources DIR]

BlueNeg (ICCV 2025) gives blue-intact 35 mm negatives at 7200 dpi
(3.53 um/px), 16-bit linear.  P1a profiles two stocks:

  Pro 400H (NPH400)  10 frames / 4 rolls, medians 12.1/11.8/11.1 um

BlueNeg's "Fuji 400" data (8 frames / 2 rolls, 14.5/13.8/12.3 um) are a
data asset only: the dataset gives a generic label and no product code, so
the identity could not be verified (see GRAIN-COLOR-FUJI400-IDENTITY.md).
The X-TRA 400 proxy was removed rather than shipped as a false identity.

The engine clump is 5.9/5.8/5.25 um (Pro 400H).  At
3.55 um/px the gate holds each channel within 20% of the stock median.
Amplitude stays the existing Fujifilm T2 ratio (0.7105); structure only.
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

LONG = 10128
PITCH_UM = 36.0 * 1000.0 / LONG
TOL = 0.20
STOCKS = {
    "fujifilm_pro_400h": {"R": 12.1, "G": 11.8, "B": 11.1},
}
COMMON = {
    "print_stock": "fujifilm_crystal_archive_typeii",
    "grain_active": True, "grain_sublayers_active": True, "grain_seed": 12345,
    "glare_active": False, "halation_active": False, "auto_exposure": False,
    "input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
    "output_color_space": "Display P3", "output_cctf_encoding": True,
}


def render(engine, base: dict, h: int, w: int, on: bool) -> np.ndarray:
    img = np.full((h, w, 3), 0.18, np.float32)
    session = engine.open(img, {**base, "grain_active": on})
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]


def acov(x: np.ndarray, axis: int) -> np.ndarray:
    q = x - x.mean()
    sp = np.fft.rfft(q, axis=axis)
    ac = np.fft.irfft(sp * np.conj(sp), axis=axis)
    ac = ac.mean(axis=1 - axis if axis == 0 else 0)
    return ac / ac[0]


def integral(ac: np.ndarray) -> float:
    acc = 0.0
    for v in ac[1:]:
        if v <= 0:
            break
        acc += v
    return acc + 1.0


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
    h = int(round(LONG * 2 / 3))
    print(f"render {LONG}x{h} at {PITCH_UM:.2f} um/px")
    failures: list[str] = []
    report: dict = {"build": engine.build_info, "pitch_um": PITCH_UM}

    def check(ok: bool, what: str):
        print(("  ok    " if ok else "  FAIL  ") + what)
        if not ok:
            failures.append(what)

    for stock, target in STOCKS.items():
        base = {**COMMON, "film_stock": stock}
        print(stock)
        on = render(engine, base, h, LONG, True)
        off = render(engine, base, h, LONG, False)
        delta = on - off
        report[stock] = {}
        for c, name in enumerate(("R", "G", "B")):
            g = delta[..., c]
            ac = acov(g, 1)
            px = integral(ac)
            um = px * PITCH_UM
            report[stock][name] = {"integral_px": float(px), "integral_um": float(um),
                                   "lag1": float(ac[1]), "std": float(g.std())}
            print(f"  {name}: lag1 {ac[1]:.3f} integral {px:.2f}px = {um:.1f}um "
                  f"(BlueNeg median {target[name]:.1f}um)")
            check(abs(um - target[name]) / target[name] < TOL,
                  f"{name} integral within {TOL:.0%} of the BlueNeg median")

    report["failures"] = failures
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\n{len(failures)} failure(s)" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())