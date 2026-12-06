#!/usr/bin/env python3
"""Phase 2 P4: per-pixel irradiance-dependent & per-channel reciprocity failure."""
from __future__ import annotations
import argparse
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "print_stock": "kodak_2383",
    "auto_exposure": False,
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}


def di(engine, image, film, time_s):
    session = engine.open(image, dict(BASE, film_stock=film, exposure_time_s=time_s))
    try:
        rgba, _ = session.render_digital_intermediate()
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]


def bw_print(engine, image, film, time_s):
    session = engine.open(image, dict(BASE, film_stock=film,
                                      print_stock="ilford_multigrade_iv_rc",
                                      exposure_time_s=time_s))
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    fields = {f["name"]: f for f in engine.params_schema()["fields"]}
    assert fields["exposure_time_s"]["range"] == [0.0, 3600.0], fields["exposure_time_s"]

    image = np.full((64, 96, 3), 0.184, np.float32)

    # 1. Below-threshold exposures remain bit-identical; past threshold brightness
    # drops cleanly due to physical exposure loss (reciprocity failure).
    for film, short, mid_t, long_t in (
        ("fujifilm_pro_400h", 0.5, 4.0, 16.0),
        ("fujifilm_xtra_400", 1.5, 8.0, 64.0),
        ("kodak_portra_400", 0.5, 8.0, 64.0),
    ):
        base = float(di(engine, image, film, 0.0).mean())
        at_short = float(di(engine, image, film, short).mean())
        assert abs(at_short - base) < 1e-4, (film, short, base, at_short)
        mid = float(di(engine, image, film, mid_t).mean())
        far = float(di(engine, image, film, long_t).mean())
        assert mid < base - 100.0, (film, mid_t, base, mid)
        assert far < mid - 100.0, (film, long_t, mid, far)
        print(f"  ok    {film}: {base:.0f} (@{short}s={at_short:.0f}) -> {mid:.0f} (@{mid_t}s) -> {far:.0f} (@{long_t}s)")

    for film, short, mid_t, long_t in (
        ("ilford_hp5_plus_400", 0.25, 4.0, 32.0),
        ("fujifilm_neopan_acros_100_ii", 60.0, 400.0, 1000.0),
    ):
        base = float(bw_print(engine, image, film, 0.0).mean())
        at_short = float(bw_print(engine, image, film, short).mean())
        assert abs(at_short - base) < 1e-4, (film, short, base, at_short)
        mid = float(bw_print(engine, image, film, mid_t).mean())
        far = float(bw_print(engine, image, film, long_t).mean())
        assert mid < base - 100.0, (film, mid_t, base, mid)
        assert far < mid - 100.0, (film, long_t, mid, far)
        print(f"  ok    {film} (Multigrade): {base:.0f} (@{short}s={at_short:.0f}) -> {mid:.0f} (@{mid_t}s) -> {far:.0f} (@{long_t}s)")

    # 2. Irradiance dependence: shadow loses more fractional signal than bright highlight.
    wedge = np.empty((64, 96, 3), np.float32)
    wedge[:, :48, :] = 0.04   # ~ -2.2 EV shadow
    wedge[:, 48:, :] = 0.50   # ~ +1.4 EV highlight
    off = di(engine, wedge, "kodak_portra_400", 0.0)
    rec = di(engine, wedge, "kodak_portra_400", 16.0)
    shd_loss = float(off[:, :48, 1].mean() - rec[:, :48, 1].mean()) / max(float(off[:, :48, 1].mean()), 1.0)
    hi_loss = float(off[:, 48:, 1].mean() - rec[:, 48:, 1].mean()) / max(float(off[:, 48:, 1].mean()), 1.0)
    assert shd_loss > hi_loss * 1.15, (shd_loss, hi_loss)
    print(f"  ok    irradiance dependence: shadow loss {shd_loss*100:.1f}% > highlight loss {hi_loss*100:.1f}%")

    # 3. Per-channel shift (Provia 100F magenta cast @ 480s; Velvia 100 warm cast @ 240s;
    #    HP5+ B&W strictly neutral R==G==B).
    def scan(film, time_s):
        session = engine.open(image, dict(BASE, film_stock=film, scan_film=True, exposure_time_s=time_s))
        try:
            rgba, _ = session.render("full")
        finally:
            session.close()
        return rgba.astype(np.float64)[..., :3].mean(axis=(0, 1))

    p0 = scan("fujifilm_provia_100f", 0.0)
    p480 = scan("fujifilm_provia_100f", 480.0)
    pr_g_over_r = (p480[1] / p0[1]) / max(p480[0] / p0[0], 1e-6)
    assert pr_g_over_r < 0.96, (p0, p480, pr_g_over_r)
    print(f"  ok    Provia 100F @480s G/R relative retention {pr_g_over_r:.3f} (magenta drift)")

    v0 = scan("fujifilm_velvia_100", 0.0)
    v240 = scan("fujifilm_velvia_100", 240.0)
    vr_b_over_r = (v240[2] / v0[2]) / max(v240[0] / v0[0], 1e-6)
    assert vr_b_over_r < 0.96, (v0, v240, vr_b_over_r)
    print(f"  ok    Velvia 100 @240s B/R relative retention {vr_b_over_r:.3f} (warm drift)")

    hp = bw_print(engine, image, "ilford_hp5_plus_400", 16.0)
    spread = float(max(abs(hp[..., 0].mean() - hp[..., 1].mean()), abs(hp[..., 1].mean() - hp[..., 2].mean())))
    assert spread < 2.0, spread
    print(f"  ok    HP5+ @16s monochrome neutrality (channel spread {spread:.2f} counts)")

    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
