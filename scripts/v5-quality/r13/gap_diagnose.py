"""Post hoc localization on two already scored primary triplets. Never a candidate."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

import chart
from discriminator import AXES
from gap_scene import generate
from gap_study import apply
from g2_report import load
from local_report import inputs
from metrics import require
from model import purple
from replay import HERE, digest, old


def diagnose(root):
    # Verify complete readbacks with gap_report first. These are conditional
    # diagnostics, selected after observing the failures.
    expected = load(HERE/"gap-evidence.json")["rv5"]
    require(expected["receipt"] == digest(root/"complete.json"), "wrong batch")
    require(load(root/"complete.json")["report.json"] == digest(root/"report.json"), "report")
    image, entries = generate("rv5")
    require(image.tobytes() == (root/"atlas.f32").read_bytes(), "chart")
    groups = load(HERE/"rv5.json")["groups"]
    records = []
    y, x = chart.Y[chart.ROI], chart.X[chart.ROI]
    for role in ("GRBG", "GBRG"):
        raw, frames = inputs(root, role)
        phase = old.LAYOUTS[role]
        (f, g3, g4), weights = apply(raw, phase, frames[2])
        require([sha256(a.tobytes()).hexdigest() for a in (g3, g4)] ==
                expected[role]["local"]["hashes"], "output drift")
        require(np.array_equal(old.sample_image(role, image)[0], raw), "raw drift")
        for i in (39, 40, 41, 54, 55, 56):
            axis, lo, hi, offset, width, peak, sigma, center, radius, _ = groups[i//9]
            kind, sign, truth, masks = entries[i]
            dx, dy = AXES[axis]
            u = (dx*x+dy*y)/np.hypot(dx, dy)-offset
            k = dx*y-dy*x
            # Privileged, noiseless geometry and amplitude, for measurement only.
            gray = lo+(hi-lo)*np.clip(.5+u/width, 0., 1.)
            colors = np.array(phase)[2*(y % 2)+x % 2]
            h = peak*np.exp(-.5*(u/sigma)**2)*chart.PURPLE[colors]
            def roi(a):
                return chart.tile(a, i)[chart.ROI].astype(float)
            obs = roi(raw)/65535.
            rows = {}
            for j in range(center-radius-1, center+radius+2):
                zone = (k == j) & (abs(u) <= 1.5)
                sites = (k == j) & (abs(u+offset) <= 4.)
                norm = np.linalg.norm(h[sites])
                estimate = np.dot(h[sites], (obs-gray)[sites])/norm**2
                rows[j] = dict(expected=float(1. if abs(j-center) > radius else .5 if kind == "half" else 0.),
                               observed=float(estimate), sigma=float(.0015/norm),
                               peak=[float(purple(roi(a)[zone]).max()) for a in (f, g3, g4)])
            # Holding F luminance and using the exact target chroma leaves a
            # common RGB error equal to delta Y. Compare its MAE against F.
            mask = masks["D"]
            err = (roi(f)-truth)[mask]
            records.append(dict(phase=role, tile=i, weight=weights[i], rows=rows,
                                mae_f=float(abs(err).mean()),
                                mae_true_chroma_fixed_y=float(abs(err @ chart.LUMA).mean())))
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = diagnose(args.primary.resolve(strict=True))
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, indent=2, allow_nan=False)
        fp.write("\n")
