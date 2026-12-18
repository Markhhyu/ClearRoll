"""Paired response experiment. Only synthetic inputs. No database path argument."""
from functools import cache
import hashlib
import json
import math
import re
import shutil
from statistics import median
import subprocess
import sys
import time

from study import CASES, HERE, ORDERS, SHAPES, check_dependencies, executable, require

DESIGN = [(case, i, order) for case in CASES
          for i, order in enumerate(ORDERS if case == "primary" else ORDERS[:2], 1)]
FIELDS = ("first", "deep", "walk")


@cache
def truth(case):
    rows, pct, cluster, _ = SHAPES[case]
    count = rows * pct // 100
    keys = []
    for i in range(rows):
        roll, frame = divmod(i, 1000)
        keys.append(f"D:\\Synthetic\\{case}\\Roll-{roll+1:04}\\Frame-{frame+1:06}.ARW" if i % 23
                    else f"D:\\合成\\{case}\\卷-{roll+1:04}\\帧-{frame+1:06}.ARW")
    keys.sort()
    start = (rows - count) // 2
    hits = (keys[start:start+count] if cluster else
            [keys[i * rows // count + rows // (2 * count)] for i in range(count)])
    trace = []
    for i in range(0, count, 500):
        part = hits[i:i+500]
        trace.append([hits[i-1] if i else None, part, part[-1] if i+500 < count else None])
    data = json.dumps(trace, ensure_ascii=False, separators=(",", ":")).encode()
    return count, len(trace), hashlib.sha256(data).hexdigest()


def validate(row, slot):
    case, _, order = slot
    require(set(row) == {"case", "pair", "order", "arms"} and
            (row["case"], row["pair"], row["order"]) == slot and
            type(row["pair"]) is int and len(row["arms"]) == 2, "pair identity")
    count, pages, trace = truth(case)
    common = None
    for arm, result in zip(order, row["arms"], strict=True):
        require(set(result) == {"ms", "bytes", "count", "pages", "trace", "meta"}, "result shape")
        require((result["count"], result["pages"], result["trace"]) == (count, pages, trace),
                "walk identity")
        m = result["meta"].copy()
        require(m.pop("arm") == arm and set(m) == {
            "seed", "schema", "case", "rows", "picks", "sqlite", "image", "plan"}, "arm identity")
        require((m["seed"], m["case"], m["rows"], m["picks"], m["sqlite"]) ==
                (65080, case, SHAPES[case][0], count, "3.55.0"), "fixture identity")
        require(all(re.fullmatch("[0-9a-f]{64}", m[k]) for k in ("image", "schema")), "fingerprint")
        require(len(m["plan"]) == 2 and all(isinstance(p, list) and p and all(
            isinstance(x, str) and x and "entries_flag_path" not in x for x in p)
            for p in m["plan"]), "plan")
        require(common is None or common == m, "different databases or plans")
        common = m
        ms, sizes = result["ms"], result["bytes"]
        require(len(ms) == len(sizes) == 3 and all(type(x) in (float, int) and math.isfinite(x)
                and x > 0 for x in ms) and all(type(x) is int and x > 0 for x in sizes), "measurements")
        require(ms[2] >= ms[0] + ms[1] and sizes[2] >= sizes[0] + sizes[1], "incomplete walk")


def run(slot, profile, deadline):
    case, index, order = slot
    binary = executable(profile).resolve(strict=True)
    if profile == "release":
        require(shutil.disk_usage(binary.parent).free >= 12 * 2**30, "disk reserve")
    remaining = deadline - time.monotonic()
    require(remaining > 0, "study timeout")
    print("start", slot, time.strftime("%FT%T%z"), file=sys.stderr, flush=True)
    proc = subprocess.run(["node", HERE / "walk.mjs", binary, case, order],
                          stdout=subprocess.PIPE, check=True, timeout=min(1800, remaining))
    row = dict(case=case, pair=index, order=order, arms=json.loads(proc.stdout))
    validate(row, slot)
    return row


def replay(data):
    require(len(data) == len(DESIGN), "sample count")
    constants = {}
    for row, slot in zip(data, DESIGN, strict=True):
        validate(row, slot)
        for a in row["arms"]:
            key = (row["case"], a["meta"]["arm"])
            fixed = (a["bytes"], a["meta"]["plan"], a["meta"]["schema"])
            require(constants.setdefault(key, fixed) == fixed, "inconsistent bytes, plan or schema")
    return {case: summarize([r for r in data if r["case"] == case]) for case in CASES}


def stats(v):
    return dict(p50=median(v), p95=sorted(v)[math.ceil(.95*len(v))-1], low=min(v), high=max(v))


def summarize(rows):
    def metric(unit, k):
        pairs = []
        for row in rows:
            values = {a["meta"]["arm"]: a[unit][k] for a in row["arms"]}
            a, b = values["A"], values["B"]
            pairs.append((a, b, b-a, (b-a)*100/a))
        def group(group_pairs):
            summary = dict(zip(("A", "B", "delta", "percent"), map(stats, zip(*group_pairs))))
            summary["better"] = sum(pair[2] < 0 for pair in group_pairs)
            summary["n"] = len(group_pairs)
            return summary
        return {"all": group(pairs), **{order: group([p for p, row in zip(pairs, rows)
                if row["order"] == order]) for order in ("AB", "BA")}}
    return {unit: {field: metric(unit, i) for i, field in enumerate(FIELDS)} for unit in ("ms", "bytes")}


def main(cmd):
    check_dependencies()
    if cmd == "replay":
        print(json.dumps(replay(json.load(sys.stdin)), indent=2))
    elif cmd == "check":
        for i, order in enumerate(("AB", "BA"), 1):
            run(("smoke", i, order), "debug", time.monotonic() + 120)
    elif cmd == "measure":
        deadline = time.monotonic() + 4*3600
        data = []
        for slot in DESIGN:
            row = run(slot, "release", deadline)
            data.append(row)
            print(json.dumps(row, separators=(",", ":")), flush=True)
        replay(data)
    elif cmd == "collect":
        data = [json.loads(line) for line in sys.stdin]
        replay(data)
        print(json.dumps(data, indent=2))
    else:
        raise SystemExit("expected check, measure, collect or replay")


if __name__ == "__main__":
    main(*sys.argv[1:])
