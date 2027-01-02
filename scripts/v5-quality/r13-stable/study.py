"""Sealed one-shot acquisition or exact replay of G6. Record both material boundaries."""
import argparse
import json
from pathlib import Path
import subprocess

from assessment import score, compact
from panels import ROOT, SEALS, make, parameters, wings
from edges import series
from g2_report import resources, load
from metrics import require
from replay import digest, old


def sources():
    paths = [*sorted(ROOT.glob("*.py")), ROOT/"G6.md", Path(wings.__file__)]
    paths += [ROOT/(name+".json") for name in SEALS]
    return {p.name: digest(p) for p in paths}


def run(name, root, build=None):
    before = sources()
    params = parameters(name)
    if build:
        require(not subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all"],
                                            cwd=ROOT, timeout=10), "dirty capture")

    def grade(codes, phase, entries, frames):
        return score(codes, phase, entries, frames, params, wing=name == "rv7w")
    panel = series(root, build, *make(name, params), grade)
    receipt = root/"stable.json"
    state = dict(files=before, batch=digest(root/"complete.json"))
    require(sources() == before, "driver drift")
    if build:
        with receipt.open("x", encoding="utf-8", newline="\n") as fp:
            json.dump(state, fp, sort_keys=True)
    require(load(receipt) == state, "frozen receipt")
    result = dict(receipt=digest(receipt), guard=resources(root, ["atlas-"+r for r in old.ORDER]),
                  reference=max(max(v["drift"]) for v in panel.values()),
                  y=max(v["max_y"] for v in panel.values()),
                  sample=max(panel[role]["sample"] for role in old.LAYOUTS))
    require(result["sample"] <= 2e-7, "CFA")
    for role in old.LAYOUTS:
        result[role] = compact(panel[role])
    return result


def report(plain, wings_root):
    plans = [load(p/"plan.json") for p in (plain, wings_root)]
    for k in ("gpu", "device", "inputs", "source"):
        require(plans[0][k] == plans[1][k], "inconsistent capture")
    require(len({n for p in plans for n in p["arms"].values()}) == 10, "reused nonce")
    return dict(source=plans[0]["source"], rv7=run("rv7", plain), rv7w=run("rv7w", wings_root))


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
