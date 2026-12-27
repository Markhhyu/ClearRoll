"""CR396-STAGE1 R2 gating: region weights, denominators, A/A and 95% upper bound.

The module implements only the frozen decision arithmetic for synthetic
controls.  It never invents a real minimum benefit delta and never signs a real
error from synthetic input.
"""

import math

FORMAT = "cr396-stage1-region-gate-v1"
PROTECTION_KEYS = ("skin", "dark", "false_color", "icc", "resource", "recovery")
REAL_EVIDENCE_KIND = "real_cfa"
SYNTHETIC_KINDS = (
    "synthetic_cfa",
    "synthetic_coincident_rgb",
    "synthetic_subpixel_1_16",
    "synthetic_group_stats",
)


def _is_num(value):
    return type(value) in (int, float) and math.isfinite(value)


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


def _check_mask(spec, reasons):
    mask = spec.get("mask")
    if type(mask) is not dict:
        reasons.add("mask_missing")
        return
    keys = ("locked_sha256", "control_sha256", "trial_sha256")
    if any(type(mask.get(k)) is not str or not mask.get(k) for k in keys):
        reasons.add("mask_missing")
        return
    if not (mask["locked_sha256"] == mask["control_sha256"] == mask["trial_sha256"]):
        reasons.add("arm_reselected_mask")
    if spec.get("reselect_from_output") is True:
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
    if (
        error == 0.0
        and aa.get("identical_required") is not True
        and aa.get("exact_repeat") is not True
    ):
        # Zero A/A is allowed only when the protocol declares an exact repeat
        # (synthetic noiseless control); otherwise it cannot establish noise.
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
        if protection[key] is not True:
            reasons.add("protection_failed")
            return


def _check_weights(spec, reasons):
    weights = spec.get("region_weights")
    if type(weights) is not dict or not weights:
        reasons.add("weights_missing")
        return
    for key, value in weights.items():
        if type(key) is not str or not key or not _is_num(value) or value <= 0:
            reasons.add("weights_invalid")
            return


def _check_delta(spec, reasons, evidence_kind):
    delta = spec.get("delta")
    if not _is_num(delta) or delta <= 0:
        reasons.add("delta_missing" if delta is None else "delta_invalid")
        return None
    if (
        evidence_kind == REAL_EVIDENCE_KIND
        and spec.get("delta_source") != "prelocked_real_aa"
    ):
        reasons.add("synthetic_threshold_not_real")
    if spec.get("delta_source") == "synthetic" and evidence_kind == REAL_EVIDENCE_KIND:
        reasons.add("synthetic_threshold_not_real")
    return float(delta)


def _check_denominator(spec, groups, reasons):
    minimum = spec.get("min_denominator")
    if not _is_num(minimum) or minimum <= 0:
        reasons.add("denominator_threshold_missing")
        return
    for group in groups:
        denom = group.get("denominator")
        if not _is_num(denom) or denom <= 0:
            reasons.add("zero_denominator")
        elif denom < minimum:
            reasons.add("denominator_below_threshold")


def nomination_gate(spec):
    """Evaluate one frozen nomination gate; return explicit reasons and CI."""
    if type(spec) is not dict:
        raise ValueError("spec must be a dict")
    reasons = set()
    evidence_kind = spec.get("evidence_kind")
    if evidence_kind not in (REAL_EVIDENCE_KIND,) + SYNTHETIC_KINDS:
        reasons.add("evidence_kind_invalid")
    if evidence_kind in SYNTHETIC_KINDS:
        reasons.add("synthetic_not_real_truth")
    _check_mask(spec, reasons)
    _check_aa(spec, reasons)
    _check_protection(spec, reasons)
    _check_weights(spec, reasons)
    delta = _check_delta(spec, reasons, evidence_kind)
    groups = spec.get("groups")
    if type(groups) not in (list, tuple) or not groups:
        reasons.add("groups_missing")
        groups = []
    _check_denominator(spec, groups, reasons)
    ids = set()
    diffs = []
    for group in groups:
        if type(group) is not dict:
            reasons.add("group_invalid")
            continue
        gid = group.get("group_id")
        if type(gid) is not str or not gid or gid in ids:
            reasons.add("group_invalid")
        else:
            ids.add(gid)
        control = group.get("control_error")
        trial = group.get("trial_error")
        if not _is_num(control) or not _is_num(trial):
            reasons.add("nonfinite")
            continue
        diffs.append(float(trial) - float(control))
    ci = None
    statistical_pass = False
    if len(diffs) >= 2:
        ci = paired_ci(diffs)
        if delta is not None:
            statistical_pass = ci["upper"] < -delta - 1e-12
            if not statistical_pass:
                reasons.add("ci_upper_not_below_minus_delta")
    elif groups:
        reasons.add("insufficient_groups")
    nomination_allowed = (
        statistical_pass and evidence_kind == REAL_EVIDENCE_KIND and not reasons
    )
    return {
        "format": FORMAT,
        "evidence_kind": evidence_kind,
        "reasons": tuple(sorted(reasons)),
        "statistical_pass": statistical_pass,
        "rule_pass": statistical_pass,
        "nomination_allowed": nomination_allowed,
        "real_error_signed": nomination_allowed,
        "ci": ci,
        "groups": len(groups),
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
    }


def gate_fixtures():
    """Named synthetic gate specs covering pass, boundary and every rejection."""
    base = {
        "evidence_kind": "real_cfa",
        "delta": 0.05,
        "delta_source": "prelocked_real_aa",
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
    cases = {"positive": dict(base)}
    cases["zero_effect"] = dict(
        base,
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.30,
                "denominator": 100.0,
            }
            for i in range(6)
        ],
    )
    cases["boundary_exact_minus_delta"] = dict(
        base,
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.25,
                "denominator": 100.0,
            }
            for i in range(6)
        ],
    )
    cases["missing_aa"] = {k: v for k, v in base.items() if k != "aa"}
    cases["zero_denominator"] = dict(
        base,
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.30 + d,
                "denominator": 0.0 if i == 0 else 100.0,
            }
            for i, d in enumerate([-0.12, -0.10, -0.14, -0.09, -0.11, -0.13])
        ],
    )
    cases["nonfinite"] = dict(
        base,
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": float("nan") if i == 0 else 0.30 + d,
                "denominator": 100.0,
            }
            for i, d in enumerate([-0.12, -0.10, -0.14, -0.09, -0.11, -0.13])
        ],
    )
    cases["missing_protection_key"] = dict(
        base, protection={k: v for k, v in base["protection"].items() if k != "skin"}
    )
    cases["protection_failed"] = dict(
        base, protection={**base["protection"], "dark": False}
    )
    cases["missing_delta"] = {k: v for k, v in base.items() if k != "delta"}
    cases["synthetic_delta_for_real"] = dict(base, delta_source="synthetic")
    cases["synthetic_coincident_rgb"] = dict(
        base, evidence_kind="synthetic_coincident_rgb"
    )
    cases["synthetic_subpixel_1_16"] = dict(
        base, evidence_kind="synthetic_subpixel_1_16"
    )
    cases["synthetic_cfa"] = dict(base, evidence_kind="synthetic_cfa")
    cases["arm_reselected_mask"] = dict(
        base, mask={**base["mask"], "trial_sha256": "b" * 64}
    )
    cases["reselect_from_output"] = dict(base, reselect_from_output=True)
    cases["weights_missing"] = {k: v for k, v in base.items() if k != "region_weights"}
    cases["weights_zero"] = dict(base, region_weights={"midgray": 0.0})
    cases["below_min_denominator"] = dict(
        base,
        groups=[
            {
                "group_id": f"G{i}",
                "control_error": 0.30,
                "trial_error": 0.30 + d,
                "denominator": 5.0 if i == 0 else 100.0,
            }
            for i, d in enumerate([-0.12, -0.10, -0.14, -0.09, -0.11, -0.13])
        ],
    )
    cases["one_group"] = dict(
        base,
        groups=[
            {
                "group_id": "G0",
                "control_error": 0.30,
                "trial_error": 0.20,
                "denominator": 100.0,
            }
        ],
    )
    cases["unexplained_zero_aa"] = dict(base, aa={"repeats": 2, "error": 0.0})
    return cases
