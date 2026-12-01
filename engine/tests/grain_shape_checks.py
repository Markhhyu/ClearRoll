#!/usr/bin/env python3
"""50D grain shape vs film density (P0-2).

The engine applies the shape LUT on the grain stage input density, not on the
DI density the earlier gate used.  This harness reads that input density from
the env-gated SPK_DEBUG_DENSITY probe, pairs it with the 48 um aperture sigma,
and checks the vector-curve ratios at D=1.2 and D=1.5 (B also 1.8).
"""
from __future__ import annotations
import argparse, os, re, sys, tempfile
from pathlib import Path
import numpy as np
from scipy.ndimage import convolve
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
    "auto_exposure": False, "grain_active": False, "glare_active": False,
    "halation_active": False, "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False, "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}
# vector curve ratios sigma(D)/sigma(1.0), from vision3_50d_granularity_curve.json
TARGET = {
    "R": [(1.2, 0.973), (1.5, 0.808)],
    "G": [(1.2, 0.906), (1.5, 0.827)],
    "B": [(1.2, 0.809), (1.5, 0.862), (1.8, 0.735)],
}

def decode(rgba: np.ndarray) -> np.ndarray:
    code = rgba / 65535.0
    b = 10.0 ** ((95.0 - 685.0) / 300.0)
    light = (np.power(10.0, (code * 1023.0 - 685.0) / 300.0) - b) / (1.0 - b)
    return -np.log10(np.maximum(light, 1e-6))

def aperture_sigma(on: np.ndarray, off: np.ndarray, width: int) -> np.ndarray:
    pitch = 35000.0 / width
    radius = 24.0 / pitch
    n = int(np.ceil(radius))
    y, x = np.mgrid[-n:n + 1, -n:n + 1]
    kernel = np.where(np.hypot(x, y) <= radius, 1.0, 0.0)
    kernel /= kernel.sum()
    return np.array([float(convolve(on[..., c] - off[..., c], kernel, mode="nearest").std())
                     for c in range(3)])

def render(engine, image, on: bool) -> np.ndarray:
    session = engine.open(image, dict(BASE, grain_active=on, grain_seed=12345))
    try:
        rgba, _ = session.render_digital_intermediate()
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]

def capture(fn):
    saved = os.dup(2)
    tmp = tempfile.TemporaryFile()
    os.dup2(tmp.fileno(), 2)
    try:
        out = fn()
    finally:
        os.dup2(saved, 2)
        os.close(saved)
    tmp.seek(0)
    text = tmp.read().decode("utf-8", "ignore")
    tmp.close()
    return out, text

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    ap.add_argument("--baseline", action="store_true", help="report only; shape is off")
    args = ap.parse_args()
    if args.baseline:
        os.environ["SPK_GRAIN_SHAPE_OFF"] = "1"
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    os.environ["SPK_DEBUG_DENSITY"] = "1"
    width, height = 384, 256
    levels = np.geomspace(0.03, 20.0, 16)
    in_d = [[], [], []]; sigma = [[], [], []]
    for value in levels:
        image = np.full((height, width, 3), float(value), np.float32)
        on, err = capture(lambda: render(engine, image, True))
        off = render(engine, image, False)
        lines = [line for line in err.splitlines() if line.startswith("density_in ")]
        match = re.search(r"density_in ([\d.]+) ([\d.]+) ([\d.]+)", lines[-1]) if lines else None
        if not match:
            print("missing density probe at", value)
            return 2
        values = [float(v) for v in match.groups()]
        measured = aperture_sigma(on, off, width)
        for c in range(3):
            in_d[c].append(values[c])
            sigma[c].append(float(measured[c]))
    failures = []
    for c, name in enumerate("RGB"):
        d = np.array(in_d[c]); s = np.array(sigma[c])
        order = np.argsort(d); d, s = d[order], s[order]
        s1 = float(np.interp(1.0, d, s))
        print(f"{name}: density range {d.min():.2f}-{d.max():.2f}")
        for target_d, target_ratio in TARGET[name]:
            if not (d.min() <= target_d <= d.max()):
                print(f"  skip D{target_d:.1f} outside range")
                continue
            ratio = float(np.interp(target_d, d, s)) / max(s1, 1e-12)
            err = abs(ratio - target_ratio) / target_ratio
            ok = err <= 0.05
            tag = "baseline" if args.baseline else ("ok    " if ok else "FAIL  ")
            print(f"  {tag} D{target_d:.1f}/D1.0 = {ratio:.3f} (target {target_ratio:.3f}, err {err*100:.1f}%)")
            if not args.baseline and not ok: failures.append(f"{name} D{target_d:.1f}")
    if args.baseline:
        return 0
    print("all checks passed" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())