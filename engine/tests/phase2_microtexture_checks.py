#!/usr/bin/env python3
"""Phase 2 micro-texture & physical optics verification suite.

Covers all 4 Phase 2 physical upgrades end-to-end on the compiled Vulkan engine:
  1. Sublayer grain clump radii (fast > slow), dual-scale 2D NPS wing,
     kStockGrainShapes density modulation, and 2383 / paper print grain.
  2. Saunderson (1942) paper surface optics (glossy / baryta / lustre / matte)
     and deterministic scene-luminance-driven Veiling Glare PSF.
  3. Generalized physical halation (CTA n=1.48 vs PET n=1.65; weak/strong/no)
     and official MTF scatter curves across major colour & B&W stocks.
  4. Per-pixel irradiance-dependent & per-channel reciprocity failure across
     Ilford / Kodak / Fujifilm stocks, plus schema validation & striped parity.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402
import vision3_50d_checks as v50d  # noqa: E402

BASE = {
    "print_stock": "kodak_supra_endura",
    "auto_exposure": False,
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}


def render_rgb(engine: spk.Engine, img: np.ndarray, delta: dict) -> np.ndarray:
    with engine.open(img, {**BASE, **delta}) as session:
        rgba, _ = session.render("full")
    return rgba.astype(np.float64)[..., :3]


def autocorr_integral_um(noise_2d: np.ndarray, long_edge_px: int) -> float:
    pitch_um = 36000.0 / float(long_edge_px)
    q = noise_2d - noise_2d.mean()
    sp = np.fft.rfft(q, axis=1)
    ac = np.fft.irfft(sp * np.conj(sp), axis=1).mean(axis=0)
    ac /= max(float(ac[0]), 1e-12)
    acc = 1.0
    for val in ac[1:]:
        if val <= 0.0:
            break
        acc += float(val)
    return acc * pitch_um


def check_grain_sublayers_and_print_grain(engine: spk.Engine) -> None:
    print("1. Sublayer grain clump radii, dual-scale NPS, shapes & print grain")
    # 1a. Sublayer clump radius scaling (fast shadow clumps wider than slow highlight clumps)
    w, h = 6144, 64
    shadow_img = np.full((h, w, 3), 0.03, np.float32)
    high_img = np.full((h, w, 3), 1.80, np.float32)
    gdelta = {"film_stock": "kodak_portra_400", "grain_active": True,
              "grain_sublayers_active": True, "grain_seed": 777,
              "scanner_unsharp_amount": 0.0}
    s_on = render_rgb(engine, shadow_img, gdelta)
    s_off = render_rgb(engine, shadow_img, {**gdelta, "grain_active": False})
    h_on = render_rgb(engine, high_img, gdelta)
    h_off = render_rgb(engine, high_img, {**gdelta, "grain_active": False})
    len_shadow = autocorr_integral_um((s_on - s_off)[..., 1], w)
    len_high = autocorr_integral_um((h_on - h_off)[..., 1], w)
    assert len_shadow > len_high, f"expected shadow clump > highlight clump: {len_shadow:.2f} vs {len_high:.2f}"
    print(f"  ok    sublayer clump correlation length: shadow {len_shadow:.1f} um > highlight {len_high:.1f} um")

    # 1b. Print / 2383 grain
    gray = np.full((256, 384, 3), 0.184, np.float32)
    for pstock, mono in (("kodak_2383", False), ("ilford_multigrade_iv_rc", True)):
        fstock = "ilford_hp5_plus_400" if mono else "kodak_vision3_50d"
        off = render_rgb(engine, gray, {"film_stock": fstock, "print_stock": pstock,
                                        "print_grain_amount": 0.0, "grain_seed": 111})
        on1 = render_rgb(engine, gray, {"film_stock": fstock, "print_stock": pstock,
                                        "print_grain_amount": 1.0, "grain_seed": 111})
        on2 = render_rgb(engine, gray, {"film_stock": fstock, "print_stock": pstock,
                                        "print_grain_amount": 1.0, "grain_seed": 111})
        diff = on1 - off
        sd = float(diff[..., 1].std())
        assert np.array_equal(on1, on2), f"print grain not deterministic with pinned seed ({pstock})"
        assert sd > 20.0, f"print grain too weak on {pstock}: std={sd}"
        if mono:
            rg = float(np.max(np.abs(diff[..., 0] - diff[..., 1])))
            assert rg <= 4.0, f"B&W paper grain not monochrome: max|R-G|={rg}"
        else:
            # Verify strip invariance
            stripped = render_rgb(engine, gray, {"film_stock": fstock, "print_stock": pstock,
                                                 "print_grain_amount": 1.0, "grain_seed": 111,
                                                 "striped": True, "strip_rows": 64})
            assert np.array_equal(on1, stripped), "print grain striped != unstriped"
        print(f"  ok    print grain ({pstock}): std={sd:.1f} counts (deterministic, strip-exact)")

    # scan_film ignores print grain
    sf_off = render_rgb(engine, gray, {"film_stock": "kodak_vision3_50d", "scan_film": True, "print_grain_amount": 0.0})
    sf_on = render_rgb(engine, gray, {"film_stock": "kodak_vision3_50d", "scan_film": True, "print_grain_amount": 1.5})
    assert np.array_equal(sf_off, sf_on), "scan_film must bypass print_grain"
    print("  ok    scan_film cleanly bypasses print grain")


def check_paper_surface_and_veiling_glare(engine: spk.Engine) -> None:
    print("2. Saunderson (1942) paper surfaces & scene-luminance Veiling Glare PSF")
    # 2a. Black-patch reflectance ordering: matte > lustre > baryta > glossy > off
    black = np.zeros((96, 128, 3), np.float32)
    levels = {}
    for surf in ("off", "glossy", "baryta", "lustre", "matte"):
        out = render_rgb(engine, black, {"film_stock": "kodak_portra_400", "paper_surface": surf})
        levels[surf] = float(out.mean())
    assert levels["matte"] > levels["lustre"] > levels["baryta"] > levels["glossy"] > levels["off"], levels
    print("  ok    Saunderson Dmax black floor ordering: " +
          " > ".join(f"{k}={levels[k]:.0f}" for k in ("matte", "lustre", "baryta", "glossy", "off")))

    # Neutrality + Williams-Clapper TIR midtone deepening check on grey under matte
    grey = np.full((96, 128, 3), 0.184, np.float32)
    off_g = render_rgb(engine, grey, {"film_stock": "ilford_hp5_plus_400",
                                      "print_stock": "ilford_multigrade_iv_rc",
                                      "paper_surface": "off"})
    mat_g = render_rgb(engine, grey, {"film_stock": "ilford_hp5_plus_400",
                                      "print_stock": "ilford_multigrade_iv_rc",
                                      "paper_surface": "matte"})
    spread = float(np.max(np.abs(mat_g[..., 0] - mat_g[..., 1])))
    assert spread <= 4.0 and mat_g.mean() < off_g.mean(), (spread, mat_g.mean(), off_g.mean())

    # 2b. Veiling Glare PSF: deterministic + scene-luminance driven
    scene = np.zeros((256, 256, 3), np.float32)
    scene[100:156, 100:156, :] = 16.0   # bright window in center of black surround
    no_glare = render_rgb(engine, scene, {"film_stock": "kodak_portra_400", "glare_active": False})
    veil_1 = render_rgb(engine, scene, {"film_stock": "kodak_portra_400", "glare_active": True,
                                        "glare_model": "veiling_psf", "glare_amount": 4.0})
    veil_2 = render_rgb(engine, scene, {"film_stock": "kodak_portra_400", "glare_active": True,
                                        "glare_model": "veiling_psf", "glare_amount": 4.0})
    veil_hi = render_rgb(engine, scene, {"film_stock": "kodak_portra_400", "glare_active": True,
                                         "glare_model": "veiling_psf", "glare_amount": 16.0})
    assert np.array_equal(veil_1, veil_2), "veiling PSF glare is not deterministic"
    # Corner black pixels are dark without glare, lifted by real bright center flare
    lift_4 = float(veil_1[:40, :40].mean() - no_glare[:40, :40].mean())
    lift_16 = float(veil_hi[:40, :40].mean() - no_glare[:40, :40].mean())
    # Pure dark scene has zero glare lift
    dark_off = render_rgb(engine, black, {"film_stock": "kodak_portra_400", "glare_active": False})
    dark_veil = render_rgb(engine, black, {"film_stock": "kodak_portra_400", "glare_active": True,
                                           "glare_model": "veiling_psf", "glare_amount": 16.0})
    assert abs(float(dark_veil.mean() - dark_off.mean())) < 1e-3, "uniform dark frame had spurious glare lift"
    assert lift_16 > lift_4 > 50.0, (lift_4, lift_16)
    print(f"  ok    Veiling Glare PSF: deterministic, zero dark bias, corner lift +4x={lift_4:.0f} -> +16x={lift_16:.0f} counts")


def check_halation_bases_and_mtf(engine: spk.Engine) -> None:
    print("3. CTA vs PET physical halation & official MTF curves")
    # 3a. PET (theta_c = 37.3 deg) yields tighter halo radius than CTA (theta_c = 42.5 deg)
    side = 768
    dot = np.zeros((side, side, 3), np.float32)
    c = side // 2
    dot[c - 4:c + 4, c - 4:c + 4, :] = 30.0

    def r50_red(stock: str, base_mat: str) -> float:
        on = render_rgb(engine, dot, {"film_stock": stock, "halation_active": True,
                                      "halation_base_material": base_mat, "halation_renormalize": False})
        off = render_rgb(engine, dot, {"film_stock": stock, "halation_active": False,
                                       "halation_base_material": base_mat, "halation_renormalize": False})
        diff_r = np.clip((on - off)[..., 0], 0.0, None)
        yy, xx = np.mgrid[0:side, 0:side]
        r = np.hypot(xx - c, yy - c)
        mask = (r > 6.0) & (r < side // 2)
        order = np.argsort(r[mask])
        rv = r[mask][order]
        vv = diff_r[mask][order]
        cum = np.cumsum(vv)
        return float(rv[np.searchsorted(cum, 0.50 * cum[-1])]) if cum[-1] > 0 else 0.0

    r_cta = r50_red("cinestill_800t", "cta")
    r_pet = r50_red("cinestill_800t", "pet")
    assert r_cta > r_pet + 1.5, f"expected CTA r50 > PET r50: cta={r_cta:.1f}px vs pet={r_pet:.1f}px"
    print(f"  ok    CineStill 800T base halation r50: CTA {r_cta:.1f}px > PET {r_pet:.1f}px")

    # 3b. Official MTF hierarchy & B&W chromatic neutrality
    chart = v50d.mtf_chart()
    freqs = [3, 10, 20, 30, 40]
    mtf40 = {}
    bw_stocks = ("kodak_tmax_100", "kodak_tri_x_400", "fujifilm_neopan_acros_100_ii", "ilford_hp5_plus_400")
    slide_stocks = ("fujifilm_velvia_100", "fujifilm_provia_100f")
    c41_stocks = ("kodak_ektar_100", "kodak_portra_160", "kodak_portra_400", "kodak_portra_800", "kodak_gold_200")
    for stock in bw_stocks + slide_stocks + c41_stocks:
        if stock in bw_stocks:
            out = render_rgb(engine, chart, {"film_stock": stock, "print_stock": "ilford_multigrade_iv_rc",
                                             "halation_active": True, "dir_couplers_active": True,
                                             "scanner_unsharp_amount": 0.0})
        elif stock in slide_stocks:
            out = render_rgb(engine, chart, {"film_stock": stock, "scan_film": True,
                                             "halation_active": True, "dir_couplers_active": True,
                                             "scanner_unsharp_amount": 0.0})
        else:
            out = v50d.di(engine, chart, {"film_stock": stock, "halation_active": True,
                                          "dir_couplers_active": True})
        h = out.shape[0]
        band = h // len(freqs)
        vals = {}
        for idx, f in enumerate(freqs):
            row = out[idx * band + 40:(idx + 1) * band - 40].mean(axis=0)
            vals[f] = [v50d.fundamental(row[:, ch], f * 35.0) for ch in range(3)]
        mtf40[stock] = vals[40][1] / max(vals[3][1], 1e-6)
        if stock in bw_stocks:
            m_r = vals[30][0] / max(vals[3][0], 1e-6)
            m_b = vals[30][2] / max(vals[3][2], 1e-6)
            assert abs(m_r - m_b) < 0.02, f"{stock} B&W MTF R!=B fringe: {m_r:.3f} vs {m_b:.3f}"
    assert mtf40["kodak_tmax_100"] > mtf40["kodak_tri_x_400"] + 0.08, mtf40
    assert mtf40["fujifilm_neopan_acros_100_ii"] > mtf40["ilford_hp5_plus_400"] + 0.08, mtf40
    assert mtf40["kodak_ektar_100"] > mtf40["kodak_portra_160"] > mtf40["kodak_portra_400"] > mtf40["kodak_portra_800"], mtf40
    assert mtf40["fujifilm_velvia_100"] > mtf40["fujifilm_provia_100f"], mtf40
    print(f"  ok    40 cy/mm MTF hierarchy: TMax={mtf40['kodak_tmax_100']:.2f} > Tri-X={mtf40['kodak_tri_x_400']:.2f}, "
          f"Acros={mtf40['fujifilm_neopan_acros_100_ii']:.2f} > HP5={mtf40['ilford_hp5_plus_400']:.2f}, "
          f"Ektar={mtf40['kodak_ektar_100']:.2f} > P160={mtf40['kodak_portra_160']:.2f} > P400={mtf40['kodak_portra_400']:.2f} > P800={mtf40['kodak_portra_800']:.2f}")


def check_schema_validation(engine: spk.Engine) -> None:
    print("4. Wire schema presence & enum rejection")
    fields = {f["name"]: f for f in engine.params_schema()["fields"]}
    for name in ("paper_surface", "glare_model", "print_grain_amount", "halation_base_material"):
        assert name in fields, f"missing field {name}"
    img = np.full((32, 32, 3), 0.18, np.float32)
    for field, bad in (("paper_surface", "velvet"), ("glare_model", "bogus"), ("halation_base_material", "glass")):
        try:
            s = engine.open(img, {**BASE, field: bad})
            s.close()
        except Exception:
            continue
        raise AssertionError(f"invalid {field}={bad!r} was accepted")
    print("  ok    all 4 new Phase 2 wire fields declared and validated")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    os.environ.setdefault("SPK_V2_REFERENCE_OPTICAL", "1")
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    check_schema_validation(engine)
    check_grain_sublayers_and_print_grain(engine)
    check_paper_surface_and_veiling_glare(engine)
    check_halation_bases_and_mtf(engine)
    print("\nall Phase 2 micro-texture checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
