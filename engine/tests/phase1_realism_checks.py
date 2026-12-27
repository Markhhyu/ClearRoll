#!/usr/bin/env python3
"""Phase 1 film realism regression checks.

Verifies all five Phase 1 areas in ClearRoll:
  1. B&W single-emulsion grain stream & ISO 6328 RMS calibration.
  2. Split Binomial-Poisson grain skewness sign reversal vs density.
  3. B&W (process=2) & E-6 (process=3) development_morph behaviour.
  4. Enlarger optical lens blur (minilab bypass, striped parity) & measured dichroics.
  5. Langmuir saturating DIR couplers & B&W same-layer-only edge neutrality.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402
from minilab_engine_checks import Env  # noqa: E402

FILM_MM = 36.0
BASE_COLOR = {
    "film_stock": "kodak_vision3_50d",
    "print_stock": "kodak_2383",
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "auto_exposure": False,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}
BASE_BW = {
    "film_stock": "ilford_hp5_plus_400",
    "print_stock": "ilford_multigrade_iv_rc",
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "auto_exposure": False,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}


def render(engine: spk.Engine, img: np.ndarray, delta: dict) -> np.ndarray:
    with engine.open(img, delta) as session:
        rgba, _ = session.render("full")
    return rgba.astype(np.float64)[..., :3]


def aperture_48um_rms(g: np.ndarray, width_px: int) -> float:
    pitch_um = FILM_MM * 1000.0 / float(width_px)
    r = 24.0 / pitch_um
    n = int(np.ceil(r))
    y, x = np.ogrid[-n:n + 1, -n:n + 1]
    disc = ((x * x + y * y) <= r * r).astype(np.float64)
    disc /= disc.sum()
    return float(fftconvolve(g, disc, mode="valid").std())


def fisher_skew(x: np.ndarray) -> float:
    centered = x - x.mean()
    sd = float(centered.std())
    if sd <= 1e-12:
        return 0.0
    return float((centered ** 3).mean() / (sd ** 3))


def check_bw_grain(engine: spk.Engine) -> None:
    print("1. B&W single-emulsion grain & ISO 6328 RMS calibration")
    w, h = 1500, 120
    gray = np.full((h, w, 3), 0.184, np.float32)
    rms: dict[str, float] = {}
    for stock in ("kodak_tri_x_400", "ilford_hp5_plus_400", "kodak_tmax_100", "fujifilm_neopan_acros_100_ii"):
        delta = {**BASE_BW, "film_stock": stock, "grain_active": True,
                 "grain_sublayers_active": True, "grain_seed": 42}
        rgb = render(engine, gray, delta)
        if stock in ("ilford_hp5_plus_400", "kodak_tri_x_400"):
            rg = float(np.max(np.abs(rgb[..., 0] - rgb[..., 1])))
            gb = float(np.max(np.abs(rgb[..., 1] - rgb[..., 2])))
            assert rg <= 2.0 and gb <= 2.0, f"{stock} B&W grain not single-stream: |R-G|={rg}, |G-B|={gb}"
            print(f"  ok    {stock} monochrome grain stream: max|R-G|={rg:.1f}, max|G-B|={gb:.1f}")
        rms[stock] = aperture_48um_rms(rgb[..., 1], w)
    print(f"  info  48um RMS @ sublayers_active=True: { {k: round(v, 1) for k, v in rms.items()} }")
    fast_min = min(rms["kodak_tri_x_400"], rms["ilford_hp5_plus_400"])
    assert fast_min > 1.5 * rms["kodak_tmax_100"], f"ISO 400 not >1.5x TMax: {rms}"
    assert rms["kodak_tmax_100"] > rms["fujifilm_neopan_acros_100_ii"], f"TMax <= Acros: {rms}"
    print("  ok    ISO 6328 48um RMS hierarchy holds (ISO 400 >> TMax 100 > Acros II)")


def check_binomial_poisson_skew(engine: spk.Engine) -> None:
    print("2. Split Binomial-Poisson grain skewness vs exposure")
    w, h = 2600, 128

    def proxy_skew(base_delta: dict, value: float) -> float:
        img = np.full((h, w, 3), value, np.float32)
        on = render(engine, img, {**base_delta, "grain_active": True})
        off = render(engine, img, {**base_delta, "grain_active": False})
        return fisher_skew((on - off)[..., 1])

    hp5_delta = {**BASE_BW, "film_stock": "ilford_hp5_plus_400", "grain_sublayers_active": True, "grain_seed": 17}
    skew_low = proxy_skew(hp5_delta, 0.02)
    skew_high = proxy_skew(hp5_delta, 0.65)
    print(f"  info  HP5+ print-proxy skew (sub=True): 0.02={skew_low:+.3f}, 0.65={skew_high:+.3f}")
    assert skew_low > 0.10, f"expected positive skew at low exposure, got {skew_low:+.3f}"
    assert skew_high < -0.10, f"expected negative skew at high exposure, got {skew_high:+.3f}"

    v3_delta = {**BASE_COLOR, "film_stock": "kodak_vision3_50d", "grain_sublayers_active": True, "grain_seed": 17}
    v3_low = proxy_skew(v3_delta, 0.02)
    v3_high = proxy_skew(v3_delta, 2.0)
    print(f"  info  VISION3 50D print-proxy skew (sub=True): 0.02={v3_low:+.3f}, 2.0={v3_high:+.3f}")
    assert v3_low > 0.20 and v3_high < v3_low - 0.30, f"50D skew did not drop cleanly: {v3_low:+.3f} -> {v3_high:+.3f}"
    print("  ok    Split Binomial-Poisson skewness falls/reverses cleanly from toe to shoulder")


def check_bw_and_e6_dev_morph(engine: spk.Engine) -> None:
    print("3. B&W (process=2) & E-6 (process=3) development_morph")
    # B&W step pair (-1 stop vs +1 stop around midgray) on HP5+:
    # measure sensitometric film density contrast (ΔD) via linear scan + print neutrality.
    img_bw = np.empty((64, 128, 3), np.float32)
    img_bw[:, :64, :] = 0.09
    img_bw[:, 64:, :] = 0.36
    deltas_d: dict[float, float] = {}
    for push in (-1.0, 0.0, 1.0):
        print_rgb = render(engine, img_bw, {**BASE_BW, "development_active": True, "development_push_stops": push})
        rg = float(np.max(np.abs(print_rgb[..., 0] - print_rgb[..., 1])))
        assert rg <= 64.0, f"HP5+ push {push} broke neutrality: max|R-G|={rg}"
        scan_lin = render(engine, img_bw, {**BASE_BW, "scan_film": True, "output_cctf_encoding": False,
                                            "development_active": True, "development_push_stops": push})
        d = -np.log10(np.clip(scan_lin[..., 1] / 65535.0, 1e-6, 1.0))
        d_lo = float(d[:, :64].mean())
        d_hi = float(d[:, 64:].mean())
        deltas_d[push] = d_hi - d_lo
    print(f"  info  HP5+ ±1-stop ΔD: pull={deltas_d[-1.0]:.3f}, std={deltas_d[0.0]:.3f}, push={deltas_d[1.0]:.3f}")
    assert deltas_d[-1.0] < deltas_d[0.0] < deltas_d[1.0], f"B&W push ΔD order failed: {deltas_d}"
    print("  ok    B&W process=2 pull softens and push steepens ΔD contrast while staying neutral")

    # E-6 reversal Ektachrome 100 on midgray
    mid = np.full((64, 64, 3), 0.184, np.float32)
    means: dict[float, float] = {}
    for push in (-1.0, 0.0, 1.0):
        rgb = render(engine, mid, {**BASE_COLOR, "film_stock": "kodak_ektachrome_100",
                                   "scan_film": True, "development_active": True,
                                   "development_push_stops": push})
        means[push] = float(rgb[..., 1].mean())
    print(f"  info  Ektachrome 100 midgray: pull={means[-1.0]:.1f}, std={means[0.0]:.1f}, push={means[1.0]:.1f}")
    assert means[-1.0] < means[0.0] - 500.0 and means[1.0] > means[0.0] + 500.0, f"E-6 push/pull failed: {means}"
    print("  ok    E-6 process=3 pull darkens and push brightens positive slide midgray")


def check_enlarger_blur_and_dichroics(engine: spk.Engine) -> None:
    print("4. Enlarger lens blur & measured dichroics")
    # Use catalogued minilab pair Portra 400 -> Portra Endura to verify minilab bypass.
    edge = np.empty((128, 256, 3), np.float32)
    edge[:, :128, :] = 0.04
    edge[:, 128:, :] = 0.60
    sharp = render(engine, edge, {**BASE_COLOR, "film_stock": "kodak_portra_400",
                                  "print_stock": "kodak_portra_endura", "enlarger_lens_blur": 0.0})
    blur_d = {**BASE_COLOR, "film_stock": "kodak_portra_400",
              "print_stock": "kodak_portra_endura", "enlarger_lens_blur": 3.0}
    blurred = render(engine, edge, blur_d)
    grad_sharp = float(np.max(np.abs(np.diff(sharp[16:-16, :, 1], axis=1))))
    grad_blur = float(np.max(np.abs(np.diff(blurred[16:-16, :, 1], axis=1))))
    print(f"  info  Portra 400/Endura edge max |dG/dx|: blur=0 -> {grad_sharp:.1f}, blur=3 -> {grad_blur:.1f}")
    assert grad_blur < 0.5 * grad_sharp, f"enlarger blur too weak or minilab not bypassed: {grad_blur} vs {grad_sharp}"

    for mask in (False, True):
        mask_opts = {"contrast_mask_active": mask}
        if mask:
            mask_opts["contrast_mask_highlights"] = 0.4
            mask_opts["contrast_mask_shadows"] = 0.4
        full = render(engine, edge, {**blur_d, **mask_opts})
        striped = render(engine, edge, {**blur_d, **mask_opts, "striped": True, "strip_rows": 32})
        max_diff = int(np.max(np.abs(full - striped)))
        assert max_diff <= 1, f"striped parity failed for contrast_mask_active={mask}: max_diff={max_diff}"
        print(f"  ok    striped parity contrast_mask_active={mask}: max_diff={max_diff}")

    patch = np.full((64, 64, 3), [0.35, 0.18, 0.08], np.float32)
    heads = ("custom", "durst_digital_light", "edmund_optics", "thorlabs")
    # 50D / 2383 now has a minilab table. It applies the change relative to
    # each head's neutral setting. Keep the original optical probe at 0.4 CC
    # and also exercise the desktop slider at 0.4 * FILTER_SHIFT_CC (16 CC).
    # Scope the overrides to these renders so the blur probe and DIR checks
    # keep their own route selection.
    for route, optical, scale in (("optical", "1", 1.0), ("desktop", None, 40.0)):
        with Env(SPK_V2_REFERENCE_OPTICAL=optical, SPK_NEGATIVE_HUE=None):
            renders = {head: render(engine, patch, {
                **BASE_COLOR,
                "enlarger_dichroics": head,
                "m_filter_shift": 0.4,
                "y_filter_shift": 0.4,
                "filter_shift_scale": scale,
            }) for head in heads}
        for i, a in enumerate(heads):
            for b in heads[i + 1:]:
                diff = float(np.max(np.abs(renders[a] - renders[b])))
                assert diff > 5.0, f"{route} dichroic heads {a} and {b} collapsed: max_diff={diff}"
                print(f"  ok    {route} dichroics {a} vs {b}: max_diff={diff}")
    try:
        render(engine, patch, {**BASE_COLOR, "enlarger_dichroics": "invalid_head"})
    except spk.EngineError as exc:
        print(f"  ok    all 4 dichroic heads distinct; invalid head rejected ({exc})")
    else:
        raise AssertionError("invalid enlarger_dichroics was accepted")


def check_langmuir_and_bw_dir(engine: spk.Engine) -> None:
    print("5. Langmuir DIR couplers & B&W edge neutrality")
    saturated = np.empty((64, 192, 3), np.float32)
    saturated[:, :64, :] = [1.5, 0.1, 0.1]
    saturated[:, 64:128, :] = [0.1, 1.5, 0.1]
    saturated[:, 128:, :] = [0.1, 0.1, 1.5]
    delta_dir = {**BASE_COLOR, "film_stock": "kodak_vision3_50d", "scan_film": True, "dir_couplers_active": True}

    prev = os.environ.get("SPK_REFERENCE_COUPLERS")
    try:
        os.environ.pop("SPK_REFERENCE_COUPLERS", None)
        langmuir_img = render(engine, saturated, delta_dir)
        os.environ["SPK_REFERENCE_COUPLERS"] = "1"
        ref_img = render(engine, saturated, delta_dir)
    finally:
        if prev is None:
            os.environ.pop("SPK_REFERENCE_COUPLERS", None)
        else:
            os.environ["SPK_REFERENCE_COUPLERS"] = prev

    diff = float(np.max(np.abs(langmuir_img - ref_img)))
    assert diff > 5.0, f"Langmuir DIR produced negligible difference vs SPK_REFERENCE_COUPLERS=1: {diff}"
    print(f"  ok    Langmuir + couplers.toml differs cleanly from reference (max_diff={diff:.1f})")

    bw_edge = np.empty((128, 256, 3), np.float32)
    bw_edge[:, :128, :] = 0.03
    bw_edge[:, 128:, :] = 0.85
    bw_out = render(engine, bw_edge, {**BASE_BW, "dir_couplers_active": True})
    rg = float(np.max(np.abs(bw_out[..., 0] - bw_out[..., 1])))
    gb = float(np.max(np.abs(bw_out[..., 1] - bw_out[..., 2])))
    assert rg <= 64.0 and gb <= 64.0, f"B&W sharp edge picked up DIR chroma shift: |R-G|={rg}, |G-B|={gb}"
    print(f"  ok    B&W sharp edge stays neutral under active DIR (max|R-G|={rg:.1f}, max|G-B|={gb:.1f})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()

    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    check_bw_grain(engine)
    check_binomial_poisson_skew(engine)
    check_bw_and_e6_dev_morph(engine)
    check_enlarger_blur_and_dichroics(engine)
    check_langmuir_and_bw_dir(engine)
    print("all Phase 1 realism checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
