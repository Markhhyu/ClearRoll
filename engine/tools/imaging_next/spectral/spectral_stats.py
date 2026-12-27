"""S2a paired, per-location decision rule. No fitting or operational data."""

import itertools
import math

import numpy as np
from spectral_io import MODELS, MODES, NAMES, SCALES, SHAPES, require

SHAPE = (7, 32, 3)
MAIN = (0, 1, 4)
EPS = 1.0e-6
CHANNELS = "RGB"


def coordinate(q):
    light, row, layer = np.unravel_index(int(q), SHAPE)
    return [NAMES[light], SHAPES[row // 4], int(row % 4), CHANNELS[layer]]


def masks():
    light, row, layer = np.indices(SHAPE)
    yield "all", np.ones(SHAPE, dtype=bool)
    for i, name in enumerate(NAMES):
        yield name, light == i
    for j, name in enumerate(SHAPES):
        yield name, row // 4 == j
    for k, key in enumerate(CHANNELS):
        yield "layer_" + key, layer == k
    for i, name in enumerate(NAMES):
        for j, label in enumerate(SHAPES):
            yield name + "/" + label, (light == i) & (row // 4 == j)


def measures(delta, mask):
    require(delta.shape == mask.shape == SHAPE and mask.dtype == np.bool_, "mask")
    series = delta[mask]
    n = len(series)
    if not n:
        return None
    require(np.isfinite(series).all(), "invalid selection")
    magnitude = abs(series)
    order = np.sort(magnitude)
    where = np.flatnonzero(mask)[np.argmax(magnitude)]
    return {
        "n": n,
        "bias": math.fsum(series) / n,
        "mae": math.fsum(magnitude) / n,
        "p95": float(order[math.ceil(95 * n / 100) - 1]),
        "max": float(order[-1]),
        "where": coordinate(where),
    }


def check_improvement(joint, mode):
    """Use the same jointly valid locations in each comparison."""
    require(mode in MODES and list(joint) == [k for k, _ in masks()], "missing group")
    failed = []
    for label, row in joint.items():
        require(set(row) == {"H", "N", "L"}, "cohort")
        if any(value is None for value in row.values()):
            failed.append([label, "empty"])
            continue
        require(len({value["n"] for value in row.values()}) == 1 and row["N"]["n"] > 0, "unpaired")
        for baseline in ("H", "L"):
            ref = row[baseline]
            new = row["N"]
            if label == "all":
                diff = ref["mae"] - new["mae"]
                if (mode == "full" and diff < 0.01) or (mode != "full" and diff <= EPS):
                    failed.append([label, baseline, "mae"])
                for tail in ("p95", "max"):
                    if new[tail] > ref[tail]:
                        failed.append([label, baseline, tail])
            else:
                for field in ("mae", "p95"):
                    if new[field] - ref[field] > EPS:
                        failed.append([label, baseline, field])
    return failed


def to_ev(truth, pred):
    require(truth.shape == SHAPE and pred.shape == (6, *SHAPE), "coverage")
    require(np.isfinite(truth).all() and np.isfinite(pred).all(), "nonfinite input")
    valid = (pred > 0) & (truth > 0)
    base = np.broadcast_to(truth, valid.shape)
    diff = np.full(pred.shape, np.nan, dtype=np.float64)
    diff[valid] = np.log2(pred[valid] / base[valid])
    require(np.array_equal(np.isfinite(diff), valid), "EV domain")
    return valid, diff


def compare(truth, pred, mode):
    valid, diff = to_ev(truth, pred)
    common = np.all(valid[list(MAIN)], axis=0)
    new_invalid = (~valid[1]) & (valid[0] | valid[4])
    bad = np.flatnonzero(new_invalid)
    joint = {}
    individual = {}
    denominators = {}
    for name, mask in masks():
        joint[name] = {MODELS[i]: measures(diff[i], mask & common) for i in MAIN}
        individual[name] = {k: measures(diff[i], mask & valid[i]) for i, k in enumerate(MODELS)}
        denominators[name] = {
            "layers": int(mask.sum()),
            "primary": int(np.sum(mask & common)),
            "new_invalid": int(np.sum(mask & new_invalid)),
            "pair_n": {
                MODELS[a] + "/" + MODELS[b]: int(np.sum(mask & valid[a] & valid[b]))
                for a, b in itertools.combinations(range(6), 2)
            },
        }
    failed = check_improvement(joint, mode)
    if len(bad):
        failed.append(["all", "new_invalid"])
    types = {}
    for label, values in [("target", truth), *zip(MODELS, pred, strict=True)]:
        types[label] = {
            "negative": int(np.sum(values < 0)),
            "zero": int(np.sum(values == 0)),
            "positive": int(np.sum(values > 0)),
            "invalid_sites": [coordinate(i) for i in np.flatnonzero(values <= 0)],
        }
    return {
        "stats": joint,
        "own_valid": individual,
        "domain": denominators,
        "signs": types,
        "new_invalid": [coordinate(i) for i in bad],
        "blockers": failed,
    }


def changes(truth, pred):
    """Rank shifts for the primary trio. Require common support across all endpoint variants."""
    rows = [to_ev(t, p) for t, p in zip(truth, pred, strict=True)]
    common = np.all(np.stack([v[list(MAIN)] for v, _ in rows]), axis=(0, 1))
    summary = {}
    for a, b in itertools.combinations(MAIN, 2):
        label = MODELS[a] + "/" + MODELS[b]
        data = []
        for name, mask in masks():
            keep = common & mask
            values = []
            for _, diff in rows:
                if keep.any():
                    x = measures(diff[a], keep)["mae"]
                    y = measures(diff[b], keep)["mae"]
                    values.append(-1 if x - y < -EPS else 1 if x - y > EPS else 0)
                else:
                    values.append(None)
            data.append([name, int(keep.sum()), *values])
        summary[label] = data
    return summary


def paired_effect(truth, pred):
    valid, diff = to_ev(truth, pred)
    lines = {}
    for a, b in ((0, 1), (0, 2), (1, 3), (2, 3), (4, 5), (0, 4), (1, 4)):
        key = MODELS[a] + "/" + MODELS[b]
        lines[key] = {}
        for name, mask in masks():
            together = mask & valid[a] & valid[b]
            lines[key][name] = {
                "first": measures(diff[a], together),
                "second": measures(diff[b], together),
                "only_first": int(np.sum(mask & valid[a] & ~valid[b])),
                "only_second": int(np.sum(mask & ~valid[a] & valid[b])),
            }
    return lines


def endpoint_ranks(results):
    """Ranks at each endpoint on the actual three-way population used in its gate."""
    output = {}
    for a, b in itertools.combinations(("H", "N", "L"), 2):
        line = []
        for name, _ in masks():
            steps = []
            for mode in MODES:
                row = results[mode]["stats"][name]
                m, n = row[a], row[b]
                if m is None or n is None:
                    steps.append([0, None])
                else:
                    require(m["n"] == n["n"], "pair mismatch")
                    gap = m["mae"] - n["mae"]
                    steps.append([m["n"], -1 if gap < -EPS else 1 if gap > EPS else 0])
            line.append([name, *steps])
        output[a + "/" + b] = line
    return output


def evaluate(data):
    report = {}
    for scale in SCALES:
        pred = np.swapaxes(data[scale], 1, 2)
        targets = data["target"]
        require(pred.shape == (3, 6, 7, 32, 3) and targets.shape == (3, *SHAPE), "grid")
        results = {}
        for k, mode in enumerate(MODES):
            row = compare(targets[k], pred[k], mode)
            row["ablation"] = paired_effect(targets[k], pred[k])
            results[mode] = row
        report[scale] = {
            "endpoint": results,
            "rank": changes(targets, pred),
            "actual_rank": endpoint_ranks(results),
        }
    report["retain"] = all(not report[s]["endpoint"][m]["blockers"] for s in SCALES for m in MODES)
    return report
