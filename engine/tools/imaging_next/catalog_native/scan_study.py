"""Compare the shipped plan with a guarded range scan, keeping full responses."""
import json
import sys
import time

from path_study import DESIGN, check_runtime, run, summarize, truth, validate
from study import CASES, SHAPES, check_dependencies, require

VISITS = [(case, 1, "AB") for case in CASES]
COUNTS = ("nVisit", "vmStep", "sort", "autoindex", "fullscanStep")
STAGES = ("prepareNs", "stepNs", "decodeNs", "serializeNs", "clientNs")


def visits(case, arm, page):
    """Index rows visited, including the extra hit before each nonterminal boundary."""
    rows, _, cluster, _ = SHAPES[case]
    count, _, _ = truth(case)
    if arm == "A":
        return count  # all flag matches before ordering, even on deep pages

    def position(i):
        return ((rows - count) // 2 + i if cluster else
                i * rows // count + rows // (2 * count))

    start = page * 500
    left = position(start - 1) + 1 if start else 0
    right = position(start + 500) + 1 if start + 500 < count else rows
    return right - left


def diagnostics(row):
    result = {}
    for arm in row["arms"]:
        label = arm["meta"]["arm"]
        pages = arm["counters"]
        require(len(pages) == arm["pages"], "missing counters")
        for i, metrics in enumerate(pages):
            require(set(metrics) == set(COUNTS + STAGES) and
                    all(type(v) is int and v >= 0 for v in metrics.values()), "counter shape")
            require(metrics["autoindex"] == metrics["fullscanStep"] == 0 and
                    metrics["sort"] == int(label == "A") and metrics["vmStep"] > 0 and
                    metrics["nVisit"] == visits(row["case"], label, i), "unexpected scan work")
        result[label] = dict(first=pages[0], deep=pages[arm["count"] * 3 // 4 // 500],
                             walk={k: sum(p[k] for p in pages) for k in COUNTS + STAGES})
    return result


def replay(data):
    require(len(data) == len(DESIGN) + len(VISITS), "sample count")
    constants, counters = {}, {}
    for i, (row, slot) in enumerate(zip(data, DESIGN + VISITS, strict=True)):
        mode = "scan" if i < len(DESIGN) else "visit"
        validate(row, slot, mode=mode)
        case = row["case"]
        for a in row["arms"]:
            fixed = (a["wire"], a["bytes"], a["meta"]["schema"], a["meta"]["image"])
            require(constants.setdefault(case, fixed) == fixed, "changed image, schema or response")
        if mode == "visit":
            counters[case] = diagnostics(row)
    return {case: {**summarize([r for r in data[:len(DESIGN)] if r["case"] == case]),
                   "diagnostics": counters[case]} for case in CASES}


def main(cmd):
    check_dependencies()
    if cmd in ("measure", "diagnose", "check", "check-visits"):
        check_runtime()
        smoke = cmd.startswith("check")
        mode = "visit" if cmd in ("diagnose", "check-visits") else "scan"
        design = VISITS if mode == "visit" else DESIGN
        if smoke:
            design = [("smoke", 1, "AB"), ("smoke", 2, "BA")]
        deadline = time.monotonic() + (240 if smoke else 4 * 3600)
        for slot in design:
            row = run(slot, "debug" if smoke else "release", deadline, mode=mode)
            print(json.dumps(row, separators=(",", ":")), flush=True)
            if mode == "visit":
                diagnostics(row)
    elif cmd == "collect":
        data = [json.loads(line) for line in sys.stdin if line.strip()]
        replay(data)
        print("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in data) + "\n]")
    elif cmd == "replay":
        print(json.dumps(replay(json.load(sys.stdin)), indent=2))
    else:
        raise SystemExit("expected check, check-visits, measure, diagnose, collect or replay")


if __name__ == "__main__":
    main(*sys.argv[1:])
