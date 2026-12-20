"""Checks shared by the offline capture and its anonymous replay. PV2 only."""

import math

from raw_checks import check
from subject_checks import ALIASES, COLD, STEPS


def arm_for(label):
    return "E" if label == "redo" else ALIASES.get(label, label)[0]


def exposure_for(label):
    arm = arm_for(label)
    return ([-1] if arm in "SCER" else []) + ([0.75 if arm == "E" else 1.5] if arm in "OCE" else [])


def neutral(layers):
    defaults = {
        "contrast": 0,
        "saturation": 0,
        "temperature": 0,
        "tint": 0,
        "shadows": 0,
        "highlights": 0,
        "opacity": 1,
        "grayscale": 0,
        "clarity": 0,
        "lumaLow": -0.25,
        "lumaHigh": 1.25,
        "lumaFeather": 0,
        "colorHue": 0,
        "colorTolerance": 0,
        "colorSaturation": 0,
    }
    return all(
        "ev" not in layer
        and not layer.get("components")
        and layer.get("enabled", True) is True
        and all(layer.get(k, value) == value for k, value in defaults.items())
        for layer in layers
    )


def cache(label, cold, hit, extra):
    check(label in (COLD if cold else STEPS), "unknown GPU step")
    check(hit is (not cold and label != "B0"), "local print cache")
    infer = label.startswith("C") if cold else label in ("S0", "C1", "C2")
    check(extra > 0 if infer else extra == 0, "local inference")


def path(label, evidence, *, hit=True):
    check(evidence["neutral"] is True and evidence["exposure"] == exposure_for(label), "effective grade")
    for name in ("display", "tiff"):
        r = evidence[name]
        check(r.get("hit") is (hit if name == "display" else True), name + " cache")
        check(r["vulkan"] is True and r["wire"] is True and r["bound"] is True, name + " route")
        if evidence["exposure"]:
            for k in ("grade", "mask"):
                value = r.get(k)
                check(type(value) in (int, float) and math.isfinite(value) and value >= 0, name + " timing")
            cpu = r.get("cpu")
            check(
                r["grade"] > 0
                and isinstance(cpu, list)
                and len(cpu) == 4
                and all(type(v) in (int, float) and v == 0 for v in cpu),
                name + " local dispatch",
            )
        else:
            check("grade" not in r and "mask" not in r and r["cpu"] == [None] * 4, name + " bypass")


def zones(diagnostic, *, failed):
    for key in ("display", "tiff"):
        stats = diagnostic[key]
        check(
            256 <= stats["near_peak"] <= stats["peak"] <= 65535
            and 64 <= stats["near_n"] <= stats["nz"] - stats["far_n"]
            and stats["nz"] <= stats["pixels"]
            and 0 <= stats["far"] <= stats["peak"]
            and stats["far_n"] >= 0
            and (stats["far"] > 0) == (stats["far_n"] > 0)
            and 0 <= stats["d"] <= 0.08
            and stats.get("failure") == ("stroke location" if stats["far"] else None),
            "stroke zones",
        )
    check(any(diagnostic[k]["far"] for k in ("display", "tiff")) == failed, "stroke verdict")


def evidence(meta):
    return {
        "neutral": neutral(meta["layers"]),
        "exposure": [layer.get("exposure") for layer in meta["layers"]],
        "display": meta["display"],
        "tiff": meta["tiff"],
    }


def check_stop(prefix, diagnostic, stop):
    """Only the specific first-sample far-field failure can be replayed here."""
    check([r["step"] for r in prefix] == STEPS[:10], "short prefix")
    for key in ("display", "tiff"):
        warm = {r["step"]: r[key] for r in prefix}
        for name in ("B3", "O3", "empty"):
            check(warm[name] == {"maximum": 0, "unequal": 0}, "prefix exact")
        means = warm["B1"]["means"] + warm["B2"]["means"]
        check(len(means) == 3 and all(math.isfinite(x) and x > 64 for x in means), "prefix blank")
        for name in ("O0", "O1", "O2", "S0"):
            r = warm[name]
            check(256 <= r["peak"] <= 65535 and 64 <= r["nz"] <= r["pixels"], "prefix signal")
            if name == "S0":
                check(0.02 <= r["nz"] / r["pixels"] <= 0.85, "prefix subject")
            else:
                check(r["far"] == 0 and 0 <= r["d"] <= 0.08, "prefix pen")
        check(diagnostic[key]["pixels"] == warm["S0"]["pixels"], "surface size")
    change, mask = diagnostic["refinement"], diagnostic["mask"]
    check(4 <= change["peak"] <= 255 and change["n"] >= 64, "refinement")
    check(0 < mask["area"] < 1 and 0.001 < mask["asymmetric"] <= 1, "mask")
    zones(diagnostic, failed=True)
    first = next(diagnostic[k] for k in ("display", "tiff") if diagnostic[k]["far"])
    check(
        stop == {"stop": "stroke location", **{k: v for k, v in first.items() if k != "failure"}},
        "wrong stop",
    )
