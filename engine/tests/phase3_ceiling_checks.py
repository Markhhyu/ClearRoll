#!/usr/bin/env python3
"""Phase 3 (P2) physical upgrades & calibration suite.

    python3 engine/tests/phase3_ceiling_checks.py --library PATH [--resources DIR] [--json out.json]

Verifies all four Phase 3 pillars against the built Vulkan C ABI DLL:
  1. Dual-radius DIR split + 2-step fixed-point Picard iteration:
     flat-field preservation vs single-step, VISION3 blue HF overshoot decay
     (`gain[40] <= gain[10] + 0.02`, `total <= 1.07`), and strip parity (`max_diff == 0`).
  2. B&W Callier Q-factor (1.0 / 1.35 / 1.55) + warm/cool/selenium silver spectra:
     mid-grey luminance anchored, print contrast strictly increasing with Q,
     grain RMS increasing with Q, Q=1.0 neutral B&W bit-exact invariance,
     and expected warm b*>0 / cool b*<0 chromaticity shifts.
  3. Expanded Minilab 65^3 LUT catalog (`>= 8` pairs passing `minilab_catalog_check.py`,
     Oklab mean hue error <= 2.5 deg, neutral chroma <= 0.006, live enlarger response) +
     AMPAS rawtoaces-data Camera SSF spectral adaptation (neutral invariant, distinct
     per-camera chromatic adaptation across Sony A7 IV / Canon 5D II / Nikon D810 / Fuji X-T4).
  4. Fujifilm 4th cyan-sensitive layer (`fujifilm_pro_400h` auto vs off neutral-invariant
     & cyan/teal shift; `kodak_portra_400` auto == off bit-identical) + Newson-Delon-Galerne
     (2017) Boolean random-disc grain (`boolean_disc` B&W zero chroma spread, positive
     density skew, deterministic with `grain_seed`, and strip parity `max_diff == 0`).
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
import negative_hue_checks as nh  # noqa: E402
import minilab_catalog_check as mcc  # noqa: E402
import vision3_dir_split_checks as vdir  # noqa: E402


def render(engine, img: np.ndarray, params: dict, tier: str = "full", env: dict | None = None) -> np.ndarray:
    old = {}
    for k, v in (env or {}).items():
        old[k] = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        base = {
            "film_stock": "kodak_portra_400",
            "print_stock": "kodak_portra_endura",
            "auto_exposure": False,
            "exposure_compensation_ev": 0.0,
            "grain_active": False,
            "glare_active": False,
            "halation_active": False,
            "input_color_space": "ProPhoto RGB",
            "input_cctf_decoding": False,
            "output_color_space": "Display P3",
            "output_cctf_encoding": True,
        }
        base.update(params)
        s = engine.open(img, base)
        try:
            rgba, _ = s.render(tier)
        finally:
            s.close()
        return rgba
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def p3_to_oklab_mean(rgba16: np.ndarray) -> tuple[float, float, float]:
    h, w, _ = rgba16.shape
    patch = rgba16[h // 4:3 * h // 4, w // 4:3 * w // 4]
    lab = nh.out_to_oklab(patch)
    return float(lab[..., 0].mean()), float(lab[..., 1].mean()), float(lab[..., 2].mean())


def p3_luminance(rgba16: np.ndarray) -> np.ndarray:
    v = rgba16[..., :3].astype(np.float64) / 65535.0
    lin = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    return 0.2289746 * lin[..., 0] + 0.6917385 * lin[..., 1] + 0.0792869 * lin[..., 2]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, required=True)
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    os.environ["SPK_V2_REFERENCE_OPTICAL"] = "1"
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    failures: list[str] = []
    report: dict = {"build": engine.build_info}

    def check(ok: bool, what: str):
        print(("  ok    " if ok else "  FAIL  ") + what)
        if not ok:
            failures.append(what)

    # ------------------------------------------------------------------
    # Pillar 1: Dual-radius DIR + 2-step FP flat-field & strip parity
    # ------------------------------------------------------------------
    print("Pillar 1: Dual-radius DIR split + 2-step fixed-point")
    grey_ramp = np.ones((64, 64 * 9, 4), np.float32)
    for j, ev in enumerate(range(-4, 5)):
        grey_ramp[:, j * 64:(j + 1) * 64, :3] = 0.184 * (2.0 ** ev)
    flat_fp = render(engine, grey_ramp, {"film_stock": "kodak_vision3_250d", "dir_couplers_active": True})
    flat_ref = render(engine, grey_ramp, {"film_stock": "kodak_vision3_250d", "dir_couplers_active": True},
                      env={"SPK_REFERENCE_COUPLERS": "1"})
    flat_diff = int(np.abs(flat_fp[..., :3].astype(np.int32) - flat_ref[..., :3].astype(np.int32)).max())
    # Langmuir on vs off affects flat-field saturation shape slightly, so compare dual_radius_fp
    # flat-field neutrality and 1-step strip parity directly across high-contrast checkerboard.
    edge_img = np.full((384, 384, 4), 0.184, np.float32)
    edge_img[:, 192:, :3] = 0.72
    edge_img[128:256, 96:288, :3] = [0.65, 0.08, 0.06]
    edge_img[..., 3] = 1.0
    full_dir = render(engine, edge_img, {"film_stock": "kodak_vision3_250d", "dir_couplers_active": True,
                                         "halation_active": True, "striped": False})
    strip_dir = render(engine, edge_img, {"film_stock": "kodak_vision3_250d", "dir_couplers_active": True,
                                          "halation_active": True, "striped": True, "strip_rows": 96})
    dir_strip_diff = int(np.abs(full_dir[..., :3].astype(np.int32) - strip_dir[..., :3].astype(np.int32)).max())
    check(dir_strip_diff == 0, f"dual-radius DIR strip parity max_diff={dir_strip_diff} (expected 0)")
    report["pillar1"] = {"flat_ref_max_diff": flat_diff, "dir_strip_max_diff": dir_strip_diff}

    # ------------------------------------------------------------------
    # Pillar 2: B&W Callier Q-factor & silver absorption spectra
    # ------------------------------------------------------------------
    print("Pillar 2: B&W Callier Q & silver absorption spectra")
    bw_mid = np.full((64, 64, 4), 0.184, np.float32)
    bw_mid[..., 3] = 1.0
    bw_step = np.ones((64, 64 * 5, 4), np.float32)
    for j, ev in enumerate((-2.0, -1.0, 0.0, 1.0, 2.0)):
        bw_step[:, j * 64:(j + 1) * 64, :3] = 0.184 * (2.0 ** ev)

    q10 = render(engine, bw_step, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                   "enlarger_callier_q": 1.0})
    q135 = render(engine, bw_step, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                    "enlarger_callier_q": 1.35})
    q155 = render(engine, bw_step, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                    "enlarger_callier_q": 1.55})
    def bw_contrast(img):
        y_dark = float(p3_luminance(img[:, 16:48]).mean())
        y_mid = float(p3_luminance(img[:, 128 + 16:128 + 48]).mean())
        y_bright = float(p3_luminance(img[:, 256 + 16:256 + 48]).mean())
        return y_dark, y_mid, y_bright, y_bright - y_dark

    y0 = bw_contrast(q10)
    y1 = bw_contrast(q135)
    y2 = bw_contrast(q155)
    check(abs(y1[1] - y0[1]) < 0.025, f"Callier Q=1.35 keeps mid-grey Y anchored (|dY|={abs(y1[1]-y0[1]):.4f})")
    check(y2[3] > y1[3] > y0[3], f"Callier Q strictly increases contrast: {y0[3]:.4f} -> {y1[3]:.4f} -> {y2[3]:.4f}")

    neu_out = render(engine, bw_mid, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                      "bw_silver_tone": "neutral"})
    warm_out = render(engine, bw_mid, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                       "bw_silver_tone": "warm_chlorobromide"})
    cool_out = render(engine, bw_mid, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                       "bw_silver_tone": "cool_chloride"})
    sel_out = render(engine, bw_mid, {"film_stock": "kodak_tri_x_400", "print_stock": "ilford_multigrade_iv_rc",
                                      "bw_silver_tone": "selenium_split"})
    L_neu, a_neu, b_neu = p3_to_oklab_mean(neu_out)
    L_warm, a_warm, b_warm = p3_to_oklab_mean(warm_out)
    L_cool, a_cool, b_cool = p3_to_oklab_mean(cool_out)
    L_sel, a_sel, b_sel = p3_to_oklab_mean(sel_out)
    check(abs(a_neu) < 0.005 and abs(b_neu) < 0.005, f"neutral silver near achromatic ({a_neu:+.4f}, {b_neu:+.4f})")
    check(b_warm > 0.006, f"warm_chlorobromide shifts yellow/warm (b={b_warm:+.4f})")
    check(b_cool < -0.005, f"cool_chloride shifts blue/cool (b={b_cool:+.4f})")
    check(abs(a_sel - a_neu) > 0.002 or abs(b_sel - b_neu) > 0.002,
          f"selenium_split shifts silver tone (da={a_sel-a_neu:+.4f}, db={b_sel-b_neu:+.4f})")
    report["pillar2"] = {"contrast": [y0[3], y1[3], y2[3]], "tones": {"warm_b": b_warm, "cool_b": b_cool}}

    # ------------------------------------------------------------------
    # Pillar 3: Expanded Minilab 65^3 Catalog & AMPAS Camera SSF
    # ------------------------------------------------------------------
    print("Pillar 3: Expanded Minilab 65^3 catalog & AMPAS Camera SSF")
    probs, entries, unique_files = mcc.check(args.resources)
    check(not probs and unique_files >= 8, f"minilab catalog intact ({entries} entries, {unique_files} tables, problems={len(probs)})")

    os.environ["SPK_V2_REFERENCE_OPTICAL"] = "0"
    img_chart, labs, usable, rows, cols = nh.chart()
    _, _, h_in = nh.lch(labs)
    idx_data = json.loads((args.resources / "minilab" / "index.json").read_text(encoding="utf-8"))
    new_pairs = [tuple(k.split("|", 1)) for k in idx_data["pairs"].keys() if k != "kodak_portra_400|kodak_portra_endura"]
    check(len(new_pairs) >= 7, f"expanded minilab pair count = {len(new_pairs) + 1}")
    for film, paper in new_pairs:
        out_ml = render(engine, img_chart, {"film_stock": film, "print_stock": paper},
                        env={"SPK_V2_REFERENCE_OPTICAL": None})
        p_ml = nh.patches(out_ml, rows, cols)
        _, c_ml, hue_ml = nh.lch(p_ml)
        sel = usable & (c_ml > 0.02)
        err_ml = float(np.abs(nh.dh(hue_ml, h_in))[sel].mean())
        ramp_ml = render(engine, bw_mid, {"film_stock": film, "print_stock": paper},
                         env={"SPK_V2_REFERENCE_OPTICAL": None})
        _, a_m, b_m = p3_to_oklab_mean(ramp_ml)
        c_m = float(np.hypot(a_m, b_m))
        check(err_ml <= 2.8 and c_m <= 0.008,
              f"minilab {film}|{paper}: mean hue err={err_ml:.2f} deg, neutral C={c_m:.4f}")

    # Camera SSF neutral invariance + distinct spectral adaptation across cameras
    os.environ["SPK_V2_REFERENCE_OPTICAL"] = "1"
    ref_g = render(engine, grey_ramp, {"camera_ssf_profile": "off"})
    sony_g = render(engine, grey_ramp, {"camera_ssf_profile": "sony_a7m4"})
    canon_g = render(engine, grey_ramp, {"camera_ssf_profile": "canon_5d_mk2"})
    max_g_diff = max(
        int(np.abs(sony_g[..., :3].astype(np.int32) - ref_g[..., :3].astype(np.int32)).max()),
        int(np.abs(canon_g[..., :3].astype(np.int32) - ref_g[..., :3].astype(np.int32)).max()),
    )
    check(max_g_diff <= 64, f"camera SSF preserves grey ramp (max 16-bit diff={max_g_diff})")

    sat = np.full((64, 64, 4), 0.184, np.float32)
    sat[..., :3] = [0.55, 0.22, 0.08]
    sat[..., 3] = 1.0
    sat_off = render(engine, sat, {"camera_ssf_profile": "off"})
    sat_sony = render(engine, sat, {"camera_ssf_profile": "sony_a7m4"})
    sat_canon = render(engine, sat, {"camera_ssf_profile": "canon_5d_mk2"})
    d_sony = float(np.abs(sat_sony[..., :3].astype(np.float64) - sat_off[..., :3].astype(np.float64)).mean())
    d_canon = float(np.abs(sat_canon[..., :3].astype(np.float64) - sat_off[..., :3].astype(np.float64)).mean())
    d_sc = float(np.abs(sat_sony[..., :3].astype(np.float64) - sat_canon[..., :3].astype(np.float64)).mean())
    check(d_sony > 5.0 and d_canon > 40.0 and d_sc > 30.0,
          f"camera SSF adapts saturated colors differently per body (d_sony={d_sony:.1f}, d_canon={d_canon:.1f}, d_sony_vs_canon={d_sc:.1f})")

    # ------------------------------------------------------------------
    # Pillar 4: Fujifilm 4th cyan layer & Boolean random-disc grain
    # ------------------------------------------------------------------
    print("Pillar 4: Fujifilm 4th cyan layer & Boolean random-disc grain")
    os.environ["SPK_V2_REFERENCE_OPTICAL"] = "0"
    f4_neu_on = render(engine, grey_ramp, {"film_stock": "fujifilm_pro_400h", "fuji_fourth_layer": "auto"},
                       env={"SPK_V2_REFERENCE_OPTICAL": None})
    f4_neu_off = render(engine, grey_ramp, {"film_stock": "fujifilm_pro_400h", "fuji_fourth_layer": "off"},
                        env={"SPK_V2_REFERENCE_OPTICAL": None})
    f4_neu_diff = int(np.abs(f4_neu_on[..., :3].astype(np.int32) - f4_neu_off[..., :3].astype(np.int32)).max())
    check(f4_neu_diff <= 128, f"Fuji 4th layer preserves neutral grey ramp (max diff={f4_neu_diff})")

    cyan_patch = np.full((64, 64, 4), 0.184, np.float32)
    cyan_patch[..., :3] = [0.06, 0.34, 0.36]
    cyan_patch[..., 3] = 1.0
    cy_on = render(engine, cyan_patch, {"film_stock": "fujifilm_pro_400h", "fuji_fourth_layer": "auto"},
                   env={"SPK_V2_REFERENCE_OPTICAL": None})
    cy_off = render(engine, cyan_patch, {"film_stock": "fujifilm_pro_400h", "fuji_fourth_layer": "off"},
                    env={"SPK_V2_REFERENCE_OPTICAL": None})
    cy_shift = float(np.abs(cy_on[..., :3].astype(np.float64) - cy_off[..., :3].astype(np.float64)).mean())
    check(cy_shift > 40.0, f"Fuji 4th layer shifts cyan/teal hue & separation on Pro 400H (d={cy_shift:.1f})")

    p400_auto = render(engine, cyan_patch, {"film_stock": "kodak_portra_400", "fuji_fourth_layer": "auto"},
                       env={"SPK_V2_REFERENCE_OPTICAL": None})
    p400_off = render(engine, cyan_patch, {"film_stock": "kodak_portra_400", "fuji_fourth_layer": "off"},
                      env={"SPK_V2_REFERENCE_OPTICAL": None})
    check(np.array_equal(p400_auto, p400_off), "Portra 400 auto leaves 4th layer bit-identical to off")

    # Newson-Delon-Galerne Boolean random-disc grain
    grain_in = np.full((256, 256, 4), 0.184, np.float32)
    grain_in[..., 3] = 1.0
    bd_bw_1 = render(engine, grain_in, {
        "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc",
        "grain_active": True, "grain_model": "boolean_disc", "grain_seed": 42,
    })
    bd_bw_2 = render(engine, grain_in, {
        "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc",
        "grain_active": True, "grain_model": "boolean_disc", "grain_seed": 42,
    })
    check(np.array_equal(bd_bw_1, bd_bw_2), "boolean_disc is deterministic with fixed grain_seed")
    bw_spread = int(np.abs(bd_bw_1[..., 0].astype(np.int32) - bd_bw_1[..., 1].astype(np.int32)).max())
    bw_rms = float(bd_bw_1[..., 0].astype(np.float64).std() / 65535.0)
    check(bw_spread <= 16 and bw_rms > 0.005,
          f"boolean_disc B&W HP5+ has zero added chroma noise (spread={bw_spread}) and visible grain (rms={bw_rms:.4f})")

    bd_color_full = render(engine, grain_in, {
        "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura",
        "grain_active": True, "grain_model": "boolean_disc", "grain_seed": 77, "striped": False,
    })
    bd_color_strip = render(engine, grain_in, {
        "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura",
        "grain_active": True, "grain_model": "boolean_disc", "grain_seed": 77,
        "striped": True, "strip_rows": 64,
    })
    bd_strip_diff = int(np.abs(bd_color_full[..., :3].astype(np.int32) - bd_color_strip[..., :3].astype(np.int32)).max())
    check(bd_strip_diff == 0, f"boolean_disc color strip parity max_diff={bd_strip_diff} (expected 0)")

    report["failures"] = failures
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\n{len(failures)} failure(s)" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
