"""Extract only the four previous fixed synthetic captures. No generic input paths."""
import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "raw02h"))
from collect import CASES, require
from diagnose import optics, validate
from raw02h_capture import sibling
from raw02h_evidence import load

FIELDS = ("negative", "trace_positive", "trace_q", "paper", "xyz", "optical")
HEADER = ["mode", "patch", "indices"] + [f"{k}_{i}" for k in FIELDS for i in range(3)]
GRID = HERE / "synthetic.csv"


def selections(fixture):
    gen = sibling("i_fixture", "raw02g/fixture.py")
    resp = sibling("i_response", "raw02g/response.py")
    for patch, mask in resp.masks(gen.description(fixture), gen.MARGIN):
        yield patch["name"], np.flatnonzero(mask)


def extract(batch, resources, previous, output):
    validate(json.loads((batch / "completed.json").read_text()),
             json.loads((batch / "health.json").read_text()))
    rows = []
    for mode, fixture, ev in CASES:
        run = batch / (mode + "H")
        _, _, gpu, proof = load(run, resources, mode, ev)
        ident = json.loads((HERE.parents[3] / "docs/imaging-next/RAW02H-ID.json").read_text())
        require(all(ident[key] == proof[key] for key in ("constants", "device_sha256",
                                                          "scanner", "sampler", "trace")), "identity")
        optical = optics(run, previous, mode)
        stages = [gpu[k] for k in ("negative", "positive", "q", "paper", "xyz")]
        if optical is not None:
            stages.append(optical)
        data = np.column_stack(stages)
        for name, ix in selections(fixture):
            # Store identical FP32 observations once, retaining every original grid index.
            groups = {}
            for i in ix:
                groups.setdefault(data[i].tobytes(), []).append(i)
            for group in groups.values():
                values = [format(x, ".9g") for x in data[group[0]]]
                require(np.asarray(values, "<f4").tobytes() == data[group[0]].tobytes(), "precision")
                rows.append([mode, name, " ".join(map(str, group)), *values,
                             *([] if optical is not None else [""]*3)])
    with output.open("x", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(rows)
    print(len(rows), "distinct observations")


def read(path=GRID):
    groups = {}
    with path.open(encoding="ascii", newline="") as stream:
        reader = csv.reader(stream)
        require(next(reader) == HEADER, "schema")
        for fields in reader:
            require(len(fields) == len(HEADER), "width")
            mode, name, indices, *values = fields
            if mode == "u":
                require(values[-3:] == [""]*3, "no uniform optical")
                values = values[:-3]
            vector = np.array(values, np.float32)
            require(np.isfinite(vector).all(), "nonfinite")
            points = groups.setdefault((mode, name), {})
            for i in map(int, indices.split()):
                require(i not in points, "duplicate point")
                points[i] = vector
    result = {}
    for mode, fixture, _ in CASES:
        for name, ix in selections(fixture):
            key = mode, name
            points = groups.pop(key, {})
            require(sorted(points) == ix.tolist(), "grid mismatch")
            matrix = np.stack([points[i] for i in ix])
            result[key] = dict(indices=ix, **{k: matrix[:, 3*j:3*j+3] for j, k in enumerate(FIELDS)
                                              if j*3 < matrix.shape[1]})
    require(not groups, "unexpected case")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("batch", "resources", "previous", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    extract(args.batch, args.resources, args.previous, args.output)
    grids = read(args.output)
    print(len(grids), "patches,", sum(len(item["indices"]) for item in grids.values()), "points")
