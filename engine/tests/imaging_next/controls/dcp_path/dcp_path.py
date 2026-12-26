"""RAW-04 diagnostic controls. Only 'capture' launches a host."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import numpy as np

from dcp_evidence import CHANNELS, load
from dcp_fixture import H, W, canonical, digest, fixture, inputs_at, local, require
from dcp_rpc import ARMS, OUTPUTS, capture

COLD = ("G0", "Gplus", "Gplus", "Gz", "G0")


def check(mode, arm, inputs, output):
    item = load(mode, arm, inputs, output)
    return {"mode": mode, "arm": arm, "device": item["device"],
            "raw_config": [row["open"]["raw_config"] for row in item["samples"]],
            "frames": [{k: digest(blob) for k, blob in row["raw"].items()}
                       for row in item["samples"]]}


def invariant(opened):
    """Only profile metadata and path-specific RAW configuration can vary."""
    meta = {k: v for k, v in opened["metadata"].items() if k != "profile"}
    return canonical(dict(opened, metadata=meta, raw_config=None))


def describe(t):
    return {key: t[key] for key in ("algorithm", "matrix", "wb")}


def compare(batches):
    refs = {}
    for mode in ("X", "T"):
        batch = batches[mode]
        first = batch["G0"]
        baseline = invariant(first["samples"][0]["open"])
        for arm in ARMS:
            item = batch[arm]
            require(item["device"] == first["device"] and item["command"] == first["command"],
                    "device, build or resources changed")
            for i, sample in enumerate(item["samples"]):
                require(invariant(sample["open"]) == baseline, "effective decode differs")
                if mode == "T":
                    orig = batches["X"][arm]["samples"][i]
                    require(orig["raw"] == sample["raw"] and
                            canonical(orig["open"]) == canonical(sample["open"]), "X/T drift")
                    if "T" in sample:
                        t = sample["T"]
                        ref = refs.setdefault(t["backend"], t)
                        require(canonical(describe(t)) == canonical(describe(ref)),
                                "WB, matrix or actual interpolation changed")
                        if t["backend"] == "cpu":
                            require(t["pre"] == ref["pre"], "CPU pre-sidecar drift")
        for i, arm in enumerate(COLD):
            same = batch["R"]["samples"][i]
            cold = batch[arm]["samples"][0]
            require(same["raw"] == cold["raw"] and canonical(same["open"]) == canonical(cold["open"]),
                    "same-session vs cold " + arm)
        s = {a: item["samples"][0] for a, item in batch.items()}
        for group in (("G0", "Gz"), ("C0", "Cplus", "Gplus", "Gw")):
            require(len({canonical(s[a]["open"]["raw_config"]) for a in group}) == 1,
                    "RAW configuration differs within path")
        for a, b in (("G0", "Gz"), ("Cplus", "Gplus"), ("Gw", "Gplus")):
            require(s[a]["raw"] == s[b]["raw"], "output mismatch " + a + "/" + b)
        for a, b in (("C0", "G0"), ("Cplus", "Gplus")):
            require(canonical(s[a]["open"]["metadata"]["profile"])
                    == canonical(s[b]["open"]["metadata"]["profile"]), "profile cross-arm drift")
        cct = [s[a]["open"]["metadata"]["profile"]["white_point_k"]
               for a in ("Cplus", "Gplus", "Gw", "Gz")]
        require(len(set(cct)) == 1, "profile white point drift")
        for name in OUTPUTS:
            require(s["C0"]["raw"][name] != s["Cplus"]["raw"][name], "inactive sentinel")
    x, t = batches["X"]["G0"], batches["T"]["G0"]
    require(Path(x["command"][0]) != Path(t["command"][0]) and x["command"][1:] == t["command"][1:] and
            dict(x["device"], version=t["device"]["version"]) == t["device"],
            "X/T mismatched resources or device")
    observations = [s["T"] for item in batches["T"].values() for s in item["samples"] if "T" in s]
    require(len(observations) == 10 and sum(t["backend"] == "cpu" for t in observations) == 5 and
            sum(t["look_pixels"] for t in observations) == 4 * W * H, "installation counts")
    return {"observed_installations": len(observations), "cpu": describe(refs["cpu"]),
            "gpu": describe(refs["gpu"]), "pre_sidecar_sha256": digest(refs["cpu"]["pre"]),
            "raw_config": {k: s[k]["open"]["raw_config"] for k in ("G0", "C0")},
            "max_half_error": max(t.get("max_half_error", 0.) for t in observations),
            "observed_look_pixels": sum(t["look_pixels"] for t in observations)}


def decompose(samples, method):
    """Identical pixel / channel across four arms, signed before subtraction."""
    dtype = {"render_linear_print": "<f4", "render_view": "<u2", "render_source": "u1"}[method]

    def rgb(arm):
        blob = samples[arm]["samples"][0]["raw"][method]
        return np.frombuffer(blob, dtype).reshape(H, W, -1)[..., :3].astype(
            np.float64 if dtype == "<f4" else np.int32)

    g0, c0, cplus, gplus = map(rgb, ("G0", "C0", "Cplus", "Gplus"))
    terms = {"total": gplus - g0, "decode_path": c0 - g0,
             "direct_table": cplus - c0, "residual": gplus - cplus}
    require(not np.any(terms["residual"]), "Gplus and Cplus differ")
    opposite = ((terms["direct_table"] < 0) & (terms["decode_path"] > 0)) | (
        (terms["direct_table"] > 0) & (terms["decode_path"] < 0))
    out = {"unit": "linear ProPhoto RGB" if dtype == "<f4" else "integer code",
           "channels": CHANNELS, "pixels": W * H, "opposing_channels": int(opposite.sum()),
           "fully_cancelled_channels": int((opposite & (terms["total"] == 0)).sum()),
           "path_resolved_on_input": bool(np.any(terms["decode_path"])),
           "tie_fields": ["y", "x", "channel", *terms]}
    for key, term in terms.items():
        peak = np.abs(term).max().item()
        # If peak=0 all components tie at zero for this term, the other signed
        # amounts are recoverable from the retained original frames.
        ties = "all_zero" if peak == 0 else [
            [int(y), int(x), "RGB"[c], *(a[y, x, c].item() for a in terms.values())]
            for y, x, c in np.argwhere(np.abs(term) == peak)]
        out[key] = {"min": term.min().item(), "max": term.max().item(), "max_abs": peak,
                    "nonzero_channels": int(np.count_nonzero(term)),
                    "nonzero_pixels": int(np.count_nonzero(np.any(term != 0, axis=2))),
                    "worst_ties": ties}
    return out


def verify(inputs, root):
    root = local(root)
    batches = {}
    for mode in ("X", "T"):
        base = local(root / mode)
        require({p.name for p in base.iterdir()} == set(ARMS), "arm inventory")
        batches[mode] = {arm: load(mode, arm, inputs, base / arm) for arm in ARMS}
    observations = compare(batches)
    return {"scope": "RAW-04 synthetic controls; independent instrumentation check required",
            "inputs": inputs_at(inputs), "processes": 14, "frames_per_build": 33,
            "device": {mode: batch["G0"]["device"] for mode, batch in batches.items()},
            "mismatched_model_applied": True, "observations": observations,
            "outputs": {method: decompose(batches["X"], method) for method in OUTPUTS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="cmd", required=True)
    cmds.add_parser("fixture").add_argument("inputs", type=Path)
    verify_cmd = cmds.add_parser("verify")
    verify_cmd.add_argument("inputs", type=Path)
    verify_cmd.add_argument("root", type=Path)
    for name in ("capture", "check"):
        sub = cmds.add_parser(name)
        sub.add_argument("mode", choices=("X", "T"))
        sub.add_argument("arm", choices=tuple(ARMS))
        if name == "capture":
            sub.add_argument("host", type=Path)
            sub.add_argument("resources", type=Path)
            sub.add_argument("--timeout", type=float, default=90)
        sub.add_argument("inputs", type=Path)
        sub.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.cmd == "fixture":
        result = fixture(args.inputs)
    elif args.cmd == "verify":
        result = verify(args.inputs, args.root)
    else:
        if args.cmd == "capture":
            capture(args.mode, args.arm, args.host, args.resources, args.inputs,
                    args.output, args.timeout)
        result = check(args.mode, args.arm, args.inputs, args.output)
    sys.stdout.buffer.write(canonical(result) + b"\n")


if __name__ == "__main__":
    main()
