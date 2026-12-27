"""CR396-STAGE1 R2 gating: region weights, denominators, A/A and 95% upper bound.

This stage-1 module verifies paper arithmetic only.  No record passed here can
receive real signoff or nomination: the stage has no authorized real evidence,
no real A/A-derived delta and no independent verification.  Missing or invalid
inputs never drop groups or compute an interval over the remaining rows.
"""

import math

FORMAT = "cr396-stage1-region-gate-v1"
PAPER_EVIDENCE_KIND = "paper_positive_control"
SYNTHETIC_KINDS = (
    "synthetic_cfa",
    "synthetic_coincident_rgb",
    "synthetic_subpixel_1_16",
    "synthetic_group_stats",
)
CALLER_REAL_KINDS = ("real_cfa", "caller_real_cfa")
PROTECTION_KEYS = (
    "skin",
    "dark",
    "false_color",
    "hair",
    "white_texture",
    "old_work",
    "icc",
    "resource",
    "recovery",
)
HEX64 = set("0123456789abcdef")


def _is_num(value):
    return type(value) in (int, float) and math.isfinite(value)


def _sha_ok(value):
    return type(value) is str and len(value) == 64 and set(value) <= HEX64


def _betacf(a, b, x):
    maxit = 200
    eps = 3e-14
    fpmin = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, maxit + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betai(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_critical(df, two_sided_alpha=0.05):
    """Two-sided Student-t critical value by bisection on the exact beta CDF."""
    if type(df) is not int or df < 1:
        raise ValueError("df must be a positive integer")
    target = two_sided_alpha / 2.0
    low, high = 0.0, 1e6
    for _ in range(120):
        mid = (low + high) / 2.0
        x = df / (df + mid * mid)
        tail = 0.5 * _betai(df / 2.0, 0.5, x)
        if tail > target:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def paired_ci(diffs, two_sided_alpha=0.05):
    """Paired group differences -> two-sided 95% interval."""
    if type(diffs) not in (list, tuple) or len(diffs) < 2:
        raise ValueError("at least two independent groups required")
    values = []
    for value in diffs:
        if not _is_num(value):
            raise ValueError("non-finite group difference")
        values.append(float(value))
    n = len(values)
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    sd = math.sqrt(var)
    se = sd / math.sqrt(n)
    tcrit = student_t_critical(n - 1, two_sided_alpha)
    half = tcrit * se
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "se": se,
        "t_critical": tcrit,
        "lower": mean - half,
        "upper": mean + half,
    }


def _check_evidence(spec, reasons):
    kind = spec.get("evidence_kind")
    if kind == PAPER_EVIDENCE_KIND:
        return kind
    if kind in CALLER_REAL_KINDS:
        reasons.add("caller_real_not_accepted_in_stage1")
    elif kind in SYNTHETIC_KINDS:
        reasons.add("synthetic_not_real_truth")
    else:
        reasons.add("evidence_kind_invalid")
    return kind


def _check_mask(spec, reasons):
    mask = spec.get("mask")
    if type(mask) is not dict:
        reasons.add("mask_missing")
        return
    keys = ("locked_sha256", "control_sha256", "trial_sha256")
    values = [mask.get(k) for k in keys]
    if any(not _sha_ok(v) for v in values):
        reasons.add("mask_invalid")
        return
    if not (values[0] == values[1] == values[2]):
        reasons.add("arm_reselected_mask")
    reselect = spec.get("reselect_from_output")
    if type(reselect) is not bool:
        reasons.add("reselect_flag_invalid")
    elif reselect:
        reasons.add("reselect_from_output")


def _check_aa(spec, reasons):
    aa = spec.get("aa")
    if type(aa) is not dict:
        reasons.add("aa_missing")
        return
    repeats = aa.get("repeats")
    error = aa.get("error")
    if type(repeats) is not int or repeats < 2 or not _is_num(error) or error < 0:
        reasons.add("aa_invalid")
        return
    exact = aa.get("exact_repeat")
    if exact is not None and type(exact) is not bool:
        reasons.add("aa_invalid")
        return
    if error == 0.0 and exact is not True:
        reasons.add("aa_zero_unexplained")


def _check_protection(spec, reasons):
    protection = spec.get("protection")
    if type(protection) is not dict:
        reasons.add("protection_missing")
        return
    for key in PROTECTION_KEYS:
        if key not in protection:
            reasons.add("protection_missing")
            return
    for key, value in protection.items():
        if type(value) is not bool:
            reasons.add("protection_invalid")
        elif value is not True:
            reasons.add("protection_failed")


def _check_weights(spec, reasons):
    weights = spec.get("region_weights")
    if type(weights) is not dict or not weights:
        reasons.add("weights_missing")
        return
    for key, value in weights.items():
        if type(key) is not str or not key.strip() or not _is_num(value) or value <= 0:
            reasons.add("weights_invalid")
            return


def _check_delta(spec, reasons):
    delta = spec.get("delta")
    if delta is None:
        reasons.add("delta_missing")
        return None
    if not _is_num(delta) or delta <= 0:
        reasons.add("delta_invalid")
        return None
    source = spec.get("delta_source")
    if source == "paper_fixture":
        pass
    elif source == "synthetic":
        reasons.add("synthetic_threshold_not_real")
    elif source in ("prelocked_real_aa", "real_aa"):
        reasons.add("real_delta_not_available_in_stage1")
    else:
        reasons.add("delta_source_invalid")
    return float(delta)


def _check_denominator_threshold(spec, reasons):
    minimum = spec.get("min_denominator")
    if not _is_num(minimum) or minimum <= 0:
        reasons.add("denominator_threshold_invalid")
        return None
    return float(minimum)


def _check_groups(groups, minimum, reasons):
    if type(groups) not in (list, tuple) or not groups:
        reasons.add("groups_missing")
        return []
    parsed = []
    ids = set()
    for group in groups:
        if type(group) is not dict:
            reasons.add("group_invalid")
            continue
        missing = [
            key
            for key in ("group_id", "control_error", "trial_error", "denominator")
            if key not in group
        ]
        if missing:
            reasons.add("group_invalid")
            continue
        gid = group["group_id"]
        if type(gid) is not str or not gid.strip() or gid in ids:
            reasons.add("group_invalid")
            continue
        ids.add(gid)
        control = group["control_error"]
        trial = group["trial_error"]
        denom = group["denominator"]
        if not _is_num(control) or not _is_num(trial) or not _is_num(denom):
            reasons.add("nonfinite")
            continue
        if control < 0 or trial < 0:
            reasons.add("negative_error")
            continue
        if denom <= 0:
            reasons.add("zero_denominator")
            continue
        if minimum is not None and denom < minimum:
            reasons.add("denominator_below_threshold")
        parsed.append((gid, float(control), float(trial), float(denom)))
    return parsed


def _blocked_result(kind, arithmetic_reasons, delta=None, groups=0):
    real_reasons = [
        "stage1_no_authorized_real_evidence",
        "paper_control_only_not_real_signoff",
    ]
    if kind != PAPER_EVIDENCE_KIND:
        real_reasons.append("evidence_not_paper_control")
    return {
        "format": FORMAT,
        "evidence_kind": kind,
        "arithmetic_reasons": tuple(sorted(set(arithmetic_reasons))),
        "real_signoff_reasons": tuple(sorted(set(real_reasons))),
        "reasons": tuple(sorted(set(arithmetic_reasons))),
        "statistical_pass": False,
        "arithmetic_pass": False,
        "rule_pass": False,
        "nomination_allowed": False,
        "real_error_signed": False,
        "ci": None,
        "groups": groups,
        "delta": delta,
    }


def nomination_gate(spec):
    """Evaluate one paper-control gate; never grants real signoff or nomination."""
    if type(spec) is not dict:
        return _blocked_result(None, {"spec_invalid"})
    reasons = set()
    kind = _check_evidence(spec, reasons)
    _check_mask(spec, reasons)
    _check_aa(spec, reasons)
    _check_protection(spec, reasons)
    _check_weights(spec, reasons)
    delta = _check_delta(spec, reasons)
    minimum = _check_denominator_threshold(spec, reasons)
    groups = spec.get("groups")
    parsed = _check_groups(groups, minimum, reasons)
    if reasons:
        return _blocked_result(
            kind,
            reasons,
            delta=delta,
            groups=len(groups) if isinstance(groups, (list, tuple)) else 0,
        )
    diffs = [trial - control for _, control, trial, _ in parsed]
    if len(diffs) < 2:
        reasons.add("insufficient_groups")
        return _blocked_result(kind, reasons, delta=delta, groups=len(parsed))
    ci = paired_ci(diffs)
    statistical_pass = ci["upper"] < -delta - 1e-12
    if not statistical_pass:
        reasons.add("ci_upper_not_below_minus_delta")
        return _blocked_result(kind, reasons, delta=delta, groups=len(parsed)) | {
            "ci": ci
        }
    real_reasons = [
        "stage1_no_authorized_real_evidence",
        "paper_control_only_not_real_signoff",
    ]
    return {
        "format": FORMAT,
        "evidence_kind": kind,
        "arithmetic_reasons": (),
        "real_signoff_reasons": tuple(real_reasons),
        "reasons": (),
        "statistical_pass": True,
        "arithmetic_pass": True,
        "rule_pass": True,
        "nomination_allowed": False,
        "real_error_signed": False,
        "ci": ci,
        "groups": len(parsed),
        "delta": delta,
    }


def group_vs_pixel_demo():
    """Correlated within-group demo: pixel-level CI passes, group-level rejects."""
    group_diffs = [-0.4, -0.4, 0.2, 0.2]
    pixels_per_group = 100
    expanded = [d for d in group_diffs for _ in range(pixels_per_group)]
    delta = 0.05
    group_ci = paired_ci(group_diffs)
    pixel_ci = paired_ci(expanded)
    return {
        "delta": delta,
        "pixels_per_group": pixels_per_group,
        "group_diffs": group_diffs,
        "group_ci": group_ci,
        "pixel_ci": pixel_ci,
        "group_rule_pass": group_ci["upper"] < -delta - 1e-12,
        "pixel_rule_pass": pixel_ci["upper"] < -delta - 1e-12,
        "nomination_allowed": False,
        "real_error_signed": False,
        "note": "paper arithmetic only; not real evidence",
    }


def _base_spec():
    return {
        "evidence_kind": PAPER_EVIDENCE_KIND,
        "delta": 0.05,
        "delta_source": "paper_fixture",
        "aa": {"repeats": 2, "error": 0.004, "exact_repeat": False},
        "protection": {key: True for key in PROTECTION_KEYS},
        "region_weights": {"midgray": 1.0, "highlight": 2.0, "texture": 1.5},
        "min_denominator": 10.0,
        "mask": {
            "locked_sha256": "a" * 64,
            "control_sha256": "a" * 64,
            "trial_sha256": "a" * 64,
        },
        "reselect_from_output": False,
        "groups": [
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.30 + d,
                "denominator": 100.0,
            }
            for i, d in enumerate([-0.12, -0.10, -0.14, -0.09, -0.11, -0.13])
        ],
    }


def gate_fixtures():
    """Named paper-control fixtures covering pass, legal boundaries and rejections."""
    base = _base_spec()

    def clone(**changes):
        spec = _base_spec()
        for key, value in changes.items():
            if key.startswith("group:"):
                field = key.split(":", 1)[1]
                spec["groups"][0][field] = value
            elif key.startswith("aa:"):
                spec["aa"][key.split(":", 1)[1]] = value
            elif key.startswith("protection:"):
                spec["protection"][key.split(":", 1)[1]] = value
            else:
                spec[key] = value
        return spec

    cases = {"positive": base}
    cases["legal_below_boundary"] = clone(
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.24,
                "denominator": 100.0,
            }
            for i in range(6)
        ]
    )
    cases["denominator_equal_min"] = clone(**{"group:denominator": 10.0})
    cases["zero_effect"] = clone(
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.30,
                "denominator": 100.0,
            }
            for i in range(6)
        ]
    )
    cases["boundary_exact_minus_delta"] = clone(
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.25,
                "denominator": 100.0,
            }
            for i in range(6)
        ]
    )
    cases["missing_aa"] = {k: v for k, v in base.items() if k != "aa"}
    cases["aa_zero_unexplained"] = clone(**{"aa:error": 0.0})
    cases["aa_repeats_one"] = clone(**{"aa:repeats": 1})
    cases["zero_denominator"] = clone(**{"group:denominator": 0.0})
    cases["negative_denominator"] = clone(**{"group:denominator": -1.0})
    cases["below_min_denominator"] = clone(**{"group:denominator": 5.0})
    cases["denominator_threshold_negative"] = clone(min_denominator=-1.0)
    cases["denominator_threshold_nan"] = clone(min_denominator=float("nan"))
    cases["nonfinite"] = clone(**{"group:trial_error": float("nan")})
    cases["infinite_group"] = clone(**{"group:trial_error": float("inf")})
    cases["negative_error"] = clone(**{"group:trial_error": -0.1})
    cases["negative_control_error"] = clone(**{"group:control_error": -0.1})
    cases["missing_protection_key"] = clone(
        protection={k: v for k, v in base["protection"].items() if k != "skin"}
    )
    cases["protection_failed"] = clone(**{"protection:dark": False})
    cases["protection_hair_failed"] = clone(**{"protection:hair": False})
    cases["protection_white_texture_failed"] = clone(
        **{"protection:white_texture": False}
    )
    cases["protection_old_work_failed"] = clone(**{"protection:old_work": False})
    cases["missing_delta"] = {k: v for k, v in base.items() if k != "delta"}
    cases["delta_zero"] = clone(delta=0.0)
    cases["delta_negative"] = clone(delta=-0.05)
    cases["synthetic_delta_for_real"] = clone(delta_source="synthetic")
    cases["real_delta_not_available"] = clone(delta_source="prelocked_real_aa")
    cases["caller_real_cfa"] = clone(evidence_kind="real_cfa")
    cases["synthetic_cfa"] = clone(evidence_kind="synthetic_cfa")
    cases["synthetic_coincident_rgb"] = clone(evidence_kind="synthetic_coincident_rgb")
    cases["synthetic_subpixel_1_16"] = clone(evidence_kind="synthetic_subpixel_1_16")
    cases["arm_reselected_mask"] = clone(
        mask={**base["mask"], "trial_sha256": "b" * 64}
    )
    cases["mask_missing"] = {k: v for k, v in base.items() if k != "mask"}
    cases["mask_invalid"] = clone(mask={**base["mask"], "locked_sha256": ""})
    for name, value in (
        ("mask_question", "?"),
        ("mask_spaces", " " * 64),
        ("mask_nonhex", "g" * 64),
        ("mask_short", "deadbeef"),
    ):
        cases[name] = clone(mask={key: value for key in base["mask"]})
    cases["reselect_from_output"] = clone(reselect_from_output=True)
    cases["weights_missing"] = {k: v for k, v in base.items() if k != "region_weights"}
    cases["weights_zero"] = clone(region_weights={"midgray": 0.0})
    cases["weights_negative"] = clone(region_weights={"midgray": -1.0})
    cases["weights_nan"] = clone(region_weights={"midgray": float("nan")})
    cases["one_group"] = clone(
        groups=[
            {
                "group_id": "G0",
                "control_error": 0.30,
                "trial_error": 0.20,
                "denominator": 100.0,
            }
        ]
    )
    cases["group_none"] = clone(groups=[None])
    cases["groups_none"] = clone(groups=None)
    cases["group_missing_field"] = clone(
        groups=[{"group_id": "G0", "control_error": 0.30, "trial_error": 0.20}]
    )
    cases["duplicate_group_id"] = clone(
        groups=[
            {
                "group_id": "G0",
                "control_error": 0.30,
                "trial_error": 0.20,
                "denominator": 100.0,
            },
            {
                "group_id": "G0",
                "control_error": 0.30,
                "trial_error": 0.20,
                "denominator": 100.0,
            },
        ]
    )
    return cases


def gate_expected_reasons():
    """Expected blocking reason per invalid paper-gate fixture (paper audit only)."""
    return {
        "zero_effect": ("ci_upper_not_below_minus_delta",),
        "boundary_exact_minus_delta": ("ci_upper_not_below_minus_delta",),
        "missing_aa": ("aa_missing",),
        "aa_zero_unexplained": ("aa_zero_unexplained",),
        "aa_repeats_one": ("aa_invalid",),
        "zero_denominator": ("zero_denominator",),
        "negative_denominator": ("zero_denominator",),
        "below_min_denominator": ("denominator_below_threshold",),
        "denominator_threshold_negative": ("denominator_threshold_invalid",),
        "denominator_threshold_nan": ("denominator_threshold_invalid",),
        "nonfinite": ("nonfinite",),
        "infinite_group": ("nonfinite",),
        "negative_error": ("negative_error",),
        "negative_control_error": ("negative_error",),
        "missing_protection_key": ("protection_missing",),
        "protection_failed": ("protection_failed",),
        "protection_hair_failed": ("protection_failed",),
        "protection_white_texture_failed": ("protection_failed",),
        "protection_old_work_failed": ("protection_failed",),
        "missing_delta": ("delta_missing",),
        "delta_zero": ("delta_invalid",),
        "delta_negative": ("delta_invalid",),
        "synthetic_delta_for_real": ("synthetic_threshold_not_real",),
        "real_delta_not_available": ("real_delta_not_available_in_stage1",),
        "caller_real_cfa": ("caller_real_not_accepted_in_stage1",),
        "synthetic_cfa": ("synthetic_not_real_truth",),
        "synthetic_coincident_rgb": ("synthetic_not_real_truth",),
        "synthetic_subpixel_1_16": ("synthetic_not_real_truth",),
        "arm_reselected_mask": ("arm_reselected_mask",),
        "mask_missing": ("mask_missing",),
        "mask_invalid": ("mask_invalid",),
        "mask_question": ("mask_invalid",),
        "mask_spaces": ("mask_invalid",),
        "mask_nonhex": ("mask_invalid",),
        "mask_short": ("mask_invalid",),
        "reselect_from_output": ("reselect_from_output",),
        "weights_missing": ("weights_missing",),
        "weights_zero": ("weights_invalid",),
        "weights_negative": ("weights_invalid",),
        "weights_nan": ("weights_invalid",),
        "one_group": ("insufficient_groups",),
        "group_none": ("group_invalid",),
        "groups_none": ("groups_missing",),
        "group_missing_field": ("group_invalid",),
        "duplicate_group_id": ("group_invalid",),
    }
