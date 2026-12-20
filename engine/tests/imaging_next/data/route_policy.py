"""Assess B3 group eligibility, problem codes, and per-route independent counts."""

from collections.abc import Mapping

ROUTES = ("S3", "C3_single", "C3_combo", "D3")
MAX_REQUIRED = 2**31 - 1
_HOLDOUT_SPLITS = ("validation", "sealed")


def validate_required(required):
    """Validate that required maps all four routes to 32-bit positive integers."""
    if not isinstance(required, Mapping) or required.keys() != set(ROUTES):
        raise ValueError("required: wrong fields")
    for route in ROUTES:
        quota = required[route]
        if type(quota) is not int or not 1 <= quota <= MAX_REQUIRED:
            raise ValueError("required: expected positive 32-bit integer")


def assess(rows, groups, conflicts, required):
    """Evaluate grouped B3 records and return (counts, problems) without mutating inputs."""
    validate_required(required)
    independent = dict.fromkeys(ROUTES, 0)
    problems = {}

    for group in groups:
        if not group:
            continue
        current = [rows[index] for index in group if rows[index]["split"] is not None]
        if not current:
            continue
        history = [rows[index] for index in group if rows[index]["split"] is None]
        head = group[0]

        reasons = list(dict.fromkeys(conflicts.get(head, ())))
        if any(row["event"] == "revoked" for row in history) and "revoked" not in reasons:
            reasons.append("revoked")
        if (
            any(row["event"] == "seen" for row in history)
            and any(row["split"] in _HOLDOUT_SPLITS for row in current)
            and "prior_use" not in reasons
        ):
            reasons.append("prior_use")
        if any(row["grant"] == "denied" for row in current) and "use_denied" not in reasons:
            reasons.append("use_denied")
        if any(row["grant"] == "unknown" for row in current) and "grant_unknown" not in reasons:
            reasons.append("grant_unknown")

        if reasons:
            problems[head] = tuple(reasons)
            continue

        for route in {row["route"] for row in current if row["split"] == "validation"}:
            if route not in independent:
                raise ValueError("invalid validation route")
            independent[route] += 1

    counts = {
        route: {
            "required": required[route],
            "independent": independent[route],
            "shortfall": max(0, required[route] - independent[route]),
        }
        for route in ROUTES
    }
    return counts, problems
