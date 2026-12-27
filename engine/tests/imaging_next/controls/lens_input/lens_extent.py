"""CPU-only extent diagnostics with an identical in-bounds denominator for all methods."""

import math

import numpy as np

if __package__:
    from . import lens_input as f
else:
    import lens_input as f


DIMS = ((384, 256), (1920, 1280), (4000, 2667), (6000, 4000), (7028, 4688), (8192, 5464), (9504, 6336))
THRESHOLD = 0.05


def decode(blob):
    f.require(len(blob) == len(DIMS) * 84 + sum(w for w, h in DIMS) * 72, "size")
    offset = 0
    data = {}
    parameters = []
    for n, (w, h) in enumerate(DIMS):
        ids = np.frombuffer(blob, "<u4", 5, offset)
        par = np.frombuffer(blob, "<f8", 8, offset + 20)
        f.require(tuple(ids) == (w, h, 0, (h - 1) // 2, h - 1), "coverage")
        f.require(np.isfinite(par).all(), "finite parameters")
        scale, inv, ns, cx, cy, focal, red, blue = par
        f.require(
            scale == float(np.float32(1.001)) and inv == float(np.float32(1) / np.float32(scale)), "scale"
        )
        f.require(
            (red, blue) == (float(np.float32(1.012)), float(np.float32(0.988))) and focal == 50, "channel"
        )
        normal = math.hypot(36, 24) / math.hypot(w, h) / 50
        f.require(
            np.allclose(
                [ns, cx, cy], [normal, normal * (w - 1) * 0.5, normal * (h - 1) * 0.5], rtol=1e-14, atol=0
            ),
            "origin",
        )
        a = np.frombuffer(blob, "<f4", w * 18, offset + 84).reshape(3, w, 6)
        f.require(np.isfinite(a).all(), "points")
        data["c" + str(n)] = a
        parameters.append(par)
        offset += 84 + w * 72
    data["sizes"] = np.array(DIMS, dtype="<u4")
    data["rows"] = np.array([[0, (h - 1) // 2, h - 1] for w, h in DIMS], dtype="<u4")
    data["scale"] = np.array([p[0] for p in parameters], dtype="<f8")
    return data, parameters


def controls(w, h, par, rows):
    scale, inv, ns, cx, cy, _, red, blue = par
    fp = np.float32
    x = np.broadcast_to(np.arange(w, dtype=float), (3, w))
    y = np.broadcast_to(rows[:, None].astype(float), (3, w))
    center = np.array([(w - 1) * 0.5, (h - 1) * 0.5])
    xy = np.stack([x, y], axis=-1)
    exact = np.stack([center + (xy - center) / scale * q for q in (1.012, 1.0, 0.988)], axis=2)
    folded = np.full(w, ns, dtype="<f4")
    folded[0] = -cx
    versions = {
        "accumulate": np.broadcast_to(np.cumsum(folded, dtype=fp), x.shape),
        "direct32": fp(x) * fp(ns) - fp(cx),
        "direct64": fp(x * ns - cx),
    }
    result = {}
    offset = fp([cx, cy])
    for tag, initial in versions.items():
        early = np.stack([initial, fp(y * ns - cy)], axis=-1)
        base = early * fp(inv)
        result[tag] = np.stack(
            [(base * fp(gain) + offset) * fp(1 / ns) for gain in (red, 1.0, blue)], axis=2
        )
    return exact, result


def status(grid, w, h):
    return (grid >= 0) & (grid <= (w - 1, h - 1))


def summarize(exact, arm, native, w, h):
    ref = status(exact, w, h)
    target = status(arm, w, h)
    valid = ref.all(axis=-1)
    inside = target.all(axis=-1)
    delta = np.abs(arm - exact)
    exceed = (delta > THRESHOLD) & valid[..., None]
    original = (np.abs(native - exact) > THRESHOLD) & valid[..., None]
    return {
        "n": int(valid.size),
        "valid": int(valid.sum()),
        "inside": int(inside.sum()),
        "common": int((inside & valid).sum()),
        "leave": int((valid & ~inside).sum()),
        "enter": int((~valid & inside).sum()),
        "valid_rows": valid.sum(axis=1).tolist(),
        "outside": (~target).sum((0, 1)).tolist(),
        "outside_ideal": (~ref).sum((0, 1)).tolist(),
        "peak": delta[valid].max(axis=0).tolist() if valid.any() else None,
        "over": exceed.sum(axis=(0, 1)).tolist(),
        "remaining": (exceed & original).sum((0, 1)).tolist(),
        "added": (exceed & ~original).sum((0, 1)).tolist(),
    }


def evaluate(blob):
    data, par = decode(blob)
    result = []
    for n, (w, h) in enumerate(DIMS):
        native = data["c" + str(n)].reshape(3, w, 3, 2)
        ref, arms = controls(w, h, par[n], data["rows"][n])
        f.require(arms["accumulate"].astype("<f4").tobytes() == native.tobytes(), "native rows")
        cases = {}
        for tag, grid in arms.items():
            f.require(np.array_equal(grid[..., 1], native[..., 1]), "row changed")
            cases[tag] = [summarize(ref[:, :, c], grid[:, :, c], native[:, :, c], w, h) for c in range(3)]
        result.append({"size": [w, h], "measures": cases})
    return result


def differences(source, first, second):
    f.require(
        all(
            a.shape == (f.H, f.W, 3) and a.dtype == np.float32 and np.isfinite(a).all()
            for a in (source, first, second)
        ),
        "small frame",
    )
    gradients = np.zeros((f.H, f.W))
    for axis in (0, 1):
        neigh = np.abs(np.diff(source.astype(float), axis=axis)).max(axis=-1)
        for start in (True, False):
            sub = [slice(None), slice(None)]
            sub[axis] = slice(1, None) if start else slice(None, -1)
            block = gradients[tuple(sub)]
            np.maximum(block, neigh, out=block)
    buckets = np.searchsorted([0.001, 0.01, 0.05], gradients, side="right")
    e = np.abs(first.astype(float) - second).max(axis=-1)
    return [
        {
            "n": int((buckets == j).sum()),
            "peak": float(e[buckets == j].max()) if np.any(buckets == j) else None,
            "over": int(((buckets == j) & (e > 2.0e-5)).sum()),
        }
        for j in range(4)
    ]
