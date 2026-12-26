"""RAW02J-D original-table full-domain joint precheck (no candidate generation).

Starts from the product original H table and treats RAW02I as an old counterexample.
Reports original-table failures (including those I recovered), expanded near-neutral
neighbour cells, all 10 offset lines, peak-to-trough falls, actual trajectories,
neighbour-cell interfaces, and separates exact table feasibility from bounded linear
relaxation.  It also reports the hypothetical I-incremental hitting set separately from
the original-table support set.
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
import raw02j_constraints as cons  # noqa: E402
import raw02j_scope as scope  # noqa: E402

MAX_OUTER_VERTEX = 12
BOUND = 0.45
TRAJ_STEP = -1e-6
TRAJ_FALL = 2e-6
G2_NEAR_CELLS = 85  # range<=1 cells with cell indices 0..12 inclusive


def _batch_grads(q, k, vol):
    """Return vertices (N,8,3), weights (N,8), dY/dvertex (N,8,3)."""
    q = np.asarray(q, np.float32).reshape(-1, 3)
    qc = np.clip(q, 0, 64)
    cell = np.minimum(qc.astype(int), 63)
    frac = qc - cell
    weights = np.stack([
        np.prod(np.where(bits, frac, 1 - frac), axis=1) for bits in scope.BITS], axis=1)
    verts = np.stack([cell + np.array(bits, int) for bits in scope.BITS], axis=1)
    paper = scope.sample(q, scope.d.UNITS, vol)["paper"].astype(float)
    chd = k["scan_chd"].reshape(81, 3).astype(float)
    base = k["scan_base"].astype(float)
    ixs = k["scan_ixs"].reshape(81, 3).astype(float)
    ep = k["scan_ep"].astype(float)
    spectra = paper @ chd.T + base
    t = np.exp2(-spectra * np.log2(10.0))
    total = t @ ixs
    raw = total * ep[:3] + ep[3:]
    M = -np.log(10.0) * np.einsum("jm,nj,jc->nmc", chd, t, ixs)
    dY = M[:, :, 1] * ep[1] * (raw[:, 1] > 0)[:, None]
    return verts, weights, weights[:, :, None] * dY[:, None, :]


def _endpoint(q):
    cell, verts, weights = scope.weights_at(q)
    nz = scope.nonzero_vertices(verts, weights)
    return cell, verts, weights, nz


def _make_item(item_id, family, kind, q_a, q_b, value, threshold, extra=None):
    ca, va, wa, nza = _endpoint(q_a)
    cb, vb, wb, nzb = _endpoint(q_b)
    path_cells, path_verts = scope.active_for_interval(q_a, q_b)
    active = sorted(set(nza) | set(nzb))
    item = {
        "id": item_id, "family": family, "kind": kind,
        "q_start": np.asarray(q_a, float).tolist(),
        "q_end": np.asarray(q_b, float).tolist(),
        "direction": {"q_delta": (np.asarray(q_b, float) - np.asarray(q_a, float)).tolist()},
        "cell_start": list(ca), "cell_end": list(cb),
        "cells": [list(c) for c in path_cells],
        "path_cells": [list(c) for c in path_cells],
        "path_vertices": [list(v) for v in path_verts],
        "vertices_start": [list(v) for v in va],
        "weights_start": [float(w) for w in wa],
        "vertices_end": [list(v) for v in vb],
        "weights_end": [float(w) for w in wb],
        "nonzero_start": [list(v) for v in nza],
        "nonzero_end": [list(v) for v in nzb],
        "active_vertices": [list(v) for v in active],
        "value": float(value), "threshold": float(threshold),
        "boundary": scope.boundary_info(path_cells),
    }
    if extra:
        item.update(extra)
    return item


def curve_specs(evidence):
    k = evidence["constants"]
    rows, trajectory = scope.d.patch_report(
        evidence["grids"], k, evidence["old"], evidence["old"])
    specs = []
    q_equal = scope._grid(scope._positive(32, k)[:, None], k)
    q_index = np.repeat((np.arange(449, dtype="f") / 32)[:, None], 3, axis=1)
    specs.append({"name": "equal", "kind": "profile", "q": q_equal,
                  "step_threshold": -1e-6, "fall_threshold": 2e-6})
    specs.append({"name": "index", "kind": "profile", "q": q_index,
                  "step_threshold": -1e-6, "fall_threshold": 2e-6})
    for off in scope.OFFSETS:
        for sign in (1, -1):
            p = scope._positive(16, k)[:, None] + np.array(off, "f") * sign
            q = scope._grid(p[(p >= k["lo"]).all(axis=1)], k)
            specs.append({"name": f"offset/{sign}{off}", "kind": "offset", "q": q,
                          "step_threshold": -5e-6, "fall_threshold": 1e-5})
    for name, q in scope.d.paths(trajectory, k, 4, 1024):
        if name in ("index", "equal"):
            continue
        specs.append({"name": f"traj/{name}", "kind": "trajectory", "q": q,
                      "step_threshold": TRAJ_STEP, "fall_threshold": TRAJ_FALL})
    return specs, rows, trajectory


def evaluate_curves(evidence):
    specs, _, _ = curve_specs(evidence)
    k = evidence["constants"]
    out = {}
    for spec in specs:
        q = spec["q"]
        entry = {}
        for tag in ("old", "new"):
            y = scope._curve_q(q, k, evidence[tag])
            drop = np.maximum.accumulate(y) - y
            ti = int(np.argmax(drop))
            pi = int(np.argmax(y[:ti + 1]))
            step = np.diff(y)
            si = int(np.argmin(step))
            failed = np.flatnonzero(step < spec["step_threshold"])
            entry[tag] = {
                "n": len(q),
                "fall": float(drop[ti]),
                "peak_q": q[pi].astype(float).tolist(),
                "trough_q": q[ti].astype(float).tolist(),
                "min_step": float(step[si]),
                "min_step_q": [q[si].astype(float).tolist(),
                               q[si + 1].astype(float).tolist()],
                "failed_steps": int(len(failed)),
                "fail_step_range": ([float(q[failed[0], 0]), float(q[failed[-1] + 1, 0])]
                                    if len(failed) else None),
                "step_fail": bool(len(failed)),
                "fall_fail": bool(drop[ti] > spec["fall_threshold"]),
                "step_threshold": spec["step_threshold"],
                "fall_threshold": spec["fall_threshold"],
            }
        out[spec["name"]] = entry
    return out, specs


def curve_failure_items(evidence, specs, tag):
    k = evidence["constants"]
    items = []
    for spec in specs:
        q = spec["q"]
        y = scope._curve_q(q, k, evidence[tag])
        step = np.diff(y)
        for i in np.flatnonzero(step < spec["step_threshold"]):
            items.append(_make_item(
                f"{spec['name']}/step/{i}", f"{spec['kind']}_step", "step",
                q[i], q[i + 1], step[i], spec["step_threshold"]))
        drop = np.maximum.accumulate(y) - y
        ti = int(np.argmax(drop))
        if drop[ti] > spec["fall_threshold"]:
            pi = int(np.argmax(y[:ti + 1]))
            items.append(_make_item(
                f"{spec['name']}/fall/{float(q[pi, 0])}->{float(q[ti, 0])}",
                f"{spec['kind']}_fall", "fall", q[pi], q[ti],
                drop[ti], spec["fall_threshold"]))
    return items


def gray_report(evidence):
    k = evidence["constants"]
    grids = evidence["grids"]
    out = {"steps": {}, "spans": {}, "middle": {}}
    old_items = []
    for mode in ("r", "k", "l"):
        blocks = [grids[(mode, f"gray_{i}")] for i in range(-8, -3)]
        ys = {}
        for tag in ("old", "new"):
            ys[tag] = [float(np.median(scope._curve_q(b["trace_q"], k, evidence[tag])))
                       for b in blocks]
        for tag in ("old", "new"):
            steps = [b - a for a, b in zip(ys[tag], ys[tag][1:])]
            out["steps"].setdefault(mode, {})[tag] = {
                "steps": steps, "failed": [i for i, s in enumerate(steps) if s < 1e-6],
                "span": ys[tag][-1] - ys[tag][0],
                "middle": ys[tag][3] - ys[tag][1],
            }
        out["spans"][mode] = {"old": ys["old"][-1] - ys["old"][0],
                              "new": ys["new"][-1] - ys["new"][0]}
        out["middle"][mode] = {"old": ys["old"][3] - ys["old"][1],
                               "new": ys["new"][3] - ys["new"][1]}
        for i in range(4):
            if ys["old"][i + 1] - ys["old"][i] < 1e-6:
                qa = np.median(blocks[i]["trace_q"], axis=0)
                qb = np.median(blocks[i + 1]["trace_q"], axis=0)
                active = set()
                cells = set()
                for b in (blocks[i], blocks[i + 1]):
                    for qq in b["trace_q"]:
                        c, vv, ww = scope.weights_at(qq)
                        cells.add(tuple(c))
                        active.update(scope.nonzero_vertices(vv, ww))
                item = _make_item(
                    f"gray/{mode}/old/{i - 8}->{i - 7}", "gray_step", "gray",
                    qa, qb, ys["old"][i + 1] - ys["old"][i], 1e-6,
                    {"blocks": [f"gray_{i - 8}", f"gray_{i - 7}"],
                     "sample_cells": [list(c) for c in sorted(cells)]})
                item["active_vertices"] = [list(v) for v in sorted(active)]
                old_items.append(item)
    # G4 dark contrast (old k middle < 1e-4).
    if out["middle"]["k"]["old"] < 1e-4:
        blocks = [grids[("k", f"gray_{i}")] for i in (-7, -5)]
        qa = np.median(blocks[0]["trace_q"], axis=0)
        qb = np.median(blocks[1]["trace_q"], axis=0)
        active, cells = set(), set()
        for b in blocks:
            for qq in b["trace_q"]:
                c, vv, ww = scope.weights_at(qq)
                cells.add(tuple(c))
                active.update(scope.nonzero_vertices(vv, ww))
        item = _make_item("gray/k/old/dark-contrast", "dark_contrast", "dark_contrast",
                          qa, qb, out["middle"]["k"]["old"], 1e-4,
                          {"blocks": ["gray_-7", "gray_-5"],
                           "sample_cells": [list(c) for c in sorted(cells)]})
        item["active_vertices"] = [list(v) for v in sorted(active)]
        old_items.append(item)
    out["old_failed_items"] = old_items
    return out


def near_all_report(evidence):
    k = evidence["constants"]
    offsets = np.array(list(product((.25, .5, .75), repeat=3)), "f")
    cells = [(i, j, l) for i in range(64) for j in range(64) for l in range(64)
             if max(i, j, l) - min(i, j, l) <= 1]
    bases = np.array(cells, "f")
    coords = (bases[:, None] + offsets).reshape(-1, 3)
    p = coords / (64 * k["inv_span"]) + k["lo"]
    deltas = {}
    for tag in ("old", "new"):
        before = scope._curve_p(p, k, evidence[tag])
        after = scope._curve_p(p + np.float32(.005), k, evidence[tag])
        deltas[tag] = after - before
    old_fail = deltas["old"] < -5e-6
    new_fail = deltas["new"] < -5e-6
    i30 = {tuple(b) for b in scope.near_neutral(evidence)["bases"]}
    rows = {}
    for ci, cell in enumerate(cells):
        sl = slice(ci * 27, (ci + 1) * 27)
        no, nn = int(old_fail[sl].sum()), int(new_fail[sl].sum())
        if no or nn:
            rows[str(cell)] = {
                "cell": list(cell), "max_index": max(cell),
                "in_g2_scope": max(cell) <= MAX_OUTER_VERTEX,
                "in_I_30": tuple(cell) in i30,
                "old_fail": no, "new_fail": nn,
                "old_only": int((old_fail[sl] & ~new_fail[sl]).sum()),
                "new_only": int((new_fail[sl] & ~old_fail[sl]).sum()),
                "both": int((old_fail[sl] & new_fail[sl]).sum()),
                "min_old": float(deltas["old"][sl].min()),
                "min_new": float(deltas["new"][sl].min()),
            }
    in_scope = [c for c in cells if max(c) <= MAX_OUTER_VERTEX]
    out_scope = [c for c in cells if max(c) > MAX_OUTER_VERTEX]
    old_items = []
    # Old failed points in G2 allowed affected cells (cell index <= 12).
    for ci, cell in enumerate(cells):
        if max(cell) > MAX_OUTER_VERTEX:
            continue
        sl = slice(ci * 27, (ci + 1) * 27)
        for local in np.flatnonzero(old_fail[sl]):
            idx = ci * 27 + int(local)
            offset = offsets[int(local)]
            q0 = coords[idx]
            q1 = q0 + np.float32(.005) * 64 * k["inv_span"]
            item = _make_item(
                f"near_old/{tuple(int(x) for x in cell)}/{tuple(float(x) for x in offset)}",
                "near_neutral", "near", q0, q1, deltas["old"][idx], -5e-6,
                {"cell": list(map(int, cell)),
                 "offset": [float(x) for x in offset],
                 "direction": {"log_positive_delta": [0.005, 0.005, 0.005],
                               "q_delta": (np.float32(.005) * 64 * k["inv_span"]).astype(float).tolist()}})
            old_items.append(item)
    summary = {
        "total_cells": len(cells), "g2_scope_cells": len(in_scope),
        "out_of_g2_cells": len(out_scope),
        "old_fail_points_all": int(old_fail.sum()),
        "new_fail_points_all": int(new_fail.sum()),
        "old_only_all": int((old_fail & ~new_fail).sum()),
        "new_only_all": int((new_fail & ~old_fail).sum()),
        "both_all": int((old_fail & new_fail).sum()),
        "old_fail_points_in_g2": int(sum(
            old_fail[ci * 27:(ci + 1) * 27].sum()
            for ci, c in enumerate(cells) if max(c) <= MAX_OUTER_VERTEX)),
        "new_fail_points_in_g2": int(sum(
            new_fail[ci * 27:(ci + 1) * 27].sum()
            for ci, c in enumerate(cells) if max(c) <= MAX_OUTER_VERTEX)),
        "old_fail_points_out_g2": int(sum(
            old_fail[ci * 27:(ci + 1) * 27].sum()
            for ci, c in enumerate(cells) if max(c) > MAX_OUTER_VERTEX)),
        "new_fail_points_out_g2": int(sum(
            new_fail[ci * 27:(ci + 1) * 27].sum()
            for ci, c in enumerate(cells) if max(c) > MAX_OUTER_VERTEX)),
        "old_fail_outside_I30_in_g2": int(sum(
            r["old_fail"] for r in rows.values()
            if r["in_g2_scope"] and not r["in_I_30"])),
        "cells_with_old_fail_outside_I30_in_g2": sorted(
            [r["cell"] for r in rows.values() if r["in_g2_scope"] and not r["in_I_30"] and r["old_fail"]],
            key=lambda c: (max(c), c)),
        "cells_with_old_fail_outside_g2": sorted(
            [r["cell"] for r in rows.values() if not r["in_g2_scope"] and r["old_fail"]],
            key=lambda c: c),
        "rows": rows,
        "old_failed_items": old_items,
        "cells": cells,
    }
    return summary


def interface_report(evidence, cells, tag="old"):
    cells = sorted(tuple(c) for c in cells)
    old, new = evidence["old"], evidence["new"]
    return {
        "cells": len(cells),
        "seams_old_baseline": scope.d.seams(cells, old, old),
        "seams_I_counterexample": scope.d.seams(cells, old, new),
        "points_per_face": 81,
        "tag": tag,
    }


def _item_gradients(items, evidence, tag):
    k = evidence["constants"]
    volume = evidence[tag]
    q_keys = []
    q_index = {}

    def key(q):
        return tuple(float(x) for x in np.asarray(q, np.float32))

    for item in items:
        for field in ("q_start", "q_end"):
            kk = key(item[field])
            if kk not in q_index:
                q_index[kk] = len(q_keys)
                q_keys.append(np.asarray(item[field], np.float32))
    q_arr = np.stack(q_keys)
    verts, weights, grads = _batch_grads(q_arr, k, volume)
    sparse = []
    for item in items:
        def g_at(q):
            idx = q_index[key(q)]
            return verts[idx], grads[idx]
        if item["kind"] == "fall":
            va, ga = g_at(item["q_start"])
            vb, gb = g_at(item["q_end"])
            net = {}
            for v, g in zip(va, ga):
                net[tuple(v)] = net.get(tuple(v), np.zeros(3)) - g
            for v, g in zip(vb, gb):
                net[tuple(v)] = net.get(tuple(v), np.zeros(3)) + g
            need = item["value"] - item["threshold"]
        else:
            va, ga = g_at(item["q_start"])
            vb, gb = g_at(item["q_end"])
            net = {}
            for v, g in zip(va, ga):
                net[tuple(v)] = net.get(tuple(v), np.zeros(3)) - g
            for v, g in zip(vb, gb):
                net[tuple(v)] = net.get(tuple(v), np.zeros(3)) + g
            need = item["threshold"] - item["value"]
        sparse.append((net, max(0.0, float(need))))
    return sparse


def _support_from_items(items, evidence, tag):
    constraints = {}
    for item in items:
        s = frozenset(tuple(v) for v in item["active_vertices"])
        constraints.setdefault(s, []).append(item["id"])
    constraints = list(constraints.items())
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
    structural = sorted(kept)
    witnesses = {str(v): [ids for s, ids in constraints if s & kept == {v}]
                 for v in structural}
    used = set()
    packing = []
    for s, _ in sorted(constraints, key=lambda cs: (len(cs[0]), sorted(cs[0]))):
        if not (s & used):
            packing.append(sorted(s))
            used |= s
    # Capacity selection using per-vertex contribution matrices.
    active_vertices = sorted({tuple(v) for item in items for v in item["active_vertices"]})
    index_map = {v: i for i, v in enumerate(active_vertices)}
    sparse = _item_gradients(items, evidence, tag)
    b = np.array([need for _, need in sparse])
    nv = len(active_vertices)
    contrib = np.zeros((len(items), nv))
    for ri, (net, _) in enumerate(sparse):
        for v, g in net.items():
            j = index_map.get(v)
            if j is not None:
                contrib[ri, j] = BOUND * np.abs(g).sum()
    S = set(structural)
    S_idx = [index_map[v] for v in S]
    cap = contrib[:, S_idx].sum(axis=1)
    for ri in np.argsort(-(b - cap)):
        if cap[ri] >= b[ri] - 1e-15:
            continue
        cand = [index_map[tuple(v)] for v in items[ri]["active_vertices"]
                if tuple(v) in index_map]
        for j in sorted(cand, key=lambda x: -contrib[ri, x]):
            if j not in S_idx:
                S_idx.append(j)
                S.add(active_vertices[j])
                cap += contrib[:, j]
                if cap[ri] >= b[ri] - 1e-15:
                    break
    removed_cap = []
    changed = True
    while changed:
        changed = False
        for j in sorted(list(S_idx), key=lambda x: (-active_vertices[x][0],
                                                    -active_vertices[x][1],
                                                    -active_vertices[x][2])):
            if np.all(cap - contrib[:, j] >= b - 1e-15):
                S_idx.remove(j)
                S.remove(active_vertices[j])
                cap -= contrib[:, j]
                removed_cap.append(active_vertices[j])
                changed = True
    support = sorted(S)
    cons.validate_support(support)
    cap_ok = cap >= b - 1e-15
    cap_witness = {}
    for v in support:
        j = index_map[v]
        bad = np.flatnonzero(cap - contrib[:, j] < b - 1e-15)
        cap_witness[str(v)] = items[int(bad[0])]["id"] if len(bad) else None
    # Build G on support columns for rank/projection.
    cols = {v: 3 * i for i, v in enumerate(support)}
    G = np.zeros((len(items), 3 * len(support)))
    for ri, (net, _) in enumerate(sparse):
        for v, g in net.items():
            if v in cols:
                G[ri, cols[v]:cols[v] + 3] = g
    rank = int(np.linalg.matrix_rank(G))
    proj_ok, proj_viol, proj_it = _project_bounded(G, b, iters=800)
    affected = sorted({
        tuple(v[i] - bts[i] for i in range(3))
        for v in support for bts in scope.BITS
        if min(v[i] - bts[i] for i in range(3)) >= 0
        and max(v[i] - bts[i] for i in range(3)) < 64})
    affected_vertices = sorted({v for c in affected for v in scope.cell_vertices(c)})
    closure_ok = all(
        tuple(v[i] - bts[i] for i in range(3)) in set(affected)
        for v in support for bts in scope.BITS
        if min(v[i] - bts[i] for i in range(3)) >= 0
        and max(v[i] - bts[i] for i in range(3)) < 64)
    return {
        "structural_support": structural,
        "structural_size": len(structural),
        "structural_deleted": [list(v) for v in removed],
        "structural_witnesses": witnesses,
        "structural_inclusion_minimal": all(bool(w) for w in witnesses.values()),
        "packing_lower_bound": len(packing),
        "packing": [list(map(list, s)) for s in packing],
        "unique_active_sets": len(constraints),
        "set_sizes": sorted({len(s) for s, _ in constraints}),
        "capacity_support": support,
        "capacity_size": len(support),
        "capacity_ok": int(cap_ok.sum()),
        "capacity_fail": int((~cap_ok).sum()),
        "capacity_witnesses": cap_witness,
        "capacity_inclusion_minimal": all(w is not None for w in cap_witness.values()),
        "deleted_from_capacity": [list(v) for v in removed_cap],
        "rank": rank,
        "full_column_rank": rank == 3 * len(support),
        "linear_projection": {"feasible": proj_ok, "max_violation": proj_viol,
                              "iterations": proj_it},
        "affected_cells": [list(c) for c in affected],
        "affected_cells_count": len(affected),
        "affected_cells_closed": closure_ok,
        "support_max_vertex_index": max(max(v) for v in support),
        "affected_max_vertex_index": max(max(v) for v in affected_vertices),
        "outer_limit_ok": max(max(v) for v in support) <= MAX_OUTER_VERTEX,
        "boundary": scope.boundary_info(affected),
    }


def _project_bounded(G, b, iters=800):
    norms = np.linalg.norm(G, axis=1)
    nz = norms > 1e-18
    if not nz.any():
        return False, float(np.max(b)), 0
    Gn = G[nz] / norms[nz, None]
    bn = b[nz] / norms[nz]
    v = np.ones(Gn.shape[1]) / np.sqrt(Gn.shape[1])
    for _ in range(20):
        v = Gn.T @ (Gn @ v)
        nv = np.linalg.norm(v)
        if nv == 0:
            break
        v /= nv
    step = 1.0 / (2.0 * max(float(np.linalg.norm(Gn @ v) ** 2), 1e-12))
    x = np.zeros(Gn.shape[1])
    for it in range(iters):
        viol = np.maximum(0.0, bn - Gn @ x)
        if viol.max() <= 1e-12:
            return True, 0.0, it
        x = np.clip(x + step * (2.0 * (Gn.T @ viol)), -BOUND, BOUND)
    return False, float(np.max(bn - Gn @ x)), iters


def full_linear_precheck(evidence, support, near_cells, iters=300):
    """Bounded first-order relaxation over all full-domain G3 + dark-contrast rows."""
    k, old = evidence["constants"], evidence["old"]
    support = [tuple(v) for v in support]
    cols = {v: 3 * i for i, v in enumerate(support)}
    grids = evidence["grids"]
    rows = []  # (need, [(q, sign), ...])
    # Gray steps and old dark-contrast protection row.
    for mode in ("r", "k", "l"):
        blocks = [grids[(mode, f"gray_{i}")] for i in range(-8, -3)]
        ys = [float(np.median(scope._curve_q(b["trace_q"], k, old))) for b in blocks]
        for i in range(4):
            qa = np.median(blocks[i]["trace_q"], axis=0)
            qb = np.median(blocks[i + 1]["trace_q"], axis=0)
            rows.append((1e-6 - (ys[i + 1] - ys[i]), [(qb, 1.0), (qa, -1.0)]))
    blocks = [grids[("k", f"gray_{i}")] for i in (-7, -5)]
    qa = np.median(blocks[0]["trace_q"], axis=0)
    qb = np.median(blocks[1]["trace_q"], axis=0)
    y_mid = float(np.median(scope._curve_q(blocks[1]["trace_q"], k, old))
                  - np.median(scope._curve_q(blocks[0]["trace_q"], k, old)))
    rows.append((1e-4 - y_mid, [(qb, 1.0), (qa, -1.0)]))
    specs, _, _ = curve_specs(evidence)
    for spec in specs:
        q = spec["q"]
        y = scope._curve_q(q, k, old)
        step = np.diff(y)
        for i in range(len(step)):
            rows.append((spec["step_threshold"] - step[i],
                         [(q[i + 1], 1.0), (q[i], -1.0)]))
        drop = np.maximum.accumulate(y) - y
        ti = int(np.argmax(drop))
        pi = int(np.argmax(y[:ti + 1]))
        rows.append((drop[ti] - spec["fall_threshold"],
                     [(q[ti], 1.0), (q[pi], -1.0)]))
    offsets = np.array(list(product((.25, .5, .75), repeat=3)), "f")
    for cell in near_cells:
        coords = np.array(cell, "f")[None, :] + offsets
        p = coords / (64 * k["inv_span"]) + k["lo"]
        before = scope._curve_p(p, k, old)
        after = scope._curve_p(p + np.float32(.005), k, old)
        delta = after - before
        for idx in range(27):
            q0 = coords[idx]
            q1 = q0 + np.float32(.005) * 64 * k["inv_span"]
            rows.append((-5e-6 - delta[idx], [(q1, 1.0), (q0, -1.0)]))
    q_keys, q_index, q_list = [], {}, []
    def key(q):
        return tuple(float(x) for x in np.asarray(q, np.float32))
    for _, terms in rows:
        for q, _ in terms:
            kk = key(q)
            if kk not in q_index:
                q_index[kk] = len(q_keys)
                q_keys.append(kk)
                q_list.append(np.asarray(q, np.float32))
    q_arr = np.stack(q_list)
    verts, weights, grads = _batch_grads(q_arr, k, old)
    # Sparse vertex gradients for each q index.
    q_sparse = []
    for qi in range(len(q_list)):
        q_sparse.append((verts[qi], grads[qi]))
    G = np.zeros((len(rows), 3 * len(support)))
    b = np.zeros(len(rows))
    for ri, (need, terms) in enumerate(rows):
        b[ri] = max(0.0, float(need))
        for q, sign in terms:
            vv, gg = q_sparse[q_index[key(q)]]
            for v, g in zip(vv, gg):
                col = cols.get(tuple(v))
                if col is not None:
                    G[ri, col:col + 3] += sign * g
    norms = np.linalg.norm(G, axis=1)
    nz = norms > 1e-18
    zero_positive = int((~nz & (b > 1e-15)).sum())
    Gn = G[nz] / norms[nz, None]
    bn = b[nz] / norms[nz]
    v = np.ones(Gn.shape[1]) / np.sqrt(Gn.shape[1])
    for _ in range(15):
        v = Gn.T @ (Gn @ v)
        nv = np.linalg.norm(v)
        if nv == 0:
            break
        v /= nv
    step = 1.0 / (2.0 * max(float(np.linalg.norm(Gn @ v) ** 2), 1e-12))
    x = np.zeros(Gn.shape[1])
    feasible, max_viol, used = False, None, iters
    for it in range(iters):
        viol = np.maximum(0.0, bn - Gn @ x)
        if viol.max() <= 1e-12:
            feasible, max_viol, used = True, 0.0, it
            break
        x = np.clip(x + step * (2.0 * (Gn.T @ viol)), -BOUND, BOUND)
    if not feasible:
        max_viol = float(np.max(bn - Gn @ x))
    return {
        "rows_total": len(rows),
        "rows_with_gradient": int(nz.sum()),
        "rows_zero_gradient_need_positive": zero_positive,
        "old_failing_rows": int((b > 1e-15).sum()),
        "old_passing_rows": int((b <= 1e-15).sum()),
        "variables_cm3": 3 * len(support),
        "projection_feasible": feasible,
        "projection_max_violation": max_viol,
        "projection_iterations": used,
        "note": "full-domain bounded linear relaxation over original-table rows; not true nonlinear feasibility",
    }


def _curve_summary(curves):
    old_fail = sum(1 for c in curves.values() if c["old"]["step_fail"] or c["old"]["fall_fail"])
    new_fail = sum(1 for c in curves.values() if c["new"]["step_fail"] or c["new"]["fall_fail"])
    return {"curves": len(curves), "old_failing_curves": old_fail,
            "new_failing_curves": new_fail}


def joint_analysis(sample_step=2):
    evidence = scope.load_evidence()
    old, new, k = evidence["old"], evidence["new"], evidence["constants"]
    curves, specs = evaluate_curves(evidence)
    gray = gray_report(evidence)
    near = near_all_report(evidence)
    old_items = list(gray["old_failed_items"]) + curve_failure_items(evidence, specs, "old") + near["old_failed_items"]
    original = _support_from_items(old_items, evidence, "old")
    # I-incremental support from the already-mapped I residual failures.
    i_report = scope.scope_report()
    i_structural = cons.structural_support(i_report)
    i_capacity = cons.capacity_support(i_report, evidence, i_structural)
    i_support = i_capacity["support"]
    # Coverage of I residual failures by the original-table support.
    i_map_original = cons.map_against_support(
        i_report, original["capacity_support"], i_report["changed_vertices"],
        sorted(scope.d.REGION))
    G_i_orig, b_i_orig, _ = cons.build_linear_system(
        i_report, evidence, original["capacity_support"])
    i_cap_ok_vec = BOUND * np.abs(G_i_orig).sum(axis=1) >= b_i_orig - 1e-15
    i_cap_orig = int(i_cap_ok_vec.sum())
    i_cap_fail_ids = [
        item["id"] for item, ok in zip(i_report["failure_items"], i_cap_ok_vec)
        if not ok]
    # Expanded near-neutral cells of the original-table support.
    affected_cells = [tuple(c) for c in original["affected_cells"]]
    near_cells = [c for c in affected_cells if max(c) - min(c) <= 1]
    i30 = {tuple(b) for b in scope.near_neutral(evidence)["bases"]}
    newly_affected = [list(c) for c in sorted(set(near_cells) - i30)]
    near_rows = near["rows"]
    near_cell_report = {
        "affected_near_cells": len(near_cells),
        "newly_affected_near_cells_vs_I30": newly_affected,
        "old_fail_points_in_affected_near_cells": int(sum(
            near_rows.get(str(c), {}).get("old_fail", 0) for c in near_cells)),
        "I_new_fail_points_in_affected_near_cells": int(sum(
            near_rows.get(str(c), {}).get("new_fail", 0) for c in near_cells)),
        "old_fail_points_in_newly_affected": int(sum(
            near_rows.get(str(c), {}).get("old_fail", 0) for c in near_cells if c not in i30)),
        "I_new_fail_points_in_newly_affected": int(sum(
            near_rows.get(str(c), {}).get("new_fail", 0) for c in near_cells if c not in i30)),
        "full_points_in_affected_near_cells": len(near_cells) * 27,
    }
    # Interface coverage.
    iface_i = interface_report(evidence, i_report["affected_cells_I"])
    iface_orig = interface_report(evidence, affected_cells)
    # Full actual table feasibility on original and I tables.
    old_curve_fail = sum(
        (c["old"]["failed_steps"] > 0) + int(c["old"]["fall_fail"]) for c in curves.values())
    new_curve_fail = sum(
        (c["new"]["failed_steps"] > 0) + int(c["new"]["fall_fail"]) for c in curves.values())
    new_items = list(curve_failure_items(evidence, specs, "new"))
    gray_new_failed = sum(len(v["new"]["failed"]) for v in gray["steps"].values())
    old_failure_rows = len(old_items)
    new_failure_rows = len(new_items) + gray_new_failed + near["new_fail_points_in_g2"]
    old_recovered_curves = sum(
        1 for c in curves.values()
        if (c["old"]["step_fail"] or c["old"]["fall_fail"])
        and not (c["new"]["step_fail"] or c["new"]["fall_fail"]))
    actual = {
        "old_H": {
            "gray_failed_steps": sum(len(v["old"]["failed"]) for v in gray["steps"].values()),
            "dark_contrast_fail": gray["middle"]["k"]["old"] < 1e-4,
            "curve_failure_rows": old_curve_fail,
            "joint_failure_rows": old_failure_rows,
            "near_neutral_old_fail_in_g2": near["old_fail_points_in_g2"],
            "near_neutral_old_fail_out_g2": near["old_fail_points_out_g2"],
            "trajectory_old_failing_curves": sum(
                1 for name, c in curves.items() if name.startswith("traj/")
                and (c["old"]["step_fail"] or c["old"]["fall_fail"])),
            "actual_feasible": False,
        },
        "new_I": {
            "gray_failed_steps": sum(len(v["new"]["failed"]) for v in gray["steps"].values()),
            "dark_contrast_fail": gray["middle"]["k"]["new"] < 1e-4,
            "curve_failure_rows": new_curve_fail,
            "joint_failure_rows": new_failure_rows,
            "near_neutral_new_fail_in_g2": near["new_fail_points_in_g2"],
            "near_neutral_new_fail_out_g2": near["new_fail_points_out_g2"],
            "trajectory_new_failing_curves": sum(
                1 for name, c in curves.items() if name.startswith("traj/")
                and (c["new"]["step_fail"] or c["new"]["fall_fail"])),
            "actual_feasible": False,
        },
        "recovery": {
            "old_failing_curves_recovered_by_I": old_recovered_curves,
            "old_failing_curves_total": sum(
                1 for c in curves.values()
                if c["old"]["step_fail"] or c["old"]["fall_fail"]),
            "near_old_only_in_g2": near["old_only_all"],
            "near_new_only_in_g2": near["new_only_all"],
            "near_persistent_in_g2": near["both_all"] - near["old_fail_points_out_g2"],
            "near_old_fail_outside_I30_in_g2": near["old_fail_outside_I30_in_g2"],
            "I_scope_residual_rows": len(i_report["failure_items"]),
        },
    }
    # Bounded joint constraint precheck: linear relaxation separate from exact tables.
    full_g3_rows = (12 + sum(len(spec["q"]) for spec in specs)
                    + len(near_cells) * 27)
    full_linear = full_linear_precheck(
        evidence, original["capacity_support"], near_cells, iters=300)
    linear = {
        "original_support_linear": {
            "variables_cm3": 3 * len(original["capacity_support"]),
            "failed_rows": len(old_items),
            "capacity_ok": original["capacity_ok"],
            "capacity_fail": original["capacity_fail"],
            "rank": original["rank"],
            "full_column_rank": original["full_column_rank"],
            "projection_feasible": original["linear_projection"]["feasible"],
            "projection_max_violation": original["linear_projection"]["max_violation"],
        },
        "I_incremental_linear": {
            "variables_cm3": 3 * len(i_support),
            "failed_rows": len(i_report["failure_items"]),
            "capacity_ok": i_capacity["capacity_ok"],
            "capacity_fail": i_capacity["capacity_fail"],
            "rank": i_capacity["rank"],
            "full_column_rank": i_capacity["full_column_rank"],
            "projection_feasible": i_capacity["linear_projection"]["feasible"],
            "hildreth_feasible": i_capacity["linear_hildreth"]["feasible"],
        },
        "exact_existing_tables": actual,
        "full_joint_linear": full_linear,
        "new_candidate_actual_feasibility": (
            "unknown/not tested: no candidate generated in phase 1; linear relaxation "
            "is not claimed as true feasibility"),
        "note": "linear relaxation is a necessary first-order precheck only",
    }
    color = cons.color_region_evidence(
        evidence, original["capacity_support"], affected_cells, sample_step=sample_step)
    budget = {
        "variables_cm3": 3 * len(original["capacity_support"]),
        "variables_common": len(original["capacity_support"]),
        "bounds_abs_density": BOUND,
        "full_g3_rows": full_g3_rows,
        "failed_rows_old": len(old_items),
        "near_cells_affected": len(near_cells),
        "color_samples": color["samples"],
        "interface_cells": len(affected_cells),
        "budget": {"outer_iterations_max": 60, "jacobian_evaluations_max": 180,
                   "function_evaluations_max": 600, "wall_seconds_max": 300,
                   "gpu": False},
        "stop_rule": "close unchanged if frozen gates fail; no second candidate/tuning",
    }
    return {
        "schema": "raw02j-joint-v1",
        "scope_clarification": "product original table as base; RAW02I as old counterexample; distinguish I-incremental hitting set from original-table support",
        "support_set_role": {
            "actual_original_table_support": "original_support.capacity_support (24 vertices)",
            "hypothetical_I_incremental_hitting_set": "I_incremental.capacity_support (12 vertices)",
        },
        "not_claimed_global_optimum": True,
        "support_lower_bound_original": original["packing_lower_bound"],
        "original_support": original,
        "I_incremental": {
            "structural_support": i_structural["support"],
            "structural_size": i_structural["size"],
            "structural_packing_lower_bound": i_structural["packing_lower_bound"],
            "capacity_support": i_support,
            "capacity_size": i_capacity["size"],
            "capacity_ok": i_capacity["capacity_ok"],
            "affected_cells": i_capacity["affected_cells_count"],
        },
        "original_support_covers_I_residual": {
            "structural_reachable": i_map_original["counts"]["under_proposed_reachable"],
            "structural_total": i_map_original["counts"]["total"],
            "capacity_ok": i_cap_orig,
            "capacity_total": len(b_i_orig),
            "capacity_fail_ids": i_cap_fail_ids,
            "I_residual_unreachable_by_original": [
                r["id"] for r in i_map_original["rows"]
                if not r["structural_reachable_proposed"]],
        },
        "curves": curves,
        "gray": {k2: v for k2, v in gray.items() if k2 != "old_failed_items"},
        "near_neutral_all": {
            k2: near[k2] for k2 in (
                "total_cells", "g2_scope_cells", "out_of_g2_cells",
                "old_fail_points_all", "new_fail_points_all",
                "old_only_all", "new_only_all", "both_all",
                "old_fail_points_in_g2", "new_fail_points_in_g2",
                "old_fail_points_out_g2", "new_fail_points_out_g2",
                "old_fail_outside_I30_in_g2", "cells_with_old_fail_outside_I30_in_g2",
                "cells_with_old_fail_outside_g2", "rows")},
        "near_cells_of_original_support": near_cell_report,
        "interfaces": {"I_cells": iface_i, "original_support_cells": iface_orig},
        "actual_feasibility": actual,
        "linear_relaxation_vs_actual": linear,
        "color_evidence_original_support_region": color,
        "solver_budget": budget,
        "no_candidate_generated": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sample-step", type=int, default=2)
    args = parser.parse_args()
    result = joint_analysis(sample_step=args.sample_step)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2), encoding="utf8")
    compact = {
        "original_support": result["original_support"]["capacity_support"],
        "original_size": result["original_support"]["capacity_size"],
        "structural_size": result["original_support"]["structural_size"],
        "packing_lower_bound": result["original_support"]["packing_lower_bound"],
        "affected_cells": result["original_support"]["affected_cells_count"],
        "max_vertex": result["original_support"]["support_max_vertex_index"],
        "capacity_ok": result["original_support"]["capacity_ok"],
        "I_incremental_support": result["I_incremental"]["capacity_support"],
        "I_incremental_size": result["I_incremental"]["capacity_size"],
        "original_covers_I": result["original_support_covers_I_residual"],
        "near_all": {k2: result["near_neutral_all"][k2]
                     for k2 in ("old_fail_points_all", "new_fail_points_all",
                                "old_fail_points_in_g2", "new_fail_points_in_g2",
                                "old_fail_points_out_g2", "old_fail_outside_I30_in_g2",
                                "cells_with_old_fail_outside_I30_in_g2",
                                "cells_with_old_fail_outside_g2")},
        "near_cells_original": result["near_cells_of_original_support"],
        "actual_feasibility": result["actual_feasibility"],
        "linear": result["linear_relaxation_vs_actual"],
        "color": result["color_evidence_original_support_region"],
        "solver_budget": result["solver_budget"],
    }
    print(json.dumps(compact, indent=2))


if __name__ == "__main__":
    main()
