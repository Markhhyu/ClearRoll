"""Independent M-Q6 consistency check for de-identified in-memory records."""

import re

CASES = (
    "OK",
    "VD",
    "PD",
    "ED",
    "VH",
    "PH",
    "EH",
    "XPD",
    "XED",
    "XPH",
    "XEH",
    "BVD",
    "BPD",
    "BED",
    "BVH",
    "BPH",
    "BEH",
    "CE",
    "LD",
    "SD",
    "SH",
)
FIELDS = {"role", "method", "pv", "target", "bypass", "flag", "reply", "states", "images"}
METHODS = {"V": "render_view", "P": "render_proof", "E": "export_frame"}
MAY_RETAIN = {"VD", "PD", "ED", "VH", "PH", "EH", "BVD"}
EXPLICIT = {"SD", "SH"}
BYPASS_PROBE = {"BVD": 3, "BPD": 4, "BED": 5}
DIGEST = re.compile(r"[0-9a-f]{64}")


def _require(condition, role, field):
    if not condition:
        raise ValueError(f"{role} {field}")


def _identity(row, role, case):
    _require(type(row) is dict and set(row) == FIELDS, role, "fields")
    if case in ("OK", "LD"):
        method = METHODS["V"]
    elif case in EXPLICIT:
        method = "set_params+render_view"
    elif case == "CE":
        method = "export_cineon"
    else:
        method = METHODS[case[-2]]
    if case in ("OK", "LD") or case in BYPASS_PROBE:
        reply = "ok"
    elif case in ("BVH", "BPH", "BEH"):
        reply = "early"
    else:
        reply = "refused"
    expected = {
        "role": role,
        "method": method,
        "pv": 1 if case == "LD" else 2,
        "target": "file" if case.startswith("X") else "session",
        "bypass": case.startswith("B"),
        "flag": "-" if case in ("OK", "CE") else case[-1],
        "reply": reply,
    }
    for field, value in expected.items():
        actual = row[field]
        _require(type(actual) is type(value) and actual == value, role, field)


def _middle(states, role, case):
    _require(type(states) is list and len(states) == 6, role, "states")
    _require(all(type(item) is str for item in states), role, "state_type")
    flag = states[1]
    _require(states == ["-", flag, flag, flag, "-", "-"], role, "state_sequence")
    if case == "LD":
        _require(flag == "D", role, "legacy_control")
    elif case in EXPLICIT:
        _require(flag == case[-1], role, "explicit_control")
    elif case in MAY_RETAIN:
        _require(flag in ("-", case[-1]), role, "unexpected_flag")
    else:
        _require(flag == "-", role, "control_residue")
    return flag


def _images(images, role, case, flag, baseline):
    _require(type(images) is list and len(images) == 12, role, "images")
    for i, image in enumerate(images):
        valid = image is None or (type(image) is str and DIGEST.fullmatch(image) is not None)
        _require(valid, role, f"image_{i}")

    current = tuple(images[:6])
    _require(None not in current, role, "missing_baseline")
    _require(current[0] == current[2] and current[3] == current[5], role, "view_export")
    _require(len(set(current)) == 4, role, "indistinguishable_controls")
    _require(baseline is None or current == baseline, role, "baseline_drift")

    probe = images[6]
    if case == "OK":
        _require(probe == current[0], role, "normal_probe")
    elif case in BYPASS_PROBE:
        _require(probe == current[BYPASS_PROBE[case]], role, "bypass_probe")
    elif case == "LD":
        _require(probe is not None and probe not in current, role, "legacy_probe")
    else:
        _require(probe is None, role, "unexpected_probe_image")

    retry = current[0] if flag == "-" else None
    _require(images[7:9] == [retry, retry], role, "retry_images")
    _require(tuple(images[9:]) == current[:3], role, "recovery_images")
    return current


def inspect(rows):
    """Validate all 42 rows or raise ValueError without exposing input values."""
    _require(type(rows) is list and len(rows) == 2 * len(CASES), "bundle", "row_count")
    result = {}
    for arm_index, arm in enumerate(("M", "R")):
        baseline = None
        for index, case in enumerate(CASES):
            role = arm + case
            row = rows[arm_index * len(CASES) + index]
            _identity(row, role, case)
            flag = _middle(row["states"], role, case)
            baseline = _images(row["images"], role, case, flag, baseline)
            # LD deliberately retains a legal PV1 setting before the PV2 retries.
            if case in EXPLICIT:
                result[role] = "explicit"
            else:
                result[role] = "residue" if case in MAY_RETAIN and flag != "-" else "clean"
    return {"rows": result}
