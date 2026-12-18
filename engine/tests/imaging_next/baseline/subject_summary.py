"""Recompute the additive desktop batch from anonymous scalar observations."""

import json
import math
from pathlib import Path

from raw_checks import check
from subject_checks import ALIASES, COLD, cache, model, non_subject, steps


def observations(rows):
    """Pair before/after evidence. Fail closed on a missing or truncated operation."""
    stream = iter(rows)

    def read():
        row = next(stream, None)
        check(isinstance(row, dict), "missing record")
        return row

    check(read() == {"scope": "additive", "model": "ISNet", "version": "1.0.0"}, "batch")
    completed = 0
    blind = 0
    for sample in range(1, len(rows) + 1):
        if completed == 4:
            break
        accepted = []
        previous = None
        order = [(False, name) for name in steps(True)] + [(True, name) for name in COLD]
        for cold, name in order:
            start = read()
            check((start["sample"], start["cold"], start["start"]) == (sample, cold, name), "step order")
            meta = start["receipt"]
            check(
                all(
                    meta[k] is True
                    for k in ("params", "geometry", "fresh", "presented", "full", "srgb", "rgba16")
                )
                and meta["errors"] == 0
                and meta["draws"] > 0,
                "presentation",
            )
            arm = "E" if name == "redo" else ALIASES.get(name, name)[0]
            check(meta["readback"] == {"B": 0, "S": 1, "O": 1, "E": 2, "C": 2}[arm], "layers")
            log = meta["log"]
            check(not log["fallback"], "fallback")
            if arm in "SCE":
                check(model(log, cold) == "CPU", "provider")
            non_subject(name, log, previous)
            prior = 0 if cold or previous is None else previous["inference"]
            cache(name, cold, meta["hit"], log["inference"] - prior)
            previous = log
            inference = log["inference"]
            result = read()
            if "blind" in result:
                check(
                    not cold
                    and arm == "S"
                    and result["blind"] == sample
                    and (result["peak"] < 256 or not 0.02 <= result["nz"] / result["pixels"] <= 0.85),
                    "blind",
                )
                blind += 1
                break
            check(
                (result["sample"], result["cold"], result["step"]) == (sample, cold, name), "result order"
            )
            check(
                result["version"] > 0
                and result["renders"] > result["stale"] >= 0
                and result["strips"] > 0
                and result["draws"] == meta["draws"]
                and result["hit"] is meta["hit"]
                and result["cache"] == log["cache"]
                and result["inference"] == inference,
                "trace",
            )
            if arm in "SCE":
                check(result["provider"] == "CPU", "model")
            else:
                check("provider" not in result and "mask" not in result, "unexpected subject receipt")
            if name[0] in "SC":
                mask = result["mask"]
                check(0 < mask["area"] < 1 and 0.001 < mask["asymmetric"] <= 1, "coverage")
            accepted.append(result)
        else:
            completed += 1
            yield accepted
    check(
        completed == 4 and read() == {"completed": [2, 2], "blind": blind} and next(stream, None) is None,
        "incomplete",
    )


def surface(group, key):
    warm = {r["step"]: r[key] for r in group if not r["cold"]}
    same = [
        r[key]
        for r in group
        if r["cold"] or r["step"].endswith("3") or (r["step"] in ALIASES and r["step"] != "edit")
    ]
    check(len(same) == 21 and all(row == {"maximum": 0, "unequal": 0} for row in same), "exact")
    means = warm["B1"]["means"] + warm["B2"]["means"]
    check(len(means) == 3 and all(math.isfinite(v) and v > 64 for v in means), "blank")
    subjects = [warm[f"S{i}"] for i in range(3)]
    combos = [warm[f"C{i}"] for i in range(3)]
    pens = [warm[f"O{i}"] for i in range(3)] + [
        combos[0]["pen"],
        subjects[1]["pen"],
        subjects[2]["pen"],
        warm["edit"],
    ]
    signals = subjects + pens + [c[k] for c in combos for k in ("subject", "total")]
    check(all(256 <= s["peak"] <= 65535 and 64 <= s["nz"] <= s["pixels"] for s in signals), "response")
    check(all(p["far"] == 0 and 0 <= p["d"] <= 0.08 for p in pens), "stroke")
    check(all(0.02 <= s["nz"] / s["pixels"] <= 0.85 for s in subjects), "subject")
    _, flip, pan = subjects
    check(
        0.85 <= flip["aligned"] <= 1
        and (
            0 <= flip["offset"] < 0.05
            or (flip["offset"] >= 0.05 and flip["mirror_error"] <= 0.06 and flip["motion"] >= 0.08)
        ),
        "flip",
    )
    check(0.80 <= pan["aligned"] <= 1 and pan["aligned"] > pan["stationary"] >= 0, "pan")
    return {
        "exact": len(same),
        "min_peak": min(s["peak"] for s in signals),
        "min_changed": min(s["nz"] for s in signals),
        "max_distance": max(s["d"] for s in pens),
        "flip": flip["aligned"],
        "pan": pan["aligned"],
        "stationary": pan["stationary"],
    }


def summarize(rows):
    results = []
    for group in observations(rows):
        results.append(
            {
                "steps": len(group),
                "dropped": sum(row["stale"] for row in group),
                "display": surface(group, "display"),
                "tiff": surface(group, "tiff"),
            }
        )
    return results


if __name__ == "__main__":
    data = Path(__file__).with_name("subject_observations.jsonl")
    print(
        json.dumps(summarize([json.loads(line) for line in data.read_text(encoding="utf8").splitlines()]))
    )
