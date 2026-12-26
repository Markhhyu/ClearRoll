"""Replay published RAW-02H grid representatives without a GPU or private artifacts."""
import csv
import json
from pathlib import Path

import numpy as np

from collect import require
from diagnose import check_rows
from raw02h_evidence import check_trace, digest, scan
from raw02h_replay import replay, sample

ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT.parent / "docs/imaging-next"


def table(docs, key):
    with (docs / f"RAW02H-{key}.csv").open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def vectors(rows, key):
    return np.array([[float(row[f"{key}_{c}"]) for c in range(3)] for row in rows], np.float32)


def check(docs=DOCS):
    ident = json.loads((docs / "RAW02H-ID.json").read_text(encoding="utf8"))
    resources = ROOT / "resources/minilab"
    catalog = json.loads((resources / "index.json").read_text(encoding="utf8"))
    cfg = catalog["pairs"]["kodak_portra_400|kodak_portra_endura"]["ProPhoto RGB"]
    require(cfg["file"] == ident["name"] and cfg["hash"] == ident["catalog_pin"], "selection")
    raw = (resources / cfg["file"]).read_bytes()
    require(digest(raw) == ident["file_sha256"] and
            digest(raw[28:]) == ident["rgb_sha256"], "table")
    lut = np.frombuffer(raw, "<f4", offset=28).reshape(65, 65, 65, 3)
    inputs = {}
    for row in table(docs, "CONSTANTS"):
        values = inputs.setdefault(row["key"], [])
        require(int(row["index"]) == len(values), "constant sequence")
        values.append(float(row["fp32"]))
    constants = {k: np.array(v, "<f4") for k, v in inputs.items()}
    require({("base_di" if k == "base" else k): digest(v.tobytes()) for k, v in constants.items()}
            == ident["constants"], "constants")
    rows = table(docs, "PATH")
    cases = [(m, f"gray_{i}") for m in "rkl" for i in range(-8, -3)] + [("u", "uniform")]
    require([(r["mode"], r["patch"]) for r in rows] == cases, "cases")
    check_rows(rows)
    exceptions = {row["mode"] + "/" + row["patch"]: int(row["q_failed_points"])
                  for row in rows if row["q_status"] == "FAIL"}
    require(ident["coordinate_exceptions"] == exceptions, "q exceptions")
    for key, limit in ident["residual_max"].items():
        require(max(float(row[key]) for row in rows) == limit, "residual summary")
    for key in ("a", "v", "positive", "raw", "q", "cell", "frac", "paper", "xyz"):
        prefix = "gpu_" if key in ("paper", "xyz") else "trace_"
        delta = np.max(abs(vectors(rows, key).astype(float) - vectors(rows, prefix + key)), axis=1)
        require(np.all(delta <= [float(r["max_" + key]) for r in rows]), "representative " + key)
    production = vectors(rows, "gpu_paper")
    check_trace(vectors(rows, "trace_paper"), production)
    sampled = sample(vectors(rows, "trace_positive"), constants, lut)
    require(np.max(abs(sampled["q"] - vectors(rows, "trace_q"))) <= 1e-5 and
            np.max(abs(sampled["paper"] - production)) <= 1e-5, "sampling residual")
    result = replay(vectors(rows, "negative"), constants, lut)
    xyz = scan(result["paper"], constants)
    observed = vectors(rows, "gpu_xyz")
    paper_delta = np.max(abs(result["paper"] - production))
    xyz_delta = np.max(abs(xyz - observed))
    require(np.max(abs(scan(production, constants) - observed)) <= 1e-6, "scan residual")
    require(paper_delta <= 1e-5 and xyz_delta <= 1e-6, "paper or scan residual")
    neutral = np.repeat(result["positive"].mean(axis=1, keepdims=True), 3, axis=1)
    y = scan(sample(neutral, constants, lut)["paper"], constants)[:, 1]
    require(np.max(abs(y - vectors(rows, "neutral_xyz")[:, 1])) <= 1e-6, "neutral replay")
    corners = table(docs, "CORNERS")
    require([(r["mode"], r["patch"], r["corner"]) for r in corners] ==
            [(m, n, f"{i:03b}") for m, n in cases for i in range(8)], "corner order")
    vertices = vectors(corners, "paper").reshape(-1, 8, 3)
    indices = vectors(corners, "index").reshape(-1, 8, 3)
    offsets = np.array([[int(bit) for bit in f"{i:03b}"] for i in range(8)])
    require(np.array_equal(indices, np.minimum(64, vectors(rows, "cell")[:, None, :] + offsets)),
            "corner indices")
    require(np.array_equal(vertices, lut[tuple(indices.astype(int).transpose(2, 0, 1))]), "vertices")
    weights = np.array([float(r["weight"]) for r in corners]).reshape(-1, 8)
    require(np.max(abs(weights.sum(1) - 1)) < 1e-6 and np.all(weights >= 0), "weights")
    require(np.max(abs((vertices * weights[..., None]).sum(1) - vectors(rows, "paper"))) < 2e-6,
            "reconstruction")
    return dict(cases=len(rows), q_failures=exceptions, paper_max=float(paper_delta), xyz_max=float(xyz_delta),
                delta_y=float(xyz[3, 1]-xyz[2, 1]), equal_delta_y=float(y[3]-y[2]))


if __name__ == "__main__":
    print(json.dumps(check(), allow_nan=False))
