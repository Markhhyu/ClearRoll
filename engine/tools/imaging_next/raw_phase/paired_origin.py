"""Compare identical landed metadata and project the effect at the input to RCD.

Only consumes the fixed raw_phase records. No file import or renderer.
"""
from collections import Counter
from pathlib import Path
import json
from struct import pack, unpack

from analyze import decode_plane, inspect, planes, read, require
from phase_fixture import CASES

EVIDENCE = Path(__file__).resolve().parents[3] / "tests/imaging_next/raw_phase/observations.jsonl"


def as_float(word):
    return unpack("<f", pack("<I", word))[0]


def f32(number):
    return unpack("<f", pack("<f", number))[0]


def signal(raw, black, scale):
    # spk_bayer_rcd.comp signal(): compatible16, without recovered samples.
    # The input codes, black and their differences are small exact integers.
    return min(f32(max(raw - black, 0) * scale), 1.0)


def prove_pair(first, second):
    """Hold all recorded production fields except the Bayer plane fixed."""
    left_case, left, left_plane, left_truth = first
    right_case, right, right_plane, right_truth = second
    require(left_case.phase == right_case.phase[::-1], "CFA control")
    for arm in ("open", "unpack"):
        # fc_request is a counterfactual queried *using* the unavailable origin.
        states = [{k: v for k, v in item["libraw"][arm].items() if k != "fc_request"}
                  for item in (left, right)]
        require(states[0] == states[1], "different LibRaw metadata")
    meta = [{k: v for k, v in item["production"].items() if k != "bayer"}
            for item in (left, right)]
    require(meta[0] == meta[1], "different production metadata")
    _, _, top, left_edge, width, height, _ = meta[0]["geometry"]
    require((top, left_edge, width, height) == (2, 2, 39, 31), "pair landing")
    differing = {(top + i // width, left_edge + i % width)
                 for i, (a, b) in enumerate(zip(left_plane, right_plane, strict=True)) if a != b}
    varying = len(left_case.black) == 4
    patch = {(8, 8), (8, 9), (9, 8), (9, 9)}
    require(differing == (patch if varying else set()), "unexpected input differences")
    require((left_truth != right_truth) == varying, "black-level ambiguity control")
    return {"first": left_case.key, "second": right_case.key, "different_codes": len(differing),
            "identical_codes": width * height - len(differing),
            "required_black": [left_truth, right_truth]}


def assess(records):
    pairs = {}
    tally = Counter()
    peak = patch_peak = 0.0
    for case, row in zip(CASES, records, strict=True):
        item = inspect(case, row)
        p = row["production"]
        plane = decode_plane(p["bayer"], planes(case)[1])
        _, _, top, left, width, _, _ = p["geometry"]
        truth = item["black"]["truth"]
        reported = p["black"]
        scale = [as_float(v) for v in p["scale_bits"]]
        if (case.start, case.size) in (((1, 1), (40, 32)), ((2, 2), (39, 31))):
            group = (item["phase"], len(case.black))
            pairs.setdefault(group, {})[case.start] = (case, row, plane, truth)
        for i, raw in enumerate(plane):
            y, x = divmod(i, width)
            slot = 2 * (y % 2) + x % 2
            a = signal(raw, reported[slot], scale[slot])
            b = signal(raw, truth[slot], scale[slot])
            tally["positions"] += 1
            peak = max(peak, abs(a - b))
            if a != b:
                tally["changed"] += 1
                tally["higher" if a > b else "lower"] += 1
            if reported[slot] != truth[slot] and a == b:
                require(a == 0 or a == 1, "unexplained equal signal")
                tally["both_zero" if a == 0 else "both_one"] += 1
            if top + y in (8, 9) and left + x in (8, 9):
                require(raw == truth[slot] and b == 0, "patch truth")
                tally["black_sites"] += 1
                tally["positive_at_black"] += int(a > 0)
                patch_peak = max(patch_peak, a)
    require(len(pairs) == 8 and all(set(x) == {(1, 1), (2, 2)} for x in pairs.values()),
            "missing matched controls")
    matched = [prove_pair(group[(1, 1)], group[(2, 2)]) for _, group in sorted(pairs.items())]
    return {"landed_metadata_pairs": matched,
            "compatible16_input_arithmetic": {**tally, "peak": peak, "black_peak": patch_peak},
            "rendered": False}


if __name__ == "__main__":
    print(json.dumps(assess(read(EVIDENCE)), indent=2, sort_keys=True))
