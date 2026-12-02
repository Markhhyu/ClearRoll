#!/usr/bin/env python3
"""50D grain: the 48 um aperture sigma must not drift with render pitch."""
from __future__ import annotations

import argparse, sys
from pathlib import Path

import numpy as np
from scipy.ndimage import convolve

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
    "auto_exposure": False, "grain_active": False, "glare_active": False,
    "halation_active": False, "scanner_unsharp_amount": 0.0,
    "input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
    "output_color_space": "Display P3", "output_cctf_encoding": True,
}
WIDTHS = (2600, 3840, 5200)

def render(engine, width: int, on: bool) -> np.ndarray:
    height = int(round(width * 2 / 3))
    img = np.full((height, width, 3), 0.18, np.float32)
    session = engine.open(img, dict(BASE, grain_active=on, grain_seed=12345))
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba.astype(np.float64)[..., 1]

def aperture_sigma(width: int, on: np.ndarray, off: np.ndarray) -> float:
    pitch = 35000.0 / width
    radius = 24.0 / pitch
    n = int(np.ceil(radius))
    y, x = np.mgrid[-n:n + 1, -n:n + 1]
    kernel = np.where(np.hypot(x, y) <= radius, 1.0, 0.0)
    kernel /= kernel.sum()
    return float(convolve(on - off, kernel, mode="nearest").std())

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    failures = []
    values = {}
    for width in WIDTHS:
        on = render(engine, width, True)
        off = render(engine, width, False)
        values[width] = aperture_sigma(width, on, off)
        print(f"  {width} px: 48 um aperture sigma {values[width]:.1f}")
    anchor = values[WIDTHS[0]]
    for width in WIDTHS[1:]:
        ratio = values[width] / anchor
        ok = 0.85 <= ratio <= 1.15
        print(("  ok    " if ok else "  FAIL  ") + f"{width} px / 2600 px = {ratio:.3f} (0.85-1.15)")
        if not ok:
            failures.append(str(width))
    print("all checks passed" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())