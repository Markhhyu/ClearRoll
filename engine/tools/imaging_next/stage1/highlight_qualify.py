"""CR396-STAGE1 R1: synthetic qualification screener for real highlight references.

No real capture record is read or implied.  The screener encodes the frozen
paper rules from the independent reviewer's freeze R1 and the research review
so that synthetic positive/negative controls can be replayed on a CPU without
touching private files or camera directories.  A synthetic fixture can only
exercise the rule logic; it never counts as an authorized independent group.
"""

import re
from fractions import Fraction

FORMAT = "cr396-stage1-highlight-qualify-v1"

SAME_CAPTURE_FIELDS = (
    "person",
    "source",
    "scene",
    "lighting",
    "white_point",
    "camera_position",
    "focus",
    "aperture",
    "iso",
)
CAPTURE_FIELDS = SAME_CAPTURE_FIELDS + ("shutter",)
RECORD_FIELDS = (
    "pair_id",
    "group_id",
    "origin",
    "truth_source",
    "long",
    "short",
    "midgray_present",
    "highlight_detail",
    "short_highlight_unclipped",
    "usage_signoff",
    "joint_dedup",
    "dual_approval",
    "license_known",
    "seen",
    "burst",
    "cross_association",
    "independent_group",
)
BOOLEAN_FIELDS = (
    "midgray_present",
    "short_highlight_unclipped",
    "usage_signoff",
    "joint_dedup",
    "dual_approval",
    "license_known",
    "seen",
    "burst",
    "cross_association",
    "independent_group",
)
HIGHLIGHT_DETAIL = ("white_shirt_texture", "backlit_bright_edge")
FORBIDDEN_TRUTH_SOURCES = (
    "raw03e_312",
    "same_shutter_918",
    "raw03f_24",
    "public_synthetic_24",
    "rescan_312",
)
ALLOWED_ORIGINS = ("authorized_group", "synthetic_fixture")
SHUTTER_RE = re.compile(r"^[1-9][0-9]*/[1-9][0-9]*$")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_TEXT = 128


def parse_shutter(value):
    """Parse an exact positive rational shutter time in seconds."""
    if type(value) is not str or not SHUTTER_RE.fullmatch(value):
        raise ValueError("shutter must be a positive integer fraction like 1/200")
    num, den = value.split("/")
    result = Fraction(int(num), int(den))
    if result <= 0:
        raise ValueError("shutter must be positive")
    return result


def _text_ok(value):
    return (
        type(value) is str
        and 0 < len(value) <= MAX_TEXT
        and value.strip() == value
        and all(32 <= ord(ch) < 127 for ch in value)
    )


def _check_capture(capture, label):
    reasons = []
    if type(capture) is not dict:
        return [f"{label}_missing"]
    for key in capture:
        if key not in CAPTURE_FIELDS:
            reasons.append("unknown_capture_field")
    for key in CAPTURE_FIELDS:
        if key not in capture:
            reasons.append("missing_capture_field")
    for field in SAME_CAPTURE_FIELDS:
        if field not in capture:
            continue
        value = capture[field]
        if field == "iso":
            if type(value) is not int or not (1 <= value <= 1_000_000):
                reasons.append("invalid_iso")
        elif not _text_ok(value):
            reasons.append(
                "empty_capture_field" if value == "" else "invalid_capture_field"
            )
    if "shutter" in capture:
        try:
            parse_shutter(capture["shutter"])
        except ValueError:
            reasons.append("invalid_shutter")
    return reasons


def _check_identifier(value, reason):
    return [] if _text_ok(value) and IDENTIFIER_RE.fullmatch(value) else [reason]


def _group_signature(long_cap):
    return tuple(long_cap.get(field) for field in SAME_CAPTURE_FIELDS)


def evaluate_pair(record):
    """Evaluate one candidate pair against the frozen R1 qualification rules.

    Returns explicit reasons.  Synthetic fixtures are logic-only and never
    authorized groups.  Counting by independent group is done in ``screen``.
    """
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    reasons = []
    for key in record:
        if key not in RECORD_FIELDS:
            reasons.append("unknown_record_field")
    for key in RECORD_FIELDS:
        if key not in record:
            reasons.append("missing_record_field")
    pair_id = record.get("pair_id")
    group_id = record.get("group_id")
    origin = record.get("origin")
    reasons.extend(_check_identifier(pair_id, "invalid_pair_id"))
    reasons.extend(_check_identifier(group_id, "invalid_group_id"))
    if origin not in ALLOWED_ORIGINS:
        reasons.append("invalid_origin")
    long_cap = record.get("long")
    short_cap = record.get("short")
    reasons.extend(_check_capture(long_cap, "long"))
    reasons.extend(_check_capture(short_cap, "short"))
    if type(long_cap) is dict and type(short_cap) is dict:
        for field in SAME_CAPTURE_FIELDS:
            left = long_cap.get(field)
            right = short_cap.get(field)
            if type(left) is not type(right) or left != right:
                reasons.append(f"changed_{field}")
        try:
            long_s = parse_shutter(long_cap.get("shutter"))
            short_s = parse_shutter(short_cap.get("shutter"))
            if long_s == short_s:
                reasons.append("same_shutter")
            elif long_s < short_s:
                reasons.append("shutter_order_invalid")
            elif long_s / short_s < 2:
                reasons.append("shutter_ratio_below_one_stop")
        except ValueError:
            pass  # already reported by _check_capture
    for field in BOOLEAN_FIELDS:
        if field in record and type(record[field]) is not bool:
            reasons.append("invalid_boolean_field")
    if record.get("midgray_present") is not True:
        reasons.append("midgray_missing")
    if record.get("highlight_detail") not in HIGHLIGHT_DETAIL:
        reasons.append("highlight_detail_missing")
    if record.get("short_highlight_unclipped") is not True:
        reasons.append("short_highlight_clipped")
    if record.get("usage_signoff") is not True:
        reasons.append("usage_not_signed")
    if record.get("joint_dedup") is not True:
        reasons.append("joint_dedup_failed")
    if record.get("dual_approval") is not True:
        reasons.append("dual_approval_missing")
    if record.get("license_known") is not True:
        reasons.append("license_unknown")
    if record.get("seen") is not False:
        reasons.append("seen_group")
    if record.get("burst") is not False:
        reasons.append("burst_not_independent")
    if record.get("cross_association") is not False:
        reasons.append("cross_association")
    if record.get("independent_group") is not True:
        reasons.append("not_independent_group")
    truth_source = record.get("truth_source")
    if truth_source in FORBIDDEN_TRUTH_SOURCES:
        reasons.append("truth_source_forbidden")
    elif (
        origin == "authorized_group" and truth_source != "authorized_independent_group"
    ):
        reasons.append("truth_source_not_authorized_group")
    elif origin == "synthetic_fixture" and truth_source != "synthetic_fixture":
        reasons.append("truth_source_mismatch")
    eligible = not reasons
    truth_status = (
        "synthetic_fixture_not_truth"
        if origin == "synthetic_fixture"
        else ("authorized_group" if eligible else "rejected_authorized_group")
    )
    return {
        "pair_id": pair_id,
        "group_id": group_id,
        "eligible_for_qualification_review": eligible,
        "reasons": tuple(sorted(set(reasons))),
        "origin": origin,
        "truth_status": truth_status,
    }


def screen(records):
    """Screen records; count qualified independent groups, never duplicate pairs.

    Authorization, usage, joint deduplication and dual approval are external
    inputs carried by the record; this synthetic tool only verifies their
    declared consistency and never issues real qualification or signoff.
    """
    if type(records) not in (list, tuple):
        raise ValueError("records must be a list or tuple")
    results = []
    seen_pair_ids = set()
    duplicate_pair_ids = []
    group_signatures = {}
    qualified_groups = set()
    qualified_pairs = 0
    authorized_groups = set()
    synthetic_checked = 0
    same_group_additional = 0
    for record in records:
        result = evaluate_pair(record)
        pair_id = result["pair_id"]
        group_id = result["group_id"]
        if type(pair_id) is str:
            if pair_id in seen_pair_ids:
                duplicate_pair_ids.append(pair_id)
                result["eligible_for_qualification_review"] = False
                result["reasons"] = tuple(
                    sorted(set(result["reasons"] + ("duplicate_pair_id",)))
                )
            else:
                seen_pair_ids.add(pair_id)
        if (
            type(group_id) is str
            and type(record) is dict
            and type(record.get("long")) is dict
        ):
            group_signatures.setdefault(group_id, set()).add(
                _group_signature(record["long"])
            )
        results.append(result)
    group_conflicts = {
        group_id
        for group_id, signatures in group_signatures.items()
        if len(signatures) > 1
    }
    for result in results:
        group_id = result["group_id"]
        if type(group_id) is str and group_id in group_conflicts:
            result["eligible_for_qualification_review"] = False
            result["reasons"] = tuple(
                sorted(set(result["reasons"] + ("group_identity_conflict",)))
            )
        origin = result["origin"]
        if origin == "synthetic_fixture":
            synthetic_checked += 1
        elif origin == "authorized_group" and type(group_id) is str:
            authorized_groups.add(group_id)
            if result["eligible_for_qualification_review"]:
                qualified_pairs += 1
                if group_id in qualified_groups:
                    same_group_additional += 1
                else:
                    qualified_groups.add(group_id)
    external_wait = not qualified_groups
    return {
        "format": FORMAT,
        "decision": "external_wait" if external_wait else "enter_qualification_review",
        "authorized_groups_seen": len(authorized_groups),
        "qualified_count": len(qualified_groups),
        "qualified_count_definition": "independent_groups",
        "qualified_pairs": qualified_pairs,
        "same_group_additional_pairs": same_group_additional,
        "duplicate_pair_ids": sorted(set(duplicate_pair_ids)),
        "qualification_unknown": not authorized_groups,
        "external_wait": external_wait,
        "synthetic_checked": synthetic_checked,
        "results": results,
        "note": (
            "No authorized independent group is present in this round; "
            "qualified count remains unknown and real highlight comparison waits externally."
            if external_wait
            else "Eligible pairs still require independent review before any highlight claim."
        ),
    }


def make_pair(**overrides):
    """Build a synthetic R1 positive control, optionally with counterexample overrides."""
    long_cap = {
        "person": "P01",
        "source": "S01",
        "scene": "SC01",
        "lighting": "daylight",
        "white_point": "D55",
        "camera_position": "tripod-A",
        "focus": "manual-1",
        "aperture": "f/5.6",
        "iso": 100,
        "shutter": "1/100",
    }
    short_cap = dict(long_cap)
    short_cap["shutter"] = "1/200"
    record = {
        "pair_id": "SYN-R1-01",
        "group_id": "SYN-G1",
        "origin": "synthetic_fixture",
        "truth_source": "synthetic_fixture",
        "long": long_cap,
        "short": short_cap,
        "midgray_present": True,
        "highlight_detail": "white_shirt_texture",
        "short_highlight_unclipped": True,
        "usage_signoff": True,
        "joint_dedup": True,
        "dual_approval": True,
        "license_known": True,
        "seen": False,
        "burst": False,
        "cross_association": False,
        "independent_group": True,
    }
    for key, value in overrides.items():
        if key in RECORD_FIELDS:
            record[key] = value
        elif key in ("long_shutter", "short_shutter", "long_iso", "short_iso"):
            side = "long" if key.startswith("long_") else "short"
            record[side][key.split("_", 1)[1]] = value
        elif key.startswith(("long_", "short_")):
            side, field = key.split("_", 1)
            record[side][field] = value
        else:
            record[key] = value
    return record


def counterexample_cases():
    """Return named synthetic R1 cases: one positive and the frozen rejections."""
    cases = {"positive_one_stop": make_pair()}
    for field in SAME_CAPTURE_FIELDS:
        record = make_pair()
        record["long"][field] = ""
        record["short"][field] = ""
        cases[f"empty_{field}"] = record
    cases["iso_bool_false"] = make_pair(long_iso=False, short_iso=False)
    cases["iso_bool_true"] = make_pair(long_iso=True, short_iso=True)
    cases["shutter_1_199"] = make_pair(short_shutter="1/199")
    cases["same_shutter"] = make_pair(long_shutter="1/100", short_shutter="1/100")
    cases["iso_changed"] = make_pair(short_iso=200)
    cases["midgray_missing"] = make_pair(midgray_present=False)
    cases["seen_burst"] = make_pair(seen=True, burst=True)
    cases["cross_person"] = make_pair(cross_association=True)
    cases["license_unknown"] = make_pair(license_known=False)
    cases["usage_unsigned"] = make_pair(usage_signoff=False)
    cases["no_dual_approval"] = make_pair(dual_approval=False)
    cases["dedup_failed"] = make_pair(joint_dedup=False)
    cases["highlight_missing"] = make_pair(highlight_detail="none")
    cases["short_highlight_clipped"] = make_pair(short_highlight_unclipped=False)
    cases["aperture_changed"] = make_pair(long_aperture="f/8")
    cases["lighting_changed"] = make_pair(long_lighting="tungsten")
    cases["white_point_changed"] = make_pair(long_white_point="D65")
    cases["source_312_truth"] = make_pair(
        truth_source="raw03e_312", independent_group=False
    )
    cases["source_918_truth"] = make_pair(
        truth_source="same_shutter_918", independent_group=False
    )
    cases["source_24_truth"] = make_pair(
        truth_source="raw03f_24", independent_group=False
    )
    cases["unknown_record_field"] = make_pair(unexpected="x")
    cases["empty_pair_id"] = make_pair(pair_id="")
    cases["empty_group_id"] = make_pair(group_id="")
    return cases
