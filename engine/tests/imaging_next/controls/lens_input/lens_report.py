"""Analytic acceptance of the frozen synthetic linear planes. No image file access."""

import numpy as np

if __package__:
    from . import lens_input as f
    from . import lens_scene as s
else:
    import lens_input as f
    import lens_scene as s

W, H = f.W, f.H
TOL = 2.0e-5
ANCHORS = ((58, 52), (249, 178), (336, 42), (383, 0), (0, 255))


def maximum(a):
    return float(np.max(np.abs(a)))


def coordinates(scale, kind, mode):
    """Inverse map in pixel-centre units, not the native row iterator."""
    f.require(0.95 <= scale <= 1.12 and kind in range(4) and mode in range(5), "arm")
    y, x = np.indices((H, W), dtype=float)
    xx, yy = (x - s.CX) / scale, (y - s.CY) / scale
    factors = (1.0, 1.0, 1.0)
    if mode:
        profile = s.PROFILES[("nominal", "nominal", "half", "reverse")[mode - 1]]
        if kind in (1, 3):
            k1, k2 = profile["poly5"]
            r2 = (xx**2 + yy**2) / (H / 2) ** 2
            mult = 1 + k1 * r2 + k2 * r2**2
            xx *= mult
            yy *= mult
        if kind in (2, 3):
            red, blue = profile["tca"]
            factors = (red, 1.0, blue)
    return np.stack([np.stack((s.CX + xx * k, s.CY + yy * k), axis=-1) for k in factors], axis=2)


def exterior(grid):
    return np.any((grid < 0) | (grid > (W - 1, H - 1)), axis=-1).sum((0, 1)).tolist()


def clip_truth(grid):
    """Four in-bounds floor/ceil neighbours per colour, three colour intersection."""
    f.require(grid.shape == (H, W, 3, 2) and np.isfinite(grid).all(), "grid")
    field = f.bitfield().astype(bool)
    x, y = grid[..., 0], grid[..., 1]
    active = (x >= 0) & (x < W) & (y >= 0) & (y < H)
    for X in (np.floor(x), np.ceil(x)):
        for Y in (np.floor(y), np.ceil(y)):
            active &= (X < W) & (Y < H)
            active &= field[Y.clip(0, H - 1).astype(int), X.clip(0, W - 1).astype(int)]
    return np.all(active, axis=2), active[..., 1]


def weights(center, extent):
    sample = np.clip(center, 0, extent - 1)
    keys = np.floor(sample).astype(int) + np.arange(-1, 3)
    t = np.abs(keys - sample)
    w = np.where(t < 1, 1 + (1.5 * t - 2.5) * t * t, np.where(t < 2, 2 + t * (-4 + t * (2.5 - 0.5 * t)), 0))
    return keys.clip(0, extent - 1), w


def joint(frame, clipped, scale):
    grid = coordinates(scale, 3, 1)
    truth, green = clip_truth(grid)
    delta = lambda a: int(np.count_nonzero(truth != a))
    src = f.ramp().astype("<f4").astype(float)
    y, x = np.indices((H, W), dtype=float)
    q = ((x - s.CX) ** 2 + (y - s.CY) ** 2) / ((W / 2) ** 2 + (H / 2) ** 2)
    p = s.PROFILES["nominal"]["pa"]
    gain = 1 + q * (p[0] + q * (p[1] + q * p[2]))
    camera = src @ np.linalg.inv(s.CAMERA_TO_OUTPUT).T / gain[..., None]
    result = []
    for x0, y0 in ANCHORS:
        channel = []
        for i, (xx, yy) in enumerate(grid[y0, x0]):
            cols, c = weights(xx, W)
            rows, r = weights(yy, H)
            channel.append(r @ camera[np.ix_(rows, cols, [i])].squeeze(2) @ c)
        predicted = s.CAMERA_TO_OUTPUT @ channel
        measured = frame[y0, x0].astype(float)
        result.append(
            {
                "xy": [x0, y0],
                "expected": predicted.tolist(),
                "observed": measured.tolist(),
                "error": maximum(predicted - measured),
                "unchanged_error": maximum(predicted - src[y0, x0]),
            }
        )
    error = max(r["error"] for r in result)
    f.require(
        delta(green) and delta(f.bitfield()) and max(r["unchanged_error"] for r in result) > TOL,
        "insensitive fixture",
    )
    return {
        "anchors": result,
        "max_anchor_error": error,
        "expected_clipped": int(truth.sum()),
        "changed_from_input": delta(f.bitfield()),
        "changed_from_green": delta(green),
        "wrong_clipped": delta(clipped),
        "exterior_rgb": exterior(grid),
        "passed": bool(error <= TOL and not delta(clipped)),
    }


def signs(rows):
    f.require(len(rows) >= 36, "rows")
    flat = np.array([rows[m]["corner_to_center"] for m in (4, 0, 3, 1)])
    dist, tca, rb = [], [], []
    line = True
    for mode in (4, 0, 3):
        d = rows[12 + mode]
        for key in ("row_sag_px", "column_sag_px"):
            line &= d[key][0][1] > 0 > d[key][-1][1]
        ids = (0, 4, 20, 24)
        dist.append([d["points"][j]["radial_px"] for j in ids])
        tca.append([rows[24 + mode]["points"][j]["radial_px"] for j in ids])
        rb.append([rows[24 + mode]["points"][j]["rb_px"] for j in ids])
    dist, tca, rb = map(np.asarray, (dist, tca, rb))
    return {
        "flat": bool((np.diff(flat, axis=0) > 0).all()),
        "distortion": bool((dist > 0).all() and (np.diff(dist, axis=0) < 0).all()),
        "tca": bool(
            (tca[..., 0] > 0).all()
            and (tca[..., 2] < 0).all()
            and (rb > 0).all()
            and (np.diff(rb, axis=0) < 0).all()
        ),
        "line_direction": bool(line),
    }


def valid(data):
    f.require(set(data) == {"rgb", "clipped", "scale"}, "fields")
    for k, dtype, shape in (("scale", "<f8", ()), ("rgb", "<f4", (H, W, 3)), ("clipped", "|u1", (H, W))):
        a = data[k]
        f.require(
            type(a) is np.ndarray
            and a.dtype.str == dtype
            and a.shape == (44, *shape)
            and np.isfinite(a).all(),
            "invalid " + k,
        )
    f.require(data["clipped"].max() <= 1 and not data["clipped"][:36].any(), "mask")
    f.require(np.all((data["scale"] >= 0.95) & (data["scale"] <= 1.12)), "magnification")
    return (data[k] for k in ("rgb", "clipped", "scale"))


def report(data):
    rgb, mask, scale = valid(data)
    inputs = f.fixtures()
    rows = []
    rotation = {k: [] for k in f.NAMES}
    reference = (1, 13, 25, 36)
    off = {}
    manual = {}
    edges = {}
    reject = []
    combined = joint(rgb[36], mask[36], scale[36])
    expected, _ = clip_truth(coordinates(scale[36], 3, 1))
    for i, (kind, mode, o) in enumerate(f.ORDER):
        k = f.NAMES[kind]
        base = reference[kind]
        factor = float(scale[i])
        if o == 1 and i < 36:
            edges[str(i)] = exterior(coordinates(factor, kind, mode))
        if not mode:
            off[k] = bool(inputs[kind].tobytes() == rgb[i].tobytes() and factor == 1.0)
            if not off[k]:
                reject.append("bypass " + k)
        elif mode == 2:
            manual[k] = bool(rgb[i].tobytes() == rgb[base].tobytes() and factor == scale[base])
            if not manual[k]:
                reject.append("manual " + k)
        if mode == 1:
            error = maximum(rgb[i].astype(float) - rgb[base])
            count = int(np.count_nonzero(mask[i] != mask[base]))
            equal = bool(factor == scale[base])
            ok = error < TOL and not count and equal
            rotation[k].append(
                {"index": i, "max_abs": error, "clip_errors": count, "same_scale": equal, "passed": ok}
            )
            if not ok:
                reject.append("orientation " + str(i))
        if kind == 3:
            limits = [float(rgb[i].min()), float(rgb[i].max())]
            keep = bool(
                limits[0] < 0
                and 1 < limits[1]
                and rotation[k][-1]["passed"]
                and combined["passed"]
                and np.array_equal(mask[i], expected)
            )
            rows.append(
                {
                    "kind": k,
                    "scale": factor,
                    "limits": limits,
                    "clipped": int(mask[i].sum()),
                    "passed": keep,
                }
            )
            if not keep:
                reject.append("joint " + str(i))
        else:
            record = s.measure(k, rgb[i], factor)
            rows.append(record)
            if record["passed"] != (mode in (1, 2)):
                reject.append("single " + str(i))
    negative = signs(rows)
    if not all(negative.values()):
        reject.append("directions")
    masses = np.array([p["mass"] for r in rows[12:36] for p in r["points"]])
    strengths = np.array([p["peak"] for r in rows[12:36] for p in r["points"]])
    f.require(masses.size == strengths.size == 1800, "point coverage")
    summary = {
        "accepted": not reject,
        "failed": reject,
        "n": len(rows),
        "windows": masses.size,
        "signal": [float(masses.min()), float(masses.max()), float(strengths.min())],
        "single_passes": [sum(r["passed"] for r in rows[i : i + 12]) for i in (0, 12, 24)],
        "nominal_peak": [
            max(rows[i + j][metric] for j in (1, 2, 5, 6, 7, 8, 9, 10, 11))
            for i, metric in (
                (0, "max_abs"),
                (12, "point_max_px"),
                (24, "point_max_px"),
                (24, "tca_max_px"),
            )
        ],
        "orientation_max": {k: max(r["max_abs"] for r in v) for k, v in rotation.items()},
        "joint_peak": combined["max_anchor_error"],
        "clipped": combined["expected_clipped"],
        "clip_mismatch": combined["wrong_clipped"],
        "negative": negative,
    }
    return {
        "summary": summary,
        "rows": rows,
        "off": off,
        "manual": manual,
        "orientation": rotation,
        "negative": negative,
        "exterior_rgb": edges,
        "joint": combined,
    }


def compare(cpu, gpu):
    c, cm, cs = valid(cpu)
    g, gm, gs = valid(gpu)
    f.require(np.array_equal(cs, gs), "scale mismatch")
    pairs = []
    for i in range(44):
        diff = np.abs(c[i].astype(float) - g[i])
        pairs.append(
            {
                "index": i,
                "peak": float(diff.max()),
                "over": int((diff.max(axis=2) > TOL).sum()),
                "mask": int(np.count_nonzero(cm[i] != gm[i])),
            }
        )
    return pairs
