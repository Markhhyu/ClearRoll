"""RAW-03C grouped diagnostics on the frozen anonymous scalar table."""
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import mean
import sys

import diagnostics
import paired_table
from reference import IDS

SEEN = dict(zip(IDS, (1, 8, 4, 1, 8, 6, 2, 7, 9, 8, 3, 1), strict=True))
NEW = {"N01": 5}
ARMS = ("A", "C", "D", "D2")


def schedule():
    for frame in (*SEEN, *NEW):
        for mode in ("ref", "flat", "none", "pos", "neg", "fz", "film"):
            if mode == "flat" and frame != "S01":
                continue
            if mode == "neg" and frame not in ("S01", "S02", "S09", "S10", "N01"):
                continue
            for arm in (("A",) if mode in ("ref", "flat", "fz") else ARMS):
                yield frame, mode, arm


def colour_guard(warm, a, zero):
    """Compare mean Oklab vectors. Hue at effectively zero chroma is unknown."""
    def delta(other):
        if warm["hue"] is None or other["hue"] is None:
            return None, None
        r, s = warm["chroma"], other["chroma"]
        angle = math.radians(warm["hue"] - other["hue"])
        ab = math.hypot(r - s, 2 * math.sqrt(r * s) * math.sin(angle / 2))
        return ab, math.hypot(ab, warm["light"] - other["light"])

    low = min(v["chroma"] for v in (warm, a, zero)) < .015
    ab, distance = delta(a)
    z_ab, z_distance = delta(zero)
    return dict(low=low, ab=ab, distance=distance, zero_ab=z_ab, zero_distance=z_distance,
                veto=ab is None or (not low and (ab > .006 or distance > .020)))


def findings(rows):
    for mode in ("none", "pos", "film", "neg"):
        for split, groups in (("seen", SEEN), ("new", NEW)):
            for arm in ARMS:
                by_group = defaultdict(list)
                rates = defaultdict(list)
                frames = {}
                for k, group in groups.items():
                    if (k, mode, "A") not in rows:
                        continue
                    row, a = rows[k, mode, arm], rows[k, mode, "A"]
                    ref = rows[k, "fz" if mode == "film" else "ref", "A"]
                    flags = (diagnostics.flags(row, a, k == "S01" and mode == "none")
                             if arm != "A" else [])
                    color = colour_guard(row["warm"], a["warm"], ref["warm"])
                    if arm != "A" and color["veto"]:
                        flags.append("perceptual")
                    rates[group].append(row["new"] / row["pixels"])
                    by_group[group].append((row["new"] - a["new"]) / row["pixels"])
                    frames[k] = dict(flags=flags, color=color, reduced=row["new"] < a["new"])
                changes = [mean(values) for values in by_group.values()]
                yield dict(split=split, mode=mode, arm=arm, groups=len(changes),
                           reductions=sum(v < 0 for v in changes),
                           new_rate=mean(mean(values) for values in rates.values()),
                           frame_reductions=sum(v["reduced"] for v in frames.values()),
                           change=mean(changes), frames=frames)


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf8", newline="") as stream:
        table = paired_table.read(stream, plan=schedule)
    print(json.dumps(list(findings(table)), allow_nan=False))
