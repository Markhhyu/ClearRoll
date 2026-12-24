"""Strip driver failure context to bounded numbers from the same process."""

LIMITS = {
    "sequence": 10000, "arm": 11, "phase": 7, "step": 64,
    "fault": 20, "category": 6, "line": 999, "source": 3,
}


def witness(data, process):
    result = (
        {}
        if process is None
        else dict(zip(("attempt", "block", "position"), process, strict=True))
    )
    unknown = dict.fromkeys(LIMITS, 0)
    if not isinstance(data, dict) or set(data) != {*LIMITS, "stage"}:
        return result | unknown
    if any(
        type(data[k]) is not int or not 0 <= data[k] <= limit
        for k, limit in LIMITS.items()
    ):
        return result | unknown
    if (
        (data["fault"] != 3 and data["category"])
        or bool(data["line"]) != bool(data["source"])
        or bool(data["sequence"]) != bool(data["phase"])
        or bool(data["arm"]) != bool(data["phase"])
        or bool(data["step"]) != (data["phase"] in (1, 2))
    ):
        return result | unknown
    return result | {k: data[k] for k in LIMITS}
