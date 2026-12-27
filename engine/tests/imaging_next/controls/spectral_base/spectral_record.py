"""Replay one sealed S baseline with an externally retained receipt digest."""

import argparse
import re
from pathlib import Path

import spectral_base as base
from spectral_inputs import material, require


def code(digest):
    require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "content id")
    return digest


def arm(index, role, registration, previous, blobs, device, scene, inputs):
    require(type(index) is int and index == 1 + len(previous), "sequence")
    measures = base.verify(blobs, role, device, scene, inputs)
    base.same([v["observed"] for v in previous], measures)
    return {
        "arm": index,
        "registration": code(registration),
        "files": {k: base.digest(v) for k, v in blobs.items()},
        "observed": measures,
    }


def seal(receipts, registration):
    require(len(receipts) == len(base.ORDER), "incomplete")
    for i, row in enumerate(receipts, 1):
        require(
            type(row["arm"]) is int and row["arm"] == i and row["registration"] == code(registration),
            "arm id",
        )
        require(
            row["observed"]["role"] == base.ORDER[i - 1]
            and set(row["files"]) == base.files(base.ORDER[i - 1]),
            "membership",
        )
    return base.canonical({"order": base.ORDER, "registration": registration, "arms": receipts})


def read(root, filename):
    p = root / filename
    base.regular(p)
    require(p.is_file() and 0 < p.stat().st_size < 2**20, filename)
    return p.read_bytes()


def replay(root, resources, registration, receipt, scene_hash, device):
    root = Path(root)
    base.regular(root)
    expected = read(root, "receipt.json")
    require(base.digest(expected) == code(receipt), "seal")
    inputs = material(Path(resources))
    results = []
    scene = None
    expected_names = ["receipt.json"]
    for i, role in enumerate(base.ORDER, 1):
        directory = f"{i:02}-{role}"
        expected_names.append(directory)
        blobs = base.folder_bytes(root / directory, role)
        if i == 1:
            scene = blobs["scene.f32"]
            require(base.digest(scene) == code(scene_hash), "source")
        results.append(arm(i, role, registration, results, blobs, device, scene, inputs))
    require(
        sorted(p.name for p in root.iterdir()) == expected_names[1:] + ["receipt.json"], "unexpected entry"
    )
    require(seal(results, registration) == expected, "replay")
    return {"arms": len(results), "receipt": receipt, "verification": "content only"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "resources", "registration", "receipt", "scene_hash", "device"):
        parser.add_argument(arg)
    print(base.canonical(replay(**vars(parser.parse_args()))).decode())
