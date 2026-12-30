"""Write only numeric timing and approved labels from validated synthetic experiments."""
import csv
import json
from pathlib import Path
import sys

from summarize import check, reduce_report


def export(crossover, paired, output):
    rows = []
    source = None
    for path, bridge in ((crossover, False), (paired, True)):
        raw = json.loads(path.read_text(encoding="utf8"))
        reduce_report(raw, bridge=bridge)
        source = source or raw["digest"]
        check(source == raw["digest"], "different inputs")
        for r in raw["rows"]:
            ident = ["bridge" if bridge else r["mode"], r["block"], r.get("variant") or r["arm"]]
            rows.append(ident + [r["first"], r["total"], r["usage"]["private_mib"],
                                 r["p50"], r["p95"], r["peak"], r["stalls"]] + r["timing"])
    with output.open("x", encoding="utf8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["mode", "block", "arm", "first", "total", "private_mib",
                         "p50", "p95", "max", "over_50"] + [f"step_{n}" for n in range(5, 53)])
        writer.writerows(rows)


if __name__ == "__main__":
    export(*map(Path, sys.argv[1:]))
