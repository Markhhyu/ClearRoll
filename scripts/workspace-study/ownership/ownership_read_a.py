"""Read only M-Q4's synthetic JSON bundle. Run with FOLDER RESULT.json.

The expected documents are constructed from the pinned desktop defaults and
the matrix, never from a captured source or target. Accepted legacy failures
are explicit classifications. No document contents are included in the report.
"""

import json
import stat
import sys
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

ROUTES = ("library", "sync", "paste")
WRITABLE = ("plain", "legacy", "active", "implicit", "sibling")
FAILURES = {
    "active-schema": "downgrade_schema",
    "active-pv": "downgrade_pv",
    "broken": "redirect_broken",
    "missing": "redirect_missing",
    "empty": "orphan_root",
}
KINDS = (*WRITABLE, "root-schema", "root-pv", *FAILURES)
BASE = {"W": "M", "X": "R"}
KEYS = {
    "arm",
    "route",
    "kind",
    "source",
    "before",
    "writes",
    "after",
    "reopened",
    "origin",
    "loads",
    "verified",
    "rpc",
}


# The M/R defaults match. These are the serialized settings, with absent
# optionals omitted (including the empty print-side dodge/burn list).
def curves():
    return {k: {"points": [[0, 0], [1, 1]]} for k in ("rgb", "luma", "red", "green", "blue")}


def adjustments(exposure):
    balance = {
        k: {"hue": 0, "saturation": 0, "luminance": 0}
        for k in ("master", "shadows", "midtones", "highlights")
    }
    return {
        "enabled": True,
        "temperature": 0,
        "tint": 0,
        "exposure": exposure,
        "contrast": 0,
        "brightness": 0,
        "saturation": 0,
        "highlights": 0,
        "shadows": 0,
        "blackPoint": 0,
        "whitePoint": 0,
        "hsl": {k: [0] * 8 for k in ("hue", "sat", "lum")},
        "curves": dict(curves(), parametric={"highlights": 0, "lights": 0, "darks": 0, "shadows": 0}),
        "colorBalance": dict(balance, balance=0),
        "vignette": {"amount": 0, "midpoint": 50},
        "local": [],
    }


def latitude():
    return {
        "highlightPullBack": 0,
        "shadowPullBack": 0,
        "shadowPercentile": 0.1,
        "highlightPercentile": 99.9,
        "active": False,
        "norm": "power",
        "highlightKnee": 2,
        "highlightRoom": 0,
        "shadowKnee": -2,
        "shadowRoom": 0,
        "rolloff": 2,
        "maxLift": 4,
    }


def film_params():
    return {
        "filmStock": "kodak_portra_400",
        "printStock": "kodak_portra_endura",
        "exposureCompensationEV": 0,
        "exposureBaselineEV": 0,
        "exposureTimeS": 0,
        "autoExposureMethod": "balanced",
        "autoExposure": True,
        "filmFormatMM": 36,
        "filmFrame": "135",
        "filmSide": "short",
        "sideLengthMM": 24,
        "grainActive": True,
        "halationActive": True,
        "printBrightnessStops": 0,
        "yFilterShift": 0,
        "mFilterShift": 0,
        "glareActive": True,
        "scanFilm": False,
        "digitalIntermediate": False,
        "extendedDynamicRange": False,
        "preflashExposure": 0,
        "scanIlluminant": "",
        "viewingIlluminant": "",
        "cameraFilter": "",
        "diffusionFilter": {"active": False, "family": "black_pro_mist", "strength": 0.5},
        "lensCharacter": {
            "active": False,
            "fieldCurvatureUm": 0,
            "astigmatismUm": 0,
            "fieldExponent": 2,
            "sharpRadius": 0,
            "comaUm": 0,
            "sphericalAmount": 0,
            "sphericalUm": 60,
            "lateralCaR": 0,
            "lateralCaB": 0,
            "locaUm": 0,
            "locaSign": "purple",
            "locaHighlightGate": 1,
        },
        "decodeCurve": curves(),
        "decodeCurveText": "",
        "filmSeed": 0,
        "lensBlurUm": 0,
        "densityCurveGamma": 1,
        "scannerWhiteCorrection": False,
        "scanUnsharpSigma": 0.7,
        "scanUnsharpAmount": 0,
        "halationRenormalize": False,
        "scannerBlackCorrection": False,
        "scannerLensBlur": 0,
        "enlargerLensBlur": 0,
        "enlargerDichroics": "custom",
        "paperSurface": "off",
        "glareModel": "veiling_psf",
        "printGrainAmount": 0,
        "halationBaseMaterial": "auto",
        "enlargerCallierQ": 1,
        "bwSilverTone": "neutral",
        "cameraSsfProfile": "off",
        "fujiFourthLayer": "auto",
        "grainModel": "physical_layers",
        "scannerModel": "off",
        "scannerAmount": 1,
        "overscanCarrier": "none",
        "development": {"active": False, "pushStops": 0, "temperatureC": 20, "trixD76Minutes": 0},
        "contrastMask": {
            "active": False,
            "highlights": 0,
            "shadows": 0,
            "core": 1,
            "scale": 0.03,
            "scheme": "gaussian",
        },
        "sceneLatitude": latitude(),
        "sceneLatitudeOther": latitude(),
        "placementIsRight": False,
        "pairSplit": 0,
        "effects": {
            "grain": 1,
            "grainLayered": True,
            "halation": 1,
            "antihalationRemoved": False,
            "highlightBoost": 0,
            "highlightHeadroom": 4,
            "scatter": 1,
            "couplersActive": True,
            "couplers": 1,
            "glare": 1,
        },
        "printEffects": True,
        "filmEdge": {
            "active": False,
            "format": "135",
            "view": "strip",
            "gate": "auto",
            "holes": "white",
            "cameraSeed": 1,
            "frameSeed": 1,
            "frameNumber": 0,
            "fog": 1,
            "falloff": 0,
            "leaks": 0,
            "edgeText": "",
            "fNumber": 0,
            "framing": "",
            "pair": False,
            "seeded": False,
        },
        "dateBack": {
            "active": False,
            "face": "lcd",
            "order": "japan",
            "placement": "frame",
            "corner": "br",
            "insetXMM": 3,
            "insetYMM": 2.4,
            "size": 1,
            "brightnessEV": 3.5,
            "text": "",
            "textB": "",
            "withData": False,
            "dataText": "",
            "customText": None,
            "camera": "135",
            "framing": "",
            "frameScale": 1,
        },
    }


def recipe(exposure, *, pv=2, schema=3, future=False, edited=False):
    out = {
        "schemaVersion": schema,
        "decoder": "libraw",
        "decode": {"whiteBalance": "As Shot", "temperature": 5500, "tint": 0, "lensCorrection": False},
        "params": film_params(),
        "adjustments": adjustments(exposure),
        "geometry": {
            "crop": {"x": 0, "y": 0, "width": 1, "height": 1},
            "angle": 0,
            "quarterTurns": 0,
            "flipH": False,
            "flipV": False,
            "aspect": "original",
        },
        "state": {"stale" if edited else "processed": {}},
    }
    if pv is not None:
        out["processVersion"] = pv
    if future:
        out["futureOnly"] = True
    return out


def target(kind):
    pv = None if kind == "legacy" else (99 if kind == "root-pv" else 2)
    doc = recipe(0.125, pv=pv, schema=99 if kind == "root-schema" else 3)
    if kind in ("plain", "legacy", "root-schema", "root-pv"):
        return doc
    if kind != "implicit":
        doc["activeVariantId"] = "absent" if kind in ("empty", "missing") else "second"
    if kind == "empty":
        return doc
    sibling = kind == "sibling"
    first = recipe(0.125 if kind == "implicit" else -0.5, schema=99 if sibling else 3, future=sibling)
    variants = [{"id": "first", "name": "first", "recipe": first}]
    if kind != "missing":
        second = (
            False
            if kind == "broken"
            else recipe(
                -0.5 if kind == "implicit" else 0.125,
                pv=99 if kind == "active-pv" else 2,
                schema=99 if kind == "active-schema" else 3,
                future=kind in ("active-schema", "active-pv"),
            )
        )
        variants.append({"id": "second", "name": "second", "recipe": second})
    snap = recipe(-0.75, pv=99 if sibling else 2, future=sibling)
    doc["variants"] = variants
    doc["snapshots"] = [
        {
            "id": "snap",
            "name": "snap",
            "variantId": "first",
            "createdAt": "2026-01-01T00:00:00Z",
            "recipe": snap,
        }
    ]
    return doc


def predicted_write(before, kind, materialize_first):
    # Replacing a future recipe removes its exclusive marker. A redirect
    # replaces first but leaves the opaque false row and snapshot intact.
    doc = deepcopy(before)
    payload = recipe(0.75, pv=None if kind == "legacy" else 2, edited=True)
    doc.update(payload)
    if "variants" in doc:
        index = 0 if kind in ("implicit", "broken", "missing") else 1
        if kind != "implicit" or materialize_first:
            doc["activeVariantId"] = ("first", "second")[index]
        doc["variants"][index]["recipe"] = payload
    return doc


class Invalid(Exception):
    """Diagnostics contain only codes and names from the independent schema."""


def require(condition, code):
    if not condition:
        raise Invalid(code)


def compare(value, expected, label):
    # JSON numbers are compared as decimal values. A boolean is never a number.
    if isinstance(expected, dict):
        require(type(value) is dict, label + ".object")
        for key, child in expected.items():
            require(key in value, label + "." + key + ".missing")
            compare(value[key], child, label + "." + key)
        require(len(value) == len(expected), label + ".extra")
    elif isinstance(expected, list):
        require(type(value) is list and len(value) == len(expected), label + ".length")
        for i, child in enumerate(expected):
            compare(value[i], child, f"{label}[{i}]")
    elif type(expected) in (int, float, Decimal):
        require(type(value) in (int, Decimal) and value == Decimal(str(expected)), label)
    else:
        require(type(value) is type(expected) and value == expected, label)


def classify(row, arm, route, kind):
    require(type(row) is dict and set(row) == KEYS, "row_keys")
    require((row["arm"], row["route"], row["kind"]) == (arm, route, kind), "identity")
    require(row["loads"] == ["A", "B"] and row["verified"] is True, "load_or_bridge")
    writes = row["writes"]
    require(type(writes) is list and len(writes) <= 1, "write_count")
    require(type(row["rpc"]) is int and row["rpc"] == 15 + len(writes), "rpc")
    source = recipe(0.75, pv=None)
    before = target(kind)
    compare(row["source"], source, "source")
    compare(row["origin"], source, "origin")
    compare(row["before"], before, "before")
    if not writes:
        require(kind not in WRITABLE, "missed_edit")
        expected, category = before, "blocked"
    else:
        require(type(writes[0]) is dict, "write_object")
        if kind in WRITABLE:
            category = "ok_write"
        else:
            require(arm in ("M", "R") and route in ("sync", "paste") and kind in FAILURES, "forbidden_edit")
            category = FAILURES[kind]
        expected = predicted_write(before, kind, "activeVariantId" in writes[0])
        compare(writes[0], expected, "write")
    compare(row["after"], expected, "after")
    compare(row["reopened"], expected, "reopened")
    return category


def compare_guarded(old, category, row):
    # Only the four observable consequences of suppressing one known write
    # may differ. All other fields, including the two inputs, must match.
    expected = dict(old, arm=row["arm"])
    if category in FAILURES.values():
        expected.update(writes=[], after=old["before"], reopened=old["before"], rpc=15)
    compare(row, expected, "paired")


def unique_object(pairs):
    out = dict(pairs)
    require(len(out) == len(pairs), "duplicate_key")
    return out


def invalid_number(_):
    raise Invalid("nonfinite_number")


def info(path, directory=False):
    item = path.lstat()
    predicate = stat.S_ISDIR if directory else stat.S_ISREG
    require(predicate(item.st_mode), "entry_type")
    require(not (getattr(item, "st_file_attributes", 0) & 0x400), "reparse_point")
    return item


def members(folder):
    info(folder, directory=True)
    return {p.name for p in folder.iterdir()}


def read(path):
    size = info(path).st_size
    require(0 < size <= 2 * 1024 * 1024, "file_size")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size, "read_length")
    return json.loads(
        raw.decode("utf-8-sig"),
        object_pairs_hook=unique_object,
        parse_float=Decimal,
        parse_constant=invalid_number,
    )


def inspect(folder):
    rows = {}
    current = None
    try:
        arms = members(folder)
        require(arms in (set("MR"), set("MRWX")), "arms")
        names = {f"{route}-{kind}.json" for route in ROUTES for kind in KINDS}
        originals = {}
        for arm in "MRWX" if len(arms) == 4 else "MR":
            current = arm
            require(members(folder / arm) == names, "members")
            for route in ROUTES:
                for kind in KINDS:
                    current = f"{arm}/{route}/{kind}"
                    row = read(folder / arm / f"{route}-{kind}.json")
                    category = classify(row, arm, route, kind)
                    if arm in BASE:
                        key = f"{BASE[arm]}/{route}/{kind}"
                        compare_guarded(originals.pop(key), rows[key], row)
                    elif len(arms) == 4:
                        originals[current] = row
                    rows[current] = category
        require(not originals and len(rows) == 36 * len(arms), "incomplete_pairs")
    except Invalid as exc:
        code = str(exc)
    except (ValueError, RecursionError, ArithmeticError, OSError):
        code = "invalid_or_unreadable_input"
    else:
        return {"rows": rows}
    return {"rows": rows, "error": {"row": current, "code": code}}


def main(args):
    if len(args) != 2:
        print("usage: ownership_read_a.py FOLDER RESULT.json", file=sys.stderr)
        return 2
    folder, dest = map(Path, args)
    if dest.suffix.lower() != ".json" or ":" in dest.name:
        print("expected a new JSON report", file=sys.stderr)
        return 2
    result = inspect(folder)
    try:
        with dest.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, allow_nan=False, indent=2)
            stream.write("\n")
    except OSError:
        print("cannot create new report", file=sys.stderr)
        return 2
    return int("error" in result)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
