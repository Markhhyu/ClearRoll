"""G1 conditional finite differences on the two approved G/B numeric replays only."""

import argparse
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cam16_cpu as cam

spec = importlib.util.spec_from_file_location("_g1_controls", HERE.parent/"controls/gamut/gamut.py")
gb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gb)
require = gb.require

# Independent B5 inventory. No device / session / process records are opened.
GROUPS = (
    ("1675f6d2f0504572171bf100aca6f79ebb1ab9adb0cdcf683d7fcd4381e06124", "anchor.f32"),
    (gb.INPUT_SHA, "input.f32 M/grade_input.f32 M/grade.f32 M/matrix_input.f32 "
                   "C/grade_input.f32 C/grade.f32 C/matrix_input.f32"),
    ("b58b858e8868a4407227d16235552ea6f2b225647522cda7c4840b8cb425fbd7",
     "X/pixels.u16 C/pixels.u16 C/pack.u16"),
    ("02e7cd7f2691e3f52588c1f561130dce5db62c38badf0b6a1d9c8814cad0290f",
     "X/table.f32 C/table.f32 M/table.f32 C/bound.f32"),
    ("6b6b190503cf50f0da68ed283957268afb1ae8a54c6527b99ec50f51162c2db4",
     "M/matrix.f32 C/matrix.f32 M/pack_input.f32 C/cam16_input.f32"),
    ("fb9b00451fc19bce15c0e1ad17d2dfe93a20a4a6fcf90eb483452b6b98d77062",
     "M/pack.u16 M/pixels.u16"),
    ("c522a433f02f446cf0604655357d978d323034dafa87c8254d0f623e475ae2fa",
     "M/settings.f32 C/settings.f32"),
    ("7df5277b03d00daf96ffcb270d8b93d63fd770889c5a0516714ed6269fdc5459",
     "M/transpose.f32 C/transpose.f32"),
    ("5dc27bfb7dd7fe4be306e5b9b6568451af668fa66d9dd28e14d5ac7fbb40b928",
     "C/cam16.f32 C/pack_input.f32"),
    ("727c982ef6add0ce35dd7ea19c2a370e2736ff7bff2046c3cad53693300b939e", "C/k.f32"),
    ("5a06021302c63d5389cba000d69e2b5896713a397d3d5d657b288e9435246c99", "C/m2r.f32"),
    ("689f37f670effc4f04fafc90dd39b991a4a8fca7fd26e239fac7383478931aaa", "C/m2x.f32"),
)
MANIFEST = {path: sha for sha, group in GROUPS for path in group.split()}


def read_batch(folder):
    data = {}
    for name in MANIFEST:
        path = folder/name
        gb._reject_reparse_ancestors(path)
        require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= 2**20,
                "missing or invalid "+name)
        data[name] = path.read_bytes()
    return data


def match(a, b):
    require(set(a) == set(b) == set(MANIFEST) and len(a) == 30, "missing numeric evidence")
    require(a == b, "cold replay drift")
    for path, sha in MANIFEST.items():
        require(gb.digest(a[path]) == sha, "B5 digest drift "+path)
    for _, group in GROUPS:
        require(len({a[name] for name in group.split()}) == 1, "binding or output mismatch")


def delta(values):
    return np.diff(values.astype("i4") if values.dtype.kind == "u" else values, axis=1)


def centers(points):
    a, b = points[[0, 5], 2048]
    d = delta(np.stack([a, b])[None, ...])[0, 0]
    return dict(A=a.tolist(), B=b.tolist(), delta=d.tolist())


def norm(x):
    return np.max(np.abs(x), axis=-1)


def gain(response, width):
    require(not np.any((width == 0) & (response != 0)), "nonzero change at repeated input")
    return np.divide(response, width, out=np.full(width.shape, np.nan), where=width > 0)


def screens(m, c):
    return dict(difference=norm(c-m) > 4, amplification=(np.abs(c)-np.abs(m)).max(axis=-1) > 4,
                norm=norm(c)-norm(m) > 4)


def segments(mask):
    # Inclusive left-column intervals, with a fresh sentinel at each row boundary.
    row, start = np.nonzero(mask & ~np.pad(mask[:, :-1], ((0, 0), (1, 0))))
    _, end = np.nonzero(mask & ~np.pad(mask[:, 1:], ((0, 0), (0, 1))))
    return np.stack([row, start, end], axis=1).tolist()


def coverage(mask):
    runs = segments(mask)
    edges = int(np.count_nonzero(mask))
    positions = edges+len(runs)
    return dict(edges=edges, positions=positions, fraction=positions/(mask.size+len(mask)),
                segments=runs)


def peak(x):
    valid = np.isfinite(x)
    if not valid.any():
        return dict(maximum=None, ties=[])
    value = x[valid].max().item()
    return dict(maximum=value, ties=segments(x == value))


def profile(x):
    # Include every tied edge via compact inclusive intervals at both levels.
    report = peak(x)
    report["rows"] = [peak(row[None, :]) for row in x]
    for index, row in enumerate(report["rows"]):
        for triple in row["ties"]:
            triple[0] = index
    return report


def stages(m, c, m16, c16):
    fields = {}
    for arm, linear, code in (("M", m, m16), ("C", c, c16)):
        encoded = gb.srgb(linear)
        clipped = np.clip(encoded, 0, 1)
        rounded = np.floor(clipped*65535+.5).astype("i4")
        residual = code.astype("i4")-rounded
        require(np.max(np.abs(residual)) <= 1, "sRGB transfer check")
        fields[arm+"_toe"] = linear <= float(np.float32(.0031308))
        for name, point in (("linear", linear), ("encoded", encoded), ("clipped", clipped),
                            ("rounded", rounded), ("code", code), ("residual", residual)):
            key = arm+"_"+name
            fields[key] = point
            fields["delta_"+key] = delta(point)
    for stage in ("linear", "encoded", "clipped", "rounded", "code", "residual"):
        fields["gap_"+stage] = fields["delta_C_"+stage]-fields["delta_M_"+stage]
    # This telescoping identity is in code units. Raw linear changes stay separate.
    fields["contribution_encoded"] = fields["gap_encoded"]*65535
    fields["contribution_clip"] = fields["gap_clipped"]*65535-fields["contribution_encoded"]
    fields["contribution_round"] = fields["gap_rounded"]-fields["gap_clipped"]*65535
    fields["contribution_residual"] = fields["gap_residual"]
    require(np.array_equal(fields["gap_rounded"]+fields["gap_residual"], fields["gap_code"]),
            "signed gap identity")
    return fields


def numeric(data):
    matrix, mx, mr, k, grid = gb._anchor(data["anchor.f32"])
    for file, bound in (("M/transpose", matrix.T), ("C/m2x", mx), ("C/m2r", mr),
                        ("C/k", k), ("C/bound", grid)):
        require(data[file+".f32"] == bound.tobytes(), file+" binding")
    require(np.all(gb.floats(data["C/settings.f32"], 64, "settings")[[0, 57]] == 0),
            "grade active")

    def rgb(file):
        return gb.floats(data[file], 3*gb.N, file).reshape(gb.H, gb.W, 3).astype("f8")

    source = rgb("input.f32")
    m, c = rgb("M/matrix.f32"), rgb("C/cam16.f32")
    matrix_error = m-source @ matrix.T
    require((np.abs(matrix_error) <= 8*2**-24*(np.abs(source) @ np.abs(matrix.T))).all(),
            "matrix check")
    packed = {}
    for arm in "MCX":
        rgba = np.frombuffer(data[arm+"/pixels.u16"], "<u2").reshape(gb.H, gb.W, 4)
        require((rgba[:, :, 3] == 65535).all(), "alpha")
        packed[arm] = rgba[:, :, :3]
    out = stages(m, c, packed["M"], packed["C"])
    out.update(source=source, delta_source=delta(source), matrix_error=matrix_error,
               X_code=packed["X"], delta_X_code=delta(packed["X"]))
    out["width"] = norm(out["delta_source"])
    out["amplification"] = np.abs(out["delta_C_code"])-np.abs(out["delta_M_code"])
    out["norm_gap"] = norm(out["delta_X_code"])-norm(out["delta_M_code"])
    out.update(matrix=matrix, to_xyz=mx, to_rgb=mr, k=k, grid=grid.reshape(64, 720))
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        model = cam.replay(m, mx.astype("f8"), mr.astype("f8"), k.astype("f8"),
                           out["grid"].astype("f8"))
        post = cam.forward(c, mx.astype("f8"), k.astype("f8"))
    require(all(np.isfinite(v).all() for v in (*model.values(), *post.values())), "CAM16 replay")
    out.update({"cpu_"+key: v for key, v in model.items()})
    for field in ("a", "bb", "den", "t", "J", "C"):
        out["cpu_post_"+field] = post[field]
    out["cpu_error"] = model["predicted"]-c
    for arm, values in (("M", model), ("C", post)):
        h, valid = values["h"], values["chromatic"]
        out[arm+"_hue"] = np.where(valid, h, np.nan)
        out[arm+"_hue_valid"] = valid
        out["delta_"+arm+"_hue"] = cam.hue_step(h, valid)
    return out


def analyze(root):
    root = Path(root)
    a = read_batch(root/"A")
    match(a, read_batch(root/"B"))
    arrays = numeric(a)
    metrics, pair, flags, hue = {}, {}, {}, {}
    for key in ("source", "M_linear", "C_linear", "M_encoded", "C_encoded", "M_clipped",
                "C_clipped", "M_rounded", "C_rounded", "M_code", "C_code", "X_code"):
        pair[key] = centers(arrays[key])
        magnitude = norm(arrays["delta_"+key])
        metrics[key] = dict(step=profile(magnitude), gain=profile(gain(magnitude, arrays["width"])))
    for name, mask in screens(arrays["delta_M_code"], arrays["delta_C_code"]).items():
        arrays["flag_"+name] = mask
        flags[name] = coverage(mask)
    for arm in "MC":
        h = arrays[arm+"_hue"]
        valid = arrays[arm+"_hue_valid"]
        dh = arrays["delta_"+arm+"_hue"]
        hc = h[[0, 5], 2048]
        hue[arm] = dict(undefined_points=int((~valid).sum()),
                        undefined_edges=int(np.isnan(dh).sum()), radians=profile(np.abs(dh)),
                        center_step=float(cam.hue_step(hc[None, :], np.isfinite(hc)[None, :])[0, 0])
                        if np.isfinite(hc).all() else None)
    summary = dict(conditional_only=True, cold_runs=2, files_per_run=30, positions=gb.N,
                   edges=gb.H*(gb.W-1), center_A_to_B=pair, metrics=metrics, screens=flags,
                   pack_checks={arm: dict(maximum=int(np.abs(arrays[arm+"_residual"]).max()),
                                          nonzero=int(np.count_nonzero(arrays[arm+"_residual"])))
                                for arm in "MC"},
                   signed_gap_abs=profile(norm(arrays["gap_code"])),
                   channel_amplification=profile(arrays["amplification"].max(axis=2)),
                   norm_gap=profile(arrays["norm_gap"]), hue_cpu=hue,
                   cpu_cam16_max_error=profile(norm(arrays["cpu_error"])),
                   cpu_is_hypothesis=True, history_reproduced=False, g2_authorized=False)
    return summary, arrays


def brief(summary):
    """The complete profiles remain available through analyze() and --full."""
    skip = {"metrics", "center_A_to_B", "signed_gap_abs", "channel_amplification",
            "norm_gap", "hue_cpu", "screens", "cpu_cam16_max_error"}
    report = {k: v for k, v in summary.items() if k not in skip}
    report["center_delta"] = {k: v["delta"] for k, v in summary["center_A_to_B"].items()}
    report["maxima"] = {k: {m: p["maximum"] for m, p in v.items()}
                        for k, v in summary["metrics"].items()}
    report["screens"] = {k: dict(v, segments=len(v["segments"]))
                         for k, v in summary["screens"].items()}
    report["max_X_step_ties"] = summary["metrics"]["X_code"]["step"]["ties"]
    report["cpu_cam16_max_error"] = summary["cpu_cam16_max_error"]["maximum"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--full", action="store_true", help="include every row and all tied intervals")
    args = parser.parse_args()
    result, _ = analyze(args.root)
    print(json.dumps(result if args.full else brief(result), allow_nan=False, separators=(",", ":")))
