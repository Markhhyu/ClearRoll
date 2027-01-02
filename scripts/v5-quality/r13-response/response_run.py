"""RV10 physical acquisition and offline replay share the same scoring."""
import argparse
import json
from pathlib import Path
import subprocess

from response import G8
from weak_color import G7
from response_grade import compact, score
from panels import ROOT as G6, crossing_chart, wings
from edges import series
from g2_report import resources, load
from metrics import require
from replay import digest, old

ROOT = Path(__file__).resolve().parent
SEALS = {"rv10": "d567d000b74ad9971c299bc98129f56ac2d52d950ca76e8ddb14cd355f298644",
         "rv10w": "3748436c7d36fbf850ac972433f9a035ba2a801e972a184844e94c2b0eeb3a62"}


def sources():
    paths = [*ROOT.glob("*.py"), ROOT/"G9.md", *G8.glob("*.py"), *G7.glob("*.py"), *G6.glob("*.py"), Path(wings.__file__)]
    paths += [ROOT/(name+".json") for name in SEALS]
    return {p.relative_to(ROOT.parent).as_posix(): digest(p) for p in sorted(paths)}


def parameters(name):
    recipe = ROOT/(name+".json")
    require(digest(recipe) == SEALS[name], "sealed recipe")
    rows = load(recipe)["groups"]
    require(len(rows) == 8 and all(len(g) == 13 and .58 <= g[11] <= 1.30 and .022 <= g[10] <= .050
                                    and abs(g[12]) <= .65 and 2 <= abs(g[7]) <= 6 for g in rows)
            and sorted(g[0] for g in rows) == [0, 0, 1, 1, 2, 2, 3, 3]
            and sorted(g[0] for g in rows if g[8] == 0) == list(range(4))
            and sorted(g[8] for g in rows) == [0]*4+[1]*2+[2]*2
            and sum(g[11] <= .8 for g in rows) >= 4
            and sum(g[5] <= .05 for g in rows) == 6
            and all(g[5] <= .05 for g in rows if not g[8])
            and {g[7] % 2 for g in rows if g[0] >= 2 and not g[8]} == {0, 1}
            and len({g[9] for g in rows}) == 8, "coverage")
    return rows


def run(name, root, build=None):
    before = sources()
    groups = parameters(name)
    wing = name == "rv10w"
    if build:
        require(not subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all"],
                                            cwd=ROOT, timeout=20), "dirty capture")

    def grade(codes, phase, entries, frames):
        return score(codes, phase, entries, frames, groups, wing=wing)
    data = wings.chart_data(groups) if wing else crossing_chart(groups)
    panel = series(root, build, *data, grade)
    receipt = root/"response.json"
    record = dict(files=before, batch=digest(root/"complete.json"))
    require(sources() == before, "driver drift")
    if build:
        with receipt.open("x", encoding="utf-8", newline="\n") as fp:
            json.dump(record, fp, sort_keys=True)
    require(load(receipt) == record, "frozen receipt")
    result = dict(receipt=digest(receipt), guard=resources(root, ["atlas-"+r for r in old.ORDER]),
                  reference=max(max(v["drift"]) for v in panel.values()),
                  y=max(v["max_y"] for v in panel.values()),
                  sample=max(panel[role]["sample"] for role in old.LAYOUTS))
    require(result["sample"] <= 2e-7, "CFA")
    for role in old.LAYOUTS:
        result[role] = dict(arms=compact(panel[role]))
    return result


def report(cross, wing):
    plans = [load(root/"plan.json") for root in (cross, wing)]
    for k in ("gpu", "device", "inputs", "source"):
        require(plans[0][k] == plans[1][k], "inconsistent capture")
    require(len({v for p in plans for v in p["arms"].values()}) == 10, "duplicate nonce")
    require(len({g[9] for name in SEALS for g in parameters(name)}) == 16, "duplicate seed")
    return dict(source=plans[0]["source"], rv10=run("rv10", cross), rv10w=run("rv10w", wing))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=(*SEALS, "report"))
    parser.add_argument("batch", type=Path)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--second", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.mode == "report":
        if not args.second or not args.output or args.capture:
            parser.error("report requires two existing batches and a new output")
        result = report(args.batch.resolve(), args.second.resolve())
        with args.output.open("x", encoding="utf-8", newline="\n") as fp:
            json.dump(result, fp, allow_nan=False, indent=1)
            fp.write("\n")
    else:
        run(args.mode, args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
