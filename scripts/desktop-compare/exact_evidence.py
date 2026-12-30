"""Publish numeric rows only. Keep local device identities, images and digests out of Git."""
import csv
import json
from pathlib import Path
import sys

from exact_stats import analyze, check


def table(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()})


def audit(batch, formal):
    check(batch["pilot"] and batch["binary"] == formal["binary"], "diagnostic provenance")
    drag = formal["kind"] == "drag"
    expected = {(a, p) for a in "TQR" for p in ("HXKL" if drag else "EDB")}
    errors = []
    for row in batch["rows"]:
        p = row["policy"]
        expected.remove((row["arm"], p))
        keys = set(row["checks"])
        if drag:
            prefix = p if p in "KL" else "H"
            goal = {"start", "Afull", "H90"} | {f"{prefix}{i}" for i in range(90)}
            if p == "K":
                goal.add("K90")
        else:
            tiers = ("half", "live", "full") if p == "B" else ("live", "full")
            goal = {"start"} | {k+t for k in "BC" for t in tiers}
        check(keys == goal and row["sent"] == len(keys), "pilot coverage")
        errors.extend(row["checks"].values())
    check(not expected and max(errors) <= 1, "pixel checkpoints")
    return dict(frames=len(errors), peak=max(errors))


def worst(errors):
    return {k:max(row[k] for row in errors) for k in ("mae", "p99", "peak", "above4")}


def evidence(lab, out):
    def load(name):
        return json.loads((lab/(name+".json")).read_text())
    d, n = load("drag/complete"), load("nav/complete")
    s = analyze(d, n)
    r = load("ref/drag")
    m = load("meter/nav")
    check(len(r["quality"]) == 91 and len(r["low"]) == 90, "quality controls")
    check(all(x["gesture"]["anchors"] == 2*r["n"]+1 for x in d["rows"] if x["policy"] == "K"),
          "measured grid")
    aux = dict(seconds=s["seconds"], passed_timing=s["timing_pass"],
               gpu_drag=audit(load("pixels/complete"), d), gpu_nav=audit(load("nav-p1/complete"), n),
               calibration=r["calibration"], grid_divisor=r["n"], grid=worst(r["quality"]),
               low=worst(r["low"]), half={k:m[k+"error"] for k in "BC"},
               stress=load("stress/quality")["recipes"], repeat=load("repeat/repeat"),
               stale=load("fallback/fallback"), regression=load("regress2/regress")["results"])
    out.mkdir()
    table(out/"EXACT-DRAG.csv", [dict(arm=a, policy=p, block=b, **row)
          for a, arm in s["drag"].items() for p, data in arm.items() for b, row in enumerate(data["runs"])])
    table(out/"EXACT-NAV.csv", [dict(arm=a, policy=p, photo=k, block=b, **row)
          for a, arm in s["nav"].items() for p, data in arm.items()
          for k, item in data.items() for b, row in enumerate(item["runs"])])
    table(out/"EXACT-QUALITY.csv", [dict(policy=p, i=i, **row)
          for p, rows in [("K", r["quality"]), ("L", r["low"])] for i, row in enumerate(rows)])
    (out/"EXACT-CHECKS.json").write_text(json.dumps(aux, allow_nan=False, indent=2)+"\n", encoding="utf8")
    print(aux["gpu_drag"], aux["gpu_nav"], aux["passed_timing"])


if __name__ == "__main__":
    evidence(*(Path(s) for s in sys.argv[1:]))
