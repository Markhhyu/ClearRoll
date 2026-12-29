"""Reduce only complete crossover batches. No local paths or raw device identifiers."""
from collections import defaultdict
import itertools
import json
import math
from pathlib import Path
import re
from statistics import median
import sys

ORDERS = ("TQR", "QRT", "RTQ", "RQT", "QTR", "TRQ")


def check(value, condition):
    if not value:
        raise ValueError(condition)


def planned():
    return [(mode, i, arm) for mode in ("resident", "upload", "transfer")
            for i, order in enumerate(ORDERS) for arm in order
            if mode != "transfer" or arm == "T"]


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def sensor_identity(line, *, gated=False):
    check(isinstance(line, str) and len(line.splitlines()) == 1, "single GPU expected")
    name, driver, gpu, temp, used, capacity = line.split(", ")
    check(name.startswith("NVIDIA ") and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", driver), "GPU identity")
    gpu, temp, used, capacity = map(float, (gpu, temp, used, capacity))
    check(all(map(finite, (gpu, temp, used, capacity))) and 0 <= gpu <= 100
          and 0 <= used <= capacity and capacity > 0, "sensor data")
    if gated:
        check(temp < 80 and used < capacity * .84, "GPU budget")
    return name, driver, capacity


def validate_backend(row, device):
    """Read selected devices and exact counts, not substrings of device enumeration logs."""
    mode, arm, data = row["mode"], row["arm"], row["backend"]
    upload = mode != "resident"
    count = 53 if upload else 1
    if arm == "T":
        # WebGPU may redact the model. Do not infer or require an exact device name.
        check(isinstance(data, dict) and data["vendor"] == "nvidia" and data["fallback"] is False
              and not data.get("error") and data["upload"] is upload
              and data["format"] in ("bgra8unorm", "rgba8unorm"), "WebGPU device or mode")
        for k, expected in dict(count=53, last=52, writes=count,
                                loads=53 if mode == "transfer" else 1).items():
            check(type(data[k]) is int and data[k] == expected, "WebGPU counts")
        return data["architecture"], data["format"], data.get("device", ""), data["ua"]

    check(isinstance(data, list) and all(isinstance(x, str) for x in data), "native log")

    def line(prefix):
        matches = [s for s in data if s.startswith(prefix)]
        check(len(matches) == 1, "missing or duplicate native receipt")
        return matches[0]

    if arm == "Q":
        selected = line("Qt ")
        suffix = " upload " + str(upload).lower()
        check(f' Vulkan QRhiDriverInfo(deviceName="{device}" ' in selected
              and selected.endswith("deviceType=Discrete)" + suffix), "Qt selected device")
        check(line("QRhi::finish successes ") == "QRhi::finish successes 53"
              and line("updates ") == f"updates 52 textures {count}", "Qt counts")
        return selected.removesuffix(suffix)
    selected = line("adapter=")
    check(selected.startswith(f'adapter="{device}" backend=Vulkan type=DiscreteGpu ')
          and " present=Fifo " in selected and "width: 960, height: 640" in selected,
          "Rust selected device or surface")
    check(line("mode=") == f"mode={mode} frames=53 uploads={count}", "Rust counts")
    return selected.partition(" origin=")[0]


def validate_batch(report, bridge=False):
    # Even a 42-row partial.json lacks the final sensor reading and elapsed time.
    check(report["pilot"] is None and finite(report["seconds"]) and 0 < report["seconds"] <= 900,
          "pilot or incomplete batch")
    check(re.fullmatch(r"[0-9a-f]{64}", report["digest"]), "source digest")
    identity = sensor_identity(report["before"])
    check(sensor_identity(report["after"]) == identity, "final GPU identity")
    pairs = [("transfer", i, arm) for i, order in enumerate(("AB", "BA", "BA", "AB", "AB", "BA"))
             for arm in order]
    plan = pairs if bridge else planned()
    blocks = list(dict.fromkeys((mode, i) for mode, i, _ in plan))
    for (mode, block, gpu, cpu), expected in zip(report["loads"], blocks, strict=True):
        check(type(block) is int and (mode, block) == expected, "sensor coverage")
        check(sensor_identity(gpu, gated=True) == identity and finite(cpu) and 0 <= cpu <= 100,
              "GPU changed or invalid CPU load")
    rows = report["rows"]
    key = "variant" if bridge else "arm"
    check([(x["mode"], x["block"], x[key]) for x in rows] == plan, "order or count")
    hz = rows[0]["hz"]
    devices = {}
    for row in rows:
        check(type(row["hz"]) is int and row["hz"] == hz > 1 and type(row["block"]) is int
              and row["endpoint"] == "fence", "display or endpoint")
        if bridge:
            meta = row["backend"]
            shared = row["variant"] == "B"
            check(row["arm"] == "T" and meta["paired"] is True and meta["shared"] is shared
                  and meta["stamps"] == 52 and meta["released"] == (52 if shared else 0), "handoff")
        else:
            check(row.get("variant") is None and not (row["arm"] == "T" and
                  (row["backend"].get("paired") or row["backend"].get("shared"))), "mixed runs")
        backend = validate_backend(row, identity[0])
        check(devices.setdefault(row["arm"], backend) == backend, "backend changed")
        readings, warm = row["timing"], row["warm"]
        check(len(readings) == 48 and len(warm) == 4, "incomplete timing")
        timings = readings + warm + [row[k] for k in ("first", "total", "p50", "p95", "peak")]
        check(all(finite(x) and x > 0 for x in timings), "invalid timing")
        # drive.py rounds each component to 0.001 ms.
        check(row["first"] + sum(readings + warm) <= row["total"] + .03
              and row["total"] <= 45000, "run duration")
        usage = row["usage"]
        check(type(usage["processes"]) is int and usage["processes"] > 0
              and all(finite(usage[k]) and usage[k] >= 0 for k in ("rss_mib", "private_mib")),
              "memory sample")
        for sample, n in zip(row["checks"], (0, 1, 4, 52), strict=True):
            check(all(type(sample[k]) is int for k in ("step", "maximum", "above_one", "differing_pixels"))
                  and sample["step"] == n and sample["above_one"] == 0
                  and 0 <= sample["differing_pixels"] <= 960 * 640 - 32 * 32
                  and sample["maximum"] == int(sample["differing_pixels"] > 0), "pixels")
        check(row["p50"] == median(readings) and row["p95"] == sorted(readings)[45], "percentile")
        check(row["peak"] == max(readings) and type(row["stalls"]) is int
              and row["stalls"] == sum(x > 50 for x in readings), "tail")
    check(sum(row["total"] for row in rows) <= 1000 * report["seconds"] + .03, "batch duration")


def reduce_report(report, bridge=False):
    try:
        validate_batch(report, bridge)
    except (KeyError, TypeError, OverflowError, AttributeError) as error:
        raise ValueError("missing or malformed crossover evidence") from error
    rows = report["rows"]
    hz = rows[0]["hz"]
    samples = defaultdict(list)
    checked = 0
    for row in rows:
        checked += len(row["checks"])
        label = row["variant"] if bridge else row["mode"] + "-" + row["arm"]
        samples[label].append(row)
    results = {}
    for label, group in samples.items():
        results[label] = dict(
            **{k: round(median(t[k] for t in group), 3) for k in ("first", "total", "p50", "p95")},
            peak=max(t["peak"] for t in group), stalls=sum(t["stalls"] for t in group),
            processes=[min(t["usage"]["processes"] for t in group),
                       max(t["usage"]["processes"] for t in group)],
            private=round(median(t["usage"]["private_mib"] for t in group), 1),
            # RSS can count shared pages repeatedly across processes.
            rss=round(median(t["usage"]["rss_mib"] for t in group), 1),
            p95s=[t["p95"] for t in group])
    pairs = {}
    compare = [("B", "A")] if bridge else [
        (mode + "-" + arm, mode + "-T") for mode in ("resident", "upload") for arm in "QR"]
    for name, base in compare:
        values = [a - b for a, b in zip(results[name]["p95s"], results[base]["p95s"], strict=True)]
        # Exact enumeration of six-block pairs; descriptive only.
        boost = sorted(median(x) for x in itertools.product(values, repeat=6))
        pairs[name] = dict(delta=round(median(values), 3), faster=sum(x < 0 for x in values),
                           interval=[round(boost[math.ceil(q*len(boost))-1], 3) for q in (.025, .975)])
    return dict(runs=len(rows), steps=len(rows)*48, hz=hz, interval=round(1000/hz, 3),
                checked=checked, maximum=max(x["maximum"] for r in rows for x in r["checks"]),
                groups=results, pairs=pairs)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    report = json.loads(path.read_text(encoding="utf8"))
    result = reduce_report(report, bridge="--bridge" in sys.argv[3:])
    print(json.dumps(result, indent=2))
    if len(sys.argv) > 2:
        with Path(sys.argv[2]).open("x", encoding="utf8") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
