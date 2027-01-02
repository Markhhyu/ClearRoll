"""Collect from pinned R-48 synthetic readbacks or replay the small decision record."""
import json
import math
from pathlib import Path
import sys

import numpy as np

from capture import ORDER, PLANES, SEEDS, folder, inspect, plane, require, sha, verify
from phase import surrogate
from structure import Model, legacy, offset, shuffle, spectrum_pair

PIN = "6a9d170605655da90954c0d7924c15ef10d68c56a2f404423315a965df2b299b"
CENTERS = (425, 1300, 2175)
HELD = tuple((seed, e, x+d) for seed in SEEDS[1:]
             for e, x in enumerate(CENTERS) for d in (-256, 256))
GATES = {"s": (.04, .02), "q": (.10, .05)}


def raw(d):
    return np.concatenate([plane(d, key) for key in PLANES], axis=-1).astype(float)


def originals(root):
    data = (root/"evidence.json").read_bytes()
    require(sha(data) == PIN == sha(Path(__file__).with_name("evidence.json").read_bytes()),
            "source run")
    frames = json.loads(data)["frames"]
    verify(frames)
    for i in range(7):
        d = folder(root, i)
        require(inspect(d, ORDER[i]) == frames[i], "original or binding changed")
    off = raw(folder(root, 0))
    # Original Foff must be identical to F0. F1 return and observer-off are read
    # again below, not counted as held-out samples.
    require(np.array_equal(raw(folder(root, 5)), off), "off seed")
    return off


def crop(v, x):
    a = v[32:224, x-96:x+96].copy()
    require(a.shape == (192, 192, 6), "crop")
    return a


def calibration(root, off):
    source = raw(folder(root, 1))-off
    back = raw(folder(root, 4))-off
    plain = raw(folder(root, 6))-off
    models, rows = [], []
    for e, x in enumerate(CENTERS):
        v = crop(source, x)
        m = Model.train(v)
        models.append(m)
        rows.append(dict(exposure=e, original=m.score(v),
                         repeat=m.score(crop(back, x)), plain=m.score(crop(plain, x))))
    return models, rows


def evaluate(model, v, j):
    seed, exposure, x = HELD[j]
    phases = []
    reference = legacy(v)
    for k in range(4):
        key = 480700 + 10*j + k
        u = surrogate(v, key)
        diagnostics = spectrum_pair(v, u)
        delta = reference-legacy(u)
        phases.append(dict(key=key, **diagnostics, **model.score(u),
                           legacy_delta=delta.tolist()))
    return dict(seed=seed, exposure=exposure, x=x, original=model.score(v),
                shift=model.score(np.roll(v, (37, -51), axis=(0, 1))),
                shuffle=model.score(shuffle(v, j)), offset=model.score(offset(v)),
                phase=phases)


def valid(score):
    for field in ("s", "q", "skew", "affine_ratio", "quadratic_ratio"):
        require(math.isfinite(score[field]), "nonfinite score")
    a, b = score["affine_ratio"], score["quadratic_ratio"]
    require(min(score["s"], score["skew"], b) >= 0 and a > 1e-6 and
            math.isclose(score["q"], 1-b/a, abs_tol=1e-10), "invalid score")


def validate(train, rows):
    require([r["exposure"] for r in train] == [0, 1, 2], "training coverage")
    for r in train:
        valid(r["original"])
        require(r["original"] == r["repeat"] == r["plain"], "return")
    require(tuple((r["seed"], r["exposure"], r["x"]) for r in rows) == HELD, "holdout")
    for j, row in enumerate(rows):
        a = row["original"]
        for key in ("original", "shift", "shuffle", "offset"):
            valid(row[key])
        for key, fields in (("shift", ("s", "q")), ("shuffle", ("q", "skew")),
                            ("offset", ("s",))):
            require(all(abs(a[k]-row[key][k]) <= 1e-9 for k in fields), key)
        require([u["key"] for u in row["phase"]] ==
                [480700 + 10*j + k for k in range(4)], "phase coverage")
        for u in row["phase"]:
            valid(u)
            delta = np.asarray(u["legacy_delta"])
            require(delta.shape == (4, 3) and np.isfinite(delta).all(), "legacy")
            require(0 <= u["spectral_error_fraction"] <= 1 and abs(u["correlation"]) < .1,
                    "surrogate")


def assess(train, rows):
    validate(train, rows)
    decision = {}
    for key, (cut, margin) in GATES.items():
        repeats = [r[w][key] for r in train for w in ("repeat", "plain")]
        genuine = [r["original"][key] for r in rows]
        fake = [p[key] for r in rows for p in r["phase"]]
        gaps = [r["original"][key]-max(p[key] for p in r["phase"]) for r in rows]
        decision[key] = (min(repeats + genuine) >= cut and max(fake) < cut
                         and min(gaps) >= margin)
    return decision


def collect(root):
    off = originals(root)
    models, train = calibration(root, off)
    rows = []
    for i in (2, 3):
        delta = raw(folder(root, i))-off
        for j, (seed, e, x) in enumerate(HELD):
            if seed == SEEDS[i-1]:
                rows.append(evaluate(models[e], crop(delta, x), j))
    return dict(source=PIN, train=train, rows=rows, decision=assess(train, rows))


def replay(data):
    require(data["source"] == PIN == sha(Path(__file__).with_name("evidence.json").read_bytes()),
            "source digest")
    rows = data["rows"]
    decision = assess(data["train"], rows)
    require(data["decision"] == decision, "verdict")
    for r in rows:
        print(r["seed"], r["exposure"], r["x"], "native, max phase, permutation, offset")
        for k in GATES:
            print(k, *(round(v, 6) for v in (
                r["original"][k], max(p[k] for p in r["phase"]),
                r["shuffle"][k], r["offset"][k])))
    deltas = np.array([p["legacy_delta"] for r in rows for p in r["phase"]])
    print("old RGBY rule", (deltas >= [.02, .05, .05]).all(axis=-1).sum(), "/ 192")
    print("decision", decision)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "collect":
        result = collect(Path(sys.argv[2]))
        replay(result)
        with Path(sys.argv[3]).open("x", encoding="ascii", newline="\n") as f:
            json.dump(result, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    elif len(sys.argv) == 3 and sys.argv[1] == "replay":
        replay(json.loads(Path(sys.argv[2]).read_bytes()))
    else:
        raise SystemExit("collect ORIGINAL_RUN NEW_FILE | replay SUMMARY")
