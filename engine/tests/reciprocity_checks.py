#!/usr/bin/env python3
"""P2 #16: profile reciprocity tables correct long exposures only where present."""
from __future__ import annotations
import argparse, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

BASE = {
    "print_stock": "kodak_2383", "auto_exposure": False, "grain_active": False,
    "glare_active": False, "halation_active": False, "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False, "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}

def di(engine, image, film, time_s):
    session = engine.open(image, dict(BASE, film_stock=film, exposure_time_s=time_s))
    try:
        rgba, _ = session.render_digital_intermediate()
    finally:
        session.close()
    return float(rgba.astype(np.float64)[..., :3].mean())

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    engine = spk.Engine(library=args.library, resources=args.resources)
    fields = {f["name"]: f for f in engine.params_schema()["fields"]}
    assert fields["exposure_time_s"]["range"] == [0.0, 3600.0], fields["exposure_time_s"]
    image = np.full((64, 96, 3), 0.18, np.float32)
    for film, short, long, far in (
        ("fujifilm_pro_400h", 0.5, 4.0, 16.0),
        ("fujifilm_xtra_400", 2.0, 4.0, 64.0),
    ):
        base = di(engine, image, film, 0.0)
        assert abs(di(engine, image, film, short) - base) < 1e-6, (film, "short exposure moved")
        mid = di(engine, image, film, long)
        high = di(engine, image, film, far)
        assert mid > base + 100.0, (film, base, mid)
        assert high > mid + 100.0, (film, mid, high)
        print(f"  ok    {film}: {base:.0f} -> {mid:.0f} -> {high:.0f} DI counts")
    base = di(engine, image, "kodak_portra_400", 0.0)
    assert abs(di(engine, image, "kodak_portra_400", 64.0) - base) < 1e-6
    print("  ok    Portra 400 has no table and does not move")
    print("all checks passed")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
