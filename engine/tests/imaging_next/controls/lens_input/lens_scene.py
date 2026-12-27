"""Independent synthetic RAW-08 input and truth. See SCENE.md for the geometry."""

import math
from numbers import Real

import numpy as np

KINDS = ("flat", "distortion", "tca")
PROFILES = {
    "nominal": {"poly5": (0.020, 0.003), "tca": (1.012, 0.988), "pa": (-0.32, 0.06, -0.02)},
    "half": {"poly5": (0.010, 0.0015), "tca": (1.006, 0.994), "pa": (-0.16, 0.03, -0.01)},
    "reverse": {"poly5": (-0.020, -0.003), "tca": (0.988, 1.012), "pa": (0.32, -0.06, 0.02)},
}
CAMERA_TO_OUTPUT = np.full((3, 3), -0.125)
np.fill_diagonal(CAMERA_TO_OUTPUT, 1.25)
CAMERA_TO_OUTPUT.flags.writeable = False

WIDTH, HEIGHT = 384, 256
CX, CY = (WIDTH - 1) / 2, (HEIGHT - 1) / 2
U, V = (-136, -68, 0, 68, 136), (-80, -40, 0, 40, 80)
FLAT = (0.25, 0.5, 0.75)
FLOOR, AMPLITUDE, SIGMA = 0.125, 0.5, 2.4
FLAT_LIMIT, POINT_LIMIT = 5e-5, 0.05


def _grid():
    y, x = np.indices((HEIGHT, WIDTH), dtype=np.float64)
    return x - CX, y - CY


def _dots(x, y):
    # Separable sum of 25 continuous Gaussians. No interpolation of a raster.
    def axis(t, offsets):
        return sum(np.exp(-0.5 * ((t - p) / SIGMA) ** 2) for p in offsets)

    return FLOOR + AMPLITUDE * axis(x, U) * axis(y, V)


def _poly5_inverse(rd, k1, k2):
    """Locate the ideal object radius that illuminated each sensor position."""

    def forward(r):
        r2 = r * r
        return r * (1 + k1 * r2 + k2 * r2**2)

    # A positive lower bound on the derivative gives a single root throughout
    # the bracket, including the opposite-sign synthetic profile.
    end = 2.4
    if 1 - 3 * abs(k1) * end**2 - 5 * abs(k2) * end**4 <= 0 or forward(end) < rd.max():
        raise ValueError("unbracketed or ambiguous poly5 mapping")
    lo, hi = np.zeros_like(rd), np.full_like(rd, end)
    for _ in range(48):
        mid = (lo + hi) / 2
        lower = forward(mid) < rd
        lo, hi = np.where(lower, mid, lo), np.where(lower, hi, mid)
    return (hi + lo) / 2


def scene(kind, profile="nominal"):
    """Return a defective linear working-RGB frame, C-order float64 (256,384,3).

    Use one nominal input across ALL native profile choices. Other input
    profiles are available to test the independence and sign of the witness.
    """
    if kind not in KINDS or profile not in PROFILES:
        raise ValueError("unknown scene or synthetic profile")
    p = PROFILES[profile]
    x, y = _grid()
    if kind == "flat":
        a, b, c = p["pa"]
        r2 = (x * x + y * y) / ((WIDTH / 2) ** 2 + (HEIGHT / 2) ** 2)
        light = 1 + a * r2 + b * r2**2 + c * r2**3
        return light[..., None] * FLAT
    if kind == "distortion":
        rd = np.hypot(x, y) / (HEIGHT / 2)
        # Both dimensions are even, so no pixel centre coincides with the axis.
        ratio = _poly5_inverse(rd, *p["poly5"]) / rd
        return np.repeat(_dots(x * ratio, y * ratio)[..., None], 3, axis=2)
    kr, kb = p["tca"]
    camera = np.stack([_dots(x / k, y / k) for k in (kr, 1.0, kb)], axis=2)
    return camera @ CAMERA_TO_OUTPUT.T


def _scale(kind, scale):
    if kind not in KINDS:
        raise ValueError("unknown scene")
    if not isinstance(scale, Real) or isinstance(scale, bool):
        raise TypeError("crop scale must be a real number")
    if not 0.95 <= scale <= 1.12 or (kind == "flat" and scale != 1):
        raise ValueError("crop scale outside the single-effect fixture")
    return float(scale)


def ideal(kind, scale=1.0):
    """Analytic object after the reported magnification, without any defect."""
    scale = _scale(kind, scale)
    if kind == "flat":
        return np.full((HEIGHT, WIDTH, 3), FLAT, dtype=np.float64)
    x, y = _grid()
    return np.repeat(_dots(x / scale, y / scale)[..., None], 3, axis=2)


def _flat_metrics(image):
    middle = image[127:129, 191:193].mean(axis=(0, 1))
    if np.any(middle <= 0):
        raise ValueError("invalid flat-field centre")
    edges = (slice(0, 8), slice(-8, None))
    corners = np.array([image[y, x].mean(axis=(0, 1)) for y in edges for x in edges])
    return {
        "center_rgb": middle.tolist(),
        "corners_rgb": corners.tolist(),
        "corner_to_center": (corners / middle).tolist(),
    }


def _point(image, u, v, scale):
    expected = np.array([CX + scale * u, CY + scale * v])
    x0, y0 = np.ceil(expected - 17).astype(int)
    x1, y1 = np.floor(expected + 17).astype(int)
    patch = image[y0 : y1 + 1, x0 : x1 + 1]
    # Inverse of (11 I - J) / 8 is (8 I + J) / 11, J = all ones.
    camera = (8 * patch + patch.sum(axis=2, keepdims=True)) / 11
    weights = np.maximum(camera - FLOOR, 0.0)
    mass = weights.sum(axis=(0, 1))
    peak = weights.max(axis=(0, 1))
    if np.any(peak < 0.2) or np.any(mass < 5) or np.any(mass > 60):
        raise ValueError(f"missing or invalid spot at ({u},{v})")
    xx = np.arange(x0, x1 + 1) @ weights.sum(axis=0) / mass
    yy = np.arange(y0, y1 + 1) @ weights.sum(axis=1) / mass
    centroid = np.column_stack((xx, yy))
    delta = centroid - expected
    radial = delta @ np.array([u, v]) / math.hypot(u, v) if u or v else None
    return {
        "uv": [u, v],
        "expected_xy": expected.tolist(),
        "camera_xy": centroid.tolist(),
        "mass": mass.tolist(),
        "peak": peak.tolist(),
        "error_px": np.linalg.norm(delta, axis=1).tolist(),
        "radial_px": radial.tolist() if radial is not None else None,
        "rg_px": float(np.linalg.norm(centroid[0] - centroid[1])),
        "bg_px": float(np.linalg.norm(centroid[2] - centroid[1])),
        "rb_px": float(np.linalg.norm(centroid[0] - centroid[2])),
    }


def _point_metrics(image, scale):
    points = [_point(image, u, v, scale) for v in V for u in U]
    corners = [points[i] for i in (0, 4, 20, 24)]
    green = np.array([p["camera_xy"][1] for p in points]).reshape(5, 5, 2)

    def bow(rows):
        # Signed cross-axis sag at the three interior stations of each line.
        t = np.array([0.25, 0.5, 0.75])
        return rows[:, 1:4] - (rows[:, :1] * (1 - t) + rows[:, 4:] * t)

    rows = bow(green[:, :, 1])
    cols = bow(green[:, :, 0].T)
    return {
        "points": points,
        "point_max_px": max(max(p["error_px"]) for p in points),
        "tca_max_px": max(max(p["rg_px"], p["bg_px"]) for p in points),
        "center_rb_px": points[12]["rb_px"],
        "corner_rb_min_px": min(p["rb_px"] for p in corners),
        "corner_rb_max_px": max(p["rb_px"] for p in corners),
        "row_sag_px": rows.tolist(),
        "column_sag_px": cols.tolist(),
        "line_max_px": float(max(np.abs(rows).max(), np.abs(cols).max())),
    }


def measure(kind, frame, scale=1.0):
    """Measure one oriented-back frame. Scale is the reported crop, never its inverse."""
    scale = _scale(kind, scale)
    if type(frame) is not np.ndarray or frame.dtype not in (np.float32, np.float64):
        raise TypeError("expected a linear float32 or float64 RGB frame")
    if frame.shape != (HEIGHT, WIDTH, 3) or not np.isfinite(frame).all():
        raise ValueError("expected a finite 256x384 RGB frame")
    image = frame.astype(np.float64, copy=False)
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        delta = image - ideal(kind, scale)
        result = {
            "kind": kind,
            "scale": scale,
            "max_abs": float(np.abs(delta).max()),
            "rmse": float(np.sqrt(np.mean(delta**2))),
        }
        if kind == "flat":
            result.update(_flat_metrics(image))
            result["passed"] = result["max_abs"] <= FLAT_LIMIT
        else:
            result.update(_point_metrics(image, scale))
            ok = result["point_max_px"] <= POINT_LIMIT
            result["passed"] = ok and (kind != "tca" or result["tca_max_px"] <= POINT_LIMIT)
    return result
