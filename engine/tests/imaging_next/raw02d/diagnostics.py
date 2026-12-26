"""Paired diagnostics for independently bound, upright sRGB16 outputs.

For a frame choose boxes once with raw02.compare.regions on ungraded PV2.
Never expose coordinates, pixels, source identity or the LUT in the summary.
"""
import math
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "raw02"))
from compare import rgb

WEIGHTS = np.array([.2126, .7152, .0722])
QUANTILES = (1, 5, 10, 20, 25, 50, 75, 80, 95, 99)


def luma(image):
    return (image @ WEIGHTS) / 65535


def colour(image):
    """Mean Oklab vector, then cylindrical coordinates. IEC sRGB, D65."""
    v = image.astype(np.float64) / 65535
    lin = np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055)**2.4)
    # Björn Ottosson, A perceptual color space for image processing (2020),
    # https://bottosson.github.io/posts/oklab/ updated 2021 matrices.
    lms = lin @ np.array([
        [.4122214708, .5363325363, .0514459929],
        [.2119034982, .6806995451, .1073969566],
        [.0883024619, .2817188376, .6299787005],
    ]).T
    light, a, b = np.cbrt(lms).mean(axis=(0, 1)) @ np.array([
        [.2104542553, .7936177850, -.0040720468],
        [1.9779984951, -2.4285922050, .4505937099],
        [.0259040371, .7827717662, -.8086757660],
    ]).T
    c = math.hypot(a, b)
    return dict(light=float(light), chroma=c, hue=math.degrees(math.atan2(b, a)) % 360
                if c > 1e-5 else None)


def hue_gap(x, y):
    if x is None or y is None:
        return None
    return abs((x - y + 180) % 360 - 180)


def region(image):
    y = luma(image)
    residual = y[1:-1, 1:-1] - .25 * (
        y[:-2, 1:-1] + y[2:, 1:-1] + y[1:-1, :-2] + y[1:-1, 2:])
    return dict(mean=float(y.mean()), std=float(y.std()),
                gradient=float(np.abs(np.diff(y, axis=1)).mean() * 255),
                residual=float(np.median(np.abs(residual)) * 255),
                p95=float(np.percentile(y, 95)), p99=float(np.percentile(y, 99)),
                black=int(np.count_nonzero(image.max(axis=2) == 0)))


def measure(image, zero, control, boxes):
    rgb(image, np.uint16)
    for other in (zero, control):
        rgb(other, np.uint16, image.shape)
    y = luma(image)
    peak = image.max(axis=2)
    b0, black = zero.max(axis=2) == 0, peak == 0
    lift = y[b0 & ~black]
    clip, was = peak == 65535, control.max(axis=2) == 65535
    count = np.count_nonzero
    quantiles = dict(zip(map(str, QUANTILES), np.percentile(y, QUANTILES).tolist()))
    codes = np.rint(y * 65535)
    bins = [int(count((codes >= a) & (codes <= b))) for a, b in
            ((0, 0), (1, 256), (257, 2048), (2049, 6553))]
    out = dict(pixels=int(y.size), percentiles=quantiles, bins=bins,
               iqr=quantiles["75"] - quantiles["25"], span=quantiles["80"] - quantiles["20"],
               zero_any=int(count(image.min(axis=2) == 0)), black=int(count(black)),
               b0=int(count(b0)), kept=int(count(b0 & black)), lifted=int(lift.size),
               lift95=float(np.percentile(lift, 95)) if lift.size else None,
               lift_max=float(lift.max()) if lift.size else None,
               new=int(count(black & ~b0)), clip=int(count(clip)),
               clip_rgb=[int(count(image[..., i] == 65535)) for i in range(3)],
               clip_all=int(count(image.min(axis=2) == 65535)),
               clip_new=int(count(clip & ~was)), clip_cleared=int(count(was & ~clip)))
    for tag in ("detail", "warm", "light", "dark", "contrast"):
        x, y0, size, _ = boxes[tag]
        roi = np.s_[y0:y0+size, x:x+size]
        sub = image[roi]
        if min(x, y0) < 0 or size != 512 or sub.shape != (512, 512, 3):
            raise ValueError("invalid box")
        row = out[tag] = region(sub)
        if tag == "warm":
            row.update(colour(sub))
            a = colour(control[roi])
            z = colour(zero[roi])
            row.update(rgb=(sub.mean(axis=(0, 1)) / 65535).tolist(),
                       vs_a=hue_gap(row["hue"], a["hue"]), vs_zero=hue_gap(row["hue"], z["hue"]),
                       chroma_ratio=row["chroma"] / a["chroma"] if a["chroma"] > 1e-5 else None)
            for key, limit in (("bottom", 0), ("top", 65535)):
                row[key] = int(count(np.any(sub == limit, axis=2)))
                row[key + "_new"] = int(count(np.any(
                    (sub == limit) & (control[roi] != limit), axis=2)))
    return out


def flags(row, a, anchor=False):
    """Describe vetoes. An empty list does not confer product eligibility."""
    failed = []
    if anchor and (row["new"] > 100 or row["clip"]):
        failed.append("anchor")
    if row["lifted"] > row["b0"] * .01 and row["lift95"] > .002:
        failed.append("lift")
    if abs(row["percentiles"]["50"] - a["percentiles"]["50"]) > .01:
        failed.append("median")
    if row["iqr"] < .95 * a["iqr"]:
        failed.append("iqr")
    for name in ("detail", "contrast"):
        if row[name]["gradient"] < .95 * a[name]["gradient"]:
            failed.append(name)
    if (a["dark"]["black"] < 512**2 * .1
            and row["dark"]["residual"] > 1.25 * a["dark"]["residual"]):
        failed.append("residual")
    warm = row["warm"]
    if None in (warm["vs_a"], warm["vs_zero"], a["warm"]["vs_zero"]):
        failed.append("hue_unknown")
    elif warm["vs_a"] > 3 or warm["vs_zero"] > a["warm"]["vs_zero"] + 2:
        failed.append("hue")
    if warm["bottom_new"] or warm["top_new"]:
        failed.append("warm_endpoints")
    if row["clip_new"] > .0005 * row["pixels"]:
        failed.append("clip")
    return failed
