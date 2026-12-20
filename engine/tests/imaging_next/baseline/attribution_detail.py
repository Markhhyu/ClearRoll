"""Account for each endpoint using means. Inspect slow actions without summing quantiles."""

import json
import sys
from pathlib import Path
from statistics import median

import attribution as model
import attribution_summary as study
from raw_checks import check

# Prefixes here are display labels. Each leaf must occur exactly once.
COMMON = {
    "state": model.STATE,
    "tail": ["liveCanvas", "fullCanvas"],
    "postLive": ["toExposure", "toArm"],
    "timer": ["delay", "timerExcess"],
}
PER_TIER = {
    "schedule": ["descriptor"],
    "keys": ["keysSent", "keysReady"],
    "parameters": ["cloneStart", "cloned", "grade", "gradeWire"],
    "bridge": ["bridgeGap"],
    "rust": ["cmdClone", "headerCopy", "encodeDrop"],
    "transport": ["conn", "pipeGap"],
    "parse": ["host.parse", "host.paramsCopy"],
    "worker": ["host.enqueue", "host.queue", "host.dispatch", "host.profiles", "host.viewRequest"],
    "mask": ["host.unpack", "host.snapshot", "host.prepare", "host.preRender"],
    "render": ["host.localRecord", "host.otherViewRecord", "host.packAndGpuFlush", "host.readback"],
    "return": ["host.reply", "decode", "fetch", "bytes", "reply", "received"],
    "residual": ["rustOther", "host.renderGap"],
}


def collapse(row, endpoint):
    leaves = model.decompose(row, row[4])[endpoint]
    groups = {k: sum(leaves.pop(key, 0) for key in keys) for k, keys in COMMON.items()}
    for tier in model.TIERS[: endpoint + 1]:
        for group, keys in PER_TIER.items():
            groups[tier + "." + group] = sum(leaves.pop(tier + "." + key) for key in keys)
    check(not leaves and sum(groups.values()) == row[endpoint], "incomplete grouping")
    return groups


def report(data):
    for i, label in enumerate(("first", "final")):
        vectors = {
            arm: [collapse(row, i) for batch in data["ticks"] for row in batch[arm]] for arm in model.ARMS
        }
        # Equal action counts by design; mean of block differences equals difference of grand means.
        levels = {arm: {k: sum(r[k] for r in group) for k in group[0]} for arm, group in vectors.items()}
        scale = model.BLOCKS * study.plan.REPS * 1000
        for a, b in study.PAIRS:
            deltas = {k: levels[b][k] - levels[a][k] for k in levels[a]}
            yield {
                "endpoint": label,
                "contrast": b + "-" + a,
                "meanMs": sum(deltas.values()) / scale,
                "componentsMs": {k: v / scale for k, v in deltas.items()},
            }
    for arm in model.ARMS:
        samples = [r for b in data["ticks"] for r in b[arm]]
        slow = [r for r in samples if r[0] >= 500000]
        rest = [r for r in samples if r[0] < 500000]

        def conditional(rows):
            if not rows:
                return None
            profiles = [model.decompose(r, r[4])[0] for r in rows]
            return {k: median(p[k] for p in profiles) / 1000 for k in profiles[0]}

        yield {
            "arm": arm,
            "slowPlain": sum(r[0] >= 500000 for b in data["plain"] for r in b[arm]),
            "slowTimed": len(slow),
            "slowStageMediansMs": conditional(slow),
            "otherStageMediansMs": conditional(rest),
            "overlapCount": sum(model.diagnostics(r)["overlap"] > 0 for r in samples),
            "thumbBeforeCanvas": sum(r[-1][0] < r[1] for r in samples),
            "thumbCompleteAtObservation": sum(r[-1][2] > 0 for r in samples),
            "saveInFlight": sum(model.diagnostics(r)["saveBeforeSubmit"] > 0 for r in samples),
            "timerExcessUs": [
                median(r[7][2] - r[7][1] - 400000 for r in samples),
                max(r[7][2] - r[7][1] - 400000 for r in samples),
            ],
        }


if __name__ == "__main__":
    data = study.parse(study.ref.read_records(Path(sys.argv[1])))
    stops = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))
    result = study.summary(data, stops)
    for record in report(data):
        print(
            json.dumps(
                dict(
                    record,
                    passed=result["passed"],
                    status=result["fallback_action"],
                    nonAdditive="arm" in record,
                ),
                allow_nan=False,
            )
        )
    sys.exit(0 if result["passed"] else 2)
