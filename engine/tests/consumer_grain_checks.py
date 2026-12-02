#!/usr/bin/env python3
"""Consumer-colour class anchor: BlueNeg Gold400/Fuji400, not exact stocks."""
from __future__ import annotations
import argparse, sys
from pathlib import Path
import numpy as np
from scipy.ndimage import convolve
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "print_stock": "kodak_supra_endura", "auto_exposure": False,
    "grain_active": True, "grain_seed": 12345, "glare_active": False,
    "halation_active": False, "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False, "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}
LEVEL = 30000.0
# Measured before the class anchor, at the same 2600 px/print level.
BASELINE = {
    "kodak_gold_200": [583.2, 491.9, 569.9],
    "kodak_ultramax_400": [597.0, 515.1, 588.6],
    "fujifilm_c200": [722.1, 483.3, 523.2],
    "fujifilm_xtra_400": [727.3, 488.8, 537.9],
}
TARGET_CORR = [14.2, 13.7, 13.5]

def render(engine, stock, value, grain):
    img = np.full((1733, 2600, 3), value, np.float32)
    session = engine.open(img, dict(BASE, film_stock=stock, grain_active=grain))
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]

def corr_um(g, pitch):
    x = g - g.mean()
    spec = np.fft.rfft(x, axis=1)
    ac = np.fft.irfft(spec * np.conj(spec), axis=1).mean(axis=0)
    ac /= ac[0]
    acc = 0.0
    for v in ac[1:]:
        if v <= 0:
            break
        acc += v
    return (acc + 1.0) * pitch

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    pitch = 35000.0 / 2600
    radius = 24.0 / pitch
    n = int(np.ceil(radius))
    yy, xx = np.mgrid[-n:n + 1, -n:n + 1]
    kernel = np.where(np.hypot(xx, yy) <= radius, 1.0, 0.0)
    kernel /= kernel.sum()
    failures = []
    for stock, baseline in BASELINE.items():
        lo, hi = 0.01, 4.0
        for _ in range(8):
            mid = 0.5 * (lo + hi)
            if render(engine, stock, mid, True).mean() < LEVEL:
                lo = mid
            else:
                hi = mid
        value = 0.5 * (lo + hi)
        on = render(engine, stock, value, True)
        off = render(engine, stock, value, False)
        delta = on - off
        aperture = np.array([float(convolve(delta[..., c], kernel, mode="nearest").std())
                             for c in range(3)])
        corr = np.array([corr_um(delta[..., c], pitch) for c in range(3)])
        ratio = aperture / np.array(baseline)
        ok_a = np.all((ratio > 0.85) & (ratio < 1.15))
        ok_c = np.all((corr > 0.8 * np.array(TARGET_CORR)) & (corr < 1.2 * np.array(TARGET_CORR)))
        print(f"{'  ok    ' if ok_a and ok_c else '  FAIL  '}{stock}: aperture {np.round(ratio,2)} vs pre-anchor, corr {np.round(corr,1)} um")
        if not (ok_a and ok_c):
            failures.append(stock)
    print("all checks passed" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())
