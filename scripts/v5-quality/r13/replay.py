"""R-13 offline verifier. Regenerate inputs. Read raw frames, never aggregate cached scores."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

import chart
import holdout
from metrics import EPS, STAGES, analyze, require
from model import reference

HERE = Path(__file__).resolve().parent
TEST = HERE.parents[2] / "engine/tests/imaging_next"
sys.path.insert(0, str(TEST / "controls/chroma"))
import chroma_readback as old  # noqa: E402

ORDER = tuple(f"{kind}-{role}" for kind in ("control", "atlas") for role in old.ORDER)


def dump(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def validate(frames):
    drift = []
    for measured, ref in zip(frames[1:], reference(frames[0]), strict=True):
        err = float(np.max(np.abs(ref - measured)))
        require(err <= EPS, "shader reference")
        drift.append(err)
    return drift


def assess(root, plan, key, report, write):
    kind, role = key.split("-")
    nonce, gpu = plan["arms"][key], plan["gpu"]
    if kind == "control":
        row = old.evaluate(old.read_batch(root/key, role), role, nonce, gpu)
        report["control"].append(row)
        if role == old.ORDER[-1]:
            report["old"] = old.summarize(report["control"])
        return
    truth = holdout.scenes()
    image = chart.atlas(truth.astype("<f4"))
    require((root/"atlas.f32").read_bytes() == image.tobytes(), "atlas")
    packet = old.read_batch(root/key, role, frame_bytes=image.nbytes)
    mode, identity, sample, frames = old.unpack_image(packet, role, nonce, gpu, image)
    require(mode == report["control"][0]["observed"], "probe drift")
    drift = validate(frames)
    data, candidates = analyze(frames, role == "RGB")
    held = {s: holdout.measure(a, truth) for s, a in zip(STAGES, (*frames, *candidates), strict=True)}
    holdout.check(held, role == "RGB", data["decisions"])
    quantization = None
    if role != "RGB":
        mosaic, idx = old.sample_image(role, image)
        quantization = float(abs(mosaic.astype(float)/65535-image[idx]).max())
    data.update(held=held, identity=identity, sample_error=sample, quantization=quantization, drift=drift)
    directory = root/f"derived-{role}"
    if write:
        directory.mkdir()
    for s, a in zip(("H", "T"), candidates, strict=True):
        path = directory/f"{s}.f32"
        if write:
            with path.open("xb") as fp:
                fp.write(a.tobytes())
        require(path.read_bytes() == a.tobytes(), "candidate replay")
        identity[path.name] = digest(path)
    report["atlas"][role] = data


def finish(report):
    require(tuple(report["atlas"]) == old.ORDER and len(report["control"]) == 5, "coverage")
    report["advance"] = {
        name: all(row["decisions"][name]["eligible"] for row in report["atlas"].values())
        for name in ("H", "T")
    }


def verify(root):
    plan = json.loads((root/"plan.json").read_bytes(), object_pairs_hook=old.decode_unique)
    arms = plan["arms"]
    require(tuple(arms) == ORDER and len(set(arms.values())) == len(ORDER), "arms")
    report = dict(control=[], atlas={})
    for key in ORDER:
        assess(root, plan, key, report, False)
    finish(report)
    require((root/"report.json").read_bytes() == dump(report).encode(), "report drift")
    for name in ("report.json", "plan.json", *(f"{key}.jsonl" for key in ORDER)):
        require(digest(root/name) == json.loads((root/"complete.json").read_bytes())[name], "receipt")
    print("control phase counts", report["old"]["counts"], "advance", report["advance"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    verify(parser.parse_args().batch.resolve(strict=True))
