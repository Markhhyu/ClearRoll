"""Plan fresh independent batches from a pilot JSON document read on stdin."""

from fractions import Fraction
import json
from math import ceil
import re
import sys

UNIT = "independent_batch"
TOP_FIELDS = {"scenario", "unit", "half_width_us", "batches"}
BATCH_FIELDS = {"id", "ab", "ba"}
ARM_FIELDS = {"a_us", "b_us"}
LABEL_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
MIN_US = 1
MAX_US = 1_000_000_000
MIN_BATCHES = 3
Z = Fraction(49, 25)  # Fixed 1.96 for the two-sided 95% normal approximation.


class InputError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise InputError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def reject_constant(token):
    raise InputError(f"non-finite number: {token}")


def load_input(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError("stdin is not valid UTF-8") from None
    try:
        return json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except InputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise InputError("invalid JSON") from None


def check_us(value, label):
    require(type(value) is int and MIN_US <= value <= MAX_US,
            f"{label} must be an integer in {MIN_US}..{MAX_US}")
    return value


def check_arm(value, label):
    require(type(value) is dict and set(value) == ARM_FIELDS,
            f"{label} must have exactly a_us and b_us")
    return check_us(value["a_us"], f"{label}.a_us"), check_us(value["b_us"], f"{label}.b_us")


def plan(raw):
    data = load_input(raw)
    require(type(data) is dict and set(data) == TOP_FIELDS,
            "top level must have exactly scenario, unit, half_width_us and batches")
    scenario = data["scenario"]
    require(type(scenario) is str and LABEL_RE.fullmatch(scenario) is not None,
            "scenario must match [A-Za-z0-9_-]{1,64}")
    require(type(data["unit"]) is str and data["unit"] == UNIT,
            "unit must be independent_batch")
    half_width = check_us(data["half_width_us"], "half_width_us")
    batches = data["batches"]
    require(type(batches) is list and len(batches) >= MIN_BATCHES,
            f"batches must be a list of at least {MIN_BATCHES} batches")

    seen, diffs = set(), []
    for index, batch in enumerate(batches):
        label = f"batches[{index}]"
        require(type(batch) is dict and set(batch) == BATCH_FIELDS,
                f"{label} must have exactly id, ab and ba")
        ident = batch["id"]
        require(type(ident) is str and LABEL_RE.fullmatch(ident) is not None,
                f"{label}.id must match [A-Za-z0-9_-]{{1,64}}")
        require(ident not in seen, f"duplicate id: {ident}")
        seen.add(ident)
        ab_a, ab_b = check_arm(batch["ab"], f"{label}.ab")
        ba_a, ba_b = check_arm(batch["ba"], f"{label}.ba")
        diffs.append(Fraction((ab_b - ab_a) + (ba_b - ba_a), 2))

    count = len(diffs)
    mean = sum(diffs, Fraction(0)) / count
    variance = sum((d - mean) ** 2 for d in diffs) / (count - 1)
    require(variance > 0, "zero variance across pilot batches")
    # Fraction ceiling is exact; never ceil a float variance.
    raw_batches = Z * Z * variance / (Fraction(half_width) ** 2)
    planned = max(2, ceil(raw_batches))
    return {
        "status": "planning_only",
        "scenario": scenario,
        "unit": data["unit"],
        "half_width_us": half_width,
        "pilot_batches": count,
        "mean_diff_us": float(mean),
        "sample_variance_us2": float(variance),
        "z": float(Z),
        "planned_batches": planned,
    }


def main(argv):
    if argv:
        print("batch_plan.py takes no arguments", file=sys.stderr)
        return 2
    try:
        result = plan(sys.stdin.buffer.read())
    except (OSError, ValueError, RecursionError) as error:
        message = str(error) if isinstance(error, InputError) else "invalid input"
        print(f"batch_plan rejected: {message}", file=sys.stderr)
        return 2
    print(json.dumps(result, allow_nan=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
