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
ROOT = HERE.parents[3]
RUNTIME = {"node": "v" + (ROOT / ".node-version").read_text().strip(),
           "tsx": json.loads((ROOT / "desktop/package-lock.json").read_text(encoding="utf-8"))
           ["packages"]["node_modules/tsx"]["version"]}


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


def validate(row, slot, *, mode="path"):
    case, _, order = slot
    require(set(row) == {"case", "pair", "order", "arms"} and
            (row["case"], row["pair"], row["order"]) == slot and
            type(row["pair"]) is int and len(row["arms"]) == 2, "pair identity")
    count, pages, trace = truth(case)
    common = None
    byte_counts = {}
    for arm, result in zip(order, row["arms"], strict=True):
        fields = {"ms", "bytes", "count", "pages", "trace", "meta"}
        if mode != "path":
            fields.update(("mode", "wire"))
            if mode == "visit":
                fields.add("counters")
            require(result["mode"] == mode and re.fullmatch("[0-9a-f]{64}", result["wire"]),
                    "wrong build or response digest")
        require(set(result) == fields, "result shape")
        require((result["count"], result["pages"], result["trace"]) == (count, pages, trace),
                "walk identity")
        m = result["meta"].copy()
        require(m.pop("arm") == arm and set(m) == {
            "seed", "schema", "case", "rows", "picks", "sqlite", "image", "plan", "runtime"}, "arm identity")
        require(m["runtime"] == RUNTIME, "Node or tsx version drift")
        require((m["seed"], m["case"], m["rows"], m["picks"], m["sqlite"]) ==
                (65080, case, SHAPES[case][0], count, "3.55.0"), "fixture identity")
        require(all(re.fullmatch("[0-9a-f]{64}", m[k]) for k in ("image", "schema")), "fingerprint")
        require(len(m["plan"]) == 2 and all(isinstance(p, list) and p and all(
            isinstance(x, str) and x and "entries_flag_path" not in x for x in p)
            for p in m["plan"]), "plan")
        if mode != "path":
            plan = (["SEARCH e USING INDEX entries_flag (flag=?)", "USE TEMP B-TREE FOR ORDER BY"]
                    if arm == "A" else ["SEARCH e USING INDEX sqlite_autoindex_entries_1 (path>?)"])
            require(m.pop("plan") == [plan, plan], "unexpected scan plan")
            m["wire"] = result["wire"]
        require(common is None or common == m, "different databases, plans or responses")
        common = m
        ms, sizes = result["ms"], result["bytes"]
        require(len(ms) == len(sizes) == 3 and all(type(x) in (float, int) and math.isfinite(x)
                and x > 0 for x in ms) and all(type(x) is int and x > 0 for x in sizes), "measurements")
        require(ms[2] >= ms[0] + ms[1] and sizes[2] >= sizes[0] + sizes[1], "incomplete walk")
        byte_counts[arm] = sizes
    if mode == "path":
        require(all(a > b for a, b in zip(byte_counts["A"], byte_counts["B"])), "wrong response size order")
    else:
        require(byte_counts["A"] == byte_counts["B"], "different response sizes")


def run(slot, profile, deadline, *, mode="path"):
    case, index, order = slot
    binary = executable(profile).resolve(strict=True)
    if profile == "release":
        require(shutil.disk_usage(binary.parent).free >= 12 * 2**30, "disk reserve")
    started = time.monotonic()
    budget = min(1800, deadline - started)
    require(budget > 0, "study timeout")
    print("start", slot, time.strftime("%FT%T%z"), file=sys.stderr, flush=True)
    # Node owns the native child's deadline and waits for close. Leave time
    # for teardown before the outer watchdog intervenes on a stuck runtime.
    try:
        proc = subprocess.run(["node", HERE / "walk.mjs", binary, case, order,
                               str(max(1, int(budget * 1000))), mode],
                              stdout=subprocess.PIPE, check=True, timeout=budget + 10)
        require(time.monotonic() - started <= budget, "pair timeout")
        row = dict(case=case, pair=index, order=order, arms=json.loads(proc.stdout))
        validate(row, slot, mode=mode)
        return row
    except Exception as error:
        print(json.dumps(dict(slot=slot, failure=type(error).__name__,
                              elapsed=time.monotonic() - started)), file=sys.stderr, flush=True)
        raise


def replay(data):
    require(len(data) == len(DESIGN), "sample count")
    constants = {}
    for row, slot in zip(data, DESIGN, strict=True):
        validate(row, slot)
        for a in row["arms"]:
            key = (row["case"], a["meta"]["arm"])
            fixed = (a["bytes"], a["meta"]["plan"], a["meta"]["schema"], a["meta"]["image"])
            require(constants.setdefault(key, fixed) == fixed, "inconsistent bytes, plan, schema or image")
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


def check_runtime():
    node = subprocess.check_output(["node", "--version"], text=True, timeout=10).strip()
    package = ROOT / "desktop/node_modules/tsx/package.json"
    require(node == RUNTIME["node"] and json.loads(package.read_text(encoding="utf-8"))
            ["version"] == RUNTIME["tsx"], "install pinned Node and desktop dependencies")


def main(cmd):
    check_dependencies()
    if cmd in ("check", "measure"):
        check_runtime()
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
        data = [json.loads(line) for line in sys.stdin if line.strip()]
        replay(data)
        print(json.dumps(data, indent=2))
    else:
        raise SystemExit("expected check, measure, collect or replay")


if __name__ == "__main__":
    main(*sys.argv[1:])
