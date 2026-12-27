"""Evaluate the fixed linear chart independently of the recorded device values."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "spectral_base"))
from reference_table import square
from spectral_inputs import require


def axis(p, n):
    require(n >= 3 and (p >= 0).all() and (p <= 1).all(), "coordinate")
    x = p * (n - 1)
    base = np.minimum(np.floor(x).astype(int), n - 2)
    neighbors = base[..., None] + np.arange(-1, 3)
    t = abs(x[..., None] - neighbors)
    # Mitchell-Netravali B=C=1/3.
    coef = np.where(t <= 1, (16 + t * t * (-36 + 21 * t)) / 18, (2 - t) ** 2 * (8 - 7 * t) / 18)
    return (n - 1) - abs((n - 1) - abs(neighbors)), coef


def weighted(table, xs, ys):
    i, r = xs
    j, c = ys
    value = np.zeros((*i.shape[:-1], 3))
    norm = np.zeros_like(value[..., 0])
    for a in range(4):
        for b in range(4):
            w = r[..., a] * c[..., b]
            value += table[i[..., a], j[..., b]] * w[..., None]
            norm += w
    require(np.isfinite(norm).all() and np.min(norm) > 0, "weight normalization")
    return value / norm[..., None]


def sample(table, uv):
    n = len(table)
    require(table.shape == (n, n, 3) and uv.shape[-1] == 2, "sample shape")
    return weighted(table, axis(uv[..., 0], n), axis(uv[..., 1], n))


def project(pixels, matrix):
    require(
        pixels.shape[-1] == 3
        and matrix.shape == (3, 3)
        and np.isfinite(pixels).all()
        and np.isfinite(matrix).all(),
        "RGB and matrix",
    )
    xyz = np.asarray(pixels, dtype=np.float64) @ np.asarray(matrix, dtype=np.float64).T
    brightness = xyz.sum(axis=-1, keepdims=True)
    uv = square(xyz[..., :2] / np.maximum(brightness, 1e-10))
    return uv, brightness, xyz


def exposure(table, matrix, image):
    uv, brightness, _ = project(image, matrix)
    values = sample(table, uv) * brightness
    require(np.isfinite(values).all(), "exposure")
    return values


def generated(table, matrix, scene):
    require(scene.shape == (48, 64, 3) and scene.dtype == np.dtype("<f4"), "fixed input")
    uv, lum, xyz = project(scene, matrix)
    lookup = sample(table, uv)
    raw = lookup * lum
    after = raw * 1.0
    full = after.copy()
    rounded = exposure(table.astype("<f4").astype(float), matrix.astype("<f4").astype(float), scene)
    require(np.isfinite(full).all() and raw.tobytes() == after.tobytes() == full.tobytes(), "unity")
    negatives = {
        "y_as_brightness": lookup * xyz[..., 1:2],
        "negative_clip": exposure(table, matrix, np.maximum(scene, 0)),
        "axis_swap": sample(table, uv[..., ::-1]) * lum,
        "wrong_scale": sample(table, np.minimum(1, uv * len(table) / (len(table) - 1))) * lum,
    }
    controls = {}
    for key, im in negatives.items():
        delta = np.abs(raw - im)
        require(np.max(delta) > 3e-5, "weak input control")
        controls[key] = {"peak": float(np.max(delta)), "affected": int(np.sum(delta > 3e-5))}
    return {
        "tc": uv,
        "brightness": lum,
        "raw": raw,
        "after": after,
        "input": full,
        "rounded": rounded,
    }, controls


def regions(scene):
    y, x = np.indices((48, 64))
    anchors = (y >= 8) & (y < 16)
    result = {"all": y >= 0, "ramp": y < 8, "color": y >= 16}
    for i, name in enumerate(("black", "neutral", "white", "bright", "warm", "blue1", "blue2", "dark")):
        result[name] = anchors & (x // 8 == i)
    require(
        np.sum(np.stack(list(result.values())[1:], axis=0), axis=0).min() == 1
        and sum(int(q.sum()) for q in result.values()) == 2 * y.size,
        "partition",
    )
    result.update(
        negative=(scene < 0).any(axis=-1),
        high=(scene > 1).any(axis=-1),
        grey=(scene == scene[..., :1]).all(axis=-1),
    )
    return result


def stats(reference, device, region):
    require(
        reference.shape == device.shape == (*region.shape, 3) and region.dtype == bool and region.any(),
        "mask",
    )
    rows = reference[region]
    observed = device[region].astype(np.float64)
    delta = abs(rows - observed)
    require(np.isfinite(delta).all(), "difference")
    hit, channel = np.unravel_index(np.argmax(delta), delta.shape)
    y, x = np.argwhere(region)[hit]
    return {
        "pixels": len(rows),
        "count": delta.size,
        "max_abs": float(delta[hit, channel]),
        "outside": int((delta > 3e-5).sum()),
        "p95": float(np.sort(delta.ravel())[(95 * delta.size - 1) // 100]),
        "mean_abs": float(delta.mean()),
        "max_layer": delta.max(axis=0).tolist(),
        "x_y_channel": [int(x), int(y), int(channel)],
        "double": float(rows[hit, channel]),
        "old": float(observed[hit, channel]),
    }
