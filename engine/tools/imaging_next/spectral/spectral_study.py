"""Run only under the preregistered offline CPU budget. No renderer, images or network."""

import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
from spectral_io import HP1_SHA256, MODELS, MODES, NAMES, SHAPES, close, require
from spectral_model import S1, collect
from spectral_stats import evaluate


def pack(record):
    return json.dumps(record, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("ascii")


def signature(blob):
    return hashlib.sha256(blob).hexdigest()


def check_cells(data, origin):
    expected = [m + "/" + k for m in MODES for k in NAMES]
    require(set(origin) == set(expected) | {"probe"} and len(origin) == 22, "condition coverage")
    require(
        origin["probe"] == signature(data["probe_raw"].astype("<f8", copy=False).tobytes()), "anchor drift"
    )
    for i, m in enumerate(MODES):
        for j, k in enumerate(NAMES):
            captured = origin[m + "/" + k]
            check = {
                "layers": {
                    arm: signature(data["raw"][i, j, z].astype("<f8", copy=False).tobytes())
                    for z, arm in enumerate(MODELS)
                },
                "input": {
                    key: signature(data[key][i, j].astype("<f8", copy=False).tobytes())
                    for key in ("white", "absolute", "rgb", "target", "inverse_white", "condition")
                },
            }
            require(captured == check, "condition " + m + "/" + k)


def bind(data, origin):
    base = {
        "white": (3, 7, 6),
        "absolute": (3, 7, 32, 6),
        "target": (3, 7, 32, 3),
        "rgb": (3, 7, 32, 3),
        "inverse_white": (3, 7, 3),
        "condition": (3, 7),
        "probe_raw": (6, 13, 3),
        "probe_inputs": (13, 3),
        "metamer_delta": (3,),
        "metamer_raw": (6, 2, 3),
        "L": (3, 3),
        "L65": (3, 3),
        "window_control": (1,),
    }
    base.update({k: (3, 7, 6, 32, 3) for k in ("raw", "own", "frozen")})
    base.update({"metamer_" + k: (2, 3) for k in ("camera", "XYZ", "rgb", "target")})
    kinds = {}
    for k in ("negative", "over_one", "nonpositive_sum", "edge"):
        for prefix, shape in (("", (3, 7, 32)), ("probe_", (13,))):
            base[prefix + k] = shape
            kinds[prefix + k] = "i" if k in ("negative", "over_one") else "b"
    require(set(base) == set(data), "incomplete ledger")
    manifest = {}
    for key, shape in base.items():
        a = data[key]
        require(
            type(a) is np.ndarray
            and a.shape == shape
            and a.dtype.kind == kinds.get(key, "f")
            and np.isfinite(a).all(),
            "data " + key,
        )
        if a.dtype.kind == "f":
            require(a.dtype == np.float64, "binary64")
        manifest[key] = {"dtype": a.dtype.str, "shape": list(shape), "sha256": signature(a.tobytes())}
    response = data["absolute"][..., :3]
    white = data["white"][..., :3]
    require((white > 0).all() and (response > 0).all(), "nonpositive direct target")
    require(np.array_equal(data["target"], response / white[:, :, None, :]), "response ratio")
    anchors = data["probe_raw"][:, 5]
    require((anchors > 0).all(), "model white")
    require(np.array_equal(data["frozen"], data["raw"] / anchors[0]), "old scale")
    require(np.array_equal(data["own"], data["raw"] / anchors[None, None, :, None, :]), "new scale")
    for key in ("metamer_camera", "metamer_XYZ", "metamer_rgb"):
        close(data[key][0], data[key][1], "metamer input")
    close(data["metamer_raw"][:, 0], data["metamer_raw"][:, 1], "metamer outputs")
    gap = abs(data["metamer_target"][0] - data["metamer_target"][1])
    close(gap, data["metamer_delta"], "metamer separation")
    require(gap.max() > 1e-6 and data["window_control"][0] > 1e-6, "identifiability")
    check_cells(data, origin)
    return manifest


def run(inputs, lamp, output):
    """Write an exclusive numeric packet and its external receipt. No table or spectrum is saved."""
    folder = Path(output).absolute()
    require(folder.parent.resolve(strict=True) == folder.parent, "unsupported destination")
    folder.mkdir()
    data, origin = collect(inputs, lamp)
    ids = bind(data, origin)
    decisions = evaluate(data)
    buf = io.BytesIO()
    np.savez(buf, **data)
    files = {"data.npz": buf.getvalue(), "decisions.json": pack(decisions)}
    receipt = pack(
        {
            "v": 1,
            "s1": S1,
            "source": HP1_SHA256,
            "layout": [MODES, NAMES, MODELS, SHAPES],
            "arrays": ids,
            "conditions": origin,
            "files": {k: signature(v) for k, v in files.items()},
        }
    )
    require(sum(map(len, files.values())) + len(receipt) <= 48 * 2**20, "file budget")
    for name, blob in [*files.items(), ("receipt.json", receipt)]:
        with (folder / name).open("xb") as f:
            require(f.write(blob) == len(blob), "write")
        require((folder / name).read_bytes() == blob, "file drift")
    return signature(receipt)


if __name__ == "__main__":
    require(len(sys.argv) == 4, "expected resources, registered CIE table and fresh output")
    print(run(*sys.argv[1:]))
