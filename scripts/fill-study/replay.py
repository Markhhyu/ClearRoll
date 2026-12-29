"""Offline Linux regression on I1's captured text. No build, probe, network or temporary files."""

import json
import sys
from pathlib import Path

from independent_check import ARMS, MAIN, STUDY, check, controls, hazards, reject, sha

RECEIPT = Path("docs/imaging-next/M-FILL-R4.json")
CAPTURE = "e0c4f82ada875913f955c2123a11b242ca0a219b"


def replay(files):
    from diagnostics import classify
    from validate import settings

    batch = files["batch.txt"].splitlines()
    check(batch[:2] == ["52322946650", "1"] and batch[3] == CAPTURE and batch[5] == MAIN, "batch")
    check(json.loads(files["m-fill/toolchain.json"])["main"] == MAIN, "wrong M")
    builds = {p: json.loads(files[f"m-fill/{p}/built.json"]) for p in ("main", "delta")}
    records = []
    counts = []
    for program, mode in ARMS:
        base = f"m-fill/{program}-{mode}"
        row = json.loads(files[f"{base}/process.json"])
        folder = Path(row["folder"])
        check(folder == Path("/home/runner/work/_temp") / base, "wrong folder")
        check(files[f"{base}/vk_layer_settings.txt"].encode() == settings(folder / "validation.log"), "settings")
        for key, name in (("stdout", "stdout"), ("stderr", "stderr"), ("layer", "validation.log")):
            data = files[f"{base}/{name}"].encode()
            check(row["streams"][key] == {"sha256": sha(data), "size": len(data)}, "stream receipt")
            row[key] = data
        counts.append(len(hazards(row["layer"], folder)))
        records.append(row)
    result = classify(records, builds)
    check(counts == [1, 0, 0, 0] and result == json.loads(files["m-fill/result.json"]), "verdict")
    return counts


def run():
    sys.path.insert(0, str(STUDY.resolve(strict=True)))
    controls()
    data = RECEIPT.read_bytes()
    check(sha(data) == "c3da80d8e87c74975706fb7294e80ab1f4984e6da71d96f869a8bc0f00700693", "receipt changed")
    files = json.loads(data)["files"]
    counts = replay(files)
    for key, other in (
        ("m-fill/main-batched/validation.log", "m-fill/main-sync/validation.log"),
        ("m-fill/delta-sync/process.json", "m-fill/main-sync/process.json"),
        ("m-fill/main-sync/vk_layer_settings.txt", "m-fill/delta-sync/vk_layer_settings.txt"),
        ("m-fill/main-batched/stderr", "m-fill/main-sync/stderr"),
    ):
        check(files[key] != files[other], "vacuous mutation")
        reject(replay, {**files, key: files[other]})
    print("I1 text replay", counts, "and 4 cross-arm substitutions rejected")


if __name__ == "__main__":
    run()
