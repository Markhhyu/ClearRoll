"""Known encoded-sRGB RGB16 charts for isolated exposure diagnostics.

These TIFFs exercise image-to-film and paper response, not sensor calibration.
Quantized/dequantized sRGB values are recorded; measured source remains the
reference after the host's colour conversion. No camera profile is synthesized.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import tifffile

WIDTH, HEIGHT, BLOCK, MARGIN = 768, 512, 128, 16
HERE = Path(__file__).resolve().parent
ICC = HERE.parents[2] / "resources/io/sRGB.icc"
GRAY = [0.184 * 2.0 ** e for e in range(-8, 3)]
COLORS = [(0.18, .09, .045), (.045, .18, .09), (.09, .045, .18),
          (.36, .18, .09), (.09, .36, .18), (.18, .09, .36),
          (.10, .08, .06), (.06, .08, .10), (.02, .01, .005),
          (.005, .01, .02), (.08, .08, .08)]


def encode(rgb):
    a = np.asarray(rgb, dtype=np.float64)
    if not np.isfinite(a).all() or np.any(a < 0) or np.any(a > 1):
        raise ValueError("linear sRGB range")
    enc = np.where(a <= .0031308, 12.92 * a, 1.055 * a ** (1 / 2.4) - .055)
    return np.rint(enc * 65535).astype(np.uint16)


def decode(code):
    a = np.asarray(code, dtype=np.float64) / 65535
    return np.where(a <= .04045, a / 12.92, ((a + .055) / 1.055) ** 2.4)


def patches():
    values = [("black", (0.,) * 3)]
    values += [(f"gray_{e:+d}", (v,) * 3) for e, v in zip(range(-8, 3), GRAY)]
    values += [("white", (1.,) * 3)]
    values += [(f"colour_{i:02}", rgb) for i, rgb in enumerate(COLORS)]
    assert len(values) == 24
    return values


def _patch(name, rect, rgb, neutral):
    codes = encode(rgb)
    return dict(name=name, rect=list(rect), neutral=bool(neutral),
                requested_srgb_linear=list(rgb), code16=codes.tolist(),
                decoded_srgb_linear=decode(codes).tolist())


def description(key):
    if key == "chart":
        blocks = [_patch(n, (c * BLOCK, r * BLOCK, (c + 1) * BLOCK, (r + 1) * BLOCK),
                         rgb, i < 13)
                  for i, (n, rgb) in enumerate(patches()) for r, c in [divmod(i, 6)]]
        return dict(width=WIDTH, height=HEIGHT, uniform=False, patches=blocks)
    if key not in ("uniform_m2", "uniform_0", "uniform_p2"):
        raise ValueError("fixture id")
    value = {"uniform_m2": .046, "uniform_0": .184, "uniform_p2": .736}[key]
    return dict(width=WIDTH, height=HEIGHT, uniform=True,
                patches=[_patch("uniform", (0, 0, WIDTH, HEIGHT), (value,) * 3, True)])


def render(spec):
    a = np.zeros((spec["height"], spec["width"], 3), dtype=np.uint16)
    for patch in spec["patches"]:
        x0, y0, x1, y1 = patch["rect"]
        a[y0:y1, x0:x1] = patch["code16"]
    return a


def write_cases(directory):
    directory = Path(directory)
    if directory.exists():
        raise ValueError("output directory must be new")
    directory.mkdir(parents=True)
    specs = {key: description(key) for key in ("chart", "uniform_m2", "uniform_0", "uniform_p2")}
    icc = ICC.read_bytes()
    for key, spec in specs.items():
        tifffile.imwrite(directory / f"{key}.tif", render(spec), photometric="rgb",
                         byteorder="<", metadata=None, iccprofile=icc, compression=None,
                         rowsperstrip=HEIGHT, extratags=[(274, "H", 1, 1, False)])
    manifest = dict(schema=1, kind="encoded_srgb_rgb16", margin=MARGIN,
                    source_semantics="known sRGB TIFF; use measured source after colour conversion",
                    fixtures=specs)
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    write_cases(args.out)
    print("wrote chart and three uniform RGB16 TIFFs plus manifest")
