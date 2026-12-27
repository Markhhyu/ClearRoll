"""Single-variable diagnostic. Decode a captured coordinate grid without rendering."""

import numpy as np

if __package__:
    from . import lens_input as f
    from . import lens_report as r
    from . import lens_scene as s
else:
    import lens_input as f
    import lens_report as r
    import lens_scene as s


def read(raw, scale):
    f.require(len(raw) == 104 + 24 * f.N, "coordinate length")
    par = np.frombuffer(raw, "<f8", 13)
    grid = np.frombuffer(raw, "<f4", offset=104).reshape(f.H, f.W, 3, 2)
    f.require(np.isfinite(par).all() and np.isfinite(grid).all(), "coordinates")
    z, inv, ns, cx, cy, focal = par[:6]
    f.require(
        0.95 < z < 1.12 and z == scale and inv == float(np.float32(1) / np.float32(scale)) and focal == 50,
        "coordinate scale",
    )
    f.require(
        np.allclose([ns, cx, cy], [0.001875, 0.001875 * s.CX, 0.001875 * s.CY], rtol=0, atol=2e-15),
        "center",
    )
    f.require(np.all(par[6:] == par[6:].astype(np.float32)), "parameter type")
    f.require(
        np.allclose(
            par[6:10], [0.020 * (50 / 12) ** 2, 0.003 * (50 / 12) ** 4, 1.012, 0.988], atol=0, rtol=1e-6
        ),
        "terms",
    )
    return par, grid


def step(par, mode):
    """All variants retain the CPU row, inverse magnification, powers and operation order."""
    fp = np.float32
    _, inv, ns, cx, cy, _, k1, k2, red, blue = par[:10]
    y = fp(np.arange(f.H)[:, None] * ns - cy)
    if mode == "accumulate":
        seq = np.full(f.W, ns, dtype=fp)
        seq[0] = -cx
        x = np.cumsum(seq, dtype=fp)
    elif mode == "direct32":
        x = np.arange(f.W, dtype=fp) * fp(ns) - fp(cx)
    elif mode == "direct64":
        x = fp(np.arange(f.W) * ns - cx)
    else:
        raise ValueError("column algorithm")
    vx, vy = x * fp(inv), y * fp(inv)
    radius = vx * vx + vy * vy
    power = fp(1) + fp(k1) * radius + fp(k2) * radius * radius
    offset = np.asarray([cx, cy], dtype=fp)
    both = np.stack((vx * power, vy * power), axis=-1)
    grid = np.stack([(both * fp(k) + offset) * fp(1 / ns) for k in (red, 1, blue)], axis=2)
    return x, grid


def diagnose(raw, recorded, scale):
    f.require(
        recorded.shape == (8, f.H, f.W) and recorded.dtype == np.uint8 and recorded.max() <= 1, "observed"
    )
    par, original = read(raw, scale)
    expected = r.coordinates(scale, 3, 1)
    base = r.clip_truth(expected)[0]
    marked = r.clip_truth(original)[0]
    ref = np.arange(f.W) * par[2] - par[3]
    methods = {}
    y, x = np.nonzero(marked != base)
    f.require(len(x) <= 128, "widespread mismatch")
    for mode in ("accumulate", "direct32", "direct64"):
        start, grid = step(par, mode)
        if mode == "accumulate":
            f.require(original.tobytes() == grid.tobytes(), "actual grid not reproduced")
        mask = r.clip_truth(grid)[0]
        diff = (start - ref) / par[2]
        methods[mode] = {
            "truth_mismatch": int((mask != base).sum()),
            "peak_initial_shift_px": r.maximum(diff),
            "native_mismatch": int((mask != marked).sum()),
            "peak_coordinate_shift_px": r.maximum(grid - expected),
            "marker_count": int(mask.sum()),
            "exterior_rgb": r.exterior(grid),
            "probes": [
                {
                    "xy": [int(i), int(j)],
                    "initial_shift_px": float(diff[i]),
                    "expected": expected[j, i].tolist(),
                    "observed": grid[j, i].tolist(),
                    "marker": bool(mask[j, i]),
                }
                for i, j in zip(x, y, strict=True)
            ],
        }
    return {
        "models": methods,
        "truth": int(base.sum()),
        "native": int(marked.sum()),
        "native_replay_mismatches": (recorded != marked).sum((1, 2)).tolist(),
        "analytical_mismatches": (recorded != base).sum((1, 2)).tolist(),
    }
