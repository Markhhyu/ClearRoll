"""Independent validation of the ordered M/R dispatch summaries in memory."""

CASES = (
    "plain",
    "library",
    "sync",
    "paste",
    "live",
    "grade",
    "bypass",
    "defaultH",
    "frame",
    "framePaste",
    "frameLive",
    "frameBypass",
    "legacy",
    "refused",
)
HALF = {"defaultH", "frame", "framePaste", "frameLive", "frameBypass"}
UNMARKED = {"plain", "grade", "defaultH", "refused"}


def _export(state):
    if state[1] == "H" and state[2]:
        return "blocked"
    return state


def _expected(arm, key):
    source = "-" if key == "plain" else ("H" if key in HALF else "D")
    pv = 1 if key == "legacy" else 2
    off = key in ("bypass", "frameBypass")
    saved_flag = "-" if key in UNMARKED else source
    saved = [pv, saved_flag, off]
    reopened = [pv, "-" if saved_flag == "H" else saved_flag, off]
    final = [pv, "D" if pv == 1 else "-", off]
    return {
        "arm": arm,
        "key": key,
        "source": source,
        "before": [pv, "-", off],
        "saved": saved,
        "reopened": reopened,
        "final": final,
        "version_allowed": reopened[1] != "D",
        "early": _export(saved),
        "frozen": _export(saved),
        "late": _export(final),
        "opened": reopened,
        "chose": key == "live",
        "unchanged": True,
        "rejected": key == "refused",
    }


def _matches(value, expected):
    # Check every scalar type, including booleans nested in the summaries.
    if type(value) is not type(expected):
        return False
    if type(expected) is list:
        return len(value) == len(expected) and all(
            _matches(value[i], field) for i, field in enumerate(expected)
        )
    return value == expected


def _classification(row):
    pv, flag, off = row["saved"]
    if row["rejected"]:
        return "refused"
    if pv == 1:
        return "legacy"
    if flag == "-":
        return "clean"
    return flag + ("-off" if off else "")


def inspect(rows: list) -> dict:
    """Return 28 classifications or raise ValueError without reporting raw data."""
    if type(rows) is not list or len(rows) != 2 * len(CASES):
        raise ValueError("dispatch row count")
    result = {}
    for block, arm in enumerate(("M", "R")):
        for index, key in enumerate(CASES):
            name = arm + "-" + key
            row = rows[block * len(CASES) + index]
            expected = _expected(arm, key)
            if type(row) is not dict or any(type(field) is not str for field in row):
                raise ValueError(f"{name} record")
            if row.keys() != expected.keys():
                raise ValueError(f"{name} fields")
            for field, value in expected.items():
                if not _matches(row[field], value):
                    raise ValueError(f"{name} {field}")
            result[name] = _classification(row)
    return result
