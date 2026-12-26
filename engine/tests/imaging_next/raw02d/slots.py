"""Allow-list export for the two independent intake denominators."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reference import APPS, BATCHES, IDS


STATES = ("VALIDATED", "MISSING_NOT_PROVIDED", "REJECTED_INTAKE", "DEFERRED_EXTERNAL")


def validate(table):
    if type(table) is not dict or set(table) != set(BATCHES):
        raise ValueError("batch")
    for frames in table.values():
        if type(frames) is not dict or set(frames) != set(IDS):
            raise ValueError("frame")
        for vendors in frames.values():
            if type(vendors) is not dict or set(vendors) != set(APPS):
                raise ValueError("vendor")
            if any(type(v) is not str or v not in STATES for v in vendors.values()):
                raise ValueError("invalid state")


def inventory(batches):
    # Intake alone cannot confirm a human's settings or authorize VALIDATED.
    result = {}
    for batch, frames in batches.items():
        rows = result[batch] = {}
        for key, vendors in frames.items():
            row = rows[key] = {}
            for app, record in vendors.items():
                row[app] = {"missing": STATES[1], "decoded": STATES[3]}.get(
                    record["status"], STATES[2])
    validate(result)
    return result


def safe_numbers(data):
    """For anonymous measurement trees with fixed ASCII labels, no free text."""
    forbidden = {"rank", "ranking", "winner", "best", "bestvendor", "overallscore",
                 "compositescore", "leaderboard", "verdictsuperior"}
    if type(data) is dict:
        for k, v in data.items():
            if (type(k) is not str or not re.fullmatch(r"[A-Za-z0-9_]{1,40}", k)
                    or any(word in k.lower().replace("_", "") for word in forbidden)):
                raise ValueError("key")
            safe_numbers(v)
    elif type(data) is list:
        for item in data:
            safe_numbers(item)
    elif data is not None:
        if type(data) not in (float, int, bool) or abs(data) >= 1e15:
            raise ValueError("nonmetric")
        json.dumps(data, allow_nan=False)


REASONS = frozenset("""
    missing duplicate decoded unsafe_path linked busy not_regular unfinished_or_size
    changed missing_or_invalid_icc icc_header other_icc pages rgb16 dimensions
    orientation_unknown_or_not_upright compression strip_bounds empty strips
    short_strip tiles decoded_shape suspected_8bit unreadable_or_codec
""".split())
FIELDS = frozenset("""
    different_size insufficient_for_local_grid profile_unconfirmed ambiguous
    local_veto screened internal_reference_rejected unavailable
""".split())


def checked_batch(batch, rows):
    """Check a single complete, anonymous batch before serializing the CLI report."""
    if batch not in BATCHES or set(rows) != set(IDS):
        raise ValueError("batch or frame")
    states = {}
    for frame, vendors in rows.items():
        if set(vendors) != set(APPS):
            raise ValueError("vendors")
        states[frame] = {}
        for app, row in vendors.items():
            data = dict(row)
            status = data.pop("status")
            if status not in REASONS or data.pop("settings") != "unknown":
                raise ValueError("status")
            states[frame][app] = {"missing": STATES[1], "decoded": STATES[3]}.get(
                status, STATES[2])
            if status != "decoded":
                if data:
                    raise ValueError("unverified data")
                continue
            if data.pop("icc") not in ("exact", "matrix_trc") or data.pop("byteorder") not in ("<", ">"):
                raise ValueError("profile")
            for pv in ("PV1", "PV2"):
                if pv not in data:
                    continue
                pair = dict(data.pop(pv))
                if pair.pop("field") not in FIELDS or set(pair) - {"excluded", "registration", "endpoints"}:
                    raise ValueError("comparison")
                safe_numbers(pair)
            if set(data) != {"scale_warning", "size", "compression", "depth", "orientation", "levels"}:
                raise ValueError("metrics")
            safe_numbers(data)
    return {"batch": batch, "states": states, "measurements": rows}
