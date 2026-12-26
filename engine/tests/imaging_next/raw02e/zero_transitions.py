"""Independent RAW-03D crossover. Count native FP32 sign and RGB16 zero events.

The first nonpositive RGB checkpoint is an observation, not proof of a
clamping instruction. In particular, per-channel signs can flip at conversion.
"""
from collections import Counter

import numpy as np

CORE = ("linear_in", "grade", "convert", "out16")
FILM = ("film_in", "film_negative")
REASONS = ("from_nonpositive", "postgrade_nonpositive", "postconvert_nonpositive",
           "positive_quantized")


def transitions(stages, *, identity=False, rows=128):
    if type(rows) is not int or not 1 <= rows <= 256:
        raise ValueError("chunk")
    keys = CORE if set(stages) == set(CORE) else CORE + FILM
    if set(stages) != set(keys):
        raise ValueError("stages")
    shape = stages["linear_in"].shape
    if len(shape) != 3 or not min(shape) or shape[2] != 3:
        raise ValueError("geometry")
    for key in keys:
        a = stages[key]
        if a.shape != shape or a.dtype != (np.uint16 if key == "out16" else np.float32):
            raise ValueError("layout")
    stats = Counter()
    channels = Counter()
    for start in range(0, shape[0], rows):
        part = [stages[k][start:start + rows].reshape(-1, 3) for k in keys]
        z, g, c, o = part[:4]
        if identity and not np.array_equal(g, z):
            raise ValueError("identity")
        for k, b in zip(keys, part, strict=True):
            if not np.isfinite(b).all():
                raise ValueError("nonfinite")
            stats[k + "_all0"] += int(np.count_nonzero((b[:, 0] == 0) & (b[:, 1] == 0) & (b[:, 2] == 0)))
            stats[k + "_neg"] += int(np.count_nonzero(b < 0))

        final = o.max(1) == 0
        zi, gi, ci = z.max(1), g.max(1), c.max(1)
        if np.any((c <= 0) & (o > 0)):
            raise ValueError("transfer mismatch")
        for name, mask in (
            ("from_nonpositive", final & (zi <= 0)),
            ("postgrade_nonpositive", final & (zi > 0) & (gi <= 0)),
            ("postconvert_nonpositive", final & (zi > 0) & (gi > 0) & (ci <= 0)),
            ("positive_quantized", final & (zi > 0) & (gi > 0) & (ci > 0)),
            ("recovered_after_grade", (gi <= 0) & ~final),
            ("final_positive", final & (ci > 0)),
        ):
            stats[name] += int(np.count_nonzero(mask))
        for name, mask in (
            ("in0", z == 0), ("grade0", g == 0), ("neg", g < 0),
            ("convert0", c == 0), ("convertneg", c < 0), ("code0", o == 0),
            ("positive_lost", (o == 0) & (c > 0)), ("negative_lost", (o == 0) & (c < 0)),
            ("exact_lost", (o == 0) & (c == 0)), ("recovered", (g <= 0) & (o > 0)),
        ):
            channels[name] += mask.sum(0)
    if sum(stats[k] for k in REASONS) != stats["out16_all0"]:
        raise ValueError("partition")
    return dict(stats, channels={k: t.tolist() for k, t in channels.items()}, pixels=shape[0] * shape[1])
