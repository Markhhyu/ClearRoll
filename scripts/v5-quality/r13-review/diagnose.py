"""Offline only. Diagnose a specific failed G5 run without issuing a capture receipt."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13"))

from edges import assess
from g2_report import load, resources
from joint_report import compact, regression
from joint_scene import generate, groups
from joint_study import evaluate, run
from metrics import require
from replay import digest, old


PLANS = ("2c26864161b1b1de1d0336f069b16b3fa0079234ad9ee8aa52eaa494918a875f",
         "918854f522a58448b1c2b31e57f8bb2813b15cb9fd71bdd1dad6c00588b45939")


def read_failure(root, plan, gate):
    require(not any((root/file).exists() for file in ("complete.json", "report.json")), "unexpected receipt")
    lines = gate.read_bytes().splitlines()
    start, end = [json.loads(lines[i]) for i in (0, -1)]
    require(start["event"] == "acquired" and end["event"] == "released" and end["exit"] == 1
            and start["run"] == end["run"] == "R13-G5-rv6x"
            and b"ValueError: drift" in lines, "missing failure")
    image, entries = generate("rv6x")
    params = groups("rv6x")
    require(image.tobytes() == (root/"atlas.f32").read_bytes() and
            digest(root/"atlas.f32") == plan["atlas"], "target drift")

    def score(raw, phase, entries, frames):
        return evaluate(raw, phase, entries, frames, params)

    values = {role: assess(root, role, plan, image, entries, score) for role in old.ORDER}
    require(all(v["mode"] == values["RGB"]["mode"] for v in values.values()), "mode")
    return values


def diagnose(g4, primary, failed, gate):
    roots = (primary, failed)
    require(tuple(digest(p/"plan.json") for p in roots) == PLANS, "different plans")
    plans = [load(p/"plan.json") for p in roots]
    for key in ("gpu", "device", "source", "inputs"):
        require(plans[0][key] == plans[1][key], "different initial inputs")
    require(len({v for p in plans for v in p["arms"].values()}) == 10, "nonce")
    data = dict(source=plans[0]["source"], **regression(g4))
    for name, root, plan in zip(("rv6", "rv6x"), roots, plans, strict=True):
        results = run(name, root) if name == "rv6" else read_failure(root, plan, gate)
        item = dict(status="complete" if name == "rv6" else "failed-drift-diagnostic-only",
                    plan=digest(root/"plan.json"), atlas=plan["atlas"],
                    guard=resources(root, ["atlas-"+role for role in old.ORDER]),
                    reference_max=max(max(r["drift"]) for r in results.values()),
                    sample_max=max(results[r]["sample"] for r in old.LAYOUTS),
                    y_max=max(r["max_y"] for r in results.values()))
        if name == "rv6":
            item["receipt"] = digest(root/"complete.json")
        else:
            item["failure_log"] = digest(gate)
            item["monitor"] = [digest(root/f"atlas-{role}.jsonl") for role in old.ORDER]
        require(item["sample_max"] <= 2e-7, "sample drift")
        for role in old.LAYOUTS:
            item[role] = compact(results[role])
        data[name] = item
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("g4", "primary", "failed", "gate", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.failed.resolve()):
        parser.error("keep failed capture read-only")
    result = diagnose(args.g4, args.primary, args.failed, args.gate)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
