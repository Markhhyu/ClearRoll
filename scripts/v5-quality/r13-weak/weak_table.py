"""Recheck G8 admission and summarize stratified results from saved JSON."""
import argparse
import json
from pathlib import Path

EPS = .000003
ROLES = ("RGGB", "GRBG", "GBRG", "BGGR")
OLD = ("rv6", "wings", "rv7", "rv7w", "rv8", "rv8w")


def read(path):
    return json.loads(path.read_bytes())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def admission(data, side):
    rows = data["rv8w"]["BGGR"]["witnesses"]

    def change(i, fraction=1.):
        item = rows[str(i)]
        return item["T"]["purple_mae"]-fraction*item["M"]["purple_mae"]

    check(change(43, .9) <= 0 and min(change(7), change(52)) < -EPS and change(61) <= EPS, "targets")
    for name in OLD:
        for role in ROLES:
            t = data[name][role]["arms"]["T"]
            check(not (t["new_noise"] or t["errors"] or t["spill"] or t["wrong"])
                  and t["change"] <= .060+EPS and t["dy"] <= 2e-6, name+" "+role)
    check(len(data["charts"]) == 5, "legacy count")
    for phases in data["charts"].values():
        for role in ROLES:
            check(phases[role]["exact"] == [72]*3, "legacy regions")
    check(len(data["analytic"]) == 15, "analytic count")
    for row in data["analytic"]:
        for area in ("D", "L", "R", "A"):
            for key in ("worse_mae", "worse_peak"):
                check(not row["areas"][area][key][2], "analytic drift")
    check(side["n"] == 192, "side coverage")
    s = side["results"]
    for kind in ("gray", "gap", "half", "full"):
        m, t = s[kind+"-M"], s[kind+"-T"]
        check(not (t["accepted"] or t["spill"]) and t["reverse"] <= m["reverse"]
              and t["any_reverse"] <= m["any_reverse"], "side "+kind)
    check(not (s["gray-changes"]["changed"] or s["gap-changes"]["added"]
               or s["full-changes"]["worse"]), "negative controls")


def table(name, chart):
    for key in ("M", "W", "R", "T"):
        arms = [chart[role]["arms"][key] for role in ROLES]
        print(name, key, "misses, errors, spill, new noise/bias, wrong",
              *(sum(len(a[k]) for a in arms) for k in ("misses", "errors", "spill", "new_noise")),
              sum(a["wrong"] for a in arms))
        for rule in ("original", "extra"):
            print(rule, "count, added, removed", *(sum(a[rule][k] for a in arms)
                                                    for k in ("count", "added", "removed")))
        for tag in arms[0]["strata"]:
            rows = [a["strata"][tag] for a in arms]
            n = sum(r["n"] for r in rows)
            print(tag, n, "RGB, P, R-B, Y", *("%.8f" % (sum(r[k][0]*r["n"] for r in rows)/n)
                                               for k in ("rgb", "purple_mae", "cross_mae", "y_mae")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("controls", type=Path)
    parser.add_argument("side", type=Path)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    controls = read(args.controls)
    admission(controls, read(args.side))
    print("development checks OK")
    if args.evidence:
        proof = read(args.evidence)
        for label in ("rv9", "rv9w"):
            table(label, proof[label])
    else:
        for label in OLD:
            table(label, controls[label])
