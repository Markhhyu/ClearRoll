"""Run the external synthetic 1.2 target with validation enabled on lavapipe."""

import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import gpu_trace
from raw_pairs import check
from raw_study import unique_fields


def parse(output, enabled):
    check(
        not re.search(r"validation error|sync-hazard|VUID-", output, re.IGNORECASE),
        "Vulkan validation error",
    )
    snapshots = []
    active = None
    for line in output.splitlines():
        if line == "snapshot begin":
            check(active is None, "nested snapshot")
            active = {"CRVK": [], "CRGPU": []}
        elif line == "snapshot end":
            check(active is not None and len(active["CRVK"]) == 1, "missing counters")
            check(bool(active["CRGPU"]) == enabled, "wrong diagnostic mode")
            snapshots.append((active["CRVK"][0], active["CRGPU"]))
            active = None
        elif line.startswith(("CRVK ", "CRGPU ")):
            check(active is not None, "logging during workload")
            kind, payload = line.split(" ", 1)
            active[kind].append(json.loads(payload, object_pairs_hook=unique_fields))
    check(len(snapshots) == 3 and active is None, "incomplete snapshots")
    for (prev, _), (curr, _) in itertools.pairwise(snapshots):
        check(curr["arm"] == "C" and curr["api"] == 0x402000 and curr["pushes"] == 0, "unexpected 1.2 path")
        check(
            curr["dispatches"] == prev["dispatches"] + 1 and curr["submits"] > prev["submits"],
            "missing work",
        )
    return snapshots


def verify_queries(snapshots):
    # CRVK's RAW validator intentionally requires the laptop vendor. Keep that
    # check intact and check this smaller, device-independent workload here.
    for seq, (counters, rows) in enumerate(snapshots):
        header, *events = rows
        check(header["t"] == "snap" and header["seq"] == seq and not header["err"], "bad capture")
        check(
            header["events"] == len(events) and all(r["i"] == i for i, r in enumerate(events)),
            "partial trace",
        )
        cap, supported = gpu_trace._parse_capability(header["cap"])
        cal = gpu_trace._parse_calibration(header["cal"])
        if not seq:
            print("timestamp bits", cap["queue_valid_bits"], "calibrated", cal["available"])
            if not supported:
                print("SKIP timestamp durations:", cap["reason"])
            continue
        kernels = [r for r in events if r["t"] == "ker"]
        submits = {r["bid"]: r for r in events if r["t"] == "sub"}
        check(len(submits) == counters["submits"] - snapshots[seq - 1][0]["submits"], "lost submission")
        check(len(kernels) == 1 and "spk_split_probe" in kernels[0]["name"], "missing probe")
        kernel = kernels[0]
        parent = submits[kernel["bid"]]
        check(parent["dispatches"] == 1 and parent["queue"] == "compute", "wrong parent")
        if not supported:
            check(all(r["gpu"] is None for r in events), "unexpected timestamp")
            continue
        kt = gpu_trace._parse_ker_gpu(kernel["gpu"], cap["query_capacity"])
        pt = gpu_trace._parse_sub_gpu(parent["gpu"], cap["query_capacity"])
        check(pt["queries"] == 4 and kt["qstart"] == 2 and kt["qend"] == 3, "wrong query layout")
        window = parent["cpu"]["end_ns"] - parent["cpu"]["start_ns"]
        span, _ = gpu_trace._tick_span(
            pt["start_tick"], pt["end_tick"], window, cap["period_ns"], cap["queue_valid_bits"]
        )
        mask = (1 << cap["queue_valid_bits"]) - 1
        a, b = ((kt[k] - pt["start_tick"]) & mask for k in ("start_tick", "end_tick"))
        check(a <= b <= span, "unbounded kernel")


def main(build):
    env = dict(os.environ, CLEARROLL_RESEARCH_ARM="C", SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
    env.pop("CLEARROLL_GPU_TRACE", None)
    runs = []
    for enabled in (False, True):
        if enabled:
            env["CLEARROLL_GPU_TRACE"] = "1"
        result = subprocess.run(
            [build / "trace_smoke", build / "study/engine/resources/vulkan"],
            env=env,
            cwd=build,
            timeout=90,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        if result.returncode or re.search(
            r"validation error|sync-hazard|VUID-", result.stdout, re.IGNORECASE
        ):
            print(result.stdout, file=sys.stderr)
            raise SystemExit(1)
        runs.append(parse(result.stdout, enabled))
    check([s[0] for s in runs[0]] == [s[0] for s in runs[1]], "changed workload")
    verify_queries(runs[1])
    print("Synthetic Vulkan uploads, dispatches and readbacks matched.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
