"""Serial paired run, or replay a JSONL evidence stream on stdin. No database path input."""
import json
import math
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import time
import tomllib

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parents[3] / "desktop/src-tauri"
CASES = ("primary", "small", "sparse", "cluster")
ORDERS = ("AB", "BA", "BA", "AB", "AB", "BA")
STEADY = {"first", "deep", "walk", "snapshot", "control"}
REQUIRED = STEADY | {"insert", "update", "flip", "first_seen", "db_bytes", "wal_bytes"}


def require(condition, context):
    if not condition:
        raise ValueError(context)


def check_dependencies():
    def manifest(root, file):
        return tomllib.loads((root / file).read_text(encoding="utf-8"))

    def packages(root):
        return {(x["name"], x["version"], x.get("checksum"))
                for x in manifest(root, "Cargo.lock")["package"] if "source" in x}

    require(packages(HERE) <= packages(DESKTOP), "desktop lock drift")
    for name in ("serde", "serde_json", "rusqlite"):
        def features(root):
            return set(manifest(root, "Cargo.toml")["dependencies"][name]["features"])
        require(features(HERE) == features(DESKTOP), f"{name} feature drift")
    for root in (HERE, DESKTOP):
        profile = manifest(root, "Cargo.toml")["profile"]["release"]
        require((profile["opt-level"], profile["codegen-units"], profile["lto"]) ==
                ("s", 4, "thin"), "release profile drift")
        for name in ("rusqlite", "libsqlite3-sys", "serde_json", "sha2"):
            require(profile["package"][name]["opt-level"] == 3, "package profile drift")


def executable(profile):
    target = Path(os.environ.get("CARGO_TARGET_DIR", HERE / "target"))
    return target / profile / ("catalog_native.exe" if os.name == "nt" else "catalog_native")


def arm(binary, case, variant, deadline):
    if case != "smoke":
        require(shutil.disk_usage(binary.parent).free >= 12 * 2**30, "disk reserve")
    remaining = deadline - time.monotonic()
    require(remaining > 0, "session deadline")
    output = subprocess.run([binary, case, variant], check=True, timeout=min(180, remaining),
                            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL).stdout
    require(len(output.splitlines()) == 1, "unexpected stdout")
    return json.loads(output)


def validate(result):
    for field in ("truth", "plans", "diagnostics"):
        require(result[field], f"missing {field}")
    metrics = result["metrics"]
    require(REQUIRED <= metrics.keys(), "missing protection metric")
    for key, values in metrics.items():
        require(isinstance(values, list) and values, key)
        if key in STEADY:
            require(len(values) == 3, key)
        if key == "first_seen":
            require(len(values) == 1, key)
        require(all(type(x) in (int, float) and math.isfinite(x)
                    and (x >= 0 if key.endswith("_bytes") else x > 0)
                    for x in values), key)


def compare(a, b):
    for result in (a, b):
        validate(result)
    require(a["truth"] == b["truth"], "A/B result mismatch")
    lengths = lambda x: {k: len(v) for k, v in x["metrics"].items()}
    require(lengths(a) == lengths(b), "unequal work")


def schedule():
    for case in CASES:
        for batch, order in enumerate(ORDERS, 1):
            for variant in order:
                yield case, batch, order, variant


def measure():
    check_dependencies()
    deadline = time.monotonic() + 5400
    binary = executable("release")
    for case, batch, order, variant in schedule():
        result = arm(binary, case, variant, deadline)
        print(json.dumps([case, batch, order, variant, result], separators=(",", ":")), flush=True)
        validate(result)
        if variant == order[0]:
            previous = result
        else:
            compare(previous, result)


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def group(pairs, name):
    a, b, delta, percent = [], [], [], []
    for _, left, right in pairs:
        x, y = left[name], right[name]
        a.extend(x)
        b.extend(y)
        base, diff = median(x), median(y) - median(x)
        delta.append(diff)
        if base:
            percent.append(100 * diff / base)
    stats = dict(a95=p95(a), b95=p95(b), a50=median(a), b50=median(b),
                 delta=median(delta), delta95=p95(delta), wins=sum(d < 0 for d in delta),
                 low=min(delta), high=max(delta))
    if len(percent) == len(pairs):
        stats.update(pct=median(percent), pct95=p95(percent))
    else:
        stats.update(pct=None, pct95=None)
    return stats


def summarize(records):
    rows = {case: [] for case in CASES}
    truth = {}
    for expected, row in zip(schedule(), records, strict=True):
        case, batch, order, variant, result = row
        require((case, batch, order, variant) == expected, "missing or reordered arm")
        if variant == order[0]:
            current = {}
        current[variant] = result
        if variant == order[1]:
            a, b = current["A"], current["B"]
            compare(a, b)
            require(truth.setdefault(case, a["truth"]) == a["truth"], "batch drift")
            rows[case].append((order, a["metrics"], b["metrics"]))
    report = {}
    for case, pairs in rows.items():
        for name in sorted(pairs[0][1]):
            stats = {key: group([p for p in pairs if key in ("all", p[0])], name)
                     for key in ("all", "AB", "BA")}
            strata = (stats["AB"], stats["BA"])
            if name in REQUIRED - {"first_seen"}:
                limit = 10 if name.endswith("_bytes") else 5
                stats["risk"] = any(s["pct"] > limit if s["pct"] is not None else s["high"] > 0
                                    for s in strata)
            if (case, name) == ("primary", "walk"):
                stats["signal"] = all(s["pct"] <= -10 and s["delta"] <= -2 for s in strata)
            report[f"{case}.{name}"] = stats
    return report


def check():
    check_dependencies()
    binary = executable("debug")
    for args in (["--self-test"], ["--bin", str(binary)]):
        subprocess.run([sys.executable, "-B", HERE / "independent.py", *args], check=True, timeout=180)
    deadline = time.monotonic() + 180
    a, b = (arm(binary, "smoke", v, deadline) for v in "AB")
    compare(a, b)
    print("Synthetic native smoke passed", a["truth"])


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["check"]:
            check()
        case ["measure"]:
            measure()
        case ["summarize"]:
            print(json.dumps(summarize(map(json.loads, sys.stdin)), allow_nan=False, indent=2))
        case _:
            sys.exit("use check, measure or summarize")
