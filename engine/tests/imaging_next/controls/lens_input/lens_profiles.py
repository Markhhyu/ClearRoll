"""Decode one paired reading of packaged PtLens rows. No database edits or image access."""

import math

import numpy as np

if __package__:
    from . import lens_extent as ext
    from . import lens_input as f
else:
    import lens_extent as ext
    import lens_input as f


DIMS = ((6000, 4000), (7028, 4688)) * 2
FP = np.float32


def calibrated(anchors, focal):
    """Reproduce the FP32 Hermite parameter order for the fixed 34 and 35 mm inputs."""
    expected = np.array([28.0, 35.0, 42.0, 50.0, 75.0] if focal == 34 else [35.0])
    f.require(np.array_equal(anchors[:, 0], expected) and np.isfinite(anchors).all(), "anchors")
    f.require(np.array_equal(anchors, anchors.astype("<f4")), "field precision")
    data = FP(anchors)
    real = data[:, 0] * (FP(1) - data[:, 2] - data[:, 3] - data[:, 4])
    f.require(np.array_equal(real, data[:, 1]), "anchor focal length")
    if focal == 35:
        return data[0]
    f.require(focal == 34, "focal")
    points = data[:3, 1:].copy()
    points[:, 1:] *= data[:3, :1]
    a, b, c = points
    # insert_spline sorts by focal - anchor, so the two knots are 35, 28.
    # The missing fourth knot uses the one-sided slope a-b.
    t = FP(1 / 7)
    t2 = t * t
    t3 = t2 * t
    h1 = FP(2) * t3 - FP(3) * t2 + FP(1)
    h2 = t3 - FP(2) * t2 + t
    h3 = FP(-2) * t3 + FP(3) * t2
    h4 = t3 - t2
    value = h1 * b + h2 * ((a - c) * FP(0.5)) + h3 * a + h4 * (a - b)
    value[1:] /= FP(focal)
    return np.array([focal, *value], dtype="<f4")


def check_parameters(p, curve, w, h):
    z, inv, ns, cx, cy, real, *coeff = p
    f.require(np.isfinite(p).all() and np.isfinite(curve).all(), "nonfinite")
    f.require(
        0.85 < z < 1.20 and z == float(FP(z)) and inv == float(FP(1) / FP(z)) and real == curve[1],
        "scale or focal",
    )
    normal = math.hypot(36, 24) / math.hypot(w, h) / real
    f.require(
        np.allclose([ns, cx, cy], [normal, normal * (w - 1) / 2, normal * (h - 1) / 2], rtol=1e-14, atol=0),
        "origin",
    )
    a, b, c = curve[2:]
    den = 1 - a - b - c
    scale = real / 12.0
    target = np.array([a * scale**3 / den**4, b * scale**2 / den**3, c * scale / den**2])
    f.require(
        np.array_equal(coeff, FP(coeff)) and np.allclose(target, coeff, rtol=2e-6, atol=1e-10),
        "PtLens coefficients",
    )


def decode(blob):
    f.require(len(blob) == (6 + 2) * 40 + 4 * 92 + sum(w * 72 for w, h in DIMS), "record length")
    offset = 0
    data = {
        "sizes": np.array(DIMS, dtype="<u4"),
        "rows": np.array([[0, (h - 1) // 2, h - 1] for w, h in DIMS], dtype="<u4"),
    }
    params = []
    loaded = []
    for i, (w, h) in enumerate(DIMS):
        if i % 2 == 0:
            n = 5 if i == 0 else 1
            knots = np.frombuffer(blob, "<f8", (n + 1) * 5, offset).reshape(n + 1, 5)
            offset += (n + 1) * 40
            curve = knots[-1]
            f.require(np.array_equal(curve, calibrated(knots[:-1], 34 if i == 0 else 35)), "interpolation")
            loaded.append(knots.tolist())
        ids = np.frombuffer(blob, "<u4", 5, offset)
        f.require(np.array_equal(ids[:2], [w, h]) and np.array_equal(ids[2:], data["rows"][i]), "geometry")
        par = np.frombuffer(blob, "<f8", 9, offset + 20)
        check_parameters(par, curve, w, h)
        if i % 2:
            f.require(np.array_equal(params[-1][5:], par[5:]), "terms changed")
        params.append(par)
        grid = np.frombuffer(blob, "<f4", 18 * w, offset + 92).reshape(3, w, 6)
        f.require(
            np.isfinite(grid).all()
            and grid[:, :, :2].tobytes() == grid[:, :, 2:4].tobytes() == grid[:, :, 4:].tobytes(),
            "channels",
        )
        data["c" + str(i)] = grid
        offset += 92 + w * 72
    data["param"] = np.asarray(params, dtype="<f8")
    return data, loaded


def maps(w, h, p, rows):
    scale, inv, ns, cx, cy, _, a, b, c = p
    x = np.arange(w, dtype=float)
    y = rows.astype(float)[:, None]

    def pair(xx, yy):
        return np.stack(np.broadcast_arrays(xx, yy), axis=-1)

    sensor = pair(x - (w - 1) / 2, y - (h - 1) / 2)
    unit = sensor * ns / scale
    radius = np.hypot(unit[..., 0], unit[..., 1])
    poly = 1 + radius * (c + radius * (b + radius * a))
    answer = sensor / scale * poly[..., None] + [(w - 1) / 2, (h - 1) / 2]
    seq = np.full(w, ns, dtype="<f4")
    seq[0] = -cx
    alternatives = {
        "accumulate": np.cumsum(seq, dtype=FP),
        "direct32": FP(x) * FP(ns) - FP(cx),
        "direct64": FP(x * ns - cx),
    }
    models = {}
    yy = FP(y * ns - cy)
    for k, initial in alternatives.items():
        v = pair(initial, yy) * FP(inv)
        r2 = v[..., 0] * v[..., 0] + v[..., 1] * v[..., 1]
        r = np.sqrt(r2)
        factor = FP(a) * r2 * r + FP(b) * r2 + FP(c) * r + FP(1)
        models[k] = (v * factor[..., None] + FP([cx, cy])) * FP(1 / ns)
    return answer, models


def evaluate(blob):
    data, loaded = decode(blob)
    results = []
    for i, (w, h) in enumerate(DIMS):
        native = data["c" + str(i)][:, :, :2]
        ideal, models = maps(w, h, data["param"][i], data["rows"][i])
        f.require(native.tobytes() == models["accumulate"].astype("<f4").tobytes(), "native replay")
        use = ext.status(ideal, w, h).all(axis=-1)
        f.require(use.any(), "empty")
        methods = {}
        for k, g in models.items():
            v = ext.summarize(ideal, g, native, w, h)
            errors = np.linalg.norm((g - ideal)[use], axis=1)
            v.update(radial=float(errors.max()), over_distance=int((errors > ext.THRESHOLD).sum()))
            methods[k] = v
        results.append(methods)
    return {"calibration": loaded, "params": data["param"].tolist(), "rows": results}
