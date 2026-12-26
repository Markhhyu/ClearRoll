"""Replay U/W controls; device execution, crash/exit logs and identity stay external."""

from pathlib import Path

import numpy as np

if __package__:
    from . import filter_units as u
else:
    import filter_units as u

require = u.require
identity = u.identity
DEPTH = (64, 64, 3)
MAX = 65535
PUBLIC = {"pixel.u16", "after.json", "open.json", "progress.json"}
WALK = {"pixel.u16", "kernel", "meta.u32", "ep.f32", "neg.f32", "rgb.f32"}


def compare_words(test, native, independent):
    identity(test, np.asarray(native, dtype="<f4"), "cast")
    reference = np.asarray(independent, dtype="<f4")
    require(
        reference.shape == test.shape
        and np.isfinite(reference).all()
        and np.isfinite(test).all()
        and np.min(test) >= 0
        and np.min(reference) >= 0,
        "float range",
    )
    delta = np.abs(test.view("<u4").astype(np.int64) - reference.view("<u4").astype(np.int64))
    require(np.max(delta) <= 1, "reference ULP")
    return int(delta.max())


def check_dispatch(d, mini, row):
    kernel = (d / "kernel").read_text("ascii")
    ep = u.array(d / "ep.f32", "<f4", (6,))
    meta = u.array(d / "meta.u32", "<u4", (4 if mini else 3,))
    require(meta[0] == 4096 and meta[1] == 81 and meta[2] > 1, "print kernel signature")
    if mini:
        require(kernel in {"spk_minilab", "spk_minilab_image"} and meta[3] == 65, "table")
        error = compare_words(ep, np.r_[row["observed"], np.zeros(3)], np.r_[row["ratio"], np.zeros(3)])
        k = None
        grid = None
    else:
        require(kernel == "spk_print_expose_develop", "optical")
        error = compare_words(
            ep, np.r_[row["inputs"]["gain"], np.zeros(3)], np.r_[row["gain"], np.zeros(3)]
        )
        grid = u.array(d / "ixs.f32", "<f4", (81, 3))
        error = max(error, compare_words(grid, row["inputs"]["ixs"], row["ixs"]))
        k = u.array(d / "k.f32", "<f4", (3,))
        require(k[0] > 0 and (k == k[0]).all(), "print exposure")
    return {"kernel": kernel, "meta": meta.tolist(), "ep": ep, "k": k, "ixs": grid, "ulp": error}


def pixels(d):
    frame = u.array(d / "pixel.u16", "<u2", (64, 64, 4))
    require(np.all(frame[:, :, 3] == MAX), "alpha")
    return frame[:, :, :3].copy()


def group(frames, j):
    return np.stack([frames[4 * j + h] for h in range(4)])


def equivalent(frames):
    for i in range(4):
        for a, b in ((0, 7), (1, 6), (1, 8)):
            if 4 * b + i in frames:
                identity(frames[4 * a + i], frames[4 * b + i], "equal CC")


def summaries(frames, mini):
    equivalent(frames)
    rows = {}
    for j in sorted({i // 4 for i in frames}):
        if j == 0 or j == 7:
            continue
        baseline = group(frames, 7 if j >= 8 else 0)
        target = group(frames, j)
        results = u.witness.measure(baseline, target)
        require(not mini or results["diagnostic"]["identical_at_rest"], "table rest")
        values = target.astype(np.int32) - baseline.astype(np.int32)
        results["range_signed"] = [
            [v.min(axis=(0, 1)).tolist(), v.max(axis=(0, 1)).tolist()] for v in values
        ]
        results["off_and_on_clipped_components"] = sum(
            int(((data == 0) | (data == MAX)).sum()) for data in (baseline, target)
        )
        rows[str(j)] = results
    return rows


def public(d, role, rows, legacy):
    require(role in u.ROLES and role[0] == "U", "public role")
    mini = role[-1] == "M"
    path = legacy.PATHS[0 if mini else 1]
    frames, times = {}, {}
    active = set()
    instances = set()
    for i in u.validate_bindings(d, role):
        one = d / f"{i:03d}"
        params = u.settings(one, i, rows[i]["inputs"]["neutral"], PUBLIC)
        opening = u.record(one / "open.json")
        require(
            opening["params"] == params == u.record(one / "after.json") == rows[i]["params"], "readback"
        )
        sid = opening["session_id"]
        require(type(sid) is str and sid and sid not in instances, "session")
        instances.add(sid)
        p = u.record(one / "progress.json")
        require(
            p["done"] is True
            and p["cancelled"] is False
            and p["pct"] == 100
            and p["memory_pressure_critical"] is False
            and p["auto_exposure_ev"] is None,
            "completion",
        )
        check = legacy.validate_path_nodes(path, p["node_times"])
        require(check["ok"], "path")
        active.add(tuple(check["printing_nodes"]))
        frames[i] = pixels(one)
        times[i] = p["node_times"]
    all_frames = np.stack(list(frames.values()))
    stats = {
        "n": len(frames),
        "nodes": [list(item) for item in sorted(active)],
        "nonuniform": int(np.any(all_frames != all_frames[:, :1, :1], axis=(1, 2, 3)).sum()),
        "clipped": int(((all_frames == 0) | (all_frames == MAX)).sum()),
        "lo": int(all_frames.min()),
        "hi": int(all_frames.max()),
        "shifts": summaries(frames, mini),
    }
    return frames, times, stats


def historical(results, legacy):
    inputs = {}
    for mode, path in zip("MO", legacy.PATHS, strict=True):
        frames, times = results["U0" + mode][:2]
        data = {}
        proof = {}
        for i, key in enumerate(legacy.CANONICAL_RENDER_ORDER):
            require(legacy.render_params(*key) == u.recipe(i), "R4 recipe drift")
            data[key] = frames[i].tobytes()
            proof[key] = times[i]
        inputs[path] = {"status": "OK", "frames": data, "node_times": proof, "returncode": 0}
    trial = legacy.evaluate_experiment(inputs, timeout_seconds=119)
    errors = legacy.verify_report_recomputation(
        trial,
        {p: d["frames"] for p, d in inputs.items()},
        {p: d["node_times"] for p, d in inputs.items()},
        require_complete=True,
    )
    require(not errors, "R4 audit " + str(errors[:2]))
    require(all(trial["integrity"].values()), "R4 paths")
    ok = results["U0M"][2]["shifts"]["1"]["original_all_pairs_over_5"]
    require(trial["verdict"]["original_criterion_status"] == ("PASS" if ok else "FAIL"), "R4 criterion")
    return trial["verdict"]


def witness(d, role, rows, public_frames, negative=None):
    mini = role == "WM"
    require(role in ("WM", "WO"), "witness role")
    fields = WALK if mini else WALK | {"ixs.f32", "k.f32"}
    state = {}
    allowed = {"fused", "split"}
    for i in u.validate_bindings(d, role):
        row = rows[i]
        one = d / f"{i:03d}"
        params = u.settings(one, i, row["inputs"]["neutral"], fields)
        require(params == row["params"], "walk settings")
        item = check_dispatch(one, mini, row)
        film = u.array(one / "neg.f32", "<f4", DEPTH)
        if negative is None:
            negative = film
        identity(film, negative, "negative changed")
        target = pixels(one)
        identity(target, public_frames[i], "walk vs public")
        rgb = u.array(one / "rgb.f32", "<f4", DEPTH)
        clipped = rgb.clip(0, 1)
        for name, quant in (
            ("split", clipped * np.float32(MAX) + np.float32(0.5)),
            ("fused", (clipped.astype(np.float64) * MAX + 0.5).astype("<f4")),
        ):
            if not np.array_equal(quant.astype("<u2"), target):
                allowed.discard(name)
        require(allowed, "pack rule")
        item["rgb"] = rgb
        state[i] = item
    for name in ("ep", "rgb") if mini else ("ep", "rgb", "k", "ixs"):
        equivalent({i: row[name] for i, row in state.items()})
    ks = sorted({float(row["k"][0]) for row in state.values()}) if not mini else []
    summary = {
        "n": len(state),
        "kernels": sorted({v["kernel"] for v in state.values()}),
        "max_ulp": max(v["ulp"] for v in state.values()),
        "allowed": sorted(allowed),
        "k": ks,
        "grids": sorted({str(v["meta"]) for v in state.values()}),
    }
    return negative, summary


def replay(root, rows, legacy):
    public_runs = {
        role: public(root / role, role, rows, legacy) for role in u.ROLES if role.startswith("U")
    }
    out = {k: r[2] for k, r in public_runs.items()}
    out["R4"] = historical(public_runs, legacy)
    neg = None
    common = {"fused", "split"}
    for mode in "MO":
        start = public_runs["U0" + mode][0]
        for i, frame in public_runs["U5" + mode][0].items():
            identity(frame, start[i], "reversed")
        role = "W" + mode
        neg, out[role] = witness(root / role, role, rows, start, neg)
        common &= set(out[role]["allowed"])
    require(common, "common packing")
    out["packing"] = sorted(common)
    return out


if __name__ == "__main__":
    import json
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "filters"))
    import filter_heads_core

    assets, header, c, d = sys.argv[1:]
    rows, c_report = u.constants(Path(c), u.spectra(Path(assets), Path(header)))
    print(
        json.dumps(
            {"constants": c_report, "device": replay(Path(d), rows, filter_heads_core)}, allow_nan=False
        )
    )
