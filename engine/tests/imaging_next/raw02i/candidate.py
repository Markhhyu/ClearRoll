"""RAW02I-D frozen dark-end local candidate for the Portra400/Endura ProPhoto LUT.

Algorithm identity: RAW02I-D-dark-end-diagonal-envelope-clamp-v1
Only synthetic/public inputs are used by this module.  The original public LUT
and measured resources are never modified; generate(source) returns new bytes
and apply() refuses to overwrite an existing destination.
"""
from __future__ import annotations

import csv
import hashlib
import json
import struct
from functools import lru_cache
from pathlib import Path

import numpy as np

ALGORITHM = "RAW02I-D-dark-end-diagonal-envelope-clamp-v1"
SIDE = 65
HEADER_BYTES = 28
PAYLOAD_BYTES = SIDE * SIDE * SIDE * 3 * 4
TOTAL_BYTES = HEADER_BYTES + PAYLOAD_BYTES
DIAGONAL_ANCHORS = tuple(range(6))
BISECTION_ITERATIONS = 64
MAX_BISECTION_HIGH = 64.0
_LOG2_10 = np.float32(3.321928094887362)

ENGINE_ROOT = Path(__file__).resolve().parents[3]
REPO_ROOT = ENGINE_ROOT.parent
DOCS = REPO_ROOT / "docs" / "imaging-next"

# Frozen minimal neighborhood: cells with a negative scan-Y step along the
# equal-component dark-end profile q0 in [0, 4], plus cells crossed by the
# actual r/k/l gray -8..-4 reversal segments.
FROZEN_CELLS = (
    (0, 0, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (2, 1, 1),
    (2, 1, 2), (2, 2, 2), (3, 2, 2), (3, 2, 3), (3, 3, 3), (4, 3, 3),
)


def _derive_frozen_vertices():
    vertices = set()
    for i, j, k in FROZEN_CELLS:
        for di in (0, 1):
            for dj in (0, 1):
                for dk in (0, 1):
                    vertices.add((i + di, j + dj, k + dk))
    return tuple(sorted(vertices))


FROZEN_VERTICES = _derive_frozen_vertices()


def frozen_cells():
    return tuple(FROZEN_CELLS)


def frozen_vertices():
    return tuple(FROZEN_VERTICES)


def _read_csv_rows(path: Path):
    with path.open(encoding="utf-8", newline="") as fp:
        return list(csv.DictReader(fp))


def _validate_public_constant_digests(ident, constants):
    """Require every loaded public FP32 constant to match RAW02H-ID bytes."""
    expected = ident.get("constants")
    if not isinstance(expected, dict):
        raise ValueError("public RAW02H-ID constants map is missing")
    for key in sorted(constants):
        id_key = "base_di" if key == "base" else key
        if id_key not in expected:
            raise ValueError(f"public constant {key} has no RAW02H-ID digest")
        actual = hashlib.sha256(
            np.asarray(constants[key], dtype="<f4").tobytes()).hexdigest()
        if actual != expected[id_key]:
            raise ValueError(
                f"public constant {key} SHA-256 does not match RAW02H-ID")


@lru_cache(maxsize=1)
def _load_public():
    ident = json.loads((DOCS / "RAW02H-ID.json").read_text(encoding="utf-8"))
    if int(ident["side"]) != SIDE:
        raise ValueError("public RAW02H-ID side is not 65")
    rows = _read_csv_rows(DOCS / "RAW02H-CONSTANTS.csv")
    grouped = {}
    for row in rows:
        key = row["key"]
        idx = int(row["index"])
        grouped.setdefault(key, []).append((idx, float(row["fp32"])))
    constants = {}
    for key, items in grouped.items():
        items.sort(key=lambda item: item[0])
        if [idx for idx, _ in items] != list(range(len(items))):
            raise ValueError(f"public constant {key} indices are not contiguous")
        constants[key] = np.array([value for _, value in items], dtype=np.float32)
    required = ("inv_span", "lo", "scan_chd", "scan_base", "scan_ixs", "scan_ep")
    for key in required:
        if key not in constants:
            raise ValueError(f"missing public constant {key}")
    if constants["inv_span"].size != 3 or constants["lo"].size != 3:
        raise ValueError("public inv_span/lo length")
    if constants["scan_chd"].size != 81 * 3 or constants["scan_ixs"].size != 81 * 3:
        raise ValueError("public scan_chd/ixs length")
    if constants["scan_base"].size != 81 or constants["scan_ep"].size != 6:
        raise ValueError("public scan_base/ep length")
    for key in required:
        if not np.isfinite(constants[key]).all():
            raise ValueError(f"public constant {key} is non-finite")
    for key in sorted(constants):
        if not np.isfinite(constants[key]).all():
            raise ValueError(f"public constant {key} is non-finite")
    _validate_public_constant_digests(ident, constants)
    lo = np.array(ident["lo"], dtype=np.float32)
    hi = np.array(ident["hi"], dtype=np.float32)
    header = (struct.pack("<I", SIDE) + lo.astype("<f4").tobytes()
              + hi.astype("<f4").tobytes())
    if len(header) != HEADER_BYTES:
        raise ValueError("public header length")
    return {
        "identity": ident,
        "header": header,
        "inv_span": constants["inv_span"],
        "lo": constants["lo"],
        "scan_chd": constants["scan_chd"].reshape(81, 3),
        "scan_base": constants["scan_base"],
        "scan_ixs": constants["scan_ixs"].reshape(81, 3),
        "scan_ep": constants["scan_ep"],
        "constants": constants,
    }


def public_header() -> bytes:
    """Return the frozen 28-byte header for the public Portra400/Endura domain."""
    return _load_public()["header"]


def _validate_source(source, *, require_public_hash=True):
    if not isinstance(source, (bytes, bytearray, memoryview)):
        raise TypeError("source must be bytes-like")
    data = bytes(source)
    if len(data) != TOTAL_BYTES:
        raise ValueError(f"source length must be {TOTAL_BYTES}")
    public = _load_public()
    if data[:HEADER_BYTES] != public["header"]:
        raise ValueError("source header does not match public RAW02H domain")
    if require_public_hash:
        expected = public["identity"]["file_sha256"]
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("source SHA-256 does not match public RAW02H H-file identity")
    lut = np.frombuffer(data, dtype="<f4", offset=HEADER_BYTES).reshape(SIDE, SIDE, SIDE, 3)
    if not np.isfinite(lut).all():
        raise ValueError("source payload contains non-finite values")
    return data, lut, public


def _scan_y(paper, public):
    cmy = np.asarray(paper, dtype=np.float32).reshape(3)
    chd = public["scan_chd"]
    base = public["scan_base"]
    ixs = public["scan_ixs"]
    ep = public["scan_ep"]
    total = np.zeros(3, dtype=np.float32)
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        for j in range(81):
            density = (cmy[0] * chd[j, 0] + cmy[1] * chd[j, 1]
                       + cmy[2] * chd[j, 2] + base[j])
            t = np.exp2((-density) * _LOG2_10)
            total = total + t * ixs[j]
        xyz = np.maximum(total * ep[:3] + ep[3:], np.float32(0.0)) + np.float32(1e-10)
    if not np.isfinite(xyz).all():
        raise ValueError("scan response is non-finite")
    return np.float32(xyz[1])


def _ratios(public):
    inv_span = public["inv_span"]
    r1 = float(np.float32(inv_span[1] / inv_span[0]))
    r2 = float(np.float32(inv_span[2] / inv_span[0]))
    if not (r1 > 0.0 and r2 > 0.0):
        raise ValueError("public inv_span ratios must be positive")
    return r1, r2


def _vertex_offset(i, j, k):
    return HEADER_BYTES + ((i * SIDE + j) * SIDE + k) * 12


def _diagonal_envelope(u, lut):
    t0 = int(np.floor(u))
    if t0 < 0:
        t0 = 0
    if t0 > DIAGONAL_ANCHORS[-2]:
        t0 = DIAGONAL_ANCHORS[-2]
    w = float(u - t0)
    p0 = lut[t0, t0, t0].astype(np.float64)
    p1 = lut[t0 + 1, t0 + 1, t0 + 1].astype(np.float64)
    return ((1.0 - w) * p0 + w * p1).astype(np.float32)


def _generate_detail(source, *, require_public_hash=True):
    data, lut, public = _validate_source(source, require_public_hash=require_public_hash)
    r1, r2 = _ratios(public)
    denom = 1.0 + 1.0 / r1 + 1.0 / r2
    out = bytearray(data)
    changes = []
    for i, j, k in FROZEN_VERTICES:
        if i == j == k:
            continue
        p_orig = lut[i, j, k].astype(np.float32)
        u = (i + j / r1 + k / r2) / denom
        p_env = _diagonal_envelope(u, lut)
        y_target = _scan_y(p_env, public)
        y_orig = _scan_y(p_orig, public)
        if float(y_orig) <= float(y_target):
            continue
        p64 = p_orig.astype(np.float64)
        low = 0.0
        high = 1.0
        while float(_scan_y((p64 + high).astype(np.float32), public)) > float(y_target):
            if high >= MAX_BISECTION_HIGH:
                raise ValueError(f"envelope unreachable at vertex {(i, j, k)}")
            high *= 2.0
        for _ in range(BISECTION_ITERATIONS):
            mid = 0.5 * (low + high)
            if float(_scan_y((p64 + mid).astype(np.float32), public)) > float(y_target):
                low = mid
            else:
                high = mid
        delta = high
        p_new = (p64 + delta).astype(np.float32)
        if not np.isfinite(p_new).all():
            raise ValueError(f"non-finite candidate at vertex {(i, j, k)}")
        new_bytes = p_new.astype("<f4").tobytes()
        old_bytes = p_orig.astype("<f4").tobytes()
        if new_bytes != old_bytes:
            offset = _vertex_offset(i, j, k)
            out[offset:offset + 12] = new_bytes
            changes.append({
                "index": [int(i), int(j), int(k)],
                "old": [float(v) for v in p_orig],
                "new": [float(v) for v in p_new],
                "old_hex": old_bytes.hex(),
                "new_hex": new_bytes.hex(),
                "delta_density": float(delta),
                "y_orig": float(y_orig),
                "y_target": float(y_target),
            })
    return bytes(out), changes


def generate(source: bytes) -> bytes:
    """Return the frozen local candidate LUT bytes without modifying source."""
    candidate, _ = _generate_detail(source, require_public_hash=True)
    return candidate


def _validate_pair(source, candidate, *, require_public_hash=True):
    source_bytes, source_lut, public = _validate_source(
        source, require_public_hash=require_public_hash)
    if not isinstance(candidate, (bytes, bytearray, memoryview)):
        raise TypeError("candidate must be bytes-like")
    candidate_bytes = bytes(candidate)
    if len(candidate_bytes) != TOTAL_BYTES:
        raise ValueError(f"candidate length must be {TOTAL_BYTES}")
    if candidate_bytes[:HEADER_BYTES] != source_bytes[:HEADER_BYTES]:
        raise ValueError("candidate header differs from source")
    cand_lut = np.frombuffer(candidate_bytes, dtype="<f4", offset=HEADER_BYTES).reshape(
        SIDE, SIDE, SIDE, 3)
    if not np.isfinite(cand_lut).all():
        raise ValueError("candidate payload contains non-finite values")
    source_u32 = np.frombuffer(source_bytes, dtype="<u4", offset=HEADER_BYTES).reshape(
        SIDE, SIDE, SIDE, 3)
    cand_u32 = np.frombuffer(candidate_bytes, dtype="<u4", offset=HEADER_BYTES).reshape(
        SIDE, SIDE, SIDE, 3)
    changed = source_u32 != cand_u32
    mask = np.zeros((SIDE, SIDE, SIDE), dtype=bool)
    for i, j, k in FROZEN_VERTICES:
        mask[i, j, k] = True
        if i == j == k and np.any(changed[i, j, k]):
            raise ValueError("candidate changed a frozen diagonal anchor")
    if np.any(changed[~mask]):
        raise ValueError("candidate changed bytes outside frozen neighborhood")
    return source_bytes, source_lut, candidate_bytes, cand_lut, public


def _changes(source: bytes, candidate: bytes, *, require_public_hash=True) -> list[dict]:
    """List actual modified frozen vertices in sorted (i,j,k) order."""
    source_bytes, source_lut, candidate_bytes, cand_lut, _ = _validate_pair(
        source, candidate, require_public_hash=require_public_hash)
    result = []
    for i, j, k in FROZEN_VERTICES:
        off = _vertex_offset(i, j, k)
        old = source_bytes[off:off + 12]
        new = candidate_bytes[off:off + 12]
        if old == new:
            continue
        result.append({
            "index": [int(i), int(j), int(k)],
            "old": [float(v) for v in source_lut[i, j, k]],
            "new": [float(v) for v in cand_lut[i, j, k]],
            "old_hex": old.hex(),
            "new_hex": new.hex(),
        })
    return result


def changes(source: bytes, candidate: bytes) -> list[dict]:
    """Public changes list; requires the public H-file SHA-256 identity."""
    return _changes(source, candidate, require_public_hash=True)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _identity(source: bytes, candidate: bytes | None = None,
              *, require_public_hash=True) -> dict:
    """Deterministic identity for a generated candidate (generates if omitted)."""
    if candidate is None:
        candidate, _ = _generate_detail(source, require_public_hash=require_public_hash)
    source_bytes, _, candidate_bytes, _, public = _validate_pair(
        source, candidate, require_public_hash=require_public_hash)
    change_list = _changes(source_bytes, candidate_bytes,
                           require_public_hash=require_public_hash)
    frozen_bytes = b"".join(
        source_bytes[_vertex_offset(i, j, k):_vertex_offset(i, j, k) + 12]
        for i, j, k in FROZEN_VERTICES)
    ident = public["identity"]
    return {
        "algorithm": ALGORITHM,
        "side": SIDE,
        "public_lut_name": ident["name"],
        "public_lut_file_sha256": ident["file_sha256"],
        "header_sha256": _sha256(source_bytes[:HEADER_BYTES]),
        "source_sha256": _sha256(source_bytes),
        "candidate_sha256": _sha256(candidate_bytes),
        "frozen_cells": [list(c) for c in FROZEN_CELLS],
        "frozen_vertex_count": len(FROZEN_VERTICES),
        "frozen_source_bytes_sha256": _sha256(frozen_bytes),
        "changes_count": len(change_list),
        "changes": change_list,
        "changes_sha256": _sha256(_canonical(change_list)),
    }


def identity(source: bytes, candidate: bytes | None = None) -> dict:
    """Public identity; requires the public H-file SHA-256 identity."""
    return _identity(source, candidate, require_public_hash=True)


def _verify(source: bytes, candidate: bytes, *, require_public_hash=True) -> dict:
    """Validate candidate structure, frozen invariants, determinism and rollback."""
    source_bytes, _, candidate_bytes, _, _ = _validate_pair(
        source, candidate, require_public_hash=require_public_hash)
    regenerated, expected_changes = _generate_detail(
        source_bytes, require_public_hash=require_public_hash)
    if candidate_bytes != regenerated:
        raise ValueError("candidate does not match deterministic frozen algorithm")
    change_list = _changes(source_bytes, candidate_bytes,
                           require_public_hash=require_public_hash)
    if len(change_list) != len(expected_changes):
        raise ValueError("candidate change count mismatch")
    restored = _rollback(source_bytes, candidate_bytes,
                         require_public_hash=require_public_hash)
    if restored != source_bytes:
        raise ValueError("rollback does not restore source bytes")
    return {
        "ok": True,
        "algorithm": ALGORITHM,
        "changes_count": len(change_list),
        "changes": change_list,
        "identity": _identity(source_bytes, candidate_bytes,
                              require_public_hash=require_public_hash),
        "rollback_exact": True,
    }


def verify(source: bytes, candidate: bytes) -> dict:
    """Public verify; requires the public H-file SHA-256 identity."""
    return _verify(source, candidate, require_public_hash=True)


def _apply(source: bytes, destination, *, require_public_hash=True) -> dict:
    """Generate and write to a new destination; never overwrites existing file."""
    candidate, _ = _generate_detail(source, require_public_hash=require_public_hash)
    path = Path(destination)
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing destination: {path}")
    created = False
    try:
        with path.open("xb") as fp:
            created = True
            fp.write(candidate)
    except Exception:
        if created and path.exists():
            try:
                path.unlink()
            except OSError:
                pass
        raise
    if path.read_bytes() != candidate:
        raise ValueError("written destination bytes differ from candidate")
    result = _identity(source, candidate, require_public_hash=require_public_hash)
    result["applied"] = True
    result["bytes_written"] = len(candidate)
    return result


def apply(source: bytes, destination) -> dict:
    """Public non-overwrite apply; requires the public H-file SHA-256 identity."""
    return _apply(source, destination, require_public_hash=True)


def _rollback(source: bytes, candidate: bytes, *, require_public_hash=True) -> bytes:
    """Restore frozen bytes from source and verify exact source reconstruction."""
    source_bytes, _, candidate_bytes, _, _ = _validate_pair(
        source, candidate, require_public_hash=require_public_hash)
    restored = bytearray(candidate_bytes)
    for i, j, k in FROZEN_VERTICES:
        off = _vertex_offset(i, j, k)
        restored[off:off + 12] = source_bytes[off:off + 12]
    result = bytes(restored)
    if result != source_bytes:
        raise ValueError("rollback failed to reconstruct source")
    return result


def rollback(source: bytes, candidate: bytes) -> bytes:
    """Public rollback; requires the public H-file SHA-256 identity."""
    return _rollback(source, candidate, require_public_hash=True)


__all__ = [
    "ALGORITHM", "SIDE", "TOTAL_BYTES", "FROZEN_CELLS", "FROZEN_VERTICES",
    "frozen_cells", "frozen_vertices", "public_header", "generate", "changes",
    "identity", "verify", "apply", "rollback",
]
