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
REQUIRED = STEADY | {"insert", "update", "flip", "first_seen", "db_bytes", "wal_bytes", "wal_flip_bytes"}
# Rows, pick %, clustered by path, production upserts per batch.
SHAPES = {"primary": (100000, 20, False, 1000), "sparse": (100000, 2, False, 1000),
          "cluster": (100000, 60, True, 1000), "small": (6000, 20, False, 300),
          "smoke": (1500, 60, False, 60)}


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
    output = subprocess.run([binary, case, variant], check=True, timeout=min(180 if case == 'smoke' else 5400, remaining),
                            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL).stdout
    require(len(output.splitlines()) == 1, "unexpected stdout")
    return json.loads(output)


def identity(result, case, variant):
    b = variant == "B"
    d = result["diagnostics"]
    truth = result["truth"]
    for obj in (result, d):
        require((obj["case"], obj["arm"]) == (case, variant), "mislabelled arm")
    n, pct, clustered, batch = SHAPES[case]
    picks = n * pct // 100
    require(d["fixture"] == dict(rows=n, pick_percent=pct, clustered=clustered, write_batch=batch)
            and d["seed"] == 65080, "fixture drift")
    require((truth["rows_initial"], truth["picks_initial"], truth["pick_pages_initial"],
             truth["snapshot_pages_initial"], truth["rows_final"]) ==
            (n, picks, math.ceil(picks / 500), math.ceil(n / 1000), n + 3 * batch), "workload drift")
    require(d["index_present_final"] is b and d["schema_version"] == "3"
            and d["sqlite_version"] == "3.55.0" and d["integrity_check"] == "ok"
            and d["foreign_key_faults"] == 0 and d["journal_mode"] == "wal", "schema")
    require(d["warmed"] == ["first", "deep", "walk", "snapshot", "control"], "warmup")
    for field in ("rollback", "lock"):
        require(d[field]["pool_cache_empty_after_error"] is True
                and d[field]["pool_cache_reopened_after_retry"] is True, field)
    wal = d["wal_flip"]
    frames = wal["full_checkpoint"]["log_frames"]
    require(wal["truth_preserved"] is True and wal["truncate_before"]["wal_bytes_after"] == 0
            and frames == wal["frames_from_wal_bytes"] > 0
            and result["metrics"]["wal_flip_bytes"] ==
            [wal["wal_bytes"]] == [32 + frames * (24 + wal["page_size"])], "WAL accounting")
    for name in ("first", "deep", "control"):
        plan = result["plans"][name]
        require(isinstance(plan, list) and plan and all(isinstance(x, str) and x for x in plan), name)
        uses = any("entries_flag_path" in x for x in plan)
        require(uses == d["plans_index_usage"][name + "_uses_entries_flag_path"]
                and (b or not uses), "plan mismatch")
    build = result["index_build"]
    if b:
        require(isinstance(build, dict) and build["stmt"] == "CREATE INDEX entries_flag_path ON entries(flag,path)"
                and all(type(build[k]) in (int, float) and 0 < build[k] < math.inf
                        for k in ("ms", "space_bytes", "wal_bytes"))
                and build["db_bytes_after"] - build["db_bytes_before"] == build["space_bytes"],
                "missing or inconsistent index cost")
    else:
        require(build is None, "unexpected index")


def validate(result):
    for field in ("truth", "plans", "diagnostics"):
        require(result[field], f"missing {field}")
    metrics = result["metrics"]
    require(REQUIRED == metrics.keys(), "missing protection metric")
    for key, values in metrics.items():
        require(isinstance(values, list) and values, key)
        count = 3 if key in STEADY | {"insert", "update", "flip"} else 1
        require(len(values) == count, key)
        require(all(type(x) in (int, float) and math.isfinite(x)
                    and (x >= 0 if key.endswith("_bytes") else x > 0)
                    for x in values), key)


def compare(a, b, case):
    identity(a, case, "A")
    identity(b, case, "B")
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
    deadline = time.monotonic() + 43200
    binary = executable("release")
    for case, batch, order, variant in schedule():
        result = arm(binary, case, variant, deadline)
        print(json.dumps([case, batch, order, variant, result], separators=(",", ":")), flush=True)
        validate(result)
        identity(result, case, variant)
        if variant == order[0]:
            current = {}
        current[variant] = result
        if variant == order[1]:
            compare(current["A"], current["B"], case)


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
    plans = {case: {"A": [], "B": []} for case in CASES}
    costs = {case: [] for case in CASES}
    for expected, row in zip(schedule(), records, strict=True):
        case, batch, order, variant, result = row
        require((case, batch, order, variant) == expected, "missing or reordered arm")
        if variant == order[0]:
            current = {}
        current[variant] = result
        if variant == order[1]:
            a, b = current["A"], current["B"]
            compare(a, b, case)
            costs[case].append(b["index_build"])
            for arm_name, data in current.items():
                if data["plans"] not in plans[case][arm_name]:
                    plans[case][arm_name].append(data["plans"])
            require(truth.setdefault(case, a["truth"]) == a["truth"], "batch drift")
            rows[case].append((order, a["metrics"], b["metrics"]))
    report = {}
    for case, pairs in rows.items():
        report[f"{case}.plans"] = plans[case]
        report[f"{case}.index_build"] = {
            key: dict(median=median(c[key] for c in costs[case]), p95=p95([c[key] for c in costs[case]]))
            for key in ("ms", "space_bytes", "wal_bytes")
        }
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


def replay(archive):
    """Expand only the fixed study schedule, then verify every original decoded record."""
    import hashlib

    rows = []
    for expected, sample in zip(schedule(), archive["samples"], strict=True):
        case, batch, order, variant, metrics, cost = sample
        require(expected == (case, batch, order, variant), "sample schedule")
        result = dict(archive["templates"][case + "." + variant], metrics=metrics)
        if variant == "B":
            result["index_build"] = dict(result["index_build"], ms=cost)
        else:
            require(cost is None, "unexpected build cost")
        rows.append([case, batch, order, variant, result])
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    require(hashlib.sha256(encoded).hexdigest() == archive["sha256"], "archive digest")
    return summarize(rows)


def check():
    check_dependencies()
    binary = executable("debug")
    for args in (["--self-test"], ["--bin", str(binary)]):
        subprocess.run([sys.executable, "-B", HERE / "independent.py", *args], check=True, timeout=180)
    deadline = time.monotonic() + 180
    a, b = (arm(binary, "smoke", v, deadline) for v in "AB")
    compare(a, b, "smoke")
    print("Synthetic native smoke passed", a["truth"])


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["check"]:
            check()
        case ["measure"]:
            measure()
        case ["summarize"]:
            print(json.dumps(summarize(map(json.loads, sys.stdin)), allow_nan=False, indent=2))
        case ["replay"]:
            print(json.dumps(replay(json.load(sys.stdin)), allow_nan=False, indent=2))
        case _:
            sys.exit("use check, measure, summarize or replay")
