"""RAW02J-D reproducible CSV export tables (no candidate generation).

Run:
  python -B engine/tests/imaging_next/raw02j/raw02j_tables.py --csv-dir <dir>
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from itertools import product
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_constraints as cons  # noqa: E402
import raw02j_joint as joint  # noqa: E402
import raw02j_scope as scope  # noqa: E402


def _s(x):
    if isinstance(x, (list, dict, tuple)):
        return json.dumps(x, separators=(",", ":"), sort_keys=True)
    if isinstance(x, (float, np.floating)):
        return format(float(x), ".12g")
    return x


def _curve_of(item_id):
    for marker in ("/step/", "/prefix_fall/", "/fall/"):
        if marker in item_id:
            return item_id.split(marker)[0]
    return item_id.split("/")[0]


def _support_coverage(items, evidence, tag, support):
    support = [tuple(v) for v in support]
    support_set = set(support)
    sparse = joint._item_gradients(items, evidence, tag)
    out = []
    for item, (net, need) in zip(items, sparse):
        active = {tuple(v) for v in item["active_vertices"]}
        sup = sorted(active & support_set)
        cap = joint.BOUND * sum(np.abs(net[v]).sum() for v in support_set if v in net)
        out.append({
            "support_active_vertices": [list(v) for v in sup],
            "support_dof_vertices": len(sup),
            "support_dof_cm3": 3 * len(sup),
            "support_diagonal_active": len([v for v in sup if v[0] == v[1] == v[2]]),
            "support_non_diagonal_active": len([v for v in sup if not (v[0] == v[1] == v[2])]),
            "structural_reachable": bool(sup),
            "capacity_ok": bool(cap >= need - 1e-15),
            "capacity_bound": float(cap),
            "required_change": float(need),
        })
    return out


def _item_rows(items, evidence, tag, support, table_name, i_changed, i_frozen):
    cov = _support_coverage(items, evidence, tag, support)
    rows = []
    for item, c in zip(items, cov):
        active = [tuple(v) for v in item["active_vertices"]]
        b = item.get("boundary", {})
        row = {
            "base_table": table_name,
            "id": item["id"], "curve": _curve_of(item["id"]),
            "family": item["family"], "kind": item["kind"],
            "direction": _s(item.get("direction")),
            "q_start": _s(item.get("q_start")), "q_end": _s(item.get("q_end")),
            "cell_start": _s(item.get("cell_start")),
            "cell_end": _s(item.get("cell_end")),
            "path_cells": _s(item.get("path_cells")),
            "vertices_start": _s(item.get("vertices_start")),
            "weights_start": _s(item.get("weights_start")),
            "vertices_end": _s(item.get("vertices_end")),
            "weights_end": _s(item.get("weights_end")),
            "nonzero_start": _s(item.get("nonzero_start")),
            "nonzero_end": _s(item.get("nonzero_end")),
            "active_vertices": _s([list(v) for v in active]),
            "active_I_changed": _s([list(v) for v in active if v in i_changed]),
            "active_I_frozen_incl_diagonal": _s([list(v) for v in active if v in i_frozen]),
            "boundary_shared_pairs": b.get("shared_pair_count", 0),
            "boundary_exterior_faces": b.get("exterior_faces", 0),
            "boundary_outer_wall_faces": b.get("outer_wall_faces", 0),
            "boundary_outside_region_adjacent_faces": b.get(
                "outside_region_adjacent_faces", 0),
            "boundary_total_boundary_faces": b.get("total_boundary_faces", 0),
            "boundary_exterior_faces_semantics": b.get("exterior_faces_semantics", ""),
            "sample_key": _s(item.get("sample_key")),
            "value": _s(item.get("value")), "threshold": _s(item.get("threshold")),
        }
        row.update({k: _s(v) for k, v in c.items()})
        rows.append(row)
    return rows


def _support_vertices(evidence, report, support, structural_support):
    support_set = set(tuple(v) for v in support)
    structural_set = set(tuple(v) for v in structural_support)
    affected = set(tuple(c) for c in report["original_support"]["affected_cells"])
    rows = []
    cap_w = report["original_support"]["capacity_witnesses"]
    struct_w = report["original_support"]["structural_witnesses"]
    for v in sorted(support_set):
        cells = sorted({
            tuple(v[i] - b[i] for i in range(3))
            for b in scope.BITS
            if min(v[i] - b[i] for i in range(3)) >= 0
            and max(v[i] - b[i] for i in range(3)) < 64})
        witnesses = struct_w.get(str(v), [])
        rows.append({
            "i": v[0], "j": v[1], "k": v[2],
            "diagonal": int(v[0] == v[1] == v[2]),
            "non_diagonal": int(not (v[0] == v[1] == v[2])),
            "in_structural_support": int(v in structural_set),
            "affected_cells": _s([list(c) for c in cells]),
            "affected_cell_count": len(cells),
            "capacity_witness": cap_w.get(str(v)),
            # J-D09: keep full witness lists in joint JSON; CSV stores count +
            # one example so every field stays below default csv field limit.
            "structural_witness_count": len(witnesses),
            "structural_witness_example": witnesses[0] if witnesses else "",
        })
    return rows


def _support_affected_cells(report, support):
    support_set = set(tuple(v) for v in support)
    affected = set(tuple(c) for c in report["original_support"]["affected_cells"])
    near_rows = report["near_neutral_all"]["rows"]
    i30_near = {tuple(c) for c in report["near_cells_of_original_support"]
                ["I30_near_cells"]}
    newly = {tuple(c) for c in report["near_cells_of_original_support"]
             ["newly_affected_near_cells_vs_I30"]}
    bnd = report["original_support"]["boundary"]
    rows = []
    for c in sorted(affected):
        verts = set(scope.cell_vertices(c))
        sv = sorted(verts & support_set)
        neigh = [tuple(n) for n in bnd["neighbors"][str(c)]]
        shared = [n for n in neigh if n in affected]
        exterior_neigh = [n for n in neigh if n not in affected]
        outer_wall = sum(
            1 for axis in range(3) for step in (-1, 1)
            if c[axis] + step < 0 or c[axis] + step >= 64)
        outside_adjacent = len(exterior_neigh)
        nr = near_rows.get(str(c), {})
        rows.append({
            "i": c[0], "j": c[1], "k": c[2],
            "max_index": max(c), "grid_range": max(c) - min(c),
            "is_near_neutral_range_le_1": int(max(c) - min(c) <= 1),
            "in_g2_scope": int(max(c) <= joint.MAX_OUTER_VERTEX),
            "in_I30_near": int(c in i30_near),
            "newly_affected_near_vs_I30": int(c in newly),
            "support_vertices": _s([list(v) for v in sv]),
            "support_vertex_count": len(sv),
            "shared_neighbor_cells": _s([list(n) for n in sorted(shared)]),
            "exterior_boundary_neighbors": _s([list(n) for n in sorted(exterior_neigh)]),
            "outer_wall_faces": outer_wall,
            "outside_region_adjacent_faces": outside_adjacent,
            "total_boundary_faces": outer_wall + outside_adjacent,
            "legacy_exterior_faces": outer_wall,
            "legacy_exterior_faces_semantics": (
                "legacy field counts table outer-wall faces only; see "
                "outside_region_adjacent_faces for in-volume faces to unaffected cells"),
            "old_fail_points_27": nr.get("old_fail", 0),
            "I_new_fail_points_27": nr.get("new_fail", 0),
            "old_only": nr.get("old_only", 0),
            "new_only": nr.get("new_only", 0),
            "both": nr.get("both", 0),
        })
    return rows


def _near_cells(report, support):
    support_set = set(tuple(v) for v in support)
    affected = set(tuple(c) for c in report["original_support"]["affected_cells"])
    near_rows = report["near_neutral_all"]["rows"]
    i30_near = {tuple(c) for c in report["near_cells_of_original_support"]
                ["I30_near_cells"]}
    newly = {tuple(c) for c in report["near_cells_of_original_support"]
             ["newly_affected_near_cells_vs_I30"]}
    rows = []
    # Re-enumerate all 442 range<=1 cells using report rows plus empty cells.
    cells = [(i, j, l) for i in range(64) for j in range(64) for l in range(64)
             if max(i, j, l) - min(i, j, l) <= 1]
    for c in cells:
        nr = near_rows.get(str(c), {})
        rows.append({
            "i": c[0], "j": c[1], "k": c[2],
            "max_index": max(c), "grid_range": max(c) - min(c),
            "in_g2_scope": int(max(c) <= joint.MAX_OUTER_VERTEX),
            "in_I30_near": int(c in i30_near),
            "affected_by_support": int(c in affected),
            "newly_affected_near_vs_I30": int(c in newly),
            "points": 27,
            "old_fail": nr.get("old_fail", 0),
            "new_fail": nr.get("new_fail", 0),
            "old_only": nr.get("old_only", 0),
            "new_only": nr.get("new_only", 0),
            "both": nr.get("both", 0),
            "min_old_delta": _s(nr.get("min_old")),
            "min_new_delta": _s(nr.get("min_new")),
        })
    return rows


def _curve_rows(curves):
    rows = []
    for name, entry in curves.items():
        old, new = entry["old"], entry["new"]
        rows.append({
            "curve": name,
            "n_points_actual": old["n"],
            "steps_actual": old["n"] - 1,
            "prefix_fall_checks_actual": old["n"] - 1,
            "step_threshold": _s(old["step_threshold"]),
            "fall_threshold": _s(old["fall_threshold"]),
            "old_failed_steps": old["failed_steps"],
            "old_prefix_violating_samples": old["prefix_violating_samples"],
            "old_max_fall": _s(old["fall"]),
            "old_peak_q": _s(old["peak_q"]),
            "old_trough_q": _s(old["trough_q"]),
            "old_min_step": _s(old["min_step"]),
            "new_failed_steps": new["failed_steps"],
            "new_prefix_violating_samples": new["prefix_violating_samples"],
            "new_max_fall": _s(new["fall"]),
            "new_peak_q": _s(new["peak_q"]),
            "new_trough_q": _s(new["trough_q"]),
            "new_min_step": _s(new["min_step"]),
            "old_step_fail": int(old["step_fail"]),
            "old_prefix_fall_fail": int(old["prefix_fall_fail"]),
            "new_step_fail": int(new["step_fail"]),
            "new_prefix_fall_fail": int(new["prefix_fall_fail"]),
        })
    return rows


def _prefix_fall_rows(evidence, specs, support):
    k = evidence["constants"]
    support_set = set(tuple(v) for v in support)
    rows = []
    for spec in specs:
        q = spec["q"]
        for tag in ("old", "new"):
            y = scope._curve_q(q, k, evidence[tag])
            peak = 0
            for i in range(1, len(y)):
                if y[i] > y[peak]:
                    peak = i
                drop = float(y[peak] - y[i])
                if drop > spec["fall_threshold"]:
                    cp, vp, wp, nzp = joint._endpoint(q[peak])
                    ct, vt, wt, nzt = joint._endpoint(q[i])
                    active = sorted(set(nzp) | set(nzt))
                    sup = sorted(set(active) & support_set)
                    rows.append({
                        "base_table": "H_old" if tag == "old" else "I_new",
                        "curve": spec["name"],
                        "trough_index": i,
                        "trough_q": _s(q[i].astype(float).tolist()),
                        "peak_index": peak,
                        "peak_q": _s(q[peak].astype(float).tolist()),
                        "fall": _s(drop),
                        "threshold": _s(spec["fall_threshold"]),
                        "trough_cell": _s(list(ct)),
                        "peak_cell": _s(list(cp)),
                        "nonzero_start": _s([list(v) for v in nzp]),
                        "nonzero_end": _s([list(v) for v in nzt]),
                        "active_vertices": _s([list(v) for v in active]),
                        "support_active_vertices": _s([list(v) for v in sup]),
                        "support_dof_vertices": len(sup),
                        "structural_reachable": int(bool(sup)),
                    })
    return rows


def _interface_rows(evidence, report):
    old, new = evidence["old"], evidence["new"]
    fractions = np.array(list(product(np.linspace(0, 1, 9), repeat=2)), "f")
    rows = []
    scopes = {
        "I_cells": [tuple(c) for c in evidence["cells"]],
        "original_support_cells": [tuple(c) for c in report["original_support"]["affected_cells"]],
    }
    for scope_name, cells in scopes.items():
        cell_set = set(cells)
        for c in sorted(cell_set):
            for axis in range(3):
                for side in (0, 1):
                    neighbor = list(c)
                    neighbor[axis] += 2 * side - 1
                    neighbor = tuple(neighbor)
                    in_volume = min(neighbor) >= 0 and max(neighbor) < 64
                    here_old = scope.d.face(old, c, axis, side, fractions)
                    here_new = scope.d.face(new, c, axis, side, fractions)
                    if not in_volume:
                        rows.append({
                            "scope": scope_name, "cell": _s(list(c)),
                            "axis": axis, "side": side, "neighbor": "",
                            "neighbor_in_scope": 0, "face_type": "outer_volume_wall",
                            "points": 81, "old_density_gap": 0.0,
                            "I_density_gap": float(np.max(np.abs(here_new - here_old))),
                        })
                    elif neighbor in cell_set:
                        there_old = scope.d.face(old, neighbor, axis, 1 - side, fractions)
                        there_new = scope.d.face(new, neighbor, axis, 1 - side, fractions)
                        rows.append({
                            "scope": scope_name, "cell": _s(list(c)),
                            "axis": axis, "side": side, "neighbor": _s(list(neighbor)),
                            "neighbor_in_scope": 1, "face_type": "shared",
                            "points": 81,
                            "old_density_gap": float(np.max(np.abs(here_old - there_old))),
                            "I_density_gap": float(np.max(np.abs(here_new - there_new))),
                        })
                    else:
                        there_old = scope.d.face(old, neighbor, axis, 1 - side, fractions)
                        there_new = scope.d.face(new, neighbor, axis, 1 - side, fractions)
                        rows.append({
                            "scope": scope_name, "cell": _s(list(c)),
                            "axis": axis, "side": side, "neighbor": _s(list(neighbor)),
                            "neighbor_in_scope": 0, "face_type": "exterior_boundary",
                            "points": 81,
                            "old_density_gap": float(np.max(np.abs(here_old - there_old))),
                            "I_density_gap": float(max(
                                np.max(np.abs(here_new - here_old)),
                                np.max(np.abs(there_new - there_old)))),
                        })
    return rows


def export_tables(sample_step=2):
    evidence = scope.load_evidence()
    report = joint.joint_analysis(sample_step=sample_step)
    curves, specs = joint.evaluate_curves(evidence)
    gray = joint.gray_report(evidence)
    near = joint.near_all_report(evidence)
    old_items = (list(gray["old_failed_items"])
                 + joint.curve_failure_items(evidence, specs, "old")
                 + near["old_failed_items"])
    new_items = (list(gray["new_failed_items"])
                 + joint.curve_failure_items(evidence, specs, "new")
                 + near["new_failed_items"])
    support = report["original_support"]["capacity_support"]
    structural = report["original_support"]["structural_support"]
    i_changed = {tuple(v) for v in evidence["changed"]}
    i_frozen = set(scope.d.REGION)
    legacy = scope.scope_report()["failure_items"]
    legacy_rows = []
    for item in legacy:
        legacy_rows.append({
            "base_table": "I_legacy_349_diagnostic",
            "id": item["id"], "family": item["family"],
            "kind": item.get("kind", item["family"]),
            "direction": _s(item.get("direction")),
            "q_start": _s(item.get("q_start")), "q_end": _s(item.get("q_end")),
            "peak_q": _s(item.get("peak_q")), "trough_q": _s(item.get("trough_q")),
            "active_vertices": _s(item.get("active_vertices")),
            "nonzero_start": _s(item.get("nonzero_start")),
            "nonzero_end": _s(item.get("nonzero_end")),
            "value": _s(item.get("delta_new", item.get("fall_new"))),
            "threshold": _s(item.get("threshold")),
            "note": "legacy fixed-peak-pair diagnostic; not used for actual support",
        })
    audit_rows = [{"key": k, "value": _s(v)}
                  for k, v in report["identity_audit"]["checks"].items()]
    for key in ("H_sha256", "I_reconstructed_sha256", "I_changed_count",
                "I_changed_non_diagonal_count", "I_changed_diagonal_count",
                "I_frozen_count", "I_frozen_diagonal_count",
                "I_frozen_non_diagonal_count", "I_prior_extra_q_fail",
                "I_candidate_gpu_measured", "grid_pin"):
        audit_rows.append({"key": key, "value": _s(report["identity_audit"][key])})
    old_rows = _item_rows(old_items, evidence, "old", support,
                          "H_old", i_changed, i_frozen)
    for row in old_rows:
        row["old_failure_status"] = "H_old_failure"
        row["regression_protection"] = 0
    old_ids = {row["id"] for row in old_rows}
    def _is_old_failure_id(item_id):
        if item_id in old_ids:
            return True
        if item_id.startswith("near_new/"):
            return item_id.replace("near_new/", "near_old/", 1) in old_ids
        if "/new/" in item_id:
            return item_id.replace("/new/", "/old/", 1) in old_ids
        return False
    new_rows = _item_rows(new_items, evidence, "new", support,
                          "I_new", i_changed, i_frozen)
    for row in new_rows:
        persistent = _is_old_failure_id(row["id"])
        row["old_failure_status"] = (
            "old_fail_persistent" if persistent else "I_new_only_regression")
        row["regression_protection"] = int(not persistent)
    return {
        "original_failures": old_rows,
        "i_failures": new_rows,
        "i_legacy_349_diagnostic": legacy_rows,
        "support_vertices": _support_vertices(evidence, report, support, structural),
        "support_affected_cells": _support_affected_cells(report, support),
        "near_cells": _near_cells(report, support),
        "curves": _curve_rows(curves),
        "prefix_fall_violations": _prefix_fall_rows(evidence, specs, support),
        "interfaces": _interface_rows(evidence, report),
        "identity_audit": audit_rows,
    }


def validate_csv_dir(csv_dir):
    """Read every exported CSV with default csv.DictReader (no limit override)."""
    out = Path(csv_dir)
    results = {}
    for path in sorted(out.glob("*.csv")):
        with path.open(encoding="utf8", newline="") as fp:
            reader = csv.DictReader(fp)
            fields = list(reader.fieldnames or [])
            if not fields:
                raise ValueError(f"empty header: {path.name}")
            rows = 0
            max_len = max((len(f) for f in fields), default=0)
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f"ragged row in {path.name}")
                rows += 1
                max_len = max(max_len, max(
                    (len(v) for v in row.values() if isinstance(v, str)), default=0))
            results[path.name] = {
                "rows": rows, "fields": fields, "max_field_len": max_len}
    return results


def write_csvs(csv_dir, sample_step=2, tables=None):
    out = Path(csv_dir)
    if out.exists():
        raise FileExistsError(str(out))
    tables = tables if tables is not None else export_tables(sample_step=sample_step)
    out.mkdir(parents=True, exist_ok=False)
    counts = {}
    for name, rows in tables.items():
        path = out / f"RAW02J-{name}.csv"
        fields = list(rows[0].keys()) if rows else []
        with path.open("x", encoding="utf8", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: _s(v) for k, v in row.items()})
        counts[name] = len(rows)
    # J-D09: verify every exported field is readable with default csv.DictReader.
    validate_csv_dir(out)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv-dir", type=Path, required=True)
    parser.add_argument("--sample-step", type=int, default=2)
    args = parser.parse_args()
    counts = write_csvs(args.csv_dir, sample_step=args.sample_step)
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
