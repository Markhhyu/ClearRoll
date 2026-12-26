"""Reconstruct and score exactly K's published delta. No selection or device launch."""
import argparse
from itertools import product
import json
from pathlib import Path

import numpy as np

import raw02k_table as t
import raw02k_assess as score
from raw02k_solve import code_pins
from raw02k_table import require, scope

DIGEST = "bed1585db4befc747a7651ab4d161e14c457e23b759fd53159ab4b9badf99bac"
DELTA = "14366fe59045b4e058591a25f69350e1fd53ccbe839b7df1d00d65a8220719f4"
TRACE = "047802390bbcf492c854badbf9fe8cb86ddc39ea1fa7d99f48d7c6696e173570"
DOCS = scope.d.DOCS


def published():
    e, pool = t.evidence()
    delta = (DOCS/"RAW02K-DELTA.csv").read_bytes().replace(b"\r\n", b"\n")
    require(t.digest(delta) == DELTA, "delta identity")
    data = t.apply(e["source"], delta, DIGEST, pool)
    require(t.apply(data, delta, DIGEST, pool, reverse=True) == e["source"], "restore")
    require(t.apply(e["source"], delta, DIGEST, pool) == data, "reproduction")
    return e, pool, data, delta


def check_receipt(record, pool):
    # The public receipt is a projection of the immutable single solve.
    require(record["source"] == t.SOURCE and record["sha256"] == DIGEST and
            record["delta"] == DELTA and record["trace"] == TRACE, "record identity")
    require(record["pins"] == code_pins() and
            record["pool"] == t.digest(pool.astype("<i4").tobytes()), "code or pool drift")
    require(record["max_calls"] == 64 and record["limit"] == 1800 and
            0 < record["seconds"] <= record["limit"] and
            1 <= record["calls"] <= record["max_calls"] and record["candidates"] == 1 and
            record["reason"] == "first_feasible_surrogate", "budget")


def verify_budget(directory, pool, payload, delta):
    raw = (directory/"trace.jsonl").read_bytes()
    lines = [json.loads(x) for x in raw.splitlines()]
    report = json.loads((directory/"receipt.json").read_text(encoding="utf8"))
    check_receipt(report, pool)
    require(t.digest(raw) == TRACE and (directory/"single.lut3d").read_bytes() == payload and
            (directory/"RAW02K-DELTA.csv").read_bytes() == delta, "solve bytes")
    require([r["event"] for r in lines] ==
            ["start", "baseline"]+["call", "residuals"]*report["calls"]+["stop"] and
            [r["call"] for r in lines[2:-1:2]] == list(range(1, report["calls"]+1)) and
            all(a["elapsed"] <= b["elapsed"] for a, b in zip(lines, lines[1:])) and
            all(lines[-1][k] == v for k, v in report.items() if k != "trace"),
            "unexpected iteration sequence")
    return report


def controls(e, pool, data, delta):
    a = e["source"]
    first, rest = delta.split(b"\n", 1)
    row, others = rest.split(b"\n", 1)
    altered = row[:-1] + (b"0" if row[-1:] != b"0" else b"1")
    forged = first+b"\n"+altered+b"\n"+others
    repeated = first+b"\n"+row+b"\n"+rest
    trials = {"wrong_base": (e["data"], delta, DIGEST, False),
              "wrong_target": (a, delta, t.SOURCE, False),
              "changed_vertex": (a, forged, DIGEST, False),
              "duplicate": (a, repeated, DIGEST, False),
              "invalid_coordinate": (a, delta.replace(row, b"13,13,13," + row.split(b",", 3)[-1]), DIGEST, False),
              "incomplete": (a, first+b"\n"+others, DIGEST, False),
              "wrong_direction": (a, delta, DIGEST, True),
              "reverse_tamper": (data, forged, DIGEST, True)}
    for name, (blob, patch, expected, rev) in trials.items():
        try:
            t.apply(blob, patch, expected, pool, reverse=rev)
        except ValueError:
            continue
        raise ValueError(f"negative control accepted: {name}")
    return sorted(trials)


def other_cells(e, vol):
    k = e["constants"]
    grid = np.array([p for p in product(range(64), repeat=3)
                     if max(p)-min(p) <= 1 and max(p) > 12], dtype="f")
    frac = np.array(list(product([.25, .5, .75], repeat=3)), "f")
    q = (grid[:, None]+frac).reshape(-1, 3)
    p = q/(64*k["inv_span"])+k["lo"]
    h, new = [scope._curve_p(p+.005, k, v) - scope._curve_p(p, k, v) for v in (e["old"], vol)]
    require(len(grid) == 357 and np.array_equal(h, new) and (h < -5e-6).sum() == 35,
            "unchanged high-index controls")
    return dict(cells=len(grid), n=len(q), old_violations=35, changed=0)


def segments(e, vol):
    q = np.repeat((np.arange(449, dtype="f")/32)[:, None], 3, axis=1)
    ys = [scope._curve_q(q, e["constants"], v) for v in (e["old"], vol)]
    return [dict(end=i+1, old=float(a.max()-a[-1]), new=float(b.max()-b[-1]),
                 new_peak_fall=float(np.max(np.maximum.accumulate(b)-b)))
            for i in range(4, 8) for a, b in [[y[i*32:(i+1)*32+1] for y in ys]]]


def recheck(directory=None):
    e, pool, data, delta = published()
    if directory is None:
        report = json.loads((DOCS/"RAW02K-RESULT.json").read_text(encoding="utf8"))["solve"]
        check_receipt(report, pool)
    else:
        report = verify_budget(directory, pool, data, delta)
    points = t.validate(e["source"], data, pool)
    vol = scope.d.volume(data)
    result = score.assess(vol)
    color = result["color"]
    q = t.dense_grid(points)
    xyz = [scope.scan(scope.sample(q, scope.d.UNITS, v)["paper"], e["constants"])
           for v in (e["old"], vol)]
    color["unique"] = score._panel("unique", q, *xyz, result["errors"])
    color["baseline_bound"] = t.certificate(points, e["old"], e["constants"])
    color["candidate_bound"] = t.certificate(points, vol, e["constants"])
    if not color["unique"]["c3"]["n"] and not color["baseline_bound"]["excludes_high"]:
        result["errors"].append("unresolved high chroma coverage")
    if color["unique"]["to_c3"]:
        result["errors"].append("introduced high chroma")
    extra = other_cells(e, vol)
    moved = points[t.incident(points)]
    profiles = result["profiles"]
    spans = segments(e, vol)
    slope = sum(float(abs(np.diff(vol.astype(float), axis=i)).max()) for i in range(3))
    require(slope/4096 > 2e-6, "explicit sampler")
    require(len(moved) >= 2 and len(points) == result["changed"], "conflict corner count")
    result.update(solve=report, other_cells=extra, conflict_corners=moved.tolist(),
                  sampler_indicator=slope/4096, index_intervals=spans,
                  rejected_controls=controls(e, pool, data, delta), rollback=True)
    # Also check the other restart on optical medians, not just paper error.
    restarted = []
    for (mode, name), sample in e["grids"].items():
        if (mode, name) not in scope.d.CORE or mode == "u":
            continue
        y, new = [scope._curve_p(sample["trace_positive"], e["constants"], v)
                  for v in (e["old"], vol)]
        restarted.append(dict(mode=mode, patch=name, old_y=float(np.median(y)),
                              new_y=float(np.median(new)), optical_y=float(np.median(
                                  sample["optical"][:, 1].astype(float)))))
    restart_issues = []
    result["restart_gray"] = score.prior.check_gray(restarted, restart_issues)
    result["errors"].extend("positive restart "+problem for problem in restart_issues)
    require(len(profiles) == 15, "profile count")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-solve", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = recheck(args.local_solve)
    if args.output:
        with args.output.open("x", encoding="utf8", newline="\n") as f:
            json.dump(result, f, allow_nan=False, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
    for key in ("changed", "cells", "conflict_corners", "G3", "rejected_controls", "errors"):
        print(key, result[key])
    print("baseline C* bound", result["color"]["baseline_bound"]["total"])
    p = result["precision"]
    local = p["local_replay"]
    print("recorded q (core, extra), strict blocks", p["prior_core_q_fail"],
          p["prior_extra_q_fail"], p["prior_paper_strict_fail"])
    print("local q (core, extra), strict blocks", local["core_q_fail"],
          local["extra_q_fail"], local["paper_strict_fail"])
    print("local vs recorded (q count, strict blocks)", local["q_drift"], local["strict_drift"])
    print("local H to K restart, new strict blocks", local["new_strict"])
    return 2 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
