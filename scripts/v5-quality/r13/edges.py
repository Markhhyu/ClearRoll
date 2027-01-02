"""Offline replay, or a separate five-route physical quality batch for R-13 G2."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess as sp

import numpy as np

from capture import ACTIVE, HERE, clear_of_known_jobs, launch, materials, owns_gate
from physical import prepare
from replay import chart, digest, dump, old, require, validate
from edge_scene import generate
from edge_score import evaluate
from sealed import HELD


def assess(root, role, plan, image, entries, score):
    folder = root/f"atlas-{role}"
    data = old.read_batch(folder, role, frame_bytes=image.nbytes)
    mode, hashes, sample, frames = old.unpack_image(data, role, plan["arms"][role], plan["gpu"], image)
    drift = validate(frames)
    o = frames[0]
    max_y = max(float(abs((frame.astype(float)-o) @ chart.LUMA).max()) for frame in frames)
    bounds = [int(np.sum((frame <= 0) | (frame >= 1))) for frame in frames]
    require(max_y <= 2e-6 and not any(bounds), "luminance or boundary")
    result = dict(mode=mode, hashes=hashes, sample=sample, drift=drift, max_y=max_y, bounds=bounds)
    if role != "RGB":
        codes = np.frombuffer(data["mosaic.u16"], dtype="<u2").reshape(image.shape[:2])
        result.update(score(codes, old.LAYOUTS[role], entries, frames))
    return result


def run(root, build):
    image, entries = generate(HELD)
    return series(root, build, image, entries, evaluate)


def series(root, build, image, entries, score):
    if build:
        gpu, device, env = prepare()
        root.mkdir()
        image.tofile(root/"atlas.f32")
        plan = dict(gpu=gpu, device=device, arms={r: secrets.token_hex(16) for r in old.ORDER},
                    inputs=materials(build), atlas=digest(root/"atlas.f32"),
                    source=sp.check_output(["git", "rev-parse", "HEAD"], cwd=HERE, text=True).strip())
        (root/"plan.json").write_bytes(dump(plan).encode())
    else:
        plan = json.loads((root/"plan.json").read_bytes(), object_pairs_hook=old.decode_unique)
    require(plan["device"]["backend"] == "physical" and plan["device"]["profile"] == "quality-only"
            and tuple(plan["arms"]) == old.ORDER and len(set(plan["arms"].values())) == 5, "plan")
    require((root/"atlas.f32").read_bytes() == image.tobytes() and digest(root/"atlas.f32") == plan["atlas"], "atlas")
    results = {}
    for role, nonce in plan["arms"].items():
        if build:
            print("capture", role, flush=True)
            launch(build, root, f"atlas-{role}", nonce, env, quality_only=True)
        result = assess(root, role, plan, image, entries, score)
        results[role] = result
        require(result["mode"] == results["RGB"]["mode"], "probe drift")
    if build:
        require(owns_gate(ACTIVE) and clear_of_known_jobs() and plan["inputs"] == materials(build), "drift")
        (root/"report.json").write_bytes(dump(results).encode())
    require((root/"report.json").read_bytes() == dump(results).encode(), "replay")
    receipt = {n: digest(root/n) for n in ("plan.json", "report.json", *(f"atlas-{r}.jsonl" for r in old.ORDER))}
    if build:
        (root/"complete.json").write_bytes(dump(receipt).encode())
    require(json.loads((root/"complete.json").read_bytes()) == receipt, "receipt")
    for role in old.LAYOUTS:
        print(role, results[role]["classifier"], results[role]["switch_pass"])
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--capture", type=Path, metavar="BUILD", help="new measure-gate run, otherwise replay")
    args = parser.parse_args()
    run(args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
