"""Synthetic development counterexamples. F is a controlled input without a crossing."""
from collections import Counter

import numpy as np

from stable import variants, chart
from panels import wings, old
from joint_scene import groups, pattern
from discriminator import AXES
from metrics import EPS


def check():
    tally = {}
    for g in groups("rv6x"):
        base, areas = pattern(g[:10], "half")
        dx, dy = AXES[g[0]]
        p = (dx*chart.X+dy*chart.Y)/np.hypot(dx, dy)
        d = (dx*chart.Y-dy*chart.X-g[7]-g[12])/(np.hypot(dx, dy)*g[11])
        vec = chart.RED if wings.color(g) == 1 else np.array([-.0001, -.0001, .9999])
        other = chart.PURPLE-vec
        noise = np.random.Generator(np.random.PCG64(g[9])).normal(0., .0015, base.shape)
        for name, support in (("far", (abs(p) >= 6)[..., None]*vec),
                              ("near", (abs(p) >= 4)[..., None]*vec),
                              ("core", (abs(p) >= 2)[..., None]*vec),
                              ("center", (p != 0)[..., None]*vec),
                              ("rival", (p <= -6)[..., None]*vec+(p >= 6)[..., None]*other)):
            counts = tally.setdefault(name, Counter(samples=0, s=0, c=0, added=0))
            rgb = base+support*(g[10]*np.exp(-.5*d*d))[..., None]
            for sign in (0, 1, -1):
                f = base[chart.ROI].astype("<f4")
                for role, phase in old.LAYOUTS.items():
                    raw = old.sample_image(role, (rgb+sign*noise).astype("<f4"))[0][chart.ROI]
                    (_, _, u, _, _, _, c, _, _), tr = variants(raw, phase, f)
                    # Restrict to absent crossing sites, including the narrow core challenge.
                    m = areas["D"] & (abs(p[chart.ROI]) < 2)
                    if name == "center":
                        m &= p[chart.ROI] == 0
                        if not m.any():
                            continue
                    counts["samples"] += 1
                    counts["s"] += int(tr["s"] != 0)
                    counts["c"] += int(tr["c"] != 0)
                    before, after = [abs(v[m, 0]-v[m, 2]) for v in (u, c)]
                    counts["added"] += int(np.any(after > before+EPS))
                    if name == "center":
                        full = base+(g[10]*np.exp(-.5*d*d))[..., None]*vec
                        twin = old.sample_image(role, (full+sign*noise).astype("<f4"))[0][chart.ROI]
                        delta = int(abs(twin.astype(int)-raw).max())
                        if not delta:
                            gap = (full-rgb)[chart.ROI][m]
                            separation = float(abs(gap[:, 0]-gap[:, 2]).max())
                            counts["min_separation"] = min(counts.get("min_separation", 1.), separation)
                        for limit, key in ((0, "identical"), (1, "one_code")):
                            counts[key] += int(delta <= limit)
                            counts[key+"_added"] += int(delta <= limit and np.any(after > before+EPS))
    return tally
