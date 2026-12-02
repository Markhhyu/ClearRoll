#!/usr/bin/env python3
"""ECN-2 push/pull: bounded speed, the right layer ordering, monotone. """
from __future__ import annotations

import argparse, json, math, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
    "auto_exposure": False, "grain_active": False, "glare_active": False,
    "input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
    "output_color_space": "Display P3", "output_cctf_encoding": True,
}

def render(engine, image, delta):
    session = engine.open(image, dict(BASE, **delta))
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]

def density(engine, push, factor, value=0.18):
    img = np.full((256, 384, 3), value * factor, np.float32)
    out = render(engine, img, {"development_active": True,
                               "development_push_stops": float(push),
                               "development_temperature_c": 20.0})
    h, w = out.shape[:2]
    return out[h // 2 - 40:h // 2 + 40, w // 2 - 40:w // 2 + 40].mean(axis=(0, 1))

def solve(engine, push, target):
    lo, hi = -2.5, 2.5
    for _ in range(13):
        mid = 0.5 * (lo + hi)
        v = density(engine, push, 2.0 ** mid)[1]
        if v < target:
            lo = mid
        else:
            hi = mid
    return 2.0 ** (0.5 * (lo + hi))

def slope(engine, push, lo=0.10, hi=0.34):
    return np.abs(density(engine, push, 1.0, hi) - density(engine, push, 1.0, lo))

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    failures = []
    report = {"build": engine.build_info}

    def check(ok, what):
        print(("  ok    " if ok else "  FAIL  ") + what)
        if not ok:
            failures.append(what)

    img = np.full((256, 384, 3), 0.18, np.float32)
    off = render(engine, img, {"development_active": False})
    zero = render(engine, img, {"development_active": True, "development_push_stops": 0.0,
                                "development_temperature_c": 20.0})
    diff = float(np.abs(off - zero).max())
    report["push0_max_abs"] = diff
    check(diff == 0.0, f"push 0 is a byte-exact bypass (max {diff:.3g})")

    target = float(density(engine, 0, 1.0)[1])
    f0 = solve(engine, 0, target)
    speeds = {}
    for push in (-1, 1, 2, 3):
        f = solve(engine, push, target)
        speeds[push] = -math.log2(f / f0)
        print(f"  push {push:+d}: factor {f:.4f}, speed {speeds[push]:+.3f} stop")
    report["speed_stops"] = {str(k): float(v) for k, v in speeds.items()}
    check(0.05 <= speeds[1] <= 0.45, f"push+1 speed {speeds[1]:+.3f} stop (ECN-2 published < 1/3, tolerance 0.45)")
    check(speeds[2] >= speeds[1] - 0.05, "push+2 is not slower than push+1")
    check(speeds[3] >= speeds[2] - 0.05, "push+3 is not slower than push+2")
    check(speeds[-1] <= 0.05, f"pull-1 does not speed the film up ({speeds[-1]:+.3f})")

    base = slope(engine, 0)
    pushed = slope(engine, 1)
    ratio = pushed / np.maximum(base, 1e-9)
    report["contrast_ratio"] = {"R": float(ratio[0]), "G": float(ratio[1]), "B": float(ratio[2])}
    text = " ".join(f"{n}:{ratio[i]:.3f}" for i, n in enumerate("RGB"))
    check(ratio[1] > ratio[0] + 0.02 and ratio[2] > ratio[0] + 0.02,
          f"push+1 strengthens green/blue more than red ({text})")

    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    print("all checks passed" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())