#!/usr/bin/env python3
"""P1 #7: the measured profiles carry ISO and grain_structure, and load."""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes as spk  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROFILES = [
    (ROOT / "resources/profiles/kodak_vision3_50d.json", "kodak_vision3_50d", 50, [7.8, 6.7, 5.7], 0.90),
    (ROOT / "resources_product/profiles/ilford_hp5_plus_400.json", "ilford_hp5_plus_400", 400, [5.5, 5.5, 5.5], 0.31),
    (ROOT / "resources/profiles/fujifilm_pro_400h.json", "fujifilm_pro_400h", 400, [5.9, 5.8, 5.25], 1.0),
]

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library", "--dylib", dest="library", type=Path, required=True)
    ap.add_argument("--resources", type=Path, default=None)
    args = ap.parse_args()
    for path, stock, iso, clump, amp in PROFILES:
        info = json.loads(path.read_text(encoding="utf-8"))["info"]
        assert info["stock"] == stock, (path, info.get("stock"))
        assert info["iso"] == iso, (path, info.get("iso"))
        gs = info["grain_structure"]
        assert gs["clump_sigma_um"] == clump, (path, gs)
        assert abs(gs["amplitude_scale"] - amp) < 1e-12, (path, gs)
        assert gs["source"], path
        print(f"  ok    {stock}: ISO {iso}, clump {clump}, amplitude {amp}")
    iso_count = 0
    statuses = {}
    for directory in (ROOT / "resources/profiles", ROOT / "resources_product/profiles"):
        for path in sorted(directory.glob("*.json")):
            info = json.loads(path.read_text(encoding="utf-8")).get("info", {})
            gs = info.get("grain_structure", {})
            status = gs.get("status") or ("measured" if "clump_sigma_um" in gs else "missing")
            if status == "blue_neg_pending":
                assert "not this exact stock" in gs.get("source", ""), (path, gs)
                assert gs.get("confidence") == "pending", (path, gs)
            statuses[status] = statuses.get(status, 0) + 1
            if info.get("stage") == "printing":
                assert info.get("iso", 0) == 0, (path, "paper carries an ISO")
                assert status == "not_applicable", (path, status)
            elif info.get("support") == "film":
                if info.get("iso", 0) > 0:
                    iso_count += 1
    assert iso_count >= 29, f"only {iso_count} film profiles declare an ISO"
    assert statuses.get("measured") == 3, statuses
    assert statuses.get("blue_neg_pending") == 4, statuses
    assert statuses.get("no_public_data") == 28, statuses
    assert statuses.get("not_applicable") == 9, statuses
    print(f"  ok    {iso_count} film profiles declare an ISO; papers stay 0")
    print(f"  ok    structure provenance {statuses}")
    engine = spk.Engine(library=args.library, resources=args.resources)
    image = np.full((64, 96, 3), 0.18, np.float32)
    for _, stock, *_ in PROFILES:
        session = engine.open(image, {"film_stock": stock, "print_stock": "kodak_2383"})
        try:
            rgba, _ = session.render("full")
        finally:
            session.close()
        assert rgba.shape[:2] == image.shape[:2], (stock, rgba.shape)
    print("all checks passed")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())