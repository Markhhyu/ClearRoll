"""Print equal-weight summaries of each chart without conflating them or canceling failures."""
from argparse import ArgumentParser
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13"))

from g2_report import load
from joint_study import STAGES
from metrics import require
from replay import old


def rows(panel):
    phases = [panel[role] for role in old.LAYOUTS]
    for arm in STAGES[2:]:
        checks = [phase["checks"][arm] for phase in phases]
        original, extra = [[sum(c[k][m] for c in checks) for m in ("count", "removed", "added")]
                           for k in ("original", "extra")]
        hits = 144-sum(len(c["misses"]) for c in checks)
        for c in checks:
            for key in ("original", "extra"):
                entry = c[key]
                require(entry["count"] == entry["added"]+entry["shared"], "breach decomposition")
        print(arm, hits, original, extra, "Y", max(c["dy"] for c in checks),
              "outside", max(c["outside"] for c in checks), "native", max(c["native"] for c in checks))
    for kind in phases[0]["groups"]:
        buckets = [phase["groups"][kind] for phase in phases]
        error = np.mean([v["mae"] for v in buckets], axis=0)
        print(kind, "detections", np.sum([v["detections"] for v in buckets], axis=0))
        print("D/L/R", np.round(error[:3], 7))
        for arm in STAGES[2:]:
            group = [v["arms"][arm] for v in buckets]
            excess = np.sum([v.get("excess", [])[:2] for v in group], axis=0)
            print(arm, "excess", excess, "wrong/n", np.sum([v["sign"] for v in group], axis=0),
                  "better/worse", np.sum([v["vs_g4"] for v in group], axis=0),
                  "green/other", [np.sum([v[s][:2] for v in group], axis=0).tolist()
                                  for s in ("green", "other")])
        for key in ("purple_mae", "cross_mae", "y_mae", "pair_purple_mae", "pair_cross_mae"):
            if key in buckets[0]["reference"]:
                print(key, np.round(np.mean([[v["reference"][key]]+
                      [v["arms"][a]["extra"][key] for a in STAGES[2:]] for v in buckets], axis=0), 8))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    report = load(args.input)
    for name in ("rv5", "rv5s", "rv6", "rv6x"):
        print(name, report[name].get("status", "regression"))
        rows(report[name])
