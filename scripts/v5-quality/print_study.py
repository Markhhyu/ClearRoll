"""R-05 B. Check six frozen repository assets and synthetic print contrasts.

No host, images, environment switches or user-supplied capture files. A contrast
identifies the variable allowed to change, never the cause of a measured image.
"""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from math import copysign
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/controls/pins"))
try:
    from audit_material_catalog import classify_profile_bytes, fnv1a64
finally:
    sys.path.pop(0)

FILM = "kodak_vision3_50d"
LEFT, RIGHT = "kodak_2383", "kodak_2393"
INDEX = "minilab/index.json"
FILTERS = "neutral_print_filters.json"
LUT = "minilab/kodak_vision3_50d__kodak_2383.lut3d"
# Exact repository bytes at product 1340567b and research 5d2a3da0. Includes
# 2393, which has no 50D table pin. Changes require a new baseline.
SHA = {
    INDEX: "36b1fc942f33b88fa1bc4fc6bb255c0ccf1f1853014cda3df07e6cfd657307be",
    FILTERS: "00db0ac0fba7213e9bcce9b2440f88e852e398541733df68873eed6033546a76",
    LUT: "21bacee2a13584f98b9a4e13e496b380a4fefb198045f949adc7aa856a82a88e",
    f"profiles/{FILM}.json": "80f1ac75e7f9ccade3728ad659d5f67165a4040083c4b30933339e941e13961d",
    f"profiles/{LEFT}.json": "d70530a7ffe0ce291d4e5d353bfbdd2ff3fb4ae1497b0d088d039c8cd3101116",
    f"profiles/{RIGHT}.json": "ee47e7c3b0b3164764ebecdc6c121909a34531c5d81ed47ca47422bdb519cb25",
}


def catalog():
    """Check source files, not a running installation or baking provenance."""
    data = {}
    for name, expected in SHA.items():
        path = ROOT / "engine/resources" / name
        if name.startswith("profiles/") and (ROOT / "engine/resources_product" / name).exists():
            raise ValueError("profile overlay")
        data[name] = path.read_bytes()
        if sha256(data[name]).hexdigest() != expected:
            raise ValueError("asset changed: " + name)
    pairs = json.loads(data[INDEX])["pairs"]
    neutral = json.loads(data[FILTERS])
    slots = pairs[FILM + "|" + LEFT]
    if set(slots) != {"sRGB", "ProPhoto RGB"} or FILM + "|" + RIGHT in pairs:
        raise ValueError("pair membership")
    binary_pin = fnv1a64(data[LUT])
    for slot in slots.values():
        if slot["file"] != Path(LUT).name or slot["hash"] != binary_pin:
            raise ValueError("table binding")
        for stock, key in ((FILM, "film_hash"), (LEFT, "paper_hash")):
            check = classify_profile_bytes(data[f"profiles/{stock}.json"], slot[key])
            if check["classification"] not in {"raw-match", "newline-only"}:
                raise ValueError("profile binding")
    profiles = {s: json.loads(data[f"profiles/{s}.json"]) for s in (FILM, LEFT, RIGHT)}
    for stock, profile in profiles.items():
        info = profile["info"]
        expected = (stock, "filming" if stock == FILM else "printing", "negative", "color")
        if (info["stock"], info["stage"], info["type"], info["channel_model"]) != expected:
            raise ValueError("profile role")
    report = {
        paper: {
            "slots": sorted(pairs.get(FILM + "|" + paper, {})),
            "neutral_cc": tuple(neutral[paper]["TH-KG3"][FILM]),
            "edr_calibration": profiles[paper]["data"]["edr_tone_map"]["calibration_film"],
        }
        for paper in (LEFT, RIGHT)
    }
    first, second = (profiles[p]["data"] for p in (LEFT, RIGHT))
    # Rows are wavelengths or log-exposure steps, not rendered pixels.
    report["unequal_rows"] = {
        key: sum(x != y for x, y in zip(first[key], second[key], strict=True))
        for key in ("wavelengths", "log_exposure", "log_sensitivity",
                    "density_curves", "channel_density", "base_density")
    }
    # Optical print development evaluates the fit, even with morphing off.
    # Count source coefficients separately from the raw density samples.
    left, right = first["density_curves_model"], second["density_curves_model"]
    report["unequal_fit_coefficients"] = {
        key: sum(x != y for a, b in zip(left[key], right[key], strict=True)
                 for x, y in zip(a, b, strict=True))
        for key in ("centers", "amplitudes", "sigmas")
    }
    return report


# Fixed three-site witness: left far field, brush centre, right far field.
# The study uses a positive print exposure stroke. The zero control retains
# its request but replaces the grid *after* the engine's empty-grid test.
@dataclass(frozen=True)
class Grid:
    active: bool
    sampled: bool
    after_clear_test: bool
    readback: tuple[float, float, float]


ZERO = Grid(True, True, True, (0., 0., 0.))
STROKE = Grid(True, True, False, (0., 1.5, 0.))


@dataclass(frozen=True)
class Arm:
    paper: str
    paper_digest: str
    cc: tuple[float, float, float]
    route: str  # synthetic dispatch, not requested route
    hue: bool
    grid: Grid | None
    table_digest: str | None  # actually sampled
    rgb: tuple[tuple[int, int, int], ...]
    film_digest: str = SHA[f"profiles/{FILM}.json"]
    batch: str = "synthetic B"
    source: str = "fixed synthetic frame"
    negative: str = "same synthetic negative"
    geometry: str = "same three sites"
    endpoint: str = "PV2/TIFF16/sRGB/fixed-transform"
    exposure: tuple[float, float, float] = (0., 0., 1.)  # baseline, compensation, print
    print_cached: bool = False
    reference_optical: str | None = None
    fourth_layer: bool = False
    other_effects: tuple[str, ...] = ()  # e.g. mask, lens blur, EDR, random effects


def invalid(a):
    if a.print_cached is not False:
        return "no_fresh_print"
    if a.reference_optical is not None or a.fourth_layer is not False or a.other_effects != ():
        return "other_nodes"
    if (a.paper not in (LEFT, RIGHT) or a.paper_digest != SHA[f"profiles/{a.paper}.json"]
            or a.film_digest != SHA[f"profiles/{FILM}.json"]):
        return "material"
    if a.route not in ("table", "fused", "split") or type(a.hue) is not bool:
        return "unknown_dispatch"
    if a.route == "table":
        if a.paper != LEFT or a.table_digest != SHA[LUT] or a.grid is not None or a.hue:
            return "table"
    elif a.table_digest is not None:
        return "table"
    elif a.hue and a.paper == LEFT:
        # An optical bypass *after* the qualified 2383 build has no hue node.
        return "other_nodes"
    if a.grid is not None:
        g = a.grid
        if (a.route != "split" or not isinstance(g, Grid) or g.active is not True
                or g.sampled is not True or type(g.after_clear_test) is not bool
                or g not in (ZERO, STROKE)
                or any(type(x) is not float or copysign(1., x) < 0 for x in g.readback)):
            return "map"
    if (not all(type(x) is str and x.strip() for x in (a.batch, a.source, a.negative, a.geometry))
            or a.endpoint != "PV2/TIFF16/sRGB/fixed-transform"
            or a.exposure != (0., 0., 1.) or any(type(x) is not float for x in a.exposure)
            or type(a.cc) is not tuple or len(a.cc) != 3
            or not all(type(x) is float and 0 <= x <= 200 for x in a.cc)):
        return "conditions"
    if (type(a.rgb) is not tuple or len(a.rgb) != 3
            or any(type(p) is not tuple or len(p) != 3
                   or not all(type(x) is int and 0 <= x <= 65535 for x in p) for p in a.rgb)):
        return "samples"
    return None


def contrast(a, b):
    """Classify a synthetic comparison. No classification is product sign-off."""
    reason = invalid(a) or invalid(b)
    if reason:
        return reason
    if any(getattr(a, k) != getattr(b, k) for k in ("batch", "source", "negative", "geometry")):
        return "conditions"
    changed = {k for k in ("paper", "cc", "route", "hue", "grid") if getattr(a, k) != getattr(b, k)}
    if not changed:
        return "no_contrast" if a.rgb == b.rgb else "unstable"
    if changed == {"grid"}:
        if {a.grid, b.grid} == {None, ZERO}:
            return "active_zero" if a.rgb == b.rgb else "activation_offset"
        if {a.grid, b.grid} != {ZERO, STROKE}:
            return "need_active_zero"
        zero, pen = (a, b) if a.grid == ZERO else (b, a)
        if any(zero.rgb[i] != pen.rgb[i] for i in (0, 2)):
            return "far_changed"
        # +1.5 EV at the paper, darker green required by this synthetic example.
        if pen.rgb[1][1] >= zero.rgb[1][1]:
            return "no_expected_response"
        return "local_stroke"
    if a.grid is not None or b.grid is not None:
        return "mixed"
    if changed == {"route"}:
        if "table" in (a.route, b.route):
            return "table_to_optical" if "fused" in (a.route, b.route) else "mixed"
        return "fusion"
    if changed == {"hue"}:
        return "hue"
    if a.route != "table" and not a.hue:
        if changed == {"paper"}:
            return "stock_fixed_head"
        if changed == {"cc"}:
            return "head"
        if changed == {"paper", "cc"}:
            return "stock_and_head"
    return "mixed"


def examples(pairs):
    # Illustrative codes only. No fit to photographs, no colour simulation.
    def grey(*samples):
        return tuple((x, x, x) for x in samples)

    a = Arm(LEFT, SHA[f"profiles/{LEFT}.json"], pairs[LEFT]["neutral_cc"],
            "table", False, None, SHA[LUT], grey(30, 50, 70))
    f = replace(a, route="fused", table_digest=None, rgb=grey(33, 55, 77))
    s = replace(f, route="split", rgb=grey(33, 54, 77))
    b = replace(s, grid=ZERO)
    c = replace(b, grid=STROKE, rgb=grey(33, 39, 77))
    cleared = replace(b, grid=Grid(False, False, False, ZERO.readback))
    d = replace(f, paper=RIGHT, paper_digest=SHA[f"profiles/{RIGHT}.json"], rgb=grey(32, 53, 71))
    e = replace(d, cc=pairs[RIGHT]["neutral_cc"], rgb=grey(34, 54, 72))
    h = replace(e, hue=True, rgb=grey(35, 56, 73))
    return {
        "A-H": contrast(a, h), "A-F": contrast(a, f), "F-D": contrast(f, d),
        "D-E": contrast(d, e), "F-E": contrast(f, e), "E-H": contrast(e, h),
        "A-C": contrast(a, c), "F-S": contrast(f, s), "S-B": contrast(s, b),
        "B-C": contrast(b, c), "clear-C": contrast(cleared, c),
        "S-C": contrast(s, c), "cached-C": contrast(replace(b, print_cached=True), c),
        "flat-C": contrast(b, replace(c, rgb=b.rgb)),
    }


if __name__ == "__main__":
    rows = catalog()
    print(json.dumps({"source_catalog": rows, "synthetic_only": examples(rows)}, indent=2))
