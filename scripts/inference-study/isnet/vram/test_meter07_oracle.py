"""Self-contained pre-frozen metrology oracle for DIR-07 (baseline 58c37ea / 8f410ba).

Independently freezes:
1. 5496 MiB target pre-screen decomposition, dynamic line, double-counting /
   omission bounds, and uncertainty caveats (never truncated downward).
2. Per-segment dir_windows diagnostic separation (registration, 7 settled
   segments, missing-sample causes, and 4 MP calibration splits; zero-fill
   of missing values strictly forbidden).
3. Render-free interleaved single-variable metrology decomposition (80 ms wait,
   scheduler, exclusive check, duplicate check removal, NVML free, PDH read)
   with strict no-tolerance-widening and no-confounding gates.
4. T1-T4 4 MP 2xD calibration gate -> independent 12/24 MP DTTDDTTD admission,
   plus honest stop-group enforcement and sealed history isolation.

Pure Python stdlib only. Zero dependency on unfinished implementations, devices,
private inputs, or disk I/O.
"""

import copy
import math
import statistics
import unittest

MIB = 1 << 20
DIMS_4 = (2400, 1668)
DIMS_12 = (4000, 3000)
DIMS_24 = (6000, 4000)
DIMS_33 = (7008, 4672)

ORDER_DT = "DTTDDTTD"
ORDER_INTERLEAVED = "ABBA"
SETTLED_SEGMENTS = ("open", "mask", "beforeView", "render", "export", "released", "closed")
METROLOGY_COMPONENTS = (
    "wait_80ms",
    "scheduler",
    "exclusive",
    "duplicate_check",
    "nvml_free",
    "pdh_read",
)
SEALED_STOPPED_GROUPS = frozenset({"dt12", "pack12", "dt12dll", "dt12mem", "ready4"})

# Frozen historical ceilings from sealed public records (staged.json, phase.json, VULKAN-RAW)
HIST_12_MAX = 1768       # max(staged png12=1524, phase12=1768)
HIST_24_MAX = 2715       # staged png24: max(peak=2712.59, pre=4654 - free=1939)
VULKAN_HEAP_REF = 3351.25
DML_MASK_DELTA = 240.52


def check(cond, reason):
    if not cond:
        raise ValueError(reason)


def num(val, lo, hi, integer=False):
    check(type(val) is int or (not integer and type(val) is float and math.isfinite(val)), "type")
    check(lo <= val <= hi, "range")


# --- 1. 5496 MiB decomposition, dynamic line, double-counting / omission audit ---
def decompose_5496(d24=HIST_24_MAX, d12=HIST_12_MAX, reserve=1024, spike=512, jitter=256):
    """Independently recompute the 5496 MiB target pre-screen and its caveats."""
    num(d24, 1, 6144)
    num(d12, 0, 6144)
    check(reserve == 1024 and spike >= 512 and jitter >= 256, "margins-lowered")
    area_ratio = (DIMS_33[0] * DIMS_33[1]) / (DIMS_24[0] * DIMS_24[1])
    scaled_24 = d24 * area_ratio
    raw_sum = scaled_24 + reserve + spike + jitter
    floor_5384 = max(5100, math.ceil(VULKAN_HEAP_REF + DML_MASK_DELTA + reserve + spike + jitter))
    dynamic_floor = max(5496, floor_5384, math.ceil(reserve + spike + jitter + max(d12, d24, scaled_24)))

    # Double-counting analysis: fixed non-scaling parts inside png24 (closed ~24, DML residual ~177..241,
    # preview Q=3400x2266x12 ~88.17 MiB, meter M=1600x1066x12 ~19.52 MiB) get over-scaled by (area_ratio - 1).
    q_mib = 12 * 3400 * 2266 / MIB
    m_mib = 12 * 1600 * 1066 / MIB
    fixed_low = 23.77 + 176.51 + q_mib + m_mib   # ~307.97 MiB
    fixed_high = 23.77 + 240.52 + q_mib + m_mib  # ~371.98 MiB
    overcount_range = (
        round(fixed_low * (area_ratio - 1.0), 2),
        round(fixed_high * (area_ratio - 1.0), 2),
    )

    # Omission analysis: 2715 is PNG (omits Bayer mosaic 62.45, RCD strip 49.94, guide 101.48 MiB,
    # LibRaw/profile/opcode host/GPU deltas); 512/256 are sensitivity terms, not proven upper bounds;
    # 6000x4000 is 8F FIR (sigma=2.743<3) while 7008x4672 is 7F IIR (sigma=3.204>=3).
    bayer_mosaic = ((2 * DIMS_33[0] * DIMS_33[1] + 3) & ~3) / MIB
    bayer_strip = DIMS_33[0] * (12 * 260 + 16 * 272) / MIB
    return {
        "areaRatio": round(area_ratio, 6),
        "scaled24MiB": round(scaled_24, 5),
        "rawSumMiB": round(raw_sum, 5),
        "floor5384": floor_5384,
        "targetFloor": dynamic_floor,
        "fixedOvercountMiB": overcount_range,
        "omittedBayerMosaicMiB": round(bayer_mosaic, 2),
        "omittedBayerStripMiB": round(bayer_strip, 2),
        "kernelSwitch": ("8F-FIR", "7F-IIR"),
        "isPhysicalUpperBound": False,
        "provenForRawDims": False,
    }


def floor_12(dynamic=4096):
    num(dynamic, 4096, 8192, True)
    return max(4096, dynamic)


def floor_24(d4_max, d12_new=0, dynamic=4507):
    num(d4_max, 1, 6144)
    num(d12_new, 0, 6144)
    num(dynamic, 4507, 8192, True)
    return max(4507, dynamic, math.ceil(1792 + max(d4_max, HIST_12_MAX, HIST_24_MAX, d12_new)))


# --- 2. Per-segment dir_windows diagnostic & missing-sample separation ---
def classify_settled_segment(rows, end_ts, max_gap_ms):
    """Classify one 1.45 s settled window without merging causes or zero-filling."""
    check(isinstance(rows, list), "rows-type")
    num(end_ts, 0.001, 1e9)
    num(max_gap_ms, 0.001, 60_000.0)
    win = [r for r in rows if end_ts - 1.0 <= r[0] <= end_ts]
    if len(win) >= 2:
        span_ms = (win[-1][0] - win[0][0]) * 1000.0
        check(span_ms >= 0.0, "non-monotonic-clock")
    else:
        span_ms = 0.0
    insuff_count = len(win) < 5
    insuff_span = span_ms < 550.0
    if insuff_count and insuff_span:
        cause = "both"
    elif insuff_count:
        cause = "count"
    elif insuff_span:
        cause = "span"
    else:
        cause = "none"
    settled = statistics.median(r[1] for r in win) if cause == "none" else None
    return {
        "count": len(win),
        "spanMs": round(span_ms, 3),
        "insufficientCount": insuff_count,
        "insufficientSpan": insuff_span,
        "missingCause": cause,
        "settledMiB": round(settled, 4) if settled is not None else None,
        "gapWarn250": max_gap_ms > 250.0,
        "gapFail1000": max_gap_ms > 1000.0,
        "passed": cause == "none" and max_gap_ms <= 1000.0,
    }


def validate_registration(reg, launch_ts, min_free, adapters, expected_adapter, reserve=1536):
    """T1: fixed 2 s pre-open PDH check on monotonic clock from launch."""
    req = {"firstMs", "count", "spanMs", "preOpenPeakMiB", "preOpenDurationSec", "preOpenMaxGapMs"}
    check(isinstance(reg, dict) and set(reg) == req, "reg-schema")
    num(launch_ts, 0.0, 1e9)
    num(reg["preOpenDurationSec"], 2.0, 10.0)
    num(reg["firstMs"], 0.001, 1000.0)
    num(reg["count"], 5, 100, True)
    num(reg["spanMs"], 550.0, 1000.0)
    num(reg["preOpenPeakMiB"], 0.001, 6144.0)
    num(reg["preOpenMaxGapMs"], 0.001, 1000.0)
    num(min_free, reserve, 8192, True)
    check(set(adapters) == {expected_adapter} and expected_adapter is not None, "adapter-mismatch")
    return True


def validate_calibration_split(gap_ms, pre_open_peak, open_settled):
    """Separate gap>250 vs preOpenPeak>=openSettled; reject missing/zero/None/bool."""
    for v in (gap_ms, pre_open_peak, open_settled):
        num(v, 0.001, 8192.0)
    gap_exceeded = gap_ms > 250.0
    pre_not_lower = pre_open_peak >= open_settled
    return {
        "gapExceeded": gap_exceeded,
        "preOpenNotLower": pre_not_lower,
        "passed": (not gap_exceeded) and (not pre_not_lower),
    }


def validate_diagnostic_run(diag):
    """Ensure all 7 segments + registration + calibration keep distinct causes without zero-fill."""
    check(isinstance(diag, dict), "diag-type")
    check(diag.get("zeroFilledMissing") is False, "zero-fill-forbidden")
    segs = diag.get("segments", {})
    check(set(segs) == set(SETTLED_SEGMENTS), "missing-segment-records")
    failed = []
    for name in SETTLED_SEGMENTS:
        s = segs[name]
        check(isinstance(s, dict) and "missingCause" in s and "settledMiB" in s, "seg-schema")
        if s["missingCause"] != "none":
            check(s["settledMiB"] is None, "failed-segment-must-not-fake-settled")
            failed.append((name, s["missingCause"]))
        else:
            num(s["settledMiB"], 0.001, 6144.0)
        if s.get("gapFail1000"):
            failed.append((name, "gap>1000"))
    return {"allSegmentsPassed": len(failed) == 0, "failures": failed}


# --- 3. Render-free interleaved single-variable metrology decomposition oracle ---
def validate_render_free_ab(study):
    """Verify render-free 80 ms loop decomposition & single-variable ABBA crossover."""
    check(study.get("renderFree") is True and study.get("rawAccess") is False, "must-be-render-free")
    check(study.get("waitMs") == 80 and study.get("gapLimitMs") == 1000, "tolerance-widened")
    check(study.get("settledMinCount") == 5 and study.get("settledMinSpanMs") == 550, "settled-widened")
    changed = study.get("changedVariables", [])
    check(isinstance(changed, list) and len(changed) == 1 and changed[0] in METROLOGY_COMPONENTS,
          "must-change-single-variable")
    pairs = study.get("pairs", [])
    check(len(pairs) == 4 and "".join(p["order"] for p in pairs) == ORDER_INTERLEAVED, "interleaved-order")
    a_max_gaps, b_max_gaps, a_short, b_short = [], [], 0, 0
    for p in pairs:
        for arm in ("A", "B"):
            r = p[arm]
            check(r["locksHeld"] is True and r["exclusive"] is True, "env-guard")
            comps = r["componentMs"]
            check(set(comps) == set(METROLOGY_COMPONENTS), "component-schema")
            for v in comps.values():
                num(v, 0.0, 2000.0)
            num(r["iterTotalMs"], 1.0, 5000.0)
            check(sum(comps.values()) <= r["iterTotalMs"] + 5.0, "component-sum-exceeds-total")
            num(r["maxGapMs"], 0.001, 5000.0)
            num(r["shortWindows"], 0, 1000, True)
        a_max_gaps.append(p["A"]["maxGapMs"])
        b_max_gaps.append(p["B"]["maxGapMs"])
        a_short += p["A"]["shortWindows"]
        b_short += p["B"]["shortWindows"]
    b_clean = max(b_max_gaps) <= 250.0 and b_short == 0
    improved = (max(b_max_gaps) < max(a_max_gaps)) or (b_short < a_short)
    return {
        "changedVariable": changed[0],
        "candidateClean": b_clean,
        "improved": improved,
        "aMaxGapMs": round(max(a_max_gaps), 2),
        "bMaxGapMs": round(max(b_max_gaps), 2),
        "bShortWindows": b_short,
    }


# --- 4. T1-T4 4 MP 2xD gate -> independent 12/24 MP DTTDDTTD admission ---
def validate_prechecks(checks, floor, preflight_free):
    check(isinstance(checks, list) and len(checks) == 4, "checks-len")
    prev = None
    for i, pt in enumerate(checks):
        check(isinstance(pt, list) and len(pt) == 8, "sensor")
        ms, free, gpu, temp, ac, disk, clear, cpu = pt
        num(ms, 0, 900_000, True)
        num(free, floor, 8192, True)
        num(gpu, 0, 29, True)
        num(temp, 1, 84, True)
        num(cpu, 0, 40)
        check(cpu < 40 and ac is True and disk is True and clear is True, "load")
        if i in (1, 2):
            check(5000 <= ms - prev <= 7000, "stability-cadence")
        if i == 3:
            check(0 < ms - prev <= 7000, "admit-cadence")
        prev = ms
    num(preflight_free, floor, checks[-1][1], True)
    vals = [p[1] for p in checks] + [preflight_free]
    check(max(vals) - min(vals) <= 256, "jitter")


def validate_ready4_gate(group):
    """T1-T3 gate: 4 MP (2400x1668) 2xD at 4096/1536 before any new 12/24 DTTDDTTD."""
    check(group.get("dims") == DIMS_4 and group.get("rawAccess") is False, "4mp-scope")
    check(group.get("usesSealedStoppedSamples") is False, "sealed-samples-forbidden")
    check(group.get("locksHeld") is True and group.get("clean") is True, "env")
    check(group.get("floor") >= 4096 and group.get("reserve") == 1536, "floor-or-reserve")
    if group.get("state") == "stopped":
        check(group.get("done") == 0 and group.get("allowNext") is False, "honest-stop")
        return {"passed": False, "allow12or24": False, "d4Max": 0}
    check(group.get("state") == "passed" and group.get("done") == 2, "incomplete-ready4")
    runs = group.get("runs", [])
    check(len(runs) == 2, "need-2-d-runs")
    demands = []
    for r in runs:
        check(r["variant"] == "D" and r["arm"] == "A" and r["printCached"] is False, "run-id")
        check(r["exitCode"] == 0 and r["verified"] is True, "exit-or-verify")
        validate_prechecks(r["checks"], group["floor"], r["preflightFree"])
        validate_registration(r["registration"], r["launchTs"], r["preOpenMinFree"],
                              r["adapters"], r["expectedAdapter"], reserve=1536)
        num(r["free"], 1536, r["preflightFree"], True)
        num(r["peak"], 0.001, 6144.0)
        num(r["working"], 0.001, 6144.0)
        num(r["shared"], 0.0, 2048.0)
        num(r["heapPeak"], 0.001, 8192.0)
        check(abs(r["peak"] - (r["preflightFree"] - r["free"])) <= 512, "pid-counter")
        check(r["heapPeak"] <= r["peak"] + 512, "heap-counter")
        num(r["elapsedSec"], 0.001, 240.0)
        diag = validate_diagnostic_run(r["diagnostic"])
        check(diag["allSegmentsPassed"] is True, "segment-failed")
        cal = validate_calibration_split(r["gapMs"], r["registration"]["preOpenPeakMiB"],
                                         r["diagnostic"]["segments"]["open"]["settledMiB"])
        check(cal["passed"] is True, "calibration-failed")
        demands.append(max(r["peak"], r["preflightFree"] - r["free"]))
    return {"passed": True, "allow12or24": True, "d4Max": max(demands), "canMixInto12or24": False}


def authorize_dt_group(ready4_verdict, target_tier, d12_new=0, allow_br=False, borrowed_group=None):
    """Authorize new 12 or 24 MP DTTDDTTD only after clean ready4 pass."""
    check(allow_br is False, "br-forbidden")
    check(borrowed_group not in SEALED_STOPPED_GROUPS, "borrowed-sealed-stop")
    check(ready4_verdict.get("allow12or24") is True and ready4_verdict.get("passed") is True,
          "ready4-required")
    check(target_tier in (12, 24), "tier-scope")
    if target_tier == 12:
        return {"authorized": True, "tier": 12, "dims": DIMS_12, "order": ORDER_DT,
                "floor": floor_12(), "reserve": 1536, "requirePreOpenGateOnAll8": True}
    return {"authorized": True, "tier": 24, "dims": DIMS_24, "order": ORDER_DT,
            "floor": floor_24(ready4_verdict["d4Max"], d12_new), "reserve": 1536,
            "requirePreOpenGateOnAll8": True}


# --- Synthetic Fixtures & Executable Positive/Negative Tests ---
def _ok_rows():
    return [(0.2 + 0.09 * i, 15.0 + i * 0.01) for i in range(20)]


def _ok_diag(open_mib=82.0):
    segs = {}
    for name in SETTLED_SEGMENTS:
        rows = [(0.1 + 0.12 * i, open_mib if name == "open" else 120.0) for i in range(9)]
        segs[name] = classify_settled_segment(rows, 1.1, max_gap_ms=135.0)
    return {"zeroFilledMissing": False, "segments": segs}


def _ok_ready4_run(peak=1095.0):
    checks = [[t, 4500, 4, 54, True, True, True, 12.0] for t in (500, 6000, 11500, 12000)]
    return {
        "variant": "D", "arm": "A", "printCached": False, "exitCode": 0, "verified": True,
        "checks": checks, "preflightFree": 4500, "free": 3405, "peak": peak, "heapPeak": 1088.0,
        "working": 690.0, "shared": 370.0, "gapMs": 140.0, "elapsedSec": 16.0,
        "launchTs": 100.0, "preOpenMinFree": 4480, "adapters": ["luid0"], "expectedAdapter": "luid0",
        "registration": {
            "firstMs": 220.0, "count": 7, "spanMs": 780.0,
            "preOpenPeakMiB": 15.32, "preOpenDurationSec": 2.0, "preOpenMaxGapMs": 130.0,
        },
        "diagnostic": _ok_diag(82.0),
    }


def _ok_ready4_group():
    return {
        "dims": DIMS_4, "rawAccess": False, "usesSealedStoppedSamples": False,
        "locksHeld": True, "clean": True, "floor": 4096, "reserve": 1536,
        "state": "passed", "done": 2, "runs": [_ok_ready4_run(1095.0), _ok_ready4_run(1098.0)],
    }


def _ok_render_free():
    def arm_row(dup_ms, gap_ms, sw):
        comps = {
            "wait_80ms": 80.5, "scheduler": 3.0, "exclusive": 22.0,
            "duplicate_check": dup_ms, "nvml_free": 1.2, "pdh_read": 2.5,
        }
        return {
            "locksHeld": True, "exclusive": True, "componentMs": comps,
            "iterTotalMs": sum(comps.values()) + 1.0, "maxGapMs": gap_ms, "shortWindows": sw,
        }
    return {
        "renderFree": True, "rawAccess": False, "waitMs": 80, "gapLimitMs": 1000,
        "settledMinCount": 5, "settledMinSpanMs": 550,
        "changedVariables": ["duplicate_check"],
        "pairs": [
            {"order": o, "A": arm_row(180.0, 290.0, 1), "B": arm_row(0.0, 118.0, 0)}
            for o in ORDER_INTERLEAVED
        ],
    }


class Meter07OracleTests(unittest.TestCase):
    def test_5496_decomposition_and_dynamic_floors(self):
        d = decompose_5496()
        self.assertEqual(d["targetFloor"], 5496)
        self.assertEqual(d["floor5384"], 5384)
        self.assertEqual(d["rawSumMiB"], 5495.86816)
        self.assertGreater(d["fixedOvercountMiB"][0], 100.0)
        self.assertGreater(d["omittedBayerMosaicMiB"], 62.0)
        self.assertFalse(d["isPhysicalUpperBound"])
        self.assertFalse(d["provenForRawDims"])
        # Dynamic upward scaling never truncates downward
        self.assertEqual(decompose_5496(d24=2800)["targetFloor"], 5612)
        self.assertRaises(ValueError, decompose_5496, reserve=1023)
        self.assertRaises(ValueError, decompose_5496, spike=256)
        self.assertRaises(ValueError, decompose_5496, jitter=255)
        self.assertEqual(floor_24(1100), 4507)
        self.assertEqual(floor_24(1100, d12_new=2800), 4592)
        self.assertRaises(ValueError, floor_24, 1100, 0, 4488)
        self.assertRaises(ValueError, floor_12, 4095)

    def test_per_segment_and_calibration_separation(self):
        # Count-only failure (4 pts spanning 0.75 s) vs span-only failure (6 pts spanning 0.50 s)
        r_cnt = classify_settled_segment([(0.2 + 0.25 * i, 80.0) for i in range(4)], 1.0, 120.0)
        self.assertEqual(r_cnt["missingCause"], "count")
        self.assertIsNone(r_cnt["settledMiB"])
        r_span = classify_settled_segment([(0.4 + 0.1 * i, 80.0) for i in range(6)], 1.0, 120.0)
        self.assertEqual(r_span["missingCause"], "span")
        self.assertIsNone(r_span["settledMiB"])
        r_both = classify_settled_segment([(0.5, 80.0), (0.6, 80.0)], 1.0, 120.0)
        self.assertEqual(r_both["missingCause"], "both")
        # Calibration split distinguishes gap>250 vs preOpen>=openSettled
        self.assertTrue(validate_calibration_split(250.0, 15.32, 82.0)["passed"])
        c_gap = validate_calibration_split(250.001, 15.32, 82.0)
        self.assertTrue(c_gap["gapExceeded"] and not c_gap["preOpenNotLower"] and not c_gap["passed"])
        c_pre = validate_calibration_split(180.0, 82.0, 82.0)
        self.assertTrue(not c_pre["gapExceeded"] and c_pre["preOpenNotLower"] and not c_pre["passed"])
        for bad in (0, None, True, float("nan")):
            self.assertRaises(ValueError, validate_calibration_split, bad, 15.0, 80.0)
        # Zero-filling a failed segment is rejected
        d = _ok_diag()
        d["segments"]["open"] = r_cnt | {"settledMiB": 0.0}
        self.assertRaisesRegex(ValueError, "must-not-fake-settled", validate_diagnostic_run, d)

    def test_render_free_single_variable_decomposition(self):
        study = _ok_render_free()
        out = validate_render_free_ab(study)
        self.assertTrue(out["candidateClean"] and out["improved"])
        self.assertEqual(out["changedVariable"], "duplicate_check")
        for edit in (
            dict(renderFree=False),
            dict(rawAccess=True),
            dict(waitMs=100),
            dict(gapLimitMs=1500),
            dict(settledMinCount=4),
            dict(settledMinSpanMs=500),
            dict(changedVariables=["duplicate_check", "pdh_read"]),
            dict(changedVariables=["unknown"]),
        ):
            self.assertRaises(ValueError, validate_render_free_ab, study | edit)
        bad_order = copy.deepcopy(study)
        bad_order["pairs"][1]["order"] = "A"
        self.assertRaisesRegex(ValueError, "interleaved-order", validate_render_free_ab, bad_order)
        bad_sum = copy.deepcopy(study)
        bad_sum["pairs"][0]["A"]["iterTotalMs"] = 50.0
        self.assertRaisesRegex(ValueError, "component-sum", validate_render_free_ab, bad_sum)

    def test_ready4_gate_and_12_24_authorization(self):
        g = _ok_ready4_group()
        v = validate_ready4_gate(g)
        self.assertTrue(v["passed"] and v["allow12or24"] and not v["canMixInto12or24"])
        self.assertEqual(authorize_dt_group(v, 12)["floor"], 4096)
        self.assertEqual(authorize_dt_group(v, 24)["floor"], 4507)
        self.assertEqual(authorize_dt_group(v, 24, d12_new=2750)["floor"], 4542)

        # Honest stopped ready4 blocks 12/24
        st = g | {"state": "stopped", "done": 0, "allowNext": False}
        v_stop = validate_ready4_gate(st)
        self.assertFalse(v_stop["allow12or24"])
        self.assertRaisesRegex(ValueError, "ready4-required", authorize_dt_group, v_stop, 24)

        # Rejections on ready4 and authorization
        self.assertRaisesRegex(ValueError, "br-forbidden", authorize_dt_group, v, 24, allow_br=True)
        for sealed in SEALED_STOPPED_GROUPS:
            self.assertRaisesRegex(ValueError, "borrowed-sealed-stop", authorize_dt_group, v, 24, borrowed_group=sealed)
        for mut in (
            lambda x: x.update(floor=4095),
            lambda x: x.update(reserve=1024),
            lambda x: x.update(usesSealedStoppedSamples=True),
            lambda x: x["runs"].pop(),
            lambda x: x["runs"][0].update(gapMs=250.001),
            lambda x: x["runs"][0]["registration"].update(firstMs=1000.001),
            lambda x: x["runs"][0]["registration"].update(count=4),
            lambda x: x["runs"][0]["registration"].update(spanMs=549.999),
            lambda x: x["runs"][0]["registration"].update(preOpenPeakMiB=82.0),
            lambda x: x["runs"][0].update(preOpenMinFree=1535),
            lambda x: x["runs"][0].update(free=1535),
            lambda x: x["runs"][0].update(adapters=["luid0", "luid1"]),
            lambda x: x["runs"][0].update(variant="T"),
        ):
            bad = copy.deepcopy(g)
            mut(bad)
            self.assertRaises(ValueError, validate_ready4_gate, bad)


if __name__ == "__main__":
    unittest.main()
