#!/usr/bin/env python3
"""P0-5a: a print EDR table is only used for the film it was calibrated on."""
from __future__ import annotations
import argparse, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "print_stock": "kodak_2383", "auto_exposure": False, "grain_active": False,
    "glare_active": False, "halation_active": False,
    "input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
    "output_color_space": "Display P3", "output_cctf_encoding": True,
}

def render(engine, image, film, edr):
    session = engine.open(image, dict(BASE, film_stock=film, extended_dynamic_range=edr))
    try:
        rgba, _ = session.render("full")
    finally:
        session.close()
    return rgba

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    print(engine.build_info)
    image = np.full((64, 96, 3), 0.18, np.float32)
    try:
        render(engine, image, "kodak_vision3_50d", True)
    except spk.EngineError as error:
        text = str(error)
        assert "calibrated for film" in text, text
        assert "kodak_portra_400" in text and "kodak_vision3_50d" in text, text
        print("  ok    50D EDR rejected:", text)
    else:
        raise AssertionError("50D accepted the Portra 400 EDR table")
    render(engine, image, "kodak_vision3_50d", False)
    print("  ok    50D without EDR still renders")
    render(engine, image, "kodak_portra_400", True)
    print("  ok    Portra 400 EDR still renders")
    print("all checks passed")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())