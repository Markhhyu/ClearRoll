"""Verify the retained result, and cross-check the raw-file audit when available."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
RESULT = ROOT / "docs/imaging-next/CAMERA-RAW-R4.json"


def check(receipt, audit=None):
    if not __debug__:
        raise RuntimeError("run without -O")
    data = receipt.read_bytes().replace(b"\r\n", b"\n")
    blob = b"blob %d\0" % len(data) + data
    assert hashlib.sha1(blob, usedforsecurity=False).hexdigest() == "55402c78859c995c8dc50aca5d09ebc36b25a18f"
    result = json.loads(data)
    assert result["finding"] == "missing_after_reopen" and result["pixel_effect"] is True
    assert result["controls_separated"] == {"matrix": True, "preview": True}
    rows = result["records"]
    assert len(rows) == 10 and rows["repeat-auto"] == rows["A0-auto"]
    assert all(len({r[k] for r in rows.values()}) == 1 for k in (
        "calibration", "linear", "node_input", "source", "node", "base"))
    assert len({r["matrix"] for r in rows.values()}) == len({r["preview"] for r in rows.values()}) == 2
    for key, row in rows.items():
        route, mode = key.split("-")
        event = row["route"][-1]
        use = mode == "sony_a7m4" or (mode == "auto" and route != "A2")
        expected = rows["A0-sony_a7m4" if use else "A0-off"]
        assert event[3:5] == (["", ""] if route == "A2" else ["Sony ILCE-7M4"] * 2)
        assert event[5:7] == [mode, "sony_a7m4" if use else ""] and row["applied"] == int(use)
        assert row["preview"] == expected["preview"] and row["matrix"] == expected["matrix"]
    assert result["deltas"] == {"A0-auto/A1-auto": [0, 0], "A0-auto/A2-auto": [12288, 30],
                                "A0-sony_a7m4/A0-off": [12288, 30], "A2-auto/A2-off": [0, 0],
                                "A0-auto/repeat-auto": [0, 0]}
    if audit:
        anchor = rows["A0-auto"]
        assert json.loads(audit.read_text()) == dict(
            run="52483512942", hosts=20, identity="lost", pixel_effect=True, controls_separate=True,
            A0_A1=[0, 0], A0_A2=[12288, 30], explicit_off=[12288, 30],
            source=anchor["source"], inputs=[anchor["linear"], anchor["node_input"]])
    print("C1-RAW-I1 retained receipt OK", "with independent audit" if audit else "summary only")


if __name__ == "__main__":
    check(RESULT, Path(sys.argv[1]) if len(sys.argv) == 2 else None)
