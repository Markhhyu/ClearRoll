"""CR396-STAGE1 R1: synthetic qualification screener for real highlight references.

No real capture record is read or implied.  The screener encodes the frozen
paper rules from the coordinator's freeze R1 and the research review
(REVIEW-20261227.md) so that synthetic positive/negative controls can be
replayed on a CPU without touching private files or camera directories.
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


def parse_shutter(value):
    """Parse an exact positive rational shutter time in seconds."""
    if type(value) is not str or not SHUTTER_RE.fullmatch(value):
        raise ValueError("shutter must be a positive integer fraction like 1/200")
    num, den = value.split("/")
    result = Fraction(int(num), int(den))
    if result <= 0:
        raise ValueError("shutter must be positive")
    return result


def _same_capture(long_cap, short_cap):
    reasons = []
    for field in SAME_CAPTURE_FIELDS:
        left = long_cap.get(field)
        right = short_cap.get(field)
        if type(left) is not type(right) or left != right or left is None:
            reasons.append(f"changed_{field}")
    return reasons


def evaluate_pair(record):
    """Evaluate one candidate pair against the frozen R1 qualification rules.

    Returns a dict with explicit reasons.  A synthetic fixture can be eligible
    for the *logic* path, but its truth_status always records that it is not a
    real independent group and can never count as qualification truth.
    """
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    pair_id = record.get("pair_id")
    origin = record.get("origin")
    reasons = []
    if type(pair_id) is not str or not pair_id:
        reasons.append("missing_pair_id")
    if origin not in ALLOWED_ORIGINS:
        reasons.append("invalid_origin")
    long_cap = record.get("long")
    short_cap = record.get("short")
    if type(long_cap) is not dict or type(short_cap) is not dict:
        return {
            "pair_id": pair_id,
            "eligible_for_qualification_review": False,
            "reasons": tuple(sorted(set(reasons + ["missing_capture"]))),
            "origin": origin,
            "truth_status": "not_truth",
        }
    reasons.extend(_same_capture(long_cap, short_cap))
    try:
        long_s = parse_shutter(long_cap.get("shutter"))
        short_s = parse_shutter(short_cap.get("shutter"))
        if long_s == short_s:
            reasons.append("same_shutter")
        elif long_s < short_s:
            reasons.append("shutter_order_invalid")
        else:
            ratio = long_s / short_s
            if ratio < 2:
                reasons.append("shutter_ratio_below_one_stop")
    except ValueError:
        reasons.append("invalid_shutter")

    if record.get("midgray_present") is not True:
        reasons.append("midgray_missing")
    detail = record.get("highlight_detail")
    if detail not in HIGHLIGHT_DETAIL:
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
        "eligible_for_qualification_review": eligible,
        "reasons": tuple(sorted(set(reasons))),
        "origin": origin,
        "truth_status": truth_status,
    }


def screen(records):
    """Screen a sequence of records; only authorized real groups can count.

    With no authorized independent group supplied, the result is the frozen
    external-wait state: qualified count is zero and the real qualified number
    stays unknown.  Synthetic fixtures are reported separately and never
    counted as truth.
    """
    if type(records) not in (list, tuple):
        raise ValueError("records must be a list or tuple")
    results = []
    qualified = 0
    authorized_seen = 0
    synthetic_checked = 0
    for record in records:
        result = evaluate_pair(record)
        results.append(result)
        origin = result["origin"]
        if origin == "synthetic_fixture":
            synthetic_checked += 1
        elif origin == "authorized_group":
            authorized_seen += 1
            if result["eligible_for_qualification_review"]:
                qualified += 1
    external_wait = authorized_seen == 0 or qualified == 0
    return {
        "format": FORMAT,
        "decision": "external_wait" if external_wait else "enter_qualification_review",
        "authorized_groups_seen": authorized_seen,
        "qualified_count": qualified,
        "qualification_unknown": authorized_seen == 0,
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
        if key in ("long_shutter", "short_shutter"):
            record["long" if key == "long_shutter" else "short"]["shutter"] = value
        elif key in ("long_iso", "short_iso"):
            record["long" if key == "long_iso" else "short"]["iso"] = value
        elif key in (
            "long_aperture",
            "long_focus",
            "long_white_point",
            "long_lighting",
            "long_camera_position",
        ):
            field = key[5:]
            record["long"][field] = value
        elif key == "highlight_detail":
            record["highlight_detail"] = value
        else:
            record[key] = value
    return record


def counterexample_cases():
    """Return named synthetic R1 cases: one positive and the frozen rejections."""
    cases = {"positive_one_stop": make_pair()}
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
    return cases
