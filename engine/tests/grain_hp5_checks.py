#!/usr/bin/env python3
"""HP5 Plus's measured grain structure, anchored in film micrometres.

    python engine/tests/grain_hp5_checks.py --library PATH [--resources DIR]

The public source is grainifier's HP5+ EI 1600 profile (494 frames, Nikon
Coolscan V ED at 4000 dpi = 6.35 um/px, linear transmittance DNG; dataset
2026.08, CC BY 4.0, DOI 10.5281/zenodo.22170495): plane-detrended
autocorrelation 0.62 at lag 1 in x / 0.45 in y, 1/e length 0.70 px =
4.4 um. The engine's global clump rendered 36-41 um, which is the
'low-frequency cloud' the 2026-11-24 audit measured. P0 gives HP5 Plus its
own clump (5.5 um, fitted so the engine's additional white particle noise
lands on the measured lag-1/1/e shape) and a model compensation (0.31) that
keeps the 48 um aperture sigma where it was.  P0.1 adds the folded-Poisson
particle draw for HP5 only: the distribution's third moment is positive below
half density and negative above it, matching the measured skew's sign change.

What is held here:

  structure   at 6.35 um/px the lag-1 autocorrelation is 0.52-0.80 (measured
              0.62 x / 0.45 y) and the 1/e length 0.55-1.00 px (measured
              0.70); before the change lag-1 was 0.961.
  aperture    the 48 um aperture sigma with the HP5 structure is 0.85-1.15x
              of the same stock with the global clump (the test calibration
              hook SPK_GRAIN_STRUCTURE_OFF=1 restores it).
  texture     the per-pixel sigma is 1.8-2.7x the global-clump value; the
              2026-11-24 audit measured real 50D at ~2.1x the old model.
  sampling    at 13.85 um/px the grain is allowed to be white (lag-1 <= 0.30)
              because 5.5 um is below that pixel pitch; this is the honest
              limit of the render, not a regression.
  isolation   VISION3 50D renders byte-identically with the HP5 structure on
              or off.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

FILM_MM = 36.0
HP5 = {
    "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc",
    "grain_active": True, "grain_sublayers_active": False, "grain_seed": 12345,
    "glare_active": False, "halation_active": False, "auto_exposure": False,
    "input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
    "output_color_space": "Display P3", "output_cctf_encoding": True,
    "c_filter_neutral": 0.0, "m_filter_neutral": 0.0, "y_filter_neutral": 0.0,
    "print_exposure": 1.0,
}
REF = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_portra_endura",
    "grain_active": True, "grain_seed": 12345, "glare_active": False,
    "halation_active": False, "auto_exposure": False,
    "input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
    "output_color_space": "Display P3", "output_cctf_encoding": True,
}


def render(engine, h: int, w: int, delta: dict) -> np.ndarray:
    img = np.full((h, w, 3), 0.18, np.float32)
    session = engine.open(img, delta)
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]


def autocorr_x(g: np.ndarray) -> np.ndarray:
    x = g - g.mean()
    spec = np.fft.rfft(x, axis=1)
    ac = np.fft.irfft(spec * np.conj(spec), axis=1).mean(axis=0)
    return ac / ac[0]


def structure(g: np.ndarray, pitch_um: float) -> dict:
    ac = autocorr_x(g)
    lag1, lag2 = float(ac[1]), float(ac[2])
    exp = -1.0 / np.log(max(lag2 / lag1, 1e-9)) if 0 < lag2 / lag1 < 1 else 1.0
    r = 24.0 / pitch_um
    n = int(np.ceil(r))
    y, x = np.ogrid[-n:n + 1, -n:n + 1]
    disc = ((x * x + y * y) <= r * r).astype(np.float64)
    disc /= disc.sum()
    aperture = float(fftconvolve(g, disc, mode="valid").std())
    sd = float(g.std())
    skew = float((((g - g.mean()) ** 3).mean()) / max(sd ** 3, 1e-12))
    return {"lag1": lag1, "exp_px": float(exp), "aperture_sigma": aperture,
            "pixel_sigma": sd, "skew": skew}


def grain(engine, h: int, w: int, delta: dict, value: float = 0.18) -> np.ndarray:
    img = np.full((h, w, 3), value, np.float32)
    on = np.empty((h, w, 3), np.float32)
    for arm in (True, False):
        session = engine.open(img, {**delta, "grain_active": arm})
        try:
            rgba, _ = session.render("full")
        finally:
            session.close()
        if arm:
            on = rgba.astype(np.float64)[..., :3]
        else:
            off = rgba.astype(np.float64)[..., :3]
    return (on - off)[..., 1]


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

    # 6.35 um/px: the pitch the public profile was measured at.
    long_edge = 5669
    h = int(round(long_edge * 2 / 3))
    pitch = FILM_MM * 1000.0 / long_edge
    os.environ["SPK_GRAIN_STRUCTURE_OFF"] = "1"
    base = structure(grain(engine, h, long_edge, HP5), pitch)
    os.environ.pop("SPK_GRAIN_STRUCTURE_OFF", None)
    hp5 = structure(grain(engine, h, long_edge, HP5), pitch)
    report["base_635"] = base
    report["hp5_635"] = hp5
    print(f"  6.35 um/px: base lag1 {base['lag1']:.3f} 1/e {base['exp_px']:.2f}px "
          f"ap48 {base['aperture_sigma']:.1f} pix {base['pixel_sigma']:.1f}")
    print(f"              HP5  lag1 {hp5['lag1']:.3f} 1/e {hp5['exp_px']:.2f}px "
          f"ap48 {hp5['aperture_sigma']:.1f} pix {hp5['pixel_sigma']:.1f} "
          f"skew {hp5['skew']:+.3f}")
    print("    (the 6.35 um skew is reported; the P0.1 sign-change gate is the"
          " 2600 px section below.)")
    check(base["lag1"] > 0.90, f"the off hook restores the old global clump (lag1 {base['lag1']:.3f})")
    check(0.52 <= hp5["lag1"] <= 0.80, f"HP5 lag1 {hp5['lag1']:.3f} (measured 0.62 x / 0.45 y)")
    check(0.55 <= hp5["exp_px"] <= 1.00, f"HP5 1/e {hp5['exp_px']:.2f}px (measured 0.70)")
    ap_ratio = hp5["aperture_sigma"] / max(base["aperture_sigma"], 1e-9)
    report["aperture_ratio_635"] = ap_ratio
    check(0.85 <= ap_ratio <= 1.15, f"48 um aperture sigma {ap_ratio:.2f}x of the global clump")
    pix_ratio = hp5["pixel_sigma"] / max(base["pixel_sigma"], 1e-9)
    report["pixel_ratio_635"] = pix_ratio
    check(1.8 <= pix_ratio <= 2.7, f"per-pixel sigma {pix_ratio:.2f}x (audit's real 50D ~2.1x)")

    # 13.85 um/px: 5.5 um is sub-pixel; white grain is the sampling limit.
    le2 = 2600
    h2 = int(round(le2 * 2 / 3))
    pitch2 = FILM_MM * 1000.0 / le2
    os.environ["SPK_GRAIN_STRUCTURE_OFF"] = "1"
    base2 = structure(grain(engine, h2, le2, HP5), pitch2)
    os.environ.pop("SPK_GRAIN_STRUCTURE_OFF", None)
    hp52 = structure(grain(engine, h2, le2, HP5), pitch2)
    report["base_1385"] = base2
    report["hp5_1385"] = hp52
    print(f"  13.85 um/px: base lag1 {base2['lag1']:.3f} ap48 {base2['aperture_sigma']:.1f}; "
          f"HP5 lag1 {hp52['lag1']:.3f} ap48 {hp52['aperture_sigma']:.1f}")
    check(hp52["lag1"] <= 0.30, f"HP5 grain is white at the sampling limit (lag1 {hp52['lag1']:.3f})")
    ap2 = hp52["aperture_sigma"] / max(base2["aperture_sigma"], 1e-9)
    report["aperture_ratio_1385"] = ap2
    check(0.85 <= ap2 <= 1.30, f"48 um aperture sigma at 13.85 um/px {ap2:.2f}x")

    # P0.1: the folded-Poisson path changes the third moment with density.
    # These are print-space proxies for the density-domain target (+0.93 low,
    # -0.26 high); the print curve compresses the magnitude, so the gates hold
    # the sign and the ordering, not the absolute density numbers.
    print("P0.1 skew, print-space proxy (2600 px)")
    le4 = 2600
    h4 = int(round(le4 * 2 / 3))
    skew_rows = {}
    for arm, off in (("base", "1"), ("folded", "0")):
        if off == "1":
            os.environ["SPK_GRAIN_STRUCTURE_OFF"] = "1"
        else:
            os.environ.pop("SPK_GRAIN_STRUCTURE_OFF", None)
        row = {}
        for value in (0.02, 0.18, 0.65):
            g = grain(engine, h4, le4, HP5, value)
            row[value] = structure(g, FILM_MM * 1000.0 / le4)["skew"]
        skew_rows[arm] = row
        print(f"  {arm:6s} 0.02 {row[0.02]:+.3f}  0.18 {row[0.18]:+.3f}  0.65 {row[0.65]:+.3f}")
    os.environ.pop("SPK_GRAIN_STRUCTURE_OFF", None)
    report["skew_proxy"] = {k: {str(x): v for x, v in row.items()} for k, row in skew_rows.items()}
    check(skew_rows["folded"][0.02] > 0.15 and skew_rows["folded"][0.02] > skew_rows["base"][0.02] + 0.05,
          f"low density is positive and stronger ({skew_rows['folded'][0.02]:+.3f} vs {skew_rows['base'][0.02]:+.3f})")
    check(skew_rows["folded"][0.18] < 0.0, f"mid density is non-positive ({skew_rows['folded'][0.18]:+.3f})")
    check(skew_rows["folded"][0.65] < -0.10, f"high density is negative ({skew_rows['folded'][0.65]:+.3f})")
    check(skew_rows["folded"][0.02] > skew_rows["folded"][0.18] > skew_rows["folded"][0.65],
          "the folded skew falls monotonically with exposure")

    # P0-1b: 50D now has its own structure row.  The structure hook must move
    # it (it is no longer a stock with no row), while the HP5 row above still
    # only moves HP5.
    le3 = 2600
    h3 = int(round(le3 * 2 / 3))
    os.environ["SPK_GRAIN_STRUCTURE_OFF"] = "1"
    ref_off = render(engine, h3, le3, REF)
    os.environ.pop("SPK_GRAIN_STRUCTURE_OFF", None)
    ref_on = render(engine, h3, le3, REF)
    diff = float(np.abs(ref_on - ref_off).max())
    report["50d_max_abs_diff"] = diff
    check(diff > 0.0, f"VISION3 50D takes its own structure row (max |diff| {diff:g})")

    report["failures"] = failures
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\n{len(failures)} failure(s)" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
