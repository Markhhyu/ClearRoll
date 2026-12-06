#!/usr/bin/env python3
"""Generate an unresampled 1:1 PNG film-realism A/B review pack with interleaved timings.

Usage:
    python engine/tools/film_ab_review.py --library PATH --resources DIR --out DIR [--photo PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import spk_ctypes as spk  # noqa: E402


def write_png_rgb8(path: Path, rgb: np.ndarray) -> None:
    """Write an 8-bit RGB PNG using standard library zlib + struct (zero PIL dependency)."""
    h, w, c = rgb.shape
    assert c == 3
    img = np.ascontiguousarray(rgb, dtype=np.uint8)
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, level=6)) + chunk(b"IEND", b"")
    path.write_bytes(png)


def make_synthetic_plate(w: int = 512, h: int = 384) -> np.ndarray:
    """Deterministic linear ProPhoto RGB synthetic plate:
    - upper-left: 4x3 saturated colour swatches (tests DIR & matrix saturation)
    - upper-right: sharp B&W/neutral step edge + highlight specular (8.0 linear)
    - lower half: mid-grey 0.184 field (left) + 11-step neutral ramp (bottom)
    """
    img = np.full((h, w, 3), 0.184, np.float32)

    # Upper-left: 4x3 colour swatches
    swatches = [
        [0.95, 0.08, 0.08], [0.08, 0.85, 0.12], [0.08, 0.22, 0.95], [0.85, 0.65, 0.08],
        [0.62, 0.15, 0.72], [0.10, 0.68, 0.72], [0.48, 0.28, 0.20], [0.92, 0.55, 0.45],
        [0.25, 0.45, 0.82], [0.18, 0.18, 0.18], [0.45, 0.45, 0.45], [0.85, 0.85, 0.85],
    ]
    cw, ch = 64, 64
    for r in range(3):
        for c in range(4):
            img[r * ch:(r + 1) * ch, c * cw:(c + 1) * cw] = swatches[r * 4 + c]

    # Upper-right: sharp step edge + bright specular circle
    img[:192, 256:384] = 0.03
    img[:192, 384:] = 0.75
    yy, xx = np.ogrid[:192, 256:512]
    spot = (yy - 96) ** 2 + (xx - 416) ** 2 <= 22 ** 2
    img[:192, 256:][spot] = 6.0

    # Bottom strip: 11-step log ramp from 0.015 to 2.4
    steps = np.geomspace(0.015, 2.4, 11)
    for k, val in enumerate(steps):
        x0 = int(round(k * w / 11))
        x1 = int(round((k + 1) * w / 11))
        img[304:, x0:x1] = float(val)

    return img


def load_plate(photo: Path | None) -> np.ndarray:
    if photo is None:
        return make_synthetic_plate()
    try:
        import tifffile  # type: ignore

        arr = tifffile.imread(str(photo))
        if arr.ndim == 2:
            arr = np.repeat(arr[..., None], 3, axis=2)
        arr = arr[..., :3].astype(np.float32)
        if arr.max() > 1.0:
            arr /= 65535.0 if arr.max() > 255.0 else 255.0
        return arr
    except Exception:
        data = np.load(str(photo)) if photo.suffix.lower() == ".npy" else None
        if data is not None:
            return np.ascontiguousarray(data[..., :3], dtype=np.float32)
        raise


def render_with_env(engine: spk.Engine, img: np.ndarray, delta: dict, env_override: dict[str, str | None]) -> tuple[np.ndarray, float]:
    saved = {k: os.environ.get(k) for k in env_override}
    try:
        for k, v in env_override.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        t0 = time.perf_counter()
        with engine.open(img, delta) as session:
            rgba, _ = session.render("full")
        ms = (time.perf_counter() - t0) * 1000.0
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return rgba[..., :3], ms


def u16_to_u8(arr: np.ndarray) -> np.ndarray:
    return np.clip(np.round(arr.astype(np.float32) / 257.0), 0, 255).astype(np.uint8)


def diff_heatmap_u8(a16: np.ndarray, b16: np.ndarray, gain: float = 6.0) -> np.ndarray:
    diff = np.abs(a16.astype(np.float32) - b16.astype(np.float32)) / 257.0
    mag = np.clip(diff.mean(axis=2) * gain, 0, 255).astype(np.uint8)
    out = np.zeros_like(mag)[..., None].repeat(3, axis=2)
    out[..., 0] = mag
    out[..., 1] = np.clip(mag * 0.45, 0, 255).astype(np.uint8)
    return out


def metrics_for_pair(a16: np.ndarray, b16: np.ndarray) -> dict:
    a = a16.astype(np.float64) / 65535.0
    b = b16.astype(np.float64) / 65535.0
    diff = np.abs(b - a)
    spread_a = float((a.max(axis=2) - a.min(axis=2)).max())
    spread_b = float((b.max(axis=2) - b.min(axis=2)).max())
    return {
        "width": int(a.shape[1]),
        "height": int(a.shape[0]),
        "mean_abs_diff": float(diff.mean()),
        "max_abs_diff": float(diff.max()),
        "mean_rgb_a": [round(float(x), 5) for x in a.mean(axis=(0, 1))],
        "mean_rgb_b": [round(float(x), 5) for x in b.mean(axis=(0, 1))],
        "max_channel_spread_a": round(spread_a, 5),
        "max_channel_spread_b": round(spread_b, 5),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--photo", type=Path, default=None)
    args = ap.parse_args()

    out_dir = args.out.resolve()
    img_dir = out_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    engine = spk.Engine(library=args.library, resources=args.resources)
    plate = load_plate(args.photo)

    base = {
        "auto_exposure": False,
        "glare_active": False,
        "halation_active": False,
        "grain_seed": 17,
        "input_color_space": "ProPhoto RGB",
        "input_cctf_decoding": False,
        "output_color_space": "Display P3",
        "output_cctf_encoding": True,
    }

    cases = [
        {
            "name": "vision3_50d_langmuir_vs_ref",
            "label_a": "Reference linear couplers (SPK_REFERENCE_COUPLERS=1)",
            "label_b": "Langmuir + couplers.toml (default)",
            "delta_a": {**base, "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383", "grain_active": False},
            "delta_b": {**base, "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383", "grain_active": False},
            "env_a": {"SPK_REFERENCE_COUPLERS": "1"},
            "env_b": {"SPK_REFERENCE_COUPLERS": None},
        },
        {
            "name": "hp5_iso6328_vs_legacy_clump",
            "label_a": "Legacy global clump (SPK_GRAIN_STRUCTURE_OFF=1)",
            "label_b": "B&W Single-Stream + ISO 6328 (default)",
            "delta_a": {**base, "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc", "grain_active": True, "grain_sublayers_active": True},
            "delta_b": {**base, "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc", "grain_active": True, "grain_sublayers_active": True},
            "env_a": {"SPK_GRAIN_STRUCTURE_OFF": "1"},
            "env_b": {"SPK_GRAIN_STRUCTURE_OFF": None},
        },
        {
            "name": "portra400_enlarger_blur",
            "label_a": "Enlarger lens blur 0.0 px",
            "label_b": "Enlarger lens blur 2.5 px",
            "delta_a": {**base, "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura", "grain_active": False, "enlarger_lens_blur": 0.0},
            "delta_b": {**base, "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura", "grain_active": False, "enlarger_lens_blur": 2.5},
            "env_a": {},
            "env_b": {},
        },
        {
            "name": "portra400_dichroics_custom_vs_durst",
            "label_a": "Dichroics: custom (analytical)",
            "label_b": "Dichroics: durst_digital_light (measured)",
            "delta_a": {**base, "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura", "grain_active": False, "enlarger_dichroics": "custom", "m_filter_shift": 0.35, "y_filter_shift": 0.35},
            "delta_b": {**base, "film_stock": "kodak_portra_400", "print_stock": "kodak_portra_endura", "grain_active": False, "enlarger_dichroics": "durst_digital_light", "m_filter_shift": 0.35, "y_filter_shift": 0.35},
            "env_a": {},
            "env_b": {},
        },
        {
            "name": "hp5_bw_std_vs_push1",
            "label_a": "HP5+ standard development (push=0)",
            "label_b": "HP5+ B&W push +1 stop",
            "delta_a": {**base, "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc", "grain_active": False, "development_active": True, "development_push_stops": 0.0},
            "delta_b": {**base, "film_stock": "ilford_hp5_plus_400", "print_stock": "ilford_multigrade_iv_rc", "grain_active": False, "development_active": True, "development_push_stops": 1.0},
            "env_a": {},
            "env_b": {},
        },
        {
            "name": "ektachrome_e6_std_vs_push1",
            "label_a": "Ektachrome 100 standard (push=0)",
            "label_b": "Ektachrome 100 E-6 push +1 stop",
            "delta_a": {**base, "film_stock": "kodak_ektachrome_100", "scan_film": True, "grain_active": False, "development_active": True, "development_push_stops": 0.0},
            "delta_b": {**base, "film_stock": "kodak_ektachrome_100", "scan_film": True, "grain_active": False, "development_active": True, "development_push_stops": 1.0},
            "env_a": {},
            "env_b": {},
        },
    ]

    rows = []
    for case in cases:
        # Trap 17: interleaved A / B / A / B timing.
        a1, ms_a1 = render_with_env(engine, plate, case["delta_a"], case["env_a"])
        b1, ms_b1 = render_with_env(engine, plate, case["delta_b"], case["env_b"])
        _, ms_a2 = render_with_env(engine, plate, case["delta_a"], case["env_a"])
        _, ms_b2 = render_with_env(engine, plate, case["delta_b"], case["env_b"])

        strip = np.concatenate([u16_to_u8(a1), u16_to_u8(b1), diff_heatmap_u8(a1, b1)], axis=1)
        png_path = img_dir / f"{case['name']}.png"
        write_png_rgb8(png_path, strip)

        m = metrics_for_pair(a1, b1)
        m["name"] = case["name"]
        m["label_a"] = case["label_a"]
        m["label_b"] = case["label_b"]
        m["ms_a_interleaved"] = [round(ms_a1, 1), round(ms_a2, 1)]
        m["ms_b_interleaved"] = [round(ms_b1, 1), round(ms_b2, 1)]
        m["png"] = str(png_path)
        rows.append(m)
        print(f"  ok    {case['name']}: max_diff={m['max_abs_diff']:.4f}, mean_diff={m['mean_abs_diff']:.5f}")

    summary = {
        "build_info": engine.build_info,
        "source": str(args.photo) if args.photo else "synthetic_16bit_plate",
        "cases": rows,
    }
    (out_dir / "ab-metrics.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    md_lines = [
        "# ClearRoll Film Realism A/B Review Pack",
        "",
        f"- **Engine**: `{engine.build_info}`",
        f"- **Plate**: `{summary['source']}` ({plate.shape[1]}x{plate.shape[0]}, 1:1 unresampled)",
        "",
        "| Case | A vs B | Mean | Max Diff | Timing A/B (ms) | Strip (A \\| B \\| 6x Diff) |",
        "| :--- | :--- | ---: | ---: | :---: | :--- |",
    ]
    for r in rows:
        md_lines.append(
            f"| `{r['name']}` | {r['label_a']} vs {r['label_b']} | {r['mean_abs_diff']:.5f} | {r['max_abs_diff']:.4f} | "
            f"{sum(r['ms_a_interleaved'])/2:.1f} / {sum(r['ms_b_interleaved'])/2:.1f} | `{Path(r['png']).name}` |"
        )
    (out_dir / "ab-report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"A/B review pack saved to: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
