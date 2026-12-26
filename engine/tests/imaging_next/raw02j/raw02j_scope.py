"""RAW02J-D scope mapping of RAW02I G3 failures (no candidate generation).

Uses only public H LUT, public RAW02I evidence CSVs/RESULT and synthetic grid;
reconstructs the evaluated RAW02I table from published vertex bytes.  Entry
evidence load audits public LUT, reconstructed I, synthetic grid and constants;
RAW02I exceptions/thresholds are kept.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from itertools import product
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
RAW02I = ROOT / "engine" / "tests" / "imaging_next" / "raw02i"
RAW02H = ROOT / "engine" / "tests" / "imaging_next" / "raw02h"
for path in (RAW02I, RAW02H):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import raw02i_diagnostics as d  # noqa: E402
import synthetic_grid  # noqa: E402
from raw02h_evidence import scan  # noqa: E402
from raw02h_replay import sample  # noqa: E402

OFFSETS = ((0.015, 0.0, 0.0), (0.0, 0.015, 0.0), (0.0, 0.0, 0.015),
           (0.025, -0.010, -0.015), (0.010, 0.020, -0.020))
NEAR_STEP = -5e-6
INDEX_STEP = -1e-6
INDEX_FALL = 2e-6
OFFSET_STEP = -5e-6
OFFSET_FALL = 1e-5
GRAY_STEP = 1e-6
BITS = tuple(product((0, 1), repeat=3))


def _doc_csv(name):
    with (d.DOCS / name).open(encoding="utf8", newline="") as fp:
        return list(csv.DictReader(fp))


def _sha256(blob):
    return hashlib.sha256(blob).hexdigest()


def identity_audit(evidence):
    """Verify full H table, reconstructed I, grid, constants and exceptions."""
    source, data = evidence["source"], evidence["data"]
    identity, result = evidence["identity"], evidence["result"]
    old, new = evidence["old"], evidence["new"]
    changed, cells = evidence["changed"], evidence["cells"]
    frozen = set(d.REGION)
    diagonal = {v for v in frozen if v[0] == v[1] == v[2]}
    changed_diagonal = [v for v in changed if v[0] == v[1] == v[2]]
    grid_bytes = synthetic_grid.GRID.read_bytes().replace(b"\r\n", b"\n")
    seams = d.seams(cells, old, new)
    checks = {
        "H_sha256_matches_RAW02H_ID": _sha256(source) == identity["file_sha256"],
        "H_sha256_matches_RAW02I_source": _sha256(source) == result["source"],
        "I_reconstructed_sha256_matches_RAW02I_derived": _sha256(data) == result["derived"],
        "RAW02I_restored_equals_source": result["restored"] == result["source"] == _sha256(source),
        "header_28_bytes_unchanged": source[:28] == data[:28],
        "length_65cube_fp32": len(source) == len(data) == 28 + 65 ** 3 * 12,
        "volume_finite_range": bool(
            np.isfinite(old).all() and np.isfinite(new).all()
            and old.min() >= 0 and old.max() <= 5
            and new.min() >= 0 and new.max() <= 5),
        "changed_count_34_and_cells_87": (
            len(changed) == result["changed"] == 34 and len(cells) == result["cells"] == 87),
        "I_changed_vertices_all_non_diagonal": len(changed_diagonal) == 0,
        "I_frozen_48_includes_diagonal": (
            len(frozen) == 48 and len(diagonal) == 5),
        "grid_pin_matches_RAW02I_inputs": _sha256(grid_bytes) == result["inputs"],
        "constants_match_ID_and_result": identity["constants"] == result["constants"],
        "H_coordinate_exceptions_match": (
            identity["coordinate_exceptions"] == result["prior_core_q_fail"]
            == {"l/gray_-8": 7}),
        "H_strict_paper_exceptions_match": (
            identity["strict_paper_exceptions"] == result["prior_paper_strict_fail"]
            == ["k/gray_-8", "l/gray_-8", "l/gray_-7", "l/gray_-5"]),
        "I_prior_extra_q_fail_65": result["prior_extra_q_fail"] == 65,
        "I_candidate_gpu_not_measured": result["candidate_gpu_measured"] is False,
        "I_faces_192_shared_102_exterior_gap0": (
            seams["shared"] == result["faces"]["shared"] == 192
            and seams["exterior"] == result["faces"]["exterior"] == 102
            and seams["max_density_gap"] == 0.0),
        "I_max_density_change_matches": (
            float(np.max(np.abs(new.astype(float) - old.astype(float))))
            == result["max_density_change"]),
    }
    if not all(checks.values()):
        bad = [k for k, ok in checks.items() if not ok]
        raise ValueError("identity audit failed: " + ",".join(bad))
    return {
        "all_ok": True,
        "checks": checks,
        "H_sha256": _sha256(source),
        "I_reconstructed_sha256": _sha256(data),
        "I_changed_count": len(changed),
        "I_changed_non_diagonal_count": len(changed) - len(changed_diagonal),
        "I_changed_diagonal_count": len(changed_diagonal),
        "I_frozen_count": len(frozen),
        "I_frozen_diagonal_count": len(diagonal),
        "I_frozen_non_diagonal_count": len(frozen) - len(diagonal),
        "H_coordinate_exceptions": identity["coordinate_exceptions"],
        "H_strict_paper_exceptions": identity["strict_paper_exceptions"],
        "I_prior_extra_q_fail": result["prior_extra_q_fail"],
        "I_candidate_gpu_measured": result["candidate_gpu_measured"],
        "grid_pin": result["inputs"],
    }


def write_json_new(path, obj):
    """Write JSON without overwriting an existing output file."""
    path = Path(path)
    if path.exists():
        raise FileExistsError(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as fp:
        fp.write(json.dumps(obj, indent=2) + "\n")
    return path


def load_evidence():
    """Reconstruct old/new volumes from public H table + RAW02I VERTICES.csv."""
    source = d.SOURCE.read_bytes()
    old = d.volume(source)
    rows = _doc_csv("RAW02I-VERTICES.csv")
    data = bytearray(source)
    view = d.volume(data)
    changed = []
    for row in rows:
        idx = tuple(int(row[k]) for k in "ijk")
        if view[idx].tobytes().hex() != row["old_hex"]:
            raise ValueError("published old vertex bytes mismatch")
        view[idx] = np.frombuffer(bytes.fromhex(row["new_hex"]), "<f4")
        changed.append(idx)
    data = bytes(data)
    new = d.volume(data)
    changed = sorted(changed)
    cells = sorted({
        tuple(v[i] - b[i] for i in range(3))
        for v in changed for b in BITS
        if min(v[i] - b[i] for i in range(3)) >= 0
        and max(v[i] - b[i] for i in range(3)) < 64})
    k = d.constants()
    grids = d.read()
    result = json.loads((d.DOCS / "RAW02I-RESULT.json").read_text(encoding="utf8"))
    evidence = {
        "source": source, "data": data, "old": old, "new": new,
        "changed": changed, "cells": cells, "constants": k, "grids": grids,
        "result": result, "identity": d.IDENTITY,
    }
    evidence["identity_audit"] = identity_audit(evidence)
    return evidence


def cell_vertices(cell):
    return tuple(tuple(int(cell[i] + b[i]) for i in range(3)) for b in BITS)


def cells_crossed(q):
    q = np.asarray(q, np.float32).reshape(-1, 3)
    qc = np.clip(q, 0, 64)
    cell = np.minimum(qc.astype(int), 63)
    return {tuple(int(v) for v in row) for row in cell}


def weights_at(q):
    q = np.asarray(q, np.float32)
    qc = np.clip(q, 0, 64)
    cell = np.minimum(qc.astype(int), 63)
    frac = qc - cell
    verts, weights = [], []
    for bits in BITS:
        w = float(np.prod(np.where(bits, frac, 1 - frac)))
        verts.append(tuple(int(cell[i] + bits[i]) for i in range(3)))
        weights.append(w)
    return tuple(int(v) for v in cell), tuple(verts), tuple(weights)


def active_for_interval(q_a, q_b):
    """Path diagnostics: exact grid-plane crossings and interval midpoints.

    Accepts (3,) endpoints or paired (N,3) arrays (e.g. gray blocks).  This is
    used only for path_cells/path_vertices/boundary metadata; endpoint weights
    and active vertex sets are unchanged.
    """
    qa = np.asarray(q_a, np.float64)
    qb = np.asarray(q_b, np.float64)
    if qa.ndim == 1 and qb.ndim == 1:
        segments = [(qa, qb)]
    elif qa.ndim == 2 and qb.ndim == 2:
        if qa.shape != qb.shape:
            raise ValueError("paired interval arrays must have equal shape")
        segments = list(zip(qa, qb))
    elif qa.ndim == 2 and qb.ndim == 1:
        segments = [(row, qb) for row in qa]
    elif qa.ndim == 1 and qb.ndim == 2:
        segments = [(qa, row) for row in qb]
    else:
        raise ValueError("interval endpoints must be (3,) or paired (N,3)")
    cells = set()
    for a, b in segments:
        if a.shape != (3,) or b.shape != (3,):
            raise ValueError("each interval endpoint must have 3 axes")
        cells.update(cells_crossed(a[None, :]))
        cells.update(cells_crossed(b[None, :]))
        delta = b - a
        ts = {0.0, 1.0}
        for axis in range(3):
            if delta[axis] == 0.0:
                continue
            lo = max(0.0, min(float(a[axis]), float(b[axis])))
            hi = min(64.0, max(float(a[axis]), float(b[axis])))
            for plane in range(int(np.ceil(lo)), int(np.floor(hi)) + 1):
                t = (plane - float(a[axis])) / float(delta[axis])
                if 0.0 < t < 1.0:
                    ts.add(float(t))
        ordered = []
        for t in sorted(ts):
            if not ordered or t - ordered[-1] > 1e-12:
                ordered.append(t)
        for t0, t1 in zip(ordered, ordered[1:]):
            if t1 <= t0:
                continue
            qm = a + (0.5 * (t0 + t1)) * delta
            cells.update(cells_crossed(qm[None, :]))
    verts = set()
    for c in cells:
        verts.update(cell_vertices(c))
    return sorted(cells), sorted(verts)


def nonzero_vertices(verts, weights):
    return [v for v, w in zip(verts, weights) if w > 0.0]


def boundary_info(cells):
    cells = {tuple(c) for c in cells}
    outer_wall = 0
    outside_adjacent = 0
    shared = set()
    neighbors = {}
    for c in sorted(cells):
        ns = []
        for axis in range(3):
            for step in (-1, 1):
                n = list(c)
                n[axis] += step
                n = tuple(n)
                if min(n) < 0 or max(n) >= 64:
                    outer_wall += 1
                    continue
                ns.append(n)
                if n in cells:
                    shared.add(tuple(sorted((c, n))))
                else:
                    outside_adjacent += 1
        neighbors[str(c)] = [list(n) for n in sorted(ns)]
    return {
        "cells": [list(c) for c in sorted(cells)],
        "cell_count": len(cells),
        "neighbors": neighbors,
        "shared_pairs": [list(p) for p in sorted(shared)],
        "shared_pair_count": len(shared),
        "outer_wall_faces": outer_wall,
        "outside_region_adjacent_faces": outside_adjacent,
        "total_boundary_faces": outer_wall + outside_adjacent,
        # Compatibility field retained with explicit legacy semantics:
        # it counts only faces on the whole-volume outer wall.
        "exterior_faces": outer_wall,
        "exterior_faces_semantics": (
            "legacy compatibility: table outer-wall faces only (neighbor outside "
            "0..63 volume); does not include in-volume faces adjacent to unaffected "
            "cells; use outer_wall_faces and outside_region_adjacent_faces"),
    }


def _curve_q(q, k, volume):
    q = np.asarray(q, np.float32)
    return scan(sample(q, d.UNITS, volume)["paper"], k)[:, 1].astype(float)


def _curve_p(p, k, volume):
    p = np.asarray(p, np.float32)
    return scan(sample(p, k, volume)["paper"], k)[:, 1].astype(float)


def _positive(steps, k):
    return k["lo"][0] + np.arange(14 * steps + 1, dtype="f") / (
        steps * 64 * k["inv_span"][0])


def _grid(p, k):
    return (p - k["lo"]) * k["inv_span"] * 64


def near_neutral(evidence):
    old, new, k = evidence["old"], evidence["new"], evidence["constants"]
    cells = evidence["cells"]
    changed = set(evidence["changed"])
    frozen = set(d.REGION)
    bases = np.array([c for c in cells if max(c) - min(c) <= 1], "f")
    offsets = np.array(list(product((.25, .5, .75), repeat=3)), "f")
    coords = (bases[:, None] + offsets).reshape(-1, 3)
    p = coords / (64 * k["inv_span"]) + k["lo"]
    before = [_curve_p(p, k, v) for v in (old, new)]
    after = [_curve_p(p + np.float32(.005), k, v) for v in (old, new)]
    deltas = [a - b for a, b in zip(after, before)]
    fail_old = deltas[0] < NEAR_STEP
    fail_new = deltas[1] < NEAR_STEP
    classes = {
        "introduced": fail_new & ~fail_old,
        "persistent": fail_new & fail_old,
        "resolved": fail_old & ~fail_new,
        "pass": ~fail_new & ~fail_old,
    }
    per_cell = {}
    points = []
    for idx in range(len(coords)):
        ci = idx // 27
        cell = tuple(int(v) for v in bases[ci])
        offset = offsets[idx % 27]
        cls = next(name for name, mask in classes.items() if mask[idx])
        if cls == "pass":
            continue
        q0 = coords[idx]
        q1 = q0 + np.float32(.005) * 64 * k["inv_span"]
        c0, v0, w0 = weights_at(q0)
        c1, v1, w1 = weights_at(q1)
        nz0, nz1 = nonzero_vertices(v0, w0), nonzero_vertices(v1, w1)
        active = sorted(set(nz0) | set(nz1))
        per_cell.setdefault(str(cell), {
            "cell": cell, "nominated": cell in d.CELLS,
            "introduced": 0, "persistent": 0, "resolved": 0,
            "active_vertices": list(cell_vertices(cell)),
            "changed_I": sorted(set(cell_vertices(cell)) & changed),
            "in_I_region": sorted(set(cell_vertices(cell)) & frozen),
            "min_delta": 0.0,
        })
        per_cell[str(cell)][cls] += 1
        per_cell[str(cell)]["min_delta"] = min(per_cell[str(cell)]["min_delta"],
                                               float(deltas[1][idx]))
        points.append({
            "id": f"near/{cell}/{tuple(float(x) for x in offset)}",
            "family": "near_neutral",
            "classification": cls,
            "cell": list(cell), "offset": [float(x) for x in offset],
            "direction": {"log_positive_delta": [0.005, 0.005, 0.005],
                          "q_delta": (np.float32(.005) * 64 * k["inv_span"]).astype(float).tolist()},
            "q_start": q0.astype(float).tolist(), "q_end": q1.astype(float).tolist(),
            "cell_start": list(c0), "cell_end": list(c1),
            "vertices_start": [list(v) for v in v0],
            "weights_start": [float(w) for w in w0],
            "vertices_end": [list(v) for v in v1],
            "weights_end": [float(w) for w in w1],
            "nonzero_start": [list(v) for v in nz0],
            "nonzero_end": [list(v) for v in nz1],
            "nonzero_vertices": [list(v) for v in active],
            "active_vertices": [list(v) for v in active],
            "delta_old": float(deltas[0][idx]),
            "delta_new": float(deltas[1][idx]),
            "threshold": NEAR_STEP,
            "active_in_I_frozen": sorted(set(active) & frozen),
            "active_changed_I": sorted(set(active) & changed),
            "boundary": boundary_info([cell]),
        })
    return {
        "bases": [list(map(int, b)) for b in bases],
        "counts": {name: int(mask.sum()) for name, mask in classes.items()},
        "per_cell": per_cell,
        "points": points,
    }


def index_profile(evidence):
    old, new, k = evidence["old"], evidence["new"], evidence["constants"]
    changed = set(evidence["changed"])
    frozen = set(d.REGION)
    q = np.repeat((np.arange(449, dtype="f") / 32)[:, None], 3, axis=1)
    yold, ynew = _curve_q(q, k, old), _curve_q(q, k, new)
    steps = []
    for i in range(len(q) - 1):
        if ynew[i + 1] - ynew[i] < INDEX_STEP:
            path_cells, path_verts = active_for_interval(q[i], q[i + 1])
            ca, va, wa = weights_at(q[i])
            cb, vb, wb = weights_at(q[i + 1])
            nz0, nz1 = nonzero_vertices(va, wa), nonzero_vertices(vb, wb)
            active = sorted(set(nz0) | set(nz1))
            steps.append({
                "id": f"index/step/{i}", "family": "index_step",
                "q_start": q[i].astype(float).tolist(),
                "q_end": q[i + 1].astype(float).tolist(),
                "direction": {"q_delta": [float(1 / 32)] * 3},
                "cells": [list(c) for c in path_cells],
                "path_cells": [list(c) for c in path_cells],
                "path_vertices": [list(v) for v in path_verts],
                "cell_start": list(ca), "cell_end": list(cb),
                "vertices_start": [list(v) for v in va],
                "weights_start": [float(w) for w in wa],
                "vertices_end": [list(v) for v in vb],
                "weights_end": [float(w) for w in wb],
                "nonzero_start": [list(v) for v in nz0],
                "nonzero_end": [list(v) for v in nz1],
                "nonzero_vertices": [list(v) for v in active],
                "active_vertices": [list(v) for v in active],
                "delta_old": float(yold[i + 1] - yold[i]),
                "delta_new": float(ynew[i + 1] - ynew[i]),
                "threshold": INDEX_STEP,
                "active_in_I_frozen": sorted(set(active) & frozen),
                "active_changed_I": sorted(set(active) & changed),
                "path_in_I_frozen": sorted(set(path_verts) & frozen),
                "boundary": boundary_info(path_cells),
            })
    falls = []
    peak = 0
    for i in range(1, len(q)):
        if ynew[i] > ynew[peak]:
            peak = i
        drop = ynew[peak] - ynew[i]
        if drop > INDEX_FALL:
            path_cells, path_verts = active_for_interval(q[peak], q[i])
            ca, va, wa = weights_at(q[peak])
            cb, vb, wb = weights_at(q[i])
            nz0, nz1 = nonzero_vertices(va, wa), nonzero_vertices(vb, wb)
            active = sorted(set(nz0) | set(nz1))
            item = {
                "id": f"index/fall/{float(q[peak, 0])}->{float(q[i, 0])}",
                "family": "index_fall",
                "peak_q": q[peak].astype(float).tolist(),
                "trough_q": q[i].astype(float).tolist(),
                "direction": {"q_delta": (q[i] - q[peak]).astype(float).tolist()},
                "cells": [list(c) for c in path_cells],
                "path_cells": [list(c) for c in path_cells],
                "path_vertices": [list(v) for v in path_verts],
                "cell_start": list(ca), "cell_end": list(cb),
                "vertices_start": [list(v) for v in va],
                "weights_start": [float(w) for w in wa],
                "vertices_end": [list(v) for v in vb],
                "weights_end": [float(w) for w in wb],
                "nonzero_start": [list(v) for v in nz0],
                "nonzero_end": [list(v) for v in nz1],
                "nonzero_vertices": [list(v) for v in active],
                "active_vertices": [list(v) for v in active],
                "fall_new": float(drop),
                "threshold": INDEX_FALL,
                "active_in_I_frozen": sorted(set(active) & frozen),
                "active_changed_I": sorted(set(active) & changed),
                "path_in_I_frozen": sorted(set(path_verts) & frozen),
                "boundary": boundary_info(path_cells),
            }
            # Keep the worst trough for each distinct peak.
            if not falls or falls[-1]["peak_q"] != item["peak_q"]:
                falls.append(item)
            elif drop > falls[-1]["fall_new"]:
                falls[-1] = item
    return {"failed_steps": steps, "failed_falls": falls,
            "old_stats": d.curve_stats(q, k, old), "new_stats": d.curve_stats(q, k, new)}


def offset_profiles(evidence):
    old, new, k = evidence["old"], evidence["new"], evidence["constants"]
    changed = set(evidence["changed"])
    frozen = set(d.REGION)
    out = {}
    for off in OFFSETS:
        for sign in (1, -1):
            p = _positive(16, k)[:, None] + np.array(off, "f") * sign
            q = _grid(p[(p >= k["lo"]).all(axis=1)], k)
            yold, ynew = _curve_q(q, k, old), _curve_q(q, k, new)
            bad_steps, bad_falls = [], []
            for i in range(len(q) - 1):
                if ynew[i + 1] - ynew[i] < OFFSET_STEP:
                    path_cells, path_verts = active_for_interval(q[i], q[i + 1])
                    ca, va, wa = weights_at(q[i])
                    cb, vb, wb = weights_at(q[i + 1])
                    nz0, nz1 = nonzero_vertices(va, wa), nonzero_vertices(vb, wb)
                    active = sorted(set(nz0) | set(nz1))
                    bad_steps.append({
                        "id": f"offset/{sign}{off}/step/{i}",
                        "family": "offset_step",
                        "q_start": q[i].astype(float).tolist(),
                        "q_end": q[i + 1].astype(float).tolist(),
                        "direction": {"offset": [sign * x for x in off],
                                      "q_delta": (q[i + 1] - q[i]).astype(float).tolist()},
                        "cells": [list(c) for c in path_cells],
                        "path_cells": [list(c) for c in path_cells],
                        "path_vertices": [list(v) for v in path_verts],
                        "cell_start": list(ca), "cell_end": list(cb),
                        "vertices_start": [list(v) for v in va],
                        "weights_start": [float(w) for w in wa],
                        "vertices_end": [list(v) for v in vb],
                        "weights_end": [float(w) for w in wb],
                        "nonzero_start": [list(v) for v in nz0],
                        "nonzero_end": [list(v) for v in nz1],
                        "nonzero_vertices": [list(v) for v in active],
                        "active_vertices": [list(v) for v in active],
                        "delta_old": float(yold[i + 1] - yold[i]),
                        "delta_new": float(ynew[i + 1] - ynew[i]),
                        "threshold": OFFSET_STEP,
                        "active_in_I_frozen": sorted(set(active) & frozen),
                        "active_changed_I": sorted(set(active) & changed),
                        "path_in_I_frozen": sorted(set(path_verts) & frozen),
                        "boundary": boundary_info(path_cells),
                    })
            peak = 0
            for i in range(1, len(q)):
                if ynew[i] > ynew[peak]:
                    peak = i
                drop = ynew[peak] - ynew[i]
                if drop > OFFSET_FALL:
                    path_cells, path_verts = active_for_interval(q[peak], q[i])
                    ca, va, wa = weights_at(q[peak])
                    cb, vb, wb = weights_at(q[i])
                    nz0, nz1 = nonzero_vertices(va, wa), nonzero_vertices(vb, wb)
                    active = sorted(set(nz0) | set(nz1))
                    item = {
                        "id": f"offset/{sign}{off}/fall/{float(q[peak, 0])}->{float(q[i, 0])}",
                        "family": "offset_fall",
                        "peak_q": q[peak].astype(float).tolist(),
                        "trough_q": q[i].astype(float).tolist(),
                        "direction": {"offset": [sign * x for x in off],
                                      "q_delta": (q[i] - q[peak]).astype(float).tolist()},
                        "cells": [list(c) for c in path_cells],
                        "path_cells": [list(c) for c in path_cells],
                        "path_vertices": [list(v) for v in path_verts],
                        "cell_start": list(ca), "cell_end": list(cb),
                        "vertices_start": [list(v) for v in va],
                        "weights_start": [float(w) for w in wa],
                        "vertices_end": [list(v) for v in vb],
                        "weights_end": [float(w) for w in wb],
                        "nonzero_start": [list(v) for v in nz0],
                        "nonzero_end": [list(v) for v in nz1],
                        "nonzero_vertices": [list(v) for v in active],
                        "active_vertices": [list(v) for v in active],
                        "fall_new": float(drop),
                        "threshold": OFFSET_FALL,
                        "active_in_I_frozen": sorted(set(active) & frozen),
                        "active_changed_I": sorted(set(active) & changed),
                        "path_in_I_frozen": sorted(set(path_verts) & frozen),
                        "boundary": boundary_info(path_cells),
                    }
                    if not bad_falls or bad_falls[-1]["peak_q"] != item["peak_q"]:
                        bad_falls.append(item)
                    elif drop > bad_falls[-1]["fall_new"]:
                        bad_falls[-1] = item
            if bad_steps or bad_falls:
                out[f"{sign} {off}"] = {"steps": bad_steps, "falls": bad_falls,
                                        "old_stats": d.curve_stats(q, k, old),
                                        "new_stats": d.curve_stats(q, k, new)}
    return out


def gray_steps(evidence):
    old, new, k = evidence["old"], evidence["new"], evidence["constants"]
    grids = evidence["grids"]
    changed = set(evidence["changed"])
    frozen = set(d.REGION)
    patch_rows, _ = d.patch_report(grids, k, old, new)
    patch_map = {(r["mode"], r["patch"]): r for r in patch_rows}
    out = {}
    for mode in ("r", "k", "l"):
        rows = [grids[(mode, f"gray_{i}")] for i in range(-8, -3)]
        # G3 gray steps use the prior.patch_report 36-point replay dY values.
        yold = [float(patch_map[(mode, f"gray_{i}")]["old_y"]) for i in range(-8, -3)]
        ynew = [float(patch_map[(mode, f"gray_{i}")]["new_y"]) for i in range(-8, -3)]
        for i in range(len(rows) - 1):
            if ynew[i + 1] - ynew[i] < GRAY_STEP:
                q_a = np.median(rows[i]["trace_q"], axis=0)
                q_b = np.median(rows[i + 1]["trace_q"], axis=0)
                cells = sorted(cells_crossed(rows[i]["trace_q"]) |
                               cells_crossed(rows[i + 1]["trace_q"]))
                path_verts = sorted({v for c in cells for v in cell_vertices(c)})
                active_set = set()
                for r in (rows[i], rows[i + 1]):
                    for qq in r["trace_q"]:
                        _, vv, ww = weights_at(qq)
                        active_set.update(nonzero_vertices(vv, ww))
                active = sorted(active_set)
                ca, va, wa = weights_at(q_a)
                cb, vb, wb = weights_at(q_b)
                nz0, nz1 = nonzero_vertices(va, wa), nonzero_vertices(vb, wb)
                label = f"gray/{mode}/{i - 8}->{i - 7}"
                out[label] = {
                    "id": label, "family": "gray_step", "mode": mode,
                    "blocks": [f"gray_{i - 8}", f"gray_{i - 7}"],
                    "n_points": [len(rows[i]["trace_q"]), len(rows[i + 1]["trace_q"])],
                    "median_q_start": q_a.astype(float).tolist(),
                    "median_q_end": q_b.astype(float).tolist(),
                    "direction": {"q_delta": (q_b - q_a).astype(float).tolist(),
                                  "note": "block medians over 36 samples per block"},
                    "cells": [list(c) for c in cells],
                    "path_cells": [list(c) for c in cells],
                    "path_vertices": [list(v) for v in path_verts],
                    "cell_start": list(ca), "cell_end": list(cb),
                    "vertices_start": [list(v) for v in va],
                    "weights_start": [float(w) for w in wa],
                    "vertices_end": [list(v) for v in vb],
                    "weights_end": [float(w) for w in wb],
                    "nonzero_start": [list(v) for v in nz0],
                    "nonzero_end": [list(v) for v in nz1],
                    "nonzero_vertices": [list(v) for v in active],
                    "active_vertices": [list(v) for v in active],
                    "delta_old": float(yold[i + 1] - yold[i]),
                    "delta_new": float(ynew[i + 1] - ynew[i]),
                    "threshold": GRAY_STEP,
                    "active_in_I_frozen": sorted(set(active) & frozen),
                    "active_changed_I": sorted(set(active) & changed),
                    "path_in_I_frozen": sorted(set(path_verts) & frozen),
                    "boundary": boundary_info(cells),
                    "value_source": "prior.patch_report 36-point replay dY (G3 values)",
                    "gradient_approx": True,
                    "gradient_note": "trace_q median gradient is an approximation for first-order precheck only",
                }
    return out


def equal_profile(evidence):
    old, new, k = evidence["old"], evidence["new"], evidence["constants"]
    q = _grid(_positive(32, k)[:, None], k)
    old_stats, new_stats = d.curve_stats(q, k, old), d.curve_stats(q, k, new)
    return {"old": old_stats, "new": new_stats,
            "passes": new_stats["min_step"] >= INDEX_STEP and new_stats["fall"] <= INDEX_FALL}


def scope_report():
    ev = load_evidence()
    near = near_neutral(ev)
    idx = index_profile(ev)
    off = offset_profiles(ev)
    gray = gray_steps(ev)
    eq = equal_profile(ev)
    failed_items = []
    for p in near["points"]:
        if p["classification"] in ("introduced", "persistent"):
            failed_items.append(p)
    failed_items.extend(idx["failed_steps"])
    failed_items.extend(idx["failed_falls"])
    for line in off.values():
        failed_items.extend(line["steps"])
        failed_items.extend(line["falls"])
    failed_items.extend(gray.values())
    all_cells = sorted({tuple(c) for item in failed_items
                        for c in item.get("cells", [item["cell_start"], item["cell_end"]])})
    all_vertices = sorted({tuple(v) for item in failed_items for v in item["active_vertices"]})
    return {
        "schema": "raw02j-scope-v1",
        "source": "RAW02I published old/new reconstruction; public H/I/grid/constants audited on entry",
        "identity_audit": ev["identity_audit"],
        "fall_mapping_note": (
            "failed_falls here are the legacy distinct-peak diagnostic pairs for the "
            "historical 349-row I residual; full precheck in raw02j_joint uses "
            "prefix-maximum checking of every violating sample"),
        "changed_vertices": [list(v) for v in ev["changed"]],
        "affected_cells_I": [list(c) for c in ev["cells"]],
        "near_neutral": near,
        "index": idx,
        "offset": off,
        "gray": gray,
        "equal": eq,
        "failure_items": failed_items,
        "failure_summary": {
            "count": len(failed_items),
            "near_neutral_introduced": near["counts"]["introduced"],
            "near_neutral_persistent": near["counts"]["persistent"],
            "near_neutral_resolved": near["counts"]["resolved"],
            "near_neutral_pass": near["counts"]["pass"],
            "index_failed_steps": len(idx["failed_steps"]),
            "index_failed_falls": len(idx["failed_falls"]),
            "offset_failed_lines": len(off),
            "offset_failed_steps": sum(len(v["steps"]) for v in off.values()),
            "offset_failed_falls": sum(len(v["falls"]) for v in off.values()),
            "gray_failed_steps": len(gray),
            "equal_profile_passes": eq["passes"],
            "active_cells": [list(c) for c in all_cells],
            "active_cells_count": len(all_cells),
            "active_vertices": [list(v) for v in all_vertices],
            "active_vertices_count": len(all_vertices),
            "active_max_index": max(max(v) for v in all_vertices) if all_vertices else None,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = scope_report()
    write_json_new(args.out, report)
    print(json.dumps(report["failure_summary"], indent=2))


if __name__ == "__main__":
    main()
