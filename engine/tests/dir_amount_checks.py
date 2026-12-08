#!/usr/bin/env python3
"""P0-3 safety gate: DIR amount stops at the monotone-inverse boundary."""
from __future__ import annotations
import argparse, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
    "auto_exposure": False, "grain_active": False, "glare_active": False,
    "halation_active": False, "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False, "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}

def render(engine, image, amount):
    session = engine.open(image, dict(BASE, dir_couplers_amount=amount))
    try:
        rgba, _ = session.render_digital_intermediate()
    finally:
        session.close()
    return rgba.astype(np.float64)[..., :3]

def coupler_scale(engine, image, amount):
    session = engine.open(image, dict(BASE, dir_couplers_amount=amount))
    try:
        return session.reply.get("coupler_monotone_scale")
    finally:
        session.close()

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    fields = {f["name"]: f for f in engine.params_schema()["fields"]}
    field = fields["dir_couplers_amount"]
    assert field["range"] == [0.0, 1.7], field["range"]
    print("  ok    schema range", field["range"])
    width, height = 256, 64
    ramp = np.linspace(0.01, 2.0, width)[None, :, None].repeat(height, 0).repeat(3, 2).astype(np.float32)
    scale = coupler_scale(engine, ramp, 1.7)
    assert isinstance(scale, (int, float)) and 0.0 < scale <= 1.0, \
        f"open reply lacks coupler_monotone_scale at 1.7: {scale!r}"
    print(f"  ok    open reports coupler_monotone_scale={scale:.3f} at 1.7")
    safe = render(engine, ramp, 1.7)
    reference = render(engine, ramp, 1.0)
    for c, name in enumerate("RGB"):
        code = safe[..., c].mean(axis=0)
        assert np.all(np.diff(code) >= 0), f"{name} non-monotone at amount 1.7"
        print(f"  ok    {name} monotone at 1.7")
    assert np.max(np.abs(safe - reference)) > 1.0, "1.7 did not change the picture"
    print("  ok    amount 1.7 changes the picture")
    for amount in (1.75, 2.0, 3.0, 4.0):
        try:
            render(engine, ramp, amount)
        except spk.EngineError as error:
            text = str(error)
            assert "outside [0.000000, 1.700000]" in text, text
            print(f"  ok    amount {amount} rejected: {text}")
        else:
            raise AssertionError(f"amount {amount} was accepted")
    print("all checks passed")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())