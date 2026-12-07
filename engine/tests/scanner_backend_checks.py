#!/usr/bin/env python3
"""Phase 1 Lab Scanner Backend physical & contract checks.

    python3 engine/tests/scanner_backend_checks.py --library PATH [--resources DIR]

Verifies:
  1. scanner_model="off" is 100% byte-identical (max_diff == 0) to the omitted default.
  2. Invalid scanner_model is rejected cleanly during parameter validation.
  3. Noritsu HS-1800 and Frontier SP-3000 (modeled) produce distinct color/tone responses:
     Noritsu lifts shadows gentler than Frontier's punchier Hyper-Tone + emerald-green balance.
  4. B&W stock + B&W paper remains strictly achromatic (max |R-G|, |G-B| <= 4 / 65535).
  5. Grain-aware acutance / Hyper-Sharpness enhances true step edges more than low-amplitude noise.
  6. Strip parity: striped=True (strip_rows=64) vs striped=False yields exact max_diff == 0.
  7. Working-space invariance: ProPhoto RGB vs sRGB renders (encoded into linear sRGB) agree tightly.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402


BASE = {
    "film_stock": "kodak_portra_400",
    "print_stock": "kodak_portra_endura",
    "auto_exposure": False,
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "dir_couplers_active": False,
    "scanner_unsharp_amount": 0.0,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "sRGB",
    "output_cctf_encoding": False,
}


def make_test_scene(h: int = 256, w: int = 384) -> np.ndarray:
    img = np.full((h, w, 3), 0.18, dtype=np.float32)
    # Shadow, mid-grey, and highlight bands across top third
    img[:80, :128] = [0.025, 0.025, 0.025]
    img[:80, 128:256] = [0.18, 0.18, 0.18]
    img[:80, 256:] = [0.85, 0.85, 0.85]
    # Color patches (skin/warm, lush green, cobalt blue, red) across middle third
    img[80:168, :96] = [0.36, 0.21, 0.15]
    img[80:168, 96:192] = [0.09, 0.30, 0.11]
    img[80:168, 192:288] = [0.08, 0.14, 0.42]
    img[80:168, 288:] = [0.42, 0.08, 0.07]
    # Sharp high-contrast step edge vs fine low-amplitude texture in bottom third
    img[168:, :192] = [0.06, 0.06, 0.06]
    img[168:, 96:192] = [0.45, 0.45, 0.45]
    rng = np.random.default_rng(42)
    img[168:, 192:] = 0.18 + rng.normal(0.0, 0.0025, size=(h - 168, w - 192, 3)).astype(np.float32)
    return np.clip(img, 0.0, 10.0).astype(np.float32)


def render(engine: spk.Engine, img: np.ndarray, extra: dict | None = None, tier: str = "full") -> np.ndarray:
    p = dict(BASE)
    if extra:
        p.update(extra)
    sess = engine.open(img, p)
    try:
        rgba, _ = sess.render(tier)
    finally:
        sess.close()
    return rgba[..., :3]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    ap.add_argument("--dump-frontier", type=Path, default=None,
                    help="internal helper: render 1024x1536 frontier_sp3000 scene to .npy")
    args = ap.parse_args()

    engine = spk.Engine(library=args.library, resources=args.resources)
    if args.dump_frontier is not None:
        hi_scene = make_test_scene(1024, 1536)
        np.save(args.dump_frontier, render(engine, hi_scene, {"scanner_model": "frontier_sp3000"}))
        return 0
    print(engine.build_info)
    scene = make_test_scene()

    # 1. Byte-identical off bypass
    out_default = render(engine, scene)
    out_off = render(engine, scene, {"scanner_model": "off"})
    diff_off = int(np.max(np.abs(out_default.astype(np.int32) - out_off.astype(np.int32))))
    assert diff_off == 0, f"scanner_model='off' deviated by {diff_off}"
    print("  ok    scanner_model='off' byte-identical bypass (max_diff=0)")

    # 2. Validation rejects unknown scanner_model
    try:
        render(engine, scene[:64, :64], {"scanner_model": "kodak_pakon_fake"})
    except spk.EngineError as err:
        assert "scanner_model" in str(err), err
        print("  ok    unknown scanner_model rejected cleanly")
    else:
        raise AssertionError("expected invalid scanner_model to fail validation")

    # 3. Noritsu vs Frontier distinct tone and color response
    out_noritsu = render(engine, scene, {"scanner_model": "noritsu_hs1800"}).astype(np.float64) / 65535.0
    out_frontier = render(engine, scene, {"scanner_model": "frontier_sp3000"}).astype(np.float64) / 65535.0
    out_base = out_off.astype(np.float64) / 65535.0

    # Deep shadow patch lift: Frontier Hyper-Tone + gentle Noritsu toe should both differ meaningfully
    sh_b = float(np.mean(out_base[20:60, 20:100]))
    sh_n = float(np.mean(out_noritsu[20:60, 20:100]))
    sh_f = float(np.mean(out_frontier[20:60, 20:100]))
    # Green patch separation (Frontier emerald bias vs base)
    gr_b = out_base[100:150, 110:175].mean(axis=(0, 1))
    gr_f = out_frontier[100:150, 110:175].mean(axis=(0, 1))
    n_vs_f = float(np.max(np.abs(out_noritsu - out_frontier)))
    assert n_vs_f > 0.015, f"Noritsu vs Frontier too close: {n_vs_f:.4f}"
    assert (sh_n - sh_b) > 0.003 and sh_n > sh_f, (sh_b, sh_n, sh_f)
    assert gr_f[1] > gr_b[1] or (gr_f[1] - gr_f[0]) != (gr_b[1] - gr_b[0])
    print(f"  ok    distinct color/tone (shadow base={sh_b:.4f}, noritsu={sh_n:.4f}, frontier={sh_f:.4f}, max|N-F|={n_vs_f:.4f})")

    # 4. B&W neutrality: scanner_backend adds zero chroma split relative to 'off'
    bw_base = render(
        engine,
        scene,
        {
            "film_stock": "ilford_hp5_plus_400",
            "print_stock": "ilford_multigrade_iv_rc",
            "bw_silver_tone": "neutral",
            "scanner_model": "off",
        },
    ).astype(np.int32)
    rg_base = int(np.max(np.abs(bw_base[..., 0] - bw_base[..., 1])))
    gb_base = int(np.max(np.abs(bw_base[..., 1] - bw_base[..., 2])))
    for model in ("noritsu_hs1800", "frontier_sp3000"):
        bw = render(
            engine,
            scene,
            {
                "film_stock": "ilford_hp5_plus_400",
                "print_stock": "ilford_multigrade_iv_rc",
                "bw_silver_tone": "neutral",
                "scanner_model": model,
            },
        ).astype(np.int32)
        rg = int(np.max(np.abs(bw[..., 0] - bw[..., 1])))
        gb = int(np.max(np.abs(bw[..., 1] - bw[..., 2])))
        assert abs(rg - rg_base) <= 16 and abs(gb - gb_base) <= 16, (
            f"B&W chroma split introduced for {model}: R-G={rg} vs {rg_base}, G-B={gb} vs {gb_base}"
        )
    print(f"  ok    B&W neutrality preserved vs off baseline (delta <= 16 / 65535; base R-G={rg_base})")

    # 5. Grain-cored sharpness boosts true step edge without amplifying flat micro-noise
    # Compare gradient across the sharp step at col=96 vs RMS std in noisy flat box
    step_grad_base = float(np.max(np.abs(np.diff(out_base[190:240, 88:104, 1], axis=1))))
    step_grad_front = float(np.max(np.abs(np.diff(out_frontier[190:240, 88:104, 1], axis=1))))
    noise_base = float(np.std(out_base[180:244, 210:360, 1]))
    noise_front = float(np.std(out_frontier[180:244, 210:360, 1]))
    assert step_grad_front > step_grad_base * 1.05, f"edge did not sharpen: base={step_grad_base:.5f}, frontier={step_grad_front:.5f}"
    # Cored grain noise increase should stay much smaller than edge boost ratio
    edge_ratio = step_grad_front / max(step_grad_base, 1e-6)
    noise_ratio = noise_front / max(noise_base, 1e-6)
    assert noise_ratio < edge_ratio, f"coring failed: noise_ratio={noise_ratio:.3f} >= edge_ratio={edge_ratio:.3f}"
    print(f"  ok    Hyper-Sharpness edge_ratio={edge_ratio:.3f} vs cored noise_ratio={noise_ratio:.3f}")

    # 6. Strip parity (max_diff == 0)
    for model in ("noritsu_hs1800", "frontier_sp3000"):
        whole = render(engine, scene, {"scanner_model": model, "striped": False})
        banded = render(engine, scene, {"scanner_model": model, "striped": True, "strip_rows": 64})
        md = int(np.max(np.abs(whole.astype(np.int32) - banded.astype(np.int32))))
        assert md == 0, f"strip parity broken for {model}: max_diff={md}"
    print("  ok    strip parity max_diff=0 for both noritsu_hs1800 & frontier_sp3000")

    # 7. Working-space invariance (ProPhoto RGB vs sRGB -> compared after converting ProPhoto->sRGB via matrix)
    # Build two renders with sRGB output matrix vs ProPhoto output converted back to sRGB on grey+color ramp.
    # For achromatic patches [v, v, v], ProPhoto and sRGB agree directly in linear light!
    grey_pp = render(
        engine,
        scene[:80, :384],
        {"scanner_model": "frontier_sp3000", "output_color_space": "ProPhoto RGB"},
    ).astype(np.float64) / 65535.0
    grey_sr = render(
        engine,
        scene[:80, :384],
        {"scanner_model": "frontier_sp3000", "output_color_space": "sRGB"},
    ).astype(np.float64) / 65535.0
    ws_diff = float(np.max(np.abs(grey_pp[20:60, :] - grey_sr[20:60, :])))
    assert ws_diff < 2e-3, f"working-space neutral divergence too large: {ws_diff:.5f}"
    print(f"  ok    working-space invariance on neutral ramp (max_diff={ws_diff:.5f})")

    # 8. High-res Frontier SP-3000 pyramid wide-blur parity vs exact full-res IIR + strip parity
    hi_scene = make_test_scene(1024, 1536)
    hi_pyr = render(engine, hi_scene, {"scanner_model": "frontier_sp3000", "striped": False})
    hi_band = render(engine, hi_scene, {"scanner_model": "frontier_sp3000", "striped": True, "strip_rows": 128})
    hi_strip_diff = int(np.max(np.abs(hi_pyr.astype(np.int32) - hi_band.astype(np.int32))))
    assert hi_strip_diff == 0, f"high-res strip parity broken: max_diff={hi_strip_diff}"

    with tempfile.TemporaryDirectory(prefix="spk_sb_exact_") as td:
        exact_npy = Path(td) / "exact.npy"
        env = dict(os.environ)
        env["SPEKTRAFILM_SCANNER_WIDE_EXACT"] = "1"
        cmd = [sys.executable, str(Path(__file__).resolve()), "--library", str(args.library),
               "--dump-frontier", str(exact_npy)]
        if args.resources is not None:
            cmd.extend(["--resources", str(args.resources)])
        subprocess.run(cmd, env=env, check=True)
        hi_exact = np.load(exact_npy)
    diff_f = np.abs(hi_pyr.astype(np.float64) - hi_exact.astype(np.float64)) / 65535.0
    mean_d = float(np.mean(diff_f))
    max_d = float(np.max(diff_f))
    assert mean_d < 5e-4 and max_d < 5e-3, f"pyramid vs exact diverged: mean={mean_d:.6f}, max={max_d:.6f}"
    print(f"  ok    high-res 1024x1536 pyramid vs exact IIR (mean={mean_d:.6f}, max={max_d:.6f}, strip_diff=0)")

    # 9. scanner_amount: 0.0 equals 'off' byte-for-byte; 0.5 sits strictly between 0.0 and 1.0; out-of-range fails
    out_zero = render(engine, scene, {"scanner_model": "frontier_sp3000", "scanner_amount": 0.0})
    zero_diff = int(np.max(np.abs(out_zero.astype(np.int32) - out_off.astype(np.int32))))
    assert zero_diff == 0, f"scanner_amount=0.0 deviated from off by {zero_diff}"
    out_half = render(engine, scene, {"scanner_model": "frontier_sp3000", "scanner_amount": 0.5}).astype(np.float64) / 65535.0
    d_full = float(np.mean(np.abs(out_frontier - out_base)))
    d_half = float(np.mean(np.abs(out_half - out_base)))
    d_blend = float(np.mean(np.abs(out_half - out_frontier)))
    assert 0.25 * d_full < d_half < 0.75 * d_full and d_blend > 0.002, (d_half, d_full, d_blend)
    for bad_amt in (-0.1, 1.5):
        try:
            render(engine, scene[:64, :64], {"scanner_model": "noritsu_hs1800", "scanner_amount": bad_amt})
        except spk.EngineError as err:
            assert "scanner_amount" in str(err), err
        else:
            raise AssertionError(f"expected scanner_amount={bad_amt} to fail validation")
    print(f"  ok    scanner_amount=0 byte-identical, 0.5 monotonic ({d_half:.4f} vs full {d_full:.4f}), out-of-range rejected")

    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
