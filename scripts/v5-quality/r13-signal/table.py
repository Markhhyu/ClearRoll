"""Print G7 reported effects by chart without mixing strata or canceling checks."""
import argparse
import json
from pathlib import Path
from statistics import mean

ROLES = ("RGGB", "GRBG", "GBRG", "BGGR")


def summarize(chart):
    phases = [chart[role]["arms"] for role in ROLES]
    for arm in ("C", "M", "H", "D"):
        rows = [p[arm] for p in phases]
        print(arm, "miss/error/spill", *(sum(len(r[k]) for r in rows) for k in ("misses", "errors", "spill")),
              "wrong/total", sum(r["wrong"] for r in rows),
              sum(g["sign"][1] for r in rows for g in r["groups"].values()),
              "Y", max(r["dy"] for r in rows), "change", max(r["change"] for r in rows))
        for name in ("original", "extra"):
            print(name, "count/added/removed", *(sum(r[name][k] for r in rows)
                                                 for k in ("count", "added", "removed")))
        for tag in rows[0]["strata"]:
            subset = [r["strata"][tag] for r in rows]
            print(tag, sum(x["n"] for x in subset), "RGB/P/R-B/Y",
                  *("%.8f" % mean(x[k][0] for x in subset)
                    for k in ("rgb", "purple_mae", "cross_mae", "y_mae")),
                  "RGB improved/worse", *(sum(x["rgb"][j] for x in subset) for j in (1, 2)))
        for name in ("green", "other"):
            bands = [g[name] for r in rows for g in r["groups"].values()]
            n, excess, total = (sum(col) for col in zip(*bands, strict=True))
            print(name, n, excess, total/n if n else None)
        print("Y noise/bias", *(mean(g[k] for r in rows for g in r["groups"].values())
                                for k in ("y_noise", "y_bias")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    report = json.loads(args.evidence.read_bytes())
    for key in ("rv6", "wings", "rv7", "rv7w", "rv8", "rv8w"):
        if key in report:
            print(key)
            summarize(report[key])
