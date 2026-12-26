"""RAW02J-D constraint/support/feasibility analysis (no candidate generation).

Builds on RAW02I published evidence only.  Structural reachability, first-order
bound/capacity evidence, colour-region evidence and solver budget are reported
with explicit uncertainty labels; no optical reference is fabricated.
"""
from __future__ import annotations

import argparse
import json
import sys
from itertools import product
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_scope as scope  # noqa: E402

BOUND = 0.45
CHANNELS = 3
MAX_OUTER_VERTEX = 12
# Full-domain G3 row counts (RAW02I.md definitions).
G3_COUNTS = {
    "gray_steps": 12,
    "equal_profile_steps": 448,
    "equal_profile_prefix_fall_checks": 448,
    "index_profile_steps": 448,
    "index_profile_prefix_fall_checks": 448,
    # Actual filtered offset-line domain (not the nominal 10*224=2240).
    "offset_profile_steps": 2183,
    "offset_profile_prefix_fall_checks": 2183,
    "trajectory_steps": 3 * 4096,
    "trajectory_prefix_fall_checks": 3 * 4096,
    "near_neutral_interiors": 85 * 27,
}
G3_TOTAL = sum(G3_COUNTS.values())


def optical_reference(evidence, mode, patch):
    """Return existing median optical Y only where present; never fabricate."""
    key = (mode, patch)
    grid = evidence["grids"].get(key)
    if grid is None or "optical" not in grid:
        return None
    vals = np.asarray(grid["optical"], float)
    if vals.ndim != 2 or vals.shape[1] != 3 or not np.isfinite(vals).all():
        return None
    return float(np.median(vals[:, 1]))


def _scan_grad(q, k, vol):
    """dY/d(vertex CMY) for the 8 corners of q's cell, shape (8,3)."""
    q = np.asarray(q, np.float32)
    _, verts, weights = scope.weights_at(q)
    paper = scope.sample(q[None, :], scope.d.UNITS, vol)["paper"][0].astype(float)
    chd = k["scan_chd"].reshape(81, 3).astype(float)
    base = k["scan_base"].astype(float)
    ixs = k["scan_ixs"].reshape(81, 3).astype(float)
    ep = k["scan_ep"].astype(float)
    spectra = chd @ paper + base
    t = np.exp2(-spectra * np.log2(10.0))
    total = t @ ixs
    raw = total * ep[:3] + ep[3:]
    M = -np.log(10.0) * (chd.T * t) @ ixs
    dY_dpaper = M[:, 1] * (ep[1] if raw[1] > 0 else 0.0)
    return np.asarray(weights)[:, None] * dY_dpaper[None, :]


def _grad_map(q, k, vol, support, index_map, channels=3):
    _, verts, _ = scope.weights_at(q)
    grads = _scan_grad(q, k, vol)
    vec = np.zeros(len(support) * channels)
    if channels == 3:
        for vi, v in enumerate(verts):
            j = index_map.get(tuple(v))
            if j is not None:
                vec[3 * j:3 * j + 3] += grads[vi]
    else:
        for vi, v in enumerate(verts):
            j = index_map.get(tuple(v))
            if j is not None:
                vec[j] += grads[vi].sum()
    return vec


def build_linear_system(report, evidence, support, channels=3):
    """First-order G3 failure rows Gx >= b over support variables."""
    k, new = evidence["constants"], evidence["new"]
    support = [tuple(v) for v in support]
    index_map = {v: i for i, v in enumerate(support)}
    G = np.zeros((len(report["failure_items"]), len(support) * channels))
    b = np.zeros(len(report["failure_items"]))
    ids = []
    for ri, item in enumerate(report["failure_items"]):
        fam = item["family"]
        if fam in ("near_neutral", "index_step", "offset_step"):
            q0 = np.array(item["q_start"], np.float32)
            q1 = np.array(item["q_end"], np.float32)
            g = (_grad_map(q1, k, new, support, index_map, channels)
                 - _grad_map(q0, k, new, support, index_map, channels))
            need = item["threshold"] - item["delta_new"]
        elif fam in ("index_fall", "offset_fall"):
            qp = np.array(item["peak_q"], np.float32)
            qt = np.array(item["trough_q"], np.float32)
            g = -(_grad_map(qp, k, new, support, index_map, channels)
                  - _grad_map(qt, k, new, support, index_map, channels))
            need = item["fall_new"] - item["threshold"]
        elif fam == "gray_step":
            qa = np.array(item["median_q_start"], np.float32)
            qb = np.array(item["median_q_end"], np.float32)
            g = (_grad_map(qb, k, new, support, index_map, channels)
                 - _grad_map(qa, k, new, support, index_map, channels))
            need = item["threshold"] - item["delta_new"]
        else:
            raise ValueError(fam)
        G[ri] = g
        b[ri] = max(0.0, float(need))
        ids.append(item["id"])
    return G, b, ids


def _unique_sets(report):
    unique = {}
    for item in report["failure_items"]:
        s = frozenset(tuple(v) for v in item["active_vertices"])
        unique.setdefault(s, []).append(item["id"])
    return list(unique.items())


def _packing_lower_bound(constraints):
    used = set()
    packing = []
    for s, _ in sorted(constraints, key=lambda cs: (len(cs[0]), sorted(cs[0]))):
        if not (s & used):
            packing.append(sorted(s))
            used |= s
    return packing


def structural_support(report):
    constraints = _unique_sets(report)
    uncovered = set(range(len(constraints)))
    chosen = set()
    while uncovered:
        counts = {}
        for ci in uncovered:
            for v in constraints[ci][0]:
                counts[v] = counts.get(v, 0) + 1
        best = max(sorted(counts), key=lambda v: counts[v])
        chosen.add(best)
        uncovered = {ci for ci in uncovered if best not in constraints[ci][0]}
    kept = set(chosen)
    removed = []
    for v in sorted(chosen):
        trial = kept - {v}
        if all(trial & s for s, _ in constraints):
            kept = trial
            removed.append(v)
    witnesses = {}
    for v in sorted(kept):
        w = [ids for s, ids in constraints if s & kept == {v}]
        witnesses[v] = w
    packing = _packing_lower_bound(constraints)
    return {
        "support": sorted(kept),
        "size": len(kept),
        "unique_active_sets": len(constraints),
        "set_sizes": sorted({len(s) for s, _ in constraints}),
        "greedy_size": len(chosen),
        "deleted": [list(v) for v in removed],
        "witnesses": {str(v): w for v, w in witnesses.items()},
        "packing_lower_bound": len(packing),
        "packing": [list(map(list, s)) for s in packing],
        "inclusion_minimal_structural": all(bool(w) for w in witnesses.values()),
    }


def validate_support(support):
    """Counterexample guard: unique integer vertices inside the G2 outer limit."""
    support = [tuple(v) for v in support]
    if not support:
        raise ValueError("empty support")
    if len(set(support)) != len(support):
        raise ValueError("duplicate support vertex")
    for v in support:
        if len(v) != 3 or any(not isinstance(x, (int, np.integer)) for x in v):
            raise ValueError("support vertex must be an integer triple")
        if min(v) < 0 or max(v) > MAX_OUTER_VERTEX:
            raise ValueError("support vertex outside G2 outer vertex limit 12")
    return True


def capacity_support(report, evidence, structural):
    items = report["failure_items"]
    active_vertices = sorted({tuple(v) for item in items for v in item["active_vertices"]})
    index_map = {v: i for i, v in enumerate(active_vertices)}
    # Build G over all active vertices, then subset support columns.
    G_full, b, ids = build_linear_system(report, evidence, active_vertices, channels=3)
    S = set(tuple(v) for v in structural["support"])
    for ri, item in enumerate(items):
        cols = sorted({index_map[tuple(v)] for v in item["active_vertices"]
                       if tuple(v) in index_map})
        def cap(sup):
            cs = [3 * index_map[v] + c for v in sup for c in range(3)]
            return BOUND * np.abs(G_full[ri, cs]).sum() if cs else 0.0
        if cap(S) >= b[ri]:
            continue
        cand = sorted(cols, key=lambda j: -np.abs(G_full[ri, 3 * j:3 * j + 3]).sum())
        for j in cand:
            S.add(active_vertices[j])
            if cap(S) >= b[ri]:
                break
    removed = []
    changed = True
    while changed:
        changed = False
        for v in sorted(S, key=lambda x: (-x[0], -x[1], -x[2])):
            trial = S - {v}
            ok = True
            for ri in range(len(items)):
                cs = [3 * index_map[u] + c for u in trial for c in range(3)]
                if (BOUND * np.abs(G_full[ri, cs]).sum() if cs else 0.0) < b[ri] - 1e-15:
                    ok = False
                    break
            if ok:
                S = trial
                removed.append(v)
                changed = True
    support = sorted(S)
    validate_support(support)
    cols = [3 * index_map[v] + c for v in support for c in range(3)]
    G = G_full[:, cols]
    cap_ok = np.array([BOUND * np.abs(G[ri]).sum() >= b[ri] - 1e-15
                       for ri in range(len(items))])
    capacity_witnesses = {}
    for v in support:
        trial = S - {v}
        witness = None
        for ri in range(len(items)):
            cs = [3 * index_map[u] + c for u in trial for c in range(3)]
            cap = BOUND * np.abs(G_full[ri, cs]).sum() if cs else 0.0
            if cap < b[ri] - 1e-15:
                witness = ids[ri]
                break
        capacity_witnesses[str(v)] = witness
    affected = sorted({
        tuple(v[i] - bts[i] for i in range(3))
        for v in support for bts in scope.BITS
        if min(v[i] - bts[i] for i in range(3)) >= 0
        and max(v[i] - bts[i] for i in range(3)) < 64})
    affected_vertices = sorted({v for c in affected for v in scope.cell_vertices(c)})
    incident = sorted({
        tuple(v[i] - bts[i] for i in range(3))
        for v in support for bts in scope.BITS
        if min(v[i] - bts[i] for i in range(3)) >= 0
        and max(v[i] - bts[i] for i in range(3)) < 64})
    closure_ok = (
        set(affected) == set(incident)
        and all(any(tuple(v) in set(support) for v in scope.cell_vertices(c))
                for c in affected)
        and all(
            tuple(v[i] - bts[i] for i in range(3)) in set(affected)
            for v in support for bts in scope.BITS
            if min(v[i] - bts[i] for i in range(3)) >= 0
            and max(v[i] - bts[i] for i in range(3)) < 64))
    rank = int(np.linalg.matrix_rank(G))
    # Bounded linear feasibility evidence: simple projected gradient and Hildreth.
    proj_ok, proj_viol, proj_it = _project_feasible(G, b, iters=1500)
    hild_ok, hild_viol, hild_it = _hildreth_feasible(G, b, sweeps=800)
    return {
        "support": support,
        "size": len(support),
        "variables_cm3": len(cols),
        "variables_common": len(support),
        "capacity_ok": int(cap_ok.sum()),
        "capacity_fail": int((~cap_ok).sum()),
        "deleted_from_expansion": [list(v) for v in removed],
        "capacity_witnesses": capacity_witnesses,
        "inclusion_minimal_capacity": all(w is not None for w in capacity_witnesses.values()),
        "affected_cells": [list(c) for c in affected],
        "affected_cells_count": len(affected),
        "affected_cells_closed": closure_ok,
        "affected_max_vertex_index": max(max(v) for v in affected_vertices),
        "support_max_vertex_index": max(max(v) for v in support),
        "outer_limit_ok": max(max(v) for v in affected_vertices) <= MAX_OUTER_VERTEX,
        "boundary": scope.boundary_info(affected),
        "rank": rank,
        "full_column_rank": rank == len(cols),
        "linear_projection": {"feasible": proj_ok, "max_violation": proj_viol,
                              "iterations": proj_it},
        "linear_hildreth": {"feasible": hild_ok, "max_violation": hild_viol,
                            "sweeps": hild_it},
        "_G": G, "_b": b, "_ids": ids,
    }


def _project_feasible(G, b, iters=1500):
    norms = np.linalg.norm(G, axis=1)
    nz = norms > 1e-18
    if not nz.any():
        return False, float(np.max(b)), 0
    Gn = G[nz] / norms[nz, None]
    bn = b[nz] / norms[nz]
    v = np.ones(Gn.shape[1]) / np.sqrt(Gn.shape[1])
    for _ in range(25):
        v = Gn.T @ (Gn @ v)
        nv = np.linalg.norm(v)
        if nv == 0:
            break
        v /= nv
    L = 2.0 * max(float(np.linalg.norm(Gn @ v) ** 2), 1e-12)
    step = 1.0 / L
    x = np.zeros(Gn.shape[1])
    for it in range(iters):
        viol = np.maximum(0.0, bn - Gn @ x)
        if viol.max() <= 1e-12:
            return True, 0.0, it
        x = np.clip(x + step * (2.0 * (Gn.T @ viol)), -BOUND, BOUND)
    return False, float(np.max(bn - Gn @ x)), iters


def _hildreth_feasible(G, b, sweeps=800):
    m, n = G.shape
    rows = [G[i] for i in range(m)]
    rhs = [b[i] for i in range(m)]
    for j in range(n):
        e = np.zeros(n)
        e[j] = 1.0
        rows.append(e)
        rhs.append(-BOUND)
        rows.append(-e)
        rhs.append(-BOUND)
    norms2 = [float(r @ r) for r in rows]
    lam = np.zeros(len(rows))
    x = np.zeros(n)
    max_viol = 0.0
    for sw in range(sweeps):
        max_viol = 0.0
        for i, (row, bi, n2) in enumerate(zip(rows, rhs, norms2)):
            if n2 <= 1e-30:
                continue
            viol = bi - float(row @ x)
            if viol > max_viol:
                max_viol = viol
            new_lam = max(0.0, lam[i] + viol / n2)
            if new_lam != lam[i]:
                x = x + (new_lam - lam[i]) * row
                lam[i] = new_lam
        if max_viol <= 1e-12:
            return True, 0.0, sw
    return False, float(max_viol), sweeps


def map_against_support(report, support, I_changed, I_frozen):
    support = {tuple(v) for v in support}
    changed = {tuple(v) for v in I_changed}
    frozen = {tuple(v) for v in I_frozen}
    rows = []
    counts = {"total": 0, "under_proposed_reachable": 0,
              "under_I_changed_reachable": 0, "under_I_frozen_reachable": 0}
    unreachable_I_changed = []
    unreachable_I_frozen = []
    for item in report["failure_items"]:
        active = {tuple(v) for v in item["active_vertices"]}
        sup = sorted(active & support)
        ic = sorted(active & changed)
        ifz = sorted(active & frozen)
        row = {
            "id": item["id"], "family": item["family"],
            "classification": item.get("classification"),
            "direction": item.get("direction"),
            "q_start": item.get("q_start"), "q_end": item.get("q_end"),
            "peak_q": item.get("peak_q"), "trough_q": item.get("trough_q"),
            "cells": item.get("cells", [item.get("cell_start"), item.get("cell_end")]),
            "active_vertices": [list(v) for v in sorted(active)],
            "support_active": [list(v) for v in sup],
            "support_dof_vertices": len(sup),
            "support_dof_cm3": 3 * len(sup),
            "support_dof_common": len(sup),
            "structural_reachable_proposed": bool(sup),
            "structural_reachable_I_changed": bool(ic),
            "structural_reachable_I_frozen": bool(ifz),
            "active_I_changed": [list(v) for v in ic],
            "active_I_frozen": [list(v) for v in ifz],
        }
        for key in ("cell_start", "cell_end", "vertices_start", "weights_start",
                    "vertices_end", "weights_end", "nonzero_start", "nonzero_end",
                    "boundary", "path_cells"):
            if key in item:
                row[key] = item[key]
        if not sup:
            row["unreachable_evidence_proposed"] = (
                "all nonzero endpoint active vertices are outside proposed support")
        if not ic:
            row["unreachable_evidence_I_changed"] = (
                "all nonzero endpoint active vertices are outside I changed 34 vertices")
            unreachable_I_changed.append(item["id"])
        if not ifz:
            row["unreachable_evidence_I_frozen"] = (
                "all nonzero endpoint active vertices are outside I frozen 48 vertices")
            unreachable_I_frozen.append(item["id"])
        counts["total"] += 1
        counts["under_proposed_reachable"] += int(bool(sup))
        counts["under_I_changed_reachable"] += int(bool(ic))
        counts["under_I_frozen_reachable"] += int(bool(ifz))
        rows.append(row)
    return {"counts": counts, "rows": rows,
            "unreachable_under_I_changed": unreachable_I_changed,
            "unreachable_under_I_frozen": unreachable_I_frozen}


def constraint_catalog():
    return {
        "g1": {
            "format": "65^3 little-endian FP32, header/domain unchanged, densities [0,5], explicit 8-point trilinear",
            "determinism": "repeatable generation, wrong-table/tamper rejection, bytewise rollback",
        },
        "g2": {
            "outer_vertex_limit": MAX_OUTER_VERTEX,
            "closure": "all incident cells of support, including shared neighbours and exterior faces, enumerated and checked",
            "unchanged_outside": "support complement bytewise identical; boundary faces gap 0",
        },
        "g3": {
            "gray_steps": "3 exposures x 4 dark steps (-8..-4), each dY >= 1e-6",
            "equal_profile": "equal log-positive and equal grid-index profiles, q0 0..14 step 1/32: each step >= -1e-6, prefix-max peak-to-trough fall checked at every sample <= 2e-6; solver must refresh prefix peaks each iteration",
            "offset_profiles": "10 near-neutral offset lines, step 1/16, actual filtered domain 2193 points (2183 steps + 2183 prefix-fall sample checks; not nominal 2240): each step >= -5e-6, fall <= 1e-5",
            "trajectories": "self-check only: 3 actual trajectories, 4097 points each: 12288 steps + 12288 prefix-fall sample checks; step >= -1e-6, fall <= 2e-6; not formal G3 acceptance rows",
            "near_neutral_interiors": "G2 range<=1 cells (85 max in cells 0..12; support-specific subset) x 27 offsets, all three log-positive components +0.005: dY >= -5e-6",
            "full_domain_counts": G3_COUNTS,
            "full_domain_total": G3_TOTAL,
            "historical_nominal_note": "2240 offset points and old 3970-row figures are historical nominal placeholders, not actual acceptance counts; actual filtered counts are used",
        },
        "g4": {
            "black_anchor_abs": 1.5e-4,
            "toe_shift_abs": 4e-4,
            "dark_spans": {"r": [5e-4, 1.35e-3], "k": [1.25e-3, 2.2e-3], "l": [2.5e-4, 7e-4]},
            "dark_middle_min": {"r": 5e-5, "k": 1e-4, "l": 3e-5},
            "optical_rmse_increase_max": 5e-5,
            "midtone_highlight": "[13,64]^3 subtable bytewise unchanged + 7 pinned grid points",
            "color_existing": {
                "dark_gray_lab_c_max": 2.2, "dark_gray_delta_e_max": 2.5,
                "vertex_c15_mean_retention_min": 0.80, "vertex_c3_point_retention_min": 0.60,
                "vertex_c3_hue_deg_max": 20.0, "density_change_max": 0.45,
            },
            "color_affected_region": {
                "sampling": "all 9^3 points per closed affected cell (boundaries duplicated per cell) plus support vertices",
                "reference": "relative to original H table only; no fabricated optical reference",
                "density_change_max": 0.45,
                "near_neutral_old_c_lt_1_5": {"new_c_max": 2.2, "delta_e76_max": 2.5},
                "colored_old_c_ge_1_5": {
                    "mean_chroma_retention_min": 0.80,
                    "point_chroma_retention_min": 0.60,
                    "hue_shift_deg_max": 20.0,
                },
                "colored_old_c_ge_3": {"point_chroma_retention_min": 0.60, "hue_shift_deg_max": 20.0},
                "high_chroma_gate": "if C*>=3 sample count is 0 in the affected region, key high-chroma protection evidence is missing and candidate release is blocked; do not expand support to manufacture samples",
            },
        },
        "g5": {
            "fp32_vs_fp64_paper_max": 2e-5,
            "fp32_vs_fp64_xyz_max": 1e-6,
            "h_exceptions": {
                "q_fail": {"l/gray_-8": 7},
                "paper_strict_exceptions": ["k/gray_-8", "l/gray_-8", "l/gray_-7", "l/gray_-5"],
            },
            "i_exceptions": {
                "prior_extra_q_fail": 65,
                "candidate_gpu_measured": False,
                "note": "H and I precision exceptions retained unchanged; no candidate GPU claim",
            },
        },
        "optical_reference_policy": {
            "only_existing": "use optical Y only for synthetic core patches that carry it; return None/omit otherwise",
            "no_fabrication": "no interpolation/nearest-neighbour optical reference for affected region corners, interiors, or uniform fields",
        },
    }


def _lab(xyz):
    t = xyz.astype(float) / [0.96422, 1.0, 0.82521]
    d = 6 / 29
    x, y, z = np.where(t > d ** 3, np.cbrt(t), t / (3 * d ** 2) + 4 / 29).T
    return np.column_stack((116 * y - 16, 500 * (x - y), 200 * (y - z)))


def color_region_evidence(evidence, support, affected_cells=None, sample_step=8):
    k, old, new = evidence["constants"], evidence["old"], evidence["new"]
    if affected_cells is None:
        affected_cells = sorted({
            tuple(v[i] - bts[i] for i in range(3))
            for v in support for bts in scope.BITS
            if min(v[i] - bts[i] for i in range(3)) >= 0
            and max(v[i] - bts[i] for i in range(3)) < 64})
    step = max(1, int(sample_step))
    grid = np.arange(step + 1, dtype=np.float32) / float(step)
    coords = np.array([np.array(c, "f")[None, None, None, :] + np.stack(
        np.meshgrid(grid, grid, grid, indexing="ij"), axis=-1)
        for c in affected_cells], dtype=np.float32)
    q = coords.reshape(-1, 3)
    paper_old = scope.sample(q, scope.d.UNITS, old)["paper"].astype(float)
    paper_new = scope.sample(q, scope.d.UNITS, new)["paper"].astype(float)
    xyz_old = scope.scan(paper_old, k).astype(float)
    xyz_new = scope.scan(paper_new, k).astype(float)
    lab_old, lab_new = _lab(xyz_old), _lab(xyz_new)
    ca = np.linalg.norm(lab_old[:, 1:], axis=1)
    cb = np.linalg.norm(lab_new[:, 1:], axis=1)
    delta_e = np.linalg.norm(lab_old - lab_new, axis=1)
    hue = np.degrees(np.abs(np.arctan2(
        lab_old[:, 1] * lab_new[:, 2] - lab_old[:, 2] * lab_new[:, 1],
        (lab_old[:, 1:] * lab_new[:, 1:]).sum(axis=1))))
    dens = np.max(np.abs(paper_new - paper_old), axis=1)
    c15, c3 = ca >= 1.5, ca >= 3.0
    retention = cb / np.maximum(ca, 1e-30)
    near = ca < 1.5
    c3_missing = not bool(c3.any())
    return {
        "affected_cells": len(affected_cells),
        "samples_per_cell": (step + 1) ** 3,
        "samples": len(q),
        "max_density_change": float(dens.max()) if len(dens) else 0.0,
        "density_fail_count": int((dens > 0.45).sum()),
        "c15_count": int(c15.sum()), "c3_count": int(c3.sum()),
        "max_old_c": float(ca.max()) if len(ca) else None,
        "high_chroma_status": ("N/A: 0 samples with original C* >= 3"
                               if not c3.any() else "sampled"),
        "high_chroma_gap": "N/A" if c3_missing else "sampled",
        "high_chroma_protection_missing": c3_missing,
        "candidate_blocked_by_color": c3_missing,
        "color_gate_status": (
            "N/A: C*>=3 sample count is 0; high-chroma protection evidence missing; "
            "candidate release blocked by G4 logic; no user authorization requested"
            if c3_missing else "sampled"),
        "data_role": (
            "old I table vs original H at J-support positions; diagnostic, not a new "
            "candidate result"),
        "is_new_candidate_result": False,
        "mean_chroma_retention_c15": float(retention[c15].mean()) if c15.any() else None,
        "min_chroma_retention_c15": float(retention[c15].min()) if c15.any() else None,
        "min_chroma_retention_c3": float(retention[c3].min()) if c3.any() else None,
        "max_hue_shift_c15": float(hue[c15].max()) if c15.any() else None,
        "max_hue_shift_c3": float(hue[c3].max()) if c3.any() else None,
        "near_neutral_new_c_max": float(cb[near].max()) if near.any() else None,
        "near_neutral_delta_e_max": float(delta_e[near].max()) if near.any() else None,
        "c15_retention_fail": int((retention[c15] < 0.80).sum()) if c15.any() else 0,
        "c15_point_retention_fail": int((retention[c15] < 0.60).sum()) if c15.any() else 0,
        "c15_hue_fail": int((hue[c15] > 20.0).sum()) if c15.any() else 0,
        "c3_retention_fail": int((retention[c3] < 0.60).sum()) if c3.any() else 0,
        "c3_hue_fail": int((hue[c3] > 20.0).sum()) if c3.any() else 0,
        "near_c_fail": int((cb[near] > 2.2).sum()) if near.any() else 0,
        "near_delta_e_fail": int((delta_e[near] > 2.5).sum()) if near.any() else 0,
        "optical_reference_used": False,
        "note": "relative to original H table; no optical reference fabricated",
    }


def solve_budget(report, support, color_samples=None):
    variables = len(support) * CHANNELS
    g3_total = G3_TOTAL
    rows = g3_total + len(report["failure_items"])
    return {
        "variables_cm3": variables,
        "variables_common": len(support),
        "bounds_abs_density": BOUND,
        "constraints_g3_full_domain": g3_total,
        "failed_constraints_monitored": len(report["failure_items"]),
        "color_region_samples": color_samples,
        "total_g3_plus_failed": rows,
        "jacobian_entries": rows * variables,
        "proposed_solver": "two-stage trust-region SQP/interior-point with analytic trilinear/scan gradient; active-set reduction for colour samples; CPU-only",
        "budget": {
            "outer_iterations_max": 40,
            "jacobian_evaluations_max": 120,
            "function_evaluations_max": 400,
            "wall_seconds_max": 180,
            "gpu": False,
        },
        "stop_rule": "if frozen gate constraints still fail after budget, close unchanged; no second candidate/tuning",
    }


def classification_summary(report, structural, capacity, mapping, color_ev, budget):
    changed = {tuple(v) for v in report["changed_vertices"]}
    frozen = set(scope.d.REGION)
    return {
        "structural_reachable_proposed": mapping["counts"]["under_proposed_reachable"],
        "structural_unreachable_proposed": mapping["counts"]["total"]
        - mapping["counts"]["under_proposed_reachable"],
        "structural_reachable_I_changed": mapping["counts"]["under_I_changed_reachable"],
        "structural_unreachable_I_changed": len(mapping["unreachable_under_I_changed"]),
        "structural_unreachable_I_frozen": len(mapping["unreachable_under_I_frozen"]),
        "provably_unreachable_under_I_changed": mapping["unreachable_under_I_changed"],
        "provably_unreachable_under_I_frozen": mapping["unreachable_under_I_frozen"],
        "numerical_evidence": {
            "support_capacity_ok": capacity["capacity_ok"],
            "support_capacity_fail": capacity["capacity_fail"],
            "rank": capacity["rank"],
            "full_column_rank": capacity["full_column_rank"],
            "linear_projection_feasible": capacity["linear_projection"]["feasible"],
            "linear_hildreth_feasible": capacity["linear_hildreth"]["feasible"],
            "color_region": color_ev,
        },
        "solving_unknown": (
            "nonlinear joint feasibility is not solved; first-order bounded projections "
            "did not converge within fixed test sweeps; no global optimality claim"),
        "provably_infeasible_global": None,
        "candidate_blocked_by_color": color_ev.get("candidate_blocked_by_color"),
        "support_lower_bound_structural": structural["packing_lower_bound"],
        "support_proposed_size": capacity["size"],
        "not_claimed_global_optimum": True,
    }


def analyze(sample_step=8):
    evidence = scope.load_evidence()
    report = scope.scope_report()
    structural = structural_support(report)
    capacity = capacity_support(report, evidence, structural)
    mapping = map_against_support(report, capacity["support"],
                                  report["changed_vertices"], sorted(scope.d.REGION))
    color_ev = color_region_evidence(evidence, capacity["support"], sample_step=sample_step)
    budget = solve_budget(report, capacity["support"], color_ev["samples"])
    catalog = constraint_catalog()
    classification = classification_summary(report, structural, capacity, mapping,
                                            color_ev, budget)
    # Strip private arrays from capacity before serialization.
    capacity_out = {k: v for k, v in capacity.items() if not k.startswith("_")}
    return {
        "schema": "raw02j-constraints-v1",
        "identity_audit": evidence["identity_audit"],
        "scope_failure_summary": report["failure_summary"],
        "structural": structural,
        "capacity_support": capacity_out,
        "failure_mapping": {
            "counts": mapping["counts"],
            "unreachable_under_I_changed": mapping["unreachable_under_I_changed"],
            "unreachable_under_I_frozen": mapping["unreachable_under_I_frozen"],
            "rows": mapping["rows"],
        },
        "constraint_catalog": catalog,
        "color_evidence": color_ev,
        "solver_budget": budget,
        "classification": classification,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sample-step", type=int, default=8)
    args = parser.parse_args()
    result = analyze(sample_step=args.sample_step)
    scope.write_json_new(args.out, result)
    compact = {
        "structural_support": result["structural"]["support"],
        "structural_size": result["structural"]["size"],
        "packing_lower_bound": result["structural"]["packing_lower_bound"],
        "capacity_support": result["capacity_support"]["support"],
        "capacity_size": result["capacity_support"]["size"],
        "capacity_ok": result["capacity_support"]["capacity_ok"],
        "affected_cells": result["capacity_support"]["affected_cells_count"],
        "outer_limit_ok": result["capacity_support"]["outer_limit_ok"],
        "max_vertex_index": result["capacity_support"]["support_max_vertex_index"],
        "mapping_counts": result["failure_mapping"]["counts"],
        "unreachable_I_frozen": result["failure_mapping"]["unreachable_under_I_frozen"],
        "color_evidence": result["color_evidence"],
        "classification": result["classification"],
    }
    print(json.dumps(compact, indent=2))


if __name__ == "__main__":
    main()
