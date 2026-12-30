"""Recheck one local batch including private RGB anchors. No device or RAW access."""
import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np

from cell import SIZE, Stop, check, compare, digest
from cross_cell import (PLAN, PRODUCT, check_reference, describe, frame_path, load,
                        probe_rows, readings, signature, verify_probe)
from replay import number, samples


def aligned(item, desc):
    return all(type(item[k]) is type(v) and item[k] == v for k, v in desc.items())


def window(rows, previous, capacity, tag):
    for index, r in enumerate(rows):
        now = number(r["ts_mono_s"])
        if not index:
            start = now - r["gap_s"]
            check(previous < start, "order")
            previous = start
        total = number(r["vram_total_mib"])
        capacity = capacity or total
        check(r["tag"] == tag and type(r["seq"]) is int and r["seq"] == index + 1
              and r["stage"] == "idle"
              and 0 < now - previous <= 1 and abs(now - previous - r["gap_s"]) < 1e-6
              and abs(now - start - r["elapsed_s"]) < 1e-6, "idle_sequence")
        if (r["breach_flags"] == ["cpu_load_breach"] and index == len(rows) - 1
                and r["complete"] is False and r["idle_cpu_limit_pct"] == 40
                and 40 <= number(r["cpu_load_pct"]) <= 100):
            # Identify the terminating point, without echoing the private batch tag.
            n = 1 if tag.endswith("_idle1") else 2
            raise Stop(f"idle_{n}_sample_{index + 1}_cpu_load_breach")
        check(r["breach_flags"] == [] and r["complete"] is (index == len(rows) - 1), "idle_sequence")
        check(r["on_ac"] is True and 0 <= number(r["temp_c"]) < 85 and r["budget_mib"] == 3100
              and min(number(r["physical_mib"]), number(r["commit_mib"])) > 16384
              and all(0 <= number(r[key]) < 40 for key in ("gpu_load_pct", "cpu_load_pct"))
              and total == capacity and number(r["vram_used_mib"]) > 0
              and r["vram_used_mib"] + 3100 + math.ceil(total * .05) < math.floor(total * .78),
              "idle_budget")
        previous = now
    check(rows and rows[-1]["ts_mono_s"] - rows[0]["ts_mono_s"] >= 30, "idle_duration")
    return previous, capacity


def verify_process(out, manifest, i, frozen, pids):
    d = describe(manifest, i)
    folder = out / d["tag"]
    result = load(folder / "result.json")
    pid = result["pid"]
    lifetime = pid, number(result["started"])
    check(type(pid) is int and pid > 0 and lifetime not in pids and lifetime[1] > 0
          and result["closed"] is True and 0 < number(result["seconds"]) < 88
          and result["device"] == manifest["device"].split(",")[0] and result["math"]
          and frozen.setdefault("math", result["math"]) == result["math"]
          and aligned(result, d), "process")
    pids.add(lifetime)
    for seq, (frame, p) in enumerate(zip(result["frames"], probe_rows(folder, i, 2), strict=True), 1):
        check(signature(frame) == signature(load(folder / f"{seq}.json"))
              and aligned(frame, dict(**d, pid=pid, seq=seq, generation=2 * i + seq))
              and signature(frame["probe"]) == signature(p), "frame")
        check(frozen.setdefault("recipe", frame["recipe"]) == frame["recipe"], "cold_recipe")
        cached = frame["cached"]
        check(type(cached) is bool and (not cached or seq == 2), "cold_cache")
        verify_probe(p, d, seq, cached, frozen)
        file = frame_path(out, manifest, i, seq)
        check(digest(file) == frame["pixels"], "pixel_identity")
        rgb = np.fromfile(file, "<u2").reshape(SIZE[1], SIZE[0], 3)
        check(np.ptp(rgb) > 0, "constant")
        check_reference(out, manifest, i, seq, rgb, frozen)
    if i >= 2:
        path = out / "linear.bin"
        pin = digest(path)
        check(path.stat().st_size == SIZE[0] * SIZE[1] * 12
              and frozen.setdefault("linear", pin) == pin, "linear_reference")
        if i == 2:
            check(np.isfinite(np.fromfile(path, "<f4")).all(), "nonfinite")
    return result


def pair(out, manifest, i):
    def read(index):
        return np.fromfile(frame_path(out, manifest, index, 1), "<u2").reshape(SIZE[1], SIZE[0], 3)
    return compare(read(i - 1), read(i))


def monitor(folder, previous, capacity, desc):
    rows = readings(folder / "samples.jsonl")
    now, total = samples(rows, previous, capacity)
    exit_point = next(r for r in rows if r["exit_code"] is not None)
    host = load(folder / "result.json")
    check(rows[4]["ts_mono_s"] <= number(host["started"])
          and host["started"] + number(host["seconds"]) <= exit_point["ts_mono_s"], "host_window")
    check(rows[0]["ts_mono_s"] - rows[0]["gap_s"] - previous >= 3
          and all(r["tag"] == desc["tag"] for r in rows)
          and exit_point["ts_mono_s"] - rows[4]["ts_mono_s"] < 119
          and now - exit_point["ts_mono_s"] < 5, "budget")
    return now, total


def review(out):
    manifest = load(out / "manifest.json")
    check(manifest["product"] == PRODUCT, "product")
    start = previous = manifest["start"]
    capacity = None
    for n in (1, 2):
        tag = f"{manifest['batch']}_idle{n}"
        previous, capacity = window(readings(out / (tag + ".jsonl")), previous, capacity, tag)
    frozen, pids, pairs = {}, set(), []
    for i in range(len(PLAN)):
        d = describe(manifest, i)
        folder = out / d["tag"]
        check(load(folder / "expected.json") == frozen, "prior")
        previous, capacity = monitor(folder, previous, capacity, d)
        verify_process(out, manifest, i, frozen, pids)
        if i % 2:
            pairs.append(pair(out, manifest, i))
            if i == 1 and pairs[0]["changed"] == 0:
                check(not (out / "linear.bin").exists()
                      and all(not (out / describe(manifest, n)["tag"]).exists() for n in range(2, 12)),
                      "extra_process")
                break
    final = load(out / "complete.json")
    check(previous < final["end"] < start + 1800 and final["manifest"] == signature(manifest)
          and final["pairs"] == pairs and final["processes"] == 2 * len(pairs), "final")
    return pairs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    try:
        print(json.dumps(review(parser.parse_args().batch)))
    except Exception as exc:
        print("rejected", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
