"""RAW-06 B2 synthetic controls for the existing Bayer chroma modes.

Inputs are the unrotated scene-linear ProPhoto RGB strips *after* RCD, before
colour cleanup. These are analytic signals with assigned ground truth. They
cannot measure a camera's noise or predict demosaicing and rendering losses.
"""

from __future__ import annotations

import math

import numpy as np

MODES = ("Off", "Denoise", "DenoiseAndDefringe")
SHAPE = (32, 96, 3)
_RGB = tuple[float, float, float]


def rois() -> dict[str, tuple[int, int, int, int]]:
    """Return half-open (x0, y0, x1, y1) rectangles in sensor coordinates."""
    return {
        "true3": (8, 4, 9, 28),
        "wide5": (24, 4, 25, 28),
        "equal3": (40, 4, 41, 28),
        "fringe1": (56, 4, 57, 28),
        "texture6": (68, 4, 92, 28),
    }


def image() -> np.ndarray:
    """Create a fresh contiguous HWC float32 chart. All panels are vertical."""
    out = np.empty(SHAPE, dtype=np.float32, order="C")
    for x, radius in ((8, 1), (24, 2), (40, 1)):
        # Keep real colour, vary the width or equalise the two neutral flanks.
        out[:, x - 8 : x - radius] = 0.197286 if x == 40 else 0.16
        out[:, x - radius : x + radius + 1] = (0.24, 0.18, 0.24)
        out[:, x + radius + 1 : x + 8] = 0.197286 if x == 40 else 0.64

    # A synthetic optical fringe with the dark side's Y and +0.06 purple.
    out[:, 48:56] = 0.16
    out[:, 56] = (0.202714, 0.142714, 0.202714)
    out[:, 57:64] = 0.64

    # Four complete cycles within the ROI, plus guard columns. R-G = d,
    # B-G = 0, Y = 0.18. The exact cosine samples avoid platform-dependent
    # trig roundoff when generating the float32 input.
    cycle = (1.0, 0.5, -0.5, -1.0, -0.5, 0.5)
    for x in range(64, SHAPE[1]):
        d = 0.004 * cycle[(x - 68) % 6]
        out[:, x] = (0.18 + 0.712 * d, 0.18 - 0.288 * d, 0.18 - 0.288 * d)
    return out


def texture_amplitude(pixels: np.ndarray) -> float:
    """First harmonic of R-G at 1/6 cycle per pixel over the full texture ROI."""
    if (
        type(pixels) is not np.ndarray
        or pixels.shape != SHAPE
        or pixels.dtype not in (np.float32, np.float64)
        or not np.isfinite(pixels).all()
    ):
        raise ValueError("expected a finite float32 or float64 RGB chart")
    x0, y0, x1, y1 = rois()["texture6"]
    patch = pixels[y0:y1, x0:x1].astype(np.float64)
    signal = (patch[..., 0] - patch[..., 1]).mean(axis=0)
    phase = np.arange(x1 - x0) * (2.0 * math.pi / 6.0)
    return 2.0 * math.hypot(float(signal @ np.cos(phase)), float(signal @ np.sin(phase))) / len(signal)


def _luma(rgb: _RGB) -> float:
    r, g, b = rgb
    return 0.2880 * r + 0.7119 * g + 0.0001 * b


def _purple(rgb: _RGB) -> float:
    r, g, b = rgb
    return max(0.0, min(r, b) - g)


def _ramp(lo: float, hi: float, value: float) -> float:
    t = min(1.0, max(0.0, (value - lo) / (hi - lo)))
    return t * t * (3.0 - 2.0 * t)


def _correct(rgb: _RGB, drg: float, dbg: float, headroom: bool) -> _RGB:
    # A common offset restores Y. In compatible16 the first cube face hit
    # limits the entire direction, so per-channel clamping would be incorrect.
    offset = 0.2880 * drg + 0.0001 * dbg
    delta = (drg - offset, -offset, dbg - offset)
    scale = 1.0
    if not headroom:
        for start, step in zip(rgb, delta):
            if abs(step) > 1e-8:
                scale = min(scale, ((1.0 if step > 0 else 0.0) - start) / step)
    return (rgb[0] + scale * delta[0], rgb[1] + scale * delta[1], rgb[2] + scale * delta[2])


def reference(pixels: np.ndarray, mode: str, *, headroom: bool = False) -> np.ndarray:
    """Independent scalar float64 expectation for spk_bayer_chroma_denoise.comp.

    Coordinates are unflipped. Supply the whole image or include both halo
    rows on each interior strip edge before cropping the result. Off widens
    the original RGB values. The two other modes sample the same source.
    """
    if type(mode) is not str or mode not in MODES or type(headroom) is not bool:
        raise ValueError("unknown Bayer chroma mode or non-boolean headroom")
    if (
        type(pixels) is not np.ndarray
        or pixels.ndim != 3
        or pixels.shape[2] != 3
        or not pixels.size
        or pixels.dtype != np.float32
        or not pixels.flags.c_contiguous
        or not np.isfinite(pixels).all()
    ):
        raise ValueError("expected nonempty contiguous finite HWC float32 RGB")
    if not headroom and (pixels.min() < 0.0 or pixels.max() > 1.0):
        raise ValueError("compatible16 input must be within [0, 1]")
    out = pixels.astype(np.float64)
    if mode == "Off":
        return out

    height, width = pixels.shape[:2]

    def sample(x: int, y: int) -> _RGB:
        i, j = min(height - 1, max(0, y)), min(width - 1, max(0, x))
        r, g, b = pixels[i, j].tolist()
        return r, g, b

    def denoise(x: int, y: int) -> _RGB:
        center = sample(x, y)
        cy = _luma(center)
        level = min(1.0, max(0.0, cy))
        yr = 0.004 + 0.035 * level
        cr = 0.006 + 0.045 * math.sqrt(level)
        u, v = center[0] - center[1], center[2] - center[1]
        total = du = dv = 0.0
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                rgb = sample(x + dx, y + dy)
                a = rgb[0] - rgb[1] - u
                b = rgb[2] - rgb[1] - v
                w = (2 - abs(dx)) * (2 - abs(dy))
                w *= 1.0 - _ramp(yr / 4, yr, abs(_luma(rgb) - cy))
                w *= 1.0 - _ramp(cr / 2, cr, max(abs(a), abs(b)))
                total += w
                du += w * a
                dv += w * b
        return _correct(center, du / total, dv / total, headroom)

    def defringe(x: int, y: int, center: _RGB) -> _RGB:
        # Only the center was denoised. Read both flanks from the input strip.
        level = max(0.0, _luma(center))
        floor = 0.002 + 0.01 * level
        purple = _purple(center)
        if purple <= floor:
            return center
        removal = 0.0
        for dx, dy in ((2, 0), (0, 2), (2, 2), (-2, 2)):
            a, b = sample(x - dx, y - dy), sample(x + dx, y + dy)
            ya, yb = _luma(a), _luma(b)
            peak = max(0.0, ya, yb)
            edge = _ramp(0.006 + 0.05 * peak, 0.020 + 0.18 * peak, abs(ya - yb))
            spike = max(0.0, purple - max(_purple(a), _purple(b)))
            isolation = _ramp(floor, 0.012 + 0.025 * level, spike)
            removal = max(removal, edge * spike * isolation)
        return _correct(center, -removal, -removal, headroom)

    for y in range(height):
        for x in range(width):
            rgb = denoise(x, y)
            out[y, x] = defringe(x, y, rgb) if mode == "DenoiseAndDefringe" else rgb
    return out
