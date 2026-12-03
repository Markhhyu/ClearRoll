#!/usr/bin/env python3
"""Write offline Windows L1 acceptance fixtures; nothing is installed or downloaded."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "tests"))
from host_smoke import write_tiff16  # noqa: E402

SOURCE = "https://github.com/andreavolpato/spektrafilm"
STOCK = "l1_smoke_v3_gold_200"


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def make_pack(target, kind, filename, payload, provenance, author="ClearRoll contributors",
              *, variant=None, version="1.0.0"):
    suffix = f"{kind}-{variant}" if variant else kind
    payload = encoded(payload)
    item = f"files/{filename}"
    manifest = {
        "schemaVersion": 1,
        "id": f"org.clearroll.l1-smoke-v3-{suffix}",
        "name": f"L1 smoke {suffix}",
        "version": version,
        "app": ">=3 <4",
        "kind": kind,
        "license": "CC-BY-SA-4.0",
        "author": {"name": author},
        "description": "Local Windows acceptance fixture, not a production content pack.",
        "provenance": provenance,
        "files": [{"path": item, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}],
    }
    archive_version = "" if version == "1.0.0" else f"-{version}"
    with ZipFile(target / f"l1-smoke-{suffix}{archive_version}.zip", "x") as archive:
        # Stored members avoid a synthetic fixture tripping the compression-ratio cap.
        for name, contents in (("manifest.json", encoded(manifest)), (item, payload)):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new or empty directory")
    target = parser.parse_args().output
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        parser.error("output directory must be empty")
    original = ROOT / "engine" / "resources" / "profiles" / "kodak_gold_200.json"
    stock = json.loads(original.read_text(encoding="utf-8"))
    stock["info"].update(stock=STOCK, name="L1 Smoke Gold 200")
    stock["metadata"]["l1SmokeModification"] = "Only info.stock and info.name were changed for this fixture; model values are untouched."
    make_pack(target, "profile", f"{STOCK}.json", stock, {
        "status": "estimated", "source": SOURCE,
        "method": "Copy of the ClearRoll bundled Kodak Gold 200 profile from the same checkout. "
                  "Changed display name and stock identifier only; no new physical measurements or fits.",
    }, "Andrea Volpato; ClearRoll contributors (fixture packaging)")

    make_pack(target, "preset", "preset.json", {
        "schemaVersion": 1, "kind": "edit", "name": "L1 Smoke Edit",
        "params": {"filmStock": "kodak_ektar_100", "printStock": "kodak_portra_endura"},
        "adjustments": {"exposure": 0.5},
    }, {"status": "unsourced", "source": "none", "method": "Synthetic UI and sidecar round-trip test."})

    border = {
        "id": "l1-smoke-v3-blue", "name": {"en": "L1 Smoke Blue", "zh": "L1 验收蓝"},
        "group": "color", "base": [38, 87, 161], "accent": [38, 87, 161],
        "ink": [245, 244, 238], "pattern": "solid", "frequency": 0, "duty": 0,
    }
    border_provenance = {"status": "unsourced", "source": "none",
                         "method": "Synthetic paper style for acceptance; not a measured material."}
    make_pack(target, "border", "border.json", border, border_provenance)
    # Same pack and style ID, deliberately different pixels in the next version.
    # This proves a frame kept the old border until the user explicitly re-links.
    rose = {**border, "name": {"en": "L1 Smoke Rose", "zh": "L1 验收玫瑰"},
            "base": [166, 53, 78], "accent": [166, 53, 78]}
    make_pack(target, "border", "border.json", rose, border_provenance, version="2.0.0")

    make_pack(target, "preset", "preset.json", {
        "schemaVersion": 1, "kind": "export", "name": "L1 Smoke Export",
        "recipe": {"format": "png", "bitDepth": 8, "colorSpace": "sRGB", "quality": 100,
                   "longEdge": 320, "instantFrame": True, "subfolder": "L1 outputs",
                   "existing": "addSuffix",
                   "naming": {"order": ["originalName"], "tokens": ["originalName"], "separator": "_"}},
    }, {"status": "unsourced", "source": "none", "method": "Synthetic export recipe for acceptance."}, variant="export")
    make_pack(target, "watermark-template", "watermark.json", {
        "text": "验收", "font": "cjk", "position": "top-left", "opacity": 0.8, "size": 0.08,
    }, {"status": "unsourced", "source": "none", "method": "Synthetic text overlay for acceptance."})

    write_tiff16(target / "l1-smoke-source.tif", 384, 256)
    write_tiff16(target / "l1-smoke-second.tif", 360, 240)
    for path in sorted(target.iterdir()):
        print(path)


if __name__ == "__main__":
    main()
