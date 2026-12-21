#!/usr/bin/env python3
"""Synthetic positive-control minilab material catalog for B2 verification.

``make_catalog(root)`` creates a brand-new directory containing four synthetic
profiles (F0, F1, P, FA), three valid 65^3 finite float16 tables, and a
version-1 ``minilab/index.json`` in the format the existing material tools and
``engine/src/core/profile.cpp`` / ``engine/src/core/minilab.cpp`` read.

The fixture is intentionally small and fully synthetic: no real material,
shared cache, or production resource is read or written.  All JSON files use
LF newlines, and every profile/table pin is the FNV-1a 64-bit digest of the
exact raw bytes stored in the catalog.

Layout and identities (also returned in the manifest):

* ``profiles/F0.json``, ``profiles/F1.json``, ``profiles/P.json`` are complete
  non-alias profiles whose file stems and ``info.stock`` values match exactly.
  ``P`` is a paper profile (``support: paper``, ``stage: printing``).
* ``profiles/FA.json`` is a legal alias: ``derived_from: F0`` with an ``info``
  override and no data of its own.
* ``F0|P`` uses ``f0_p_srgb.lut3d`` for sRGB and ``f0_p_prophoto.lut3d`` for
  ProPhoto RGB (two distinct tables, first float16 values 1.0 and 2.0).
* ``F1|P`` uses ``f1_fa_p_shared.lut3d`` for both spaces (first value 3.0).
* ``FA|P`` also uses ``f1_fa_p_shared.lut3d`` for both spaces and carries the
  correct ``film_base_hash`` for F0.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
from pathlib import Path

SIDE = 65
DTYPE = "float16"
SPACES = ("sRGB", "ProPhoto RGB")

FILM_A = "F0"
FILM_B = "F1"
PAPER = "P"
ALIAS = "FA"
STOCKS = (FILM_A, FILM_B, PAPER, ALIAS)
ALIAS_BASE = FILM_A
PAIR_KEYS = (
    f"{FILM_A}|{PAPER}",
    f"{FILM_B}|{PAPER}",
    f"{ALIAS}|{PAPER}",
)

TABLE_F0_SRGB = "f0_p_srgb.lut3d"
TABLE_F0_PROPHOTO = "f0_p_prophoto.lut3d"
TABLE_SHARED = "f1_fa_p_shared.lut3d"
TABLE_FIRST_VALUES = {
    TABLE_F0_SRGB: 1.0,
    TABLE_F0_PROPHOTO: 2.0,
    TABLE_SHARED: 3.0,
}
TABLE_NAMES = tuple(TABLE_FIRST_VALUES)

# 28-byte table header: int32 side, float32 lo[3], float32 hi[3].
# The log-positive domain [-1, 4] contains every payload value used here.
TABLE_HEADER = struct.pack("<i3f3f", SIDE, -1.0, -1.0, -1.0, 4.0, 4.0, 4.0)
TABLE_HEADER_BYTES = 28
TABLE_PAYLOAD_VALUES = SIDE ** 3 * 3
TABLE_PAYLOAD_BYTES = TABLE_PAYLOAD_VALUES * 2
TABLE_BYTES = TABLE_HEADER_BYTES + TABLE_PAYLOAD_BYTES

FNV_OFFSET = 14695981039346656037
FNV_PRIME = 1099511628211
FNV_MASK = (1 << 64) - 1


def fnv1a64(data: bytes) -> str:
    """FNV-1a 64-bit digest in the engine's 16-lowercase-hex form."""
    h = FNV_OFFSET
    prime = FNV_PRIME
    mask = FNV_MASK
    for byte in data:
        h = ((h ^ byte) * prime) & mask
    return f"{h:016x}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def table_bytes(first_value: float) -> bytes:
    """Build a valid 65^3 float16 table whose first payload value is marked.

    Every other payload value is +0.0, which is finite in float16.  The header
    has side 65 and a finite, increasing per-channel domain.
    """
    value = float(first_value)
    if not math.isfinite(value):
        raise ValueError(f"first table value must be finite: {first_value!r}")
    packed = struct.pack("<e", value)
    if struct.unpack("<e", packed)[0] != value:
        raise ValueError(f"first table value is not exact in float16: {first_value!r}")
    payload = bytearray(TABLE_PAYLOAD_BYTES)
    payload[:2] = packed
    return TABLE_HEADER + bytes(payload)


def _json_bytes(document) -> bytes:
    """Serialize JSON with LF newlines and no non-standard numeric values."""
    text = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    data = text.encode("utf-8")
    if b"\r" in data:
        raise ValueError("fixture JSON must use LF newlines only")
    return data


def _profile_document(stock: str, *, seed: int, paper: bool) -> dict:
    """A complete synthetic profile accepted by ``Profile::from_json``."""
    offset = 0.01 * seed
    wavelengths = [380.0 + 5.0 * i for i in range(81)]
    log_exposure = [-2.0, -1.0, 0.0, 1.0, 2.0]
    data = {
        "wavelengths": wavelengths,
        "log_sensitivity": [
            [round(-0.5 - 0.01 * i - 0.1 * c - offset, 6) for c in range(3)]
            for i in range(81)
        ],
        "channel_density": [
            [round(0.2 + 0.002 * i + 0.01 * c + offset, 6) for c in range(3)]
            for i in range(81)
        ],
        "base_density": [
            round(0.1 + 0.001 * i + offset + (0.02 if paper else 0.0), 6)
            for i in range(81)
        ],
        "midscale_neutral_density": [
            round(0.3 + 0.001 * i + offset + (0.03 if paper else 0.0), 6)
            for i in range(81)
        ],
        "log_exposure": log_exposure,
        "density_curves": [
            [
                round(0.05 + 0.1 * k + 0.02 * c + offset + (0.04 if paper else 0.0), 6)
                for c in range(3)
            ]
            for k in range(len(log_exposure))
        ],
        "density_curves_layers": [
            [
                [round(0.01 + 0.02 * layer + 0.005 * c + 0.001 * k + offset, 6) for c in range(3)]
                for layer in range(3)
            ]
            for k in range(len(log_exposure))
        ],
    }
    info = {
        "stock": stock,
        "name": f"Synthetic {stock}",
        "type": "negative",
        "support": "paper" if paper else "film",
        "stage": "printing" if paper else "filming",
        "use": "still",
        "antihalation": "no" if paper else "strong",
        "target_print": None if paper else PAPER,
        "base_material": "synthetic_paper" if paper else "synthetic_film",
        "base_thickness_um": 200.0 if paper else 120.0,
        "channel_model": "color",
        "densitometer": "status_A" if paper else "status_M",
        "log_sensitivity_density_over_min": 1.0 if paper else 0.2,
        "reference_illuminant": "TH-KG3" if paper else "D55",
        "viewing_illuminant": "D50",
        "iso": 0 if paper else 100,
        "grain_structure": {
            "status": "not_applicable" if paper else "no_public_data",
            "source": "synthetic fixture",
            "confidence": "n/a" if paper else "none",
        },
    }
    return {
        "metadata": {
            "what": f"synthetic positive-control fixture profile {stock}",
            "license": "synthetic test data only; no measured material",
        },
        "info": info,
        "data": data,
    }


def _alias_document() -> dict:
    """A legal ``derived_from`` alias over F0 with its own info overrides."""
    return {
        "derived_from": ALIAS_BASE,
        "metadata": {
            "what": "synthetic legal alias fixture over F0",
            "license": "synthetic test data only; no measured material",
        },
        "info": {
            "stock": ALIAS,
            "name": "Synthetic Alias FA",
            "type": "negative",
            "support": "film",
            "stage": "filming",
            "use": "still",
            "antihalation": "no",
            "target_print": PAPER,
            "channel_model": "color",
            "densitometer": "status_M",
            "log_sensitivity_density_over_min": 0.2,
            "reference_illuminant": "D55",
            "viewing_illuminant": "D50",
        },
    }


def make_catalog(root: Path) -> dict:
    """Create the complete synthetic catalog under a brand-new ``root``.

    ``root`` must not exist (neither as a directory nor as a file).  The
    function returns a JSON-serializable manifest with relative paths, raw
    FNV-1a 64 pins, SHA-256 digests, and the exact index pairs for freezing
    ground truth.
    """
    root = Path(root)
    if root.exists() or root.is_symlink():
        raise FileExistsError(f"catalog root must not already exist: {root}")
    root.mkdir(parents=True)
    profiles_dir = root / "profiles"
    minilab_dir = root / "minilab"
    profiles_dir.mkdir()
    minilab_dir.mkdir()

    documents = {
        FILM_A: _profile_document(FILM_A, seed=1, paper=False),
        FILM_B: _profile_document(FILM_B, seed=2, paper=False),
        PAPER: _profile_document(PAPER, seed=3, paper=True),
        ALIAS: _alias_document(),
    }
    profile_hashes = {}
    profile_manifest = {}
    for stock in STOCKS:
        raw = _json_bytes(documents[stock])
        (profiles_dir / f"{stock}.json").write_bytes(raw)
        digest = fnv1a64(raw)
        profile_hashes[stock] = digest
        profile_manifest[stock] = {
            "file": f"profiles/{stock}.json",
            "fnv1a64": digest,
            "sha256": sha256_hex(raw),
            "derived_from": ALIAS_BASE if stock == ALIAS else None,
        }

    table_hashes = {}
    table_manifest = {}
    for name in TABLE_NAMES:
        first_value = TABLE_FIRST_VALUES[name]
        raw = table_bytes(first_value)
        (minilab_dir / name).write_bytes(raw)
        digest = fnv1a64(raw)
        table_hashes[name] = digest
        table_manifest[name] = {
            "file": f"minilab/{name}",
            "first_value": first_value,
            "fnv1a64": digest,
            "sha256": sha256_hex(raw),
        }

    def entry(file_name: str, film_stock: str, calibration_space: str,
              *, alias: bool = False) -> dict:
        item = {
            "file": file_name,
            "side": SIDE,
            "dtype": DTYPE,
            "hash": table_hashes[file_name],
            "film_hash": profile_hashes[film_stock],
            "paper_hash": profile_hashes[PAPER],
            "look_retention": 1,
            "calibration_space": calibration_space,
        }
        if alias:
            item["film_base_hash"] = profile_hashes[ALIAS_BASE]
        return item

    pairs = {
        f"{FILM_A}|{PAPER}": {
            "sRGB": entry(TABLE_F0_SRGB, FILM_A, "sRGB"),
            "ProPhoto RGB": entry(TABLE_F0_PROPHOTO, FILM_A, "ProPhoto RGB"),
        },
        f"{FILM_B}|{PAPER}": {
            "sRGB": entry(TABLE_SHARED, FILM_B, "ProPhoto RGB"),
            "ProPhoto RGB": entry(TABLE_SHARED, FILM_B, "ProPhoto RGB"),
        },
        f"{ALIAS}|{PAPER}": {
            "sRGB": entry(TABLE_SHARED, ALIAS, "ProPhoto RGB", alias=True),
            "ProPhoto RGB": entry(TABLE_SHARED, ALIAS, "ProPhoto RGB", alias=True),
        },
    }

    index_raw = _json_bytes({"version": 1, "pairs": pairs})
    (minilab_dir / "index.json").write_bytes(index_raw)
    index_manifest = {
        "file": "minilab/index.json",
        "fnv1a64": fnv1a64(index_raw),
        "sha256": sha256_hex(index_raw),
    }
    return {
        "root": str(root),
        "stocks": list(STOCKS),
        "spaces": list(SPACES),
        "profiles": profile_manifest,
        "tables": table_manifest,
        "index": index_manifest,
        "pairs": pairs,
    }
