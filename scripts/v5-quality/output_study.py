"""R-05 synthetic counterexamples only. No host, files, or colour model."""

from collections import Counter
from dataclasses import dataclass
import math
import struct


def to8(code):
    """The shader's integer step from an encoded unsigned 16-bit channel."""
    if type(code) is not int or not 0 <= code <= 65535:
        raise ValueError("invalid channel")
    return (code * 255 + 32767) // 65535


def quantization():
    codes = [to8(i) for i in range(65536)]
    widths = Counter(codes)
    return {
        "levels": len(widths),
        "hidden_adjacent": sum(a == b for a, b in zip(codes, codes[1:])),
        "max_hidden_delta": max(widths.values()) - 1,
        "min_delta_at_514": min(b - a for a, b in zip(codes, codes[514:])),
    }


# Each entry is (view, file). The third route retains the PV2 lightness shoulder.
# A plain run has neither a dispatch observation nor a pre-compression readback.
PV1 = {
    "plain": (None, None),
    "base": ("matrix", "cam16"),
    "both_off": ("matrix", "matrix"),
    "both_on": ("cam16", "cam16"),
    "reverse": ("cam16", "matrix"),
    "restore": ("matrix", "cam16"),
}
PV2 = {
    "plain": (None, None),
    "base": ("cam16_shoulder", "cam16_shoulder"),
    "restore": ("cam16_shoulder", "cam16_shoulder"),
}


@dataclass(frozen=True)
class Sample:
    sequence: int
    phase: str
    endpoint: str
    pv: int
    style: str
    route: str | None
    linear: bytes | None  # two RGB32F pixels just after the target matrix
    rgb: tuple[int, ...]  # same two pixels after packing and removing alpha
    frame: str
    geometry: str
    target: str
    bits: int


def classify(samples, pv, style):
    """Check the fixed two-pixel model, never a product capture or batch."""
    if type(pv) is not int or pv not in (1, 2) or style not in ("none", "2383", "2393"):
        return "incomparable"
    plan = PV1 if pv == 1 else PV2
    if type(samples) not in (list, tuple) or len(samples) != 4 * len(plan):
        return "incomparable"

    upstream = set()
    pairs = {}
    i = 0
    for phase, routes in plan.items():
        pairs[phase] = []
        for _ in range(2):
            for endpoint, route in zip(("view", "file"), routes, strict=True):
                s = samples[i]
                i += 1
                if (type(s) is not Sample or type(s.sequence) is not int or s.sequence != i
                        or type(s.pv) is not int or s.pv != pv or s.style != style
                        or s.phase != phase or s.endpoint != endpoint or s.route != route
                        or s.frame != "fixture-A" or s.geometry != "2x1-unscaled"
                        or s.target != "sRGB" or type(s.bits) is not int or s.bits != 16
                        or type(s.rgb) is not tuple or len(s.rgb) != 6
                        or any(type(c) is not int or not 0 <= c <= 65535 for c in s.rgb)):
                    return "incomparable"
                if phase == "plain":
                    if s.linear is not None:
                        return "incomparable"
                else:
                    if (type(s.linear) is not bytes or len(s.linear) != 24
                            or not all(map(math.isfinite, struct.unpack("<6f", s.linear)))):
                        return "incomparable"
                    upstream.add(s.linear)
                pairs[phase].append(s.rgb)

    if len(upstream) != 1:
        return "upstream_differs"
    if any(pair[:2] != pair[2:] for pair in pairs.values()):
        return "unstable"
    base = pairs["base"][:2]
    if pairs["plain"][:2] != base or pairs["restore"][:2] != base:
        return "control_failed"
    view, file = base
    if pv == 2:
        return "no_difference" if view == file else "same_route_residual"
    if pairs["both_off"][:2] != [view, view] or pairs["both_on"][:2] != [file, file]:
        return "same_route_residual"
    if pairs["reverse"][:2] != [file, view]:
        return "reverse_failed"
    return "no_difference" if view == file else "consistent_with_transform"


def example():
    """Invented endpoints: one pixel hides a 256-code change, one crosses 514."""
    view = (25572, 25700, 25828, 0, 65535, 25701)
    file = (25828, 25701, 25572, 514, 65534, 25701)
    linear = struct.pack("<6f", .1, .2, .3, -.1, 1.1, .5)
    samples = []
    for phase, routes in PV1.items():
        for _ in range(2):
            for endpoint, route in zip(("view", "file"), routes, strict=True):
                rgb = file if route == "cam16" or (route is None and endpoint == "file") else view
                samples.append(Sample(len(samples) + 1, phase, endpoint, 1, "2383", route,
                                      linear if route else None, rgb,
                                      "fixture-A", "2x1-unscaled", "sRGB", 16))
    return samples


if __name__ == "__main__":
    print("integer_quantization", quantization())
    # Frozen per-cell summaries, R05-HALF.md lines 19–21. No new measurements.
    for style, over, peak in (("none", 184690, 45136), ("2383", 2173309, 17688),
                              ("2393", 2268678, 18779)):
        print("PV1", style, "q8_pixels_delta_ge_2_at_least", over,
              "q8_peak_at_least", peak // 257)
    demo = example()
    for s in demo[:2]:
        print("synthetic", s.endpoint, s.rgb, "q8", tuple(map(to8, s.rgb)))
    print("synthetic", classify(demo, 1, "2383"))
