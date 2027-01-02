"""Attempted counterexample for a paired score plus spectra. Both images are constructed."""
import json
from pathlib import Path
import sys

import numpy as np

from capture import folder, require
from structure import legacy, spectrum_diagnostics
from structure_trial import HELD, PIN, calibration, crop, originals, raw, valid

A = (0, 1, 4, 6)
B = (4, 5, 7, 11)


def mask(indices):
    return np.isin(np.arange(12), indices)


def overlaps(m):
    return [int(np.sum(m & np.roll(m, k))) for k in range(12)]


def witness(m):
    return int(np.sum(m & np.roll(m, -1) & np.roll(m, -4)))


def assemble(first, second, labels):
    return np.concatenate([first if hit else second for hit in labels], axis=1)


def strips(v):
    return v[:, :16], v[:, 96:112]


def pair(v):
    a, b = mask(A), mask(B)
    require(overlaps(a) == overlaps(b) and a.sum() == b.sum() == 4, "overlaps")
    require(not any(np.array_equal(a, np.roll(t, k))
                    for k in range(12) for t in (b, b[::-1])), "translation/reflection")
    first, second = strips(v)
    require(not np.array_equal(first, second), "identical strips")
    return assemble(first, second, a), assemble(first, second, b)


def verdict(data):
    require(data["source"] == PIN and data["overlap"] == overlaps(mask(A)) == overlaps(mask(B)),
            "source or overlap")
    require(data["witnesses"] == [witness(mask(A)), witness(mask(B))]
            and len(set(data["witnesses"])) == 2, "third-order witness")
    require(0 <= data["spectral_error_fraction"] <= 1 and abs(data["correlation"]) <= 1,
            "invalid spectrum/correlation")
    a, b = data["a"], data["b"]
    valid(a)
    valid(b)
    both = min(a["q"], b["q"]) >= .1 and abs(a["q"]-b["q"]) <= 1e-9
    eligible = abs(data["correlation"]) < .1
    return dict(both_pass_q=both, eligible=eligible, counterexample=both and eligible)


def collect(root):
    off = originals(root)
    models, _ = calibration(root, off)
    seed, e, x = HELD[0]
    require((seed, e, x) == (317, 0, 169), "fixture")
    v = crop(raw(folder(root, 2))-off, x)
    a, b = pair(v)
    info = spectrum_diagnostics(a, b)
    result = dict(source=PIN, **info, overlap=overlaps(mask(A)),
                  witnesses=[witness(mask(A)), witness(mask(B))],
                  a=models[e].score(a), b=models[e].score(b),
                  legacy_delta=(legacy(a)-legacy(b)).tolist())
    result.update(verdict(result))
    return result


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "collect":
        data = collect(Path(sys.argv[2]))
        with Path(sys.argv[3]).open("x", encoding="ascii", newline="\n") as f:
            json.dump(data, f, allow_nan=False, indent=2)
            f.write("\n")
    elif len(sys.argv) == 3 and sys.argv[1] == "replay":
        data = json.loads(Path(sys.argv[2]).read_bytes())
        require(all(data[k] == value for k, value in verdict(data).items()), "decision drift")
    else:
        raise SystemExit("collect ORIGINAL_RUN NEW_FILE | replay SUMMARY")
    print(data)
