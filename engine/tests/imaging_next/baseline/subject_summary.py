"""Recompute the paired or full desktop batch from anonymous scalar observations."""

import json
import math
from pathlib import Path

import subject_gpu as gpu
from raw_checks import check
from subject_checks import ALIASES, COLD, cache, model, non_subject, steps


def observations(rows, *, paired, local=False, stopped=False):
    """Pair before/after evidence. Fail closed on a missing or truncated operation."""
    check(not stopped or (local and not paired), "R0 diagnostic only")
    stream = iter(rows)

    def read():
        row = next(stream, None)
        check(isinstance(row, dict), "missing record")
        check(not {"failure", "stop", "interrupted"}.intersection(row), "aborted operation")
        return row

    scope = "additive" if paired else "including refinement"
    header = {"scope": scope, "model": "ISNet", "version": "1.0.0"}
    if local:
        header["route"] = "local-pv2"
    check(read() == header, "batch")
    completed = 0
    blind = 0
    for sample in range(1, len(rows) + 1):
        if completed == 4:
            break
        accepted = []
        previous = None
        order = [(False, name) for name in steps(paired)] + [(True, name) for name in COLD]
        for cold, name in order:
            start = read()
            check(
                (start.get("sample"), start.get("cold"), start.get("start")) == (sample, cold, name),
                "step order",
            )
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
            check(meta["readback"] == {"B": 0, "S": 1, "R": 1, "O": 1, "E": 2, "C": 2}[arm], "layers")
            log = meta["log"]
            check(not log["fallback"], "fallback")
            if arm in "SCER":
                check(model(log, cold) == "CPU", "provider")
            non_subject(name, log, previous)
            prior = 0 if cold or previous is None else previous["inference"]
            check(log["inference"] >= prior, "inference counter")
            if local:
                gpu.path(name, meta["gpu"], hit=meta["hit"])
            (gpu.cache if local else cache)(name, cold, meta["hit"], log["inference"] - prior)
            previous = log
            inference = log["inference"]
            diagnostic = read().copy() if name == "R0" else None
            if stopped and diagnostic is not None:
                check(sample == 1 and not cold, "first failure")
                gpu.check_stop(accepted, diagnostic, next(stream, None))
                check(next(stream, None) is None, "continued after stop")
                yield accepted, diagnostic
                return
            result = read()
            if "blind" in result:
                check(not local, "blind fixed sample")
                check(
                    not cold
                    and name in ("S0", "S1", "S2")
                    and result["blind"] == sample
                    and (result["peak"] < 256 or not 0.02 <= result["nz"] / result["pixels"] <= 0.85),
                    "blind",
                )
                blind += 1
                break
            check(
                (result.get("sample"), result.get("cold"), result.get("step")) == (sample, cold, name),
                "result order",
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
            if arm in "SCER":
                check(result["provider"] == "CPU", "model")
            else:
                check("provider" not in result and "mask" not in result, "unexpected subject receipt")
            if name[0] in "SCR":
                mask = result["mask"]
                check(0 < mask["area"] < 1 and 0.001 < mask["asymmetric"] <= 1, "coverage")
            if name == "R0":
                change = result["refinement"]
                check(4 <= change["peak"] <= 255 and change["n"] >= 64, "refinement")
                if local:
                    gpu.zones(diagnostic, failed=False)
                    for key in ("display", "tiff"):
                        diagnostic[key] = {
                            k: v
                            for k, v in diagnostic[key].items()
                            if k not in ("near_peak", "near_n", "far_n")
                        }
                fields = (
                    ("refinement", "display", "tiff", "mask")
                    if local
                    else ("refinement", "display", "tiff")
                )
                check(
                    diagnostic == {k: result[k] for k in fields}
                    and all("failure" not in result[k] for k in ("display", "tiff")),
                    "refinement diagnostic",
                )
            if name == "reset":
                check("mask" not in result, "unexpected reset preview")
            accepted.append(result)
        else:
            completed += 1
            yield accepted
    check(
        completed == 4 and read() == {"completed": [2, 2], "blind": blind} and next(stream, None) is None,
        "incomplete",
    )


def surface(group, key, *, paired):
    warm = {r["step"]: r[key] for r in group if not r["cold"]}
    same = [
        r[key]
        for r in group
        if r["cold"] or r["step"].endswith("3") or (r["step"] in ALIASES and r["step"] != "edit")
    ]
    check(
        len(same) == (21 if paired else 22) and all(row == {"maximum": 0, "unequal": 0} for row in same),
        "exact",
    )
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
    if not paired:
        pens.append(warm["R0"])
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


def summarize(rows, *, paired=True, local=False):
    results = []
    for group in observations(rows, paired=paired, local=local):
        results.append(
            {
                "steps": len(group),
                "dropped": sum(row["stale"] for row in group),
                "display": surface(group, "display", paired=paired),
                "tiff": surface(group, "tiff", paired=paired),
            }
        )
    return results


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--full", action="store_true", help="require optical R0, its diagnostic and reset")
    source.add_argument(
        "--gpu-local",
        choices=("stop", "repeat", "paired", "fixed", "control"),
        help="recheck local PV2 evidence",
    )
    args = parser.parse_args()
    name = "subject_refined" if args.full else "subject_observations"
    if args.gpu_local:
        name = "subject_gpu_" + args.gpu_local
    data = Path(__file__).with_name(name + ".jsonl")
    rows = [json.loads(line) for line in data.read_text(encoding="utf8").splitlines()]
    if args.gpu_local in ("stop", "repeat"):
        ((prefix, diagnostic),) = observations(rows, paired=False, local=True, stopped=True)
        print(json.dumps(dict(status="failed R0", accepted=len(prefix), diagnostic=diagnostic)))
        raise SystemExit(2)
    paired = not args.full and args.gpu_local != "fixed"
    print(json.dumps(summarize(rows, paired=paired, local=bool(args.gpu_local))))
