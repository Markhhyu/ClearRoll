"""Self-contained pre-frozen oracle for CR65F-DIR-06 (baseline e539109).

Freezes safety floors, DT/TD/DT/TD observer perturbation bounds, node-level
attribution and tied-peak gates, single-change FIR consume-input candidate
preconditions, uninstrumented benefit gates, sync/reuse mode rules, and
imaging/quality veto thresholds. Zero dependency on future implementation,
devices, private inputs, or disk I/O.
"""

import copy
import math
import statistics
import unittest

MIB = 1 << 20
ORDER_DT = "DTTDDTTD"
ORDER_AB = "ABBAABBA"
DIMS_12 = (4000, 3000)
DIMS_24 = (6000, 4000)
DIMS_33 = (7008, 4672)
DIMS_6562 = (6562, 4374)
DIMS_6563 = (6563, 4374)

REQUIRED_SITES = (
    "apply_corr_1",
    "r1_same",
    "r1_inter",
    "apply_corr_2",
    "r2_same",
    "r2_inter",
    "apply_corr_3",
)
TIED_7F_IIR_SITES = frozenset({"apply_corr_1", "r1_same", "r1_inter", "r2_same", "r2_inter"})
EXEC_MODES = frozenset({"default_batched", "sync_dispatch", "varied_submit_budget"})

FP32_MAX_ABS = 3e-5
FP32_OUTLIER_FRAC = 1e-5


def check(cond, reason):
    if not cond:
        raise ValueError(reason)


def num(val, lo, hi, integer=False):
    check(type(val) is int or (not integer and type(val) is float and math.isfinite(val)), "type")
    check(lo <= val <= hi, "range")


def plane_bytes(dims):
    return 12 * dims[0] * dims[1]


def same_sigma(dims):
    return 16.0 * max(dims) / 35000.0


def fir_coeff_bytes(dims):
    sigma = same_sigma(dims)
    if sigma >= 3.0:
        return 0
    radius = int(3.0 * sigma + 0.5)
    return 3 * 4 * (2 * radius + 1) + 3 * 4


def spike_mib(dims, gap_ms):
    plane = math.ceil(plane_bytes(dims) / MIB)
    return max(plane, 512 if (gap_ms > 250.0 or plane > 256) else 256)


# --- 1. Safety floors & minimum verifiable execution sequence ---
def phase12_floor(dynamic=4096):
    num(dynamic, 4096, 8192, True)
    return max(4096, dynamic)


def phase24_floor(d12_max, dynamic=4488):
    num(d12_max, 1, 6144)
    num(dynamic, 4488, 8192, True)
    return max(4488, dynamic, math.ceil(1792 + max(2696.0, d12_max)))


def high_tier_floor(d12_max, d24_max, dynamic=5496):
    num(d12_max, 0, 6144)
    num(d24_max, 0, 6144)
    num(dynamic, 5496, 8192, True)
    scaled_24 = d24_max * (DIMS_33[0] * DIMS_33[1]) / (DIMS_24[0] * DIMS_24[1])
    return max(5496, dynamic, math.ceil(1792 + max(d12_max, d24_max, scaled_24)))


def dng_floor(max_png_demand, worst_gap_ms, dims=DIMS_33):
    num(max_png_demand, 1, 6144)
    num(worst_gap_ms, 0.001, 1000.0)
    return max(5100, math.ceil(1024 + max_png_demand + 512 + spike_mib(dims, worst_gap_ms) + 256))


def raw_a_floor(dng_demand, dng_gap_ms, dng_dims, actual_raw_dims):
    check(tuple(dng_dims) == tuple(actual_raw_dims), "target-dims-mismatch")
    num(dng_demand, 1, 6144)
    num(dng_gap_ms, 0.001, 1000.0)
    return max(5100, math.ceil(1024 + dng_demand + 256 + spike_mib(actual_raw_dims, dng_gap_ms) + 256))


def validate_sequence(stages_done, allow_br=False):
    """Enforce strict step order; insufficient evidence retains default and stops."""
    check(allow_br is False, "br-forbidden")
    allowed = [
        "phase12_dt",
        "phase24_dt",
        "node_attribution",
        "fir_consume_instrumented",
        "fir_consume_uninstrumented",
        "high_tier_screen",
        "full_png_ladder",
        "same_dim_dng",
        "raw_a_single",
    ]
    check(isinstance(stages_done, list) and len(stages_done) >= 1, "empty-sequence")
    for idx, step in enumerate(stages_done):
        check(step == allowed[idx], f"out-of-order:{step}")
    return True


# --- 2. Node-level observation & tied-peak attribution oracle ---
def validate_node_records(records, dims):
    check(isinstance(records, list) and len(records) >= len(REQUIRED_SITES), "missing-sites")
    seen_sites = set()
    prev_seq = -1
    max_req = 0
    max_sites = []
    for rec in records:
        req_keys = {
            "site", "frame", "round", "branch", "component", "alloc_seq",
            "requested", "capacity", "live", "free", "pending", "persistent",
            "alloc_bytes", "resident", "batch_serial", "submit_serial", "tied_set",
        }
        check(isinstance(rec, dict) and set(rec) == req_keys, "node-schema")
        check(rec["site"] in REQUIRED_SITES, "unknown-site")
        num(rec["frame"], 0, 1000, True)
        num(rec["round"], 1, 2, True)
        check(rec["branch"] in ("same", "inter", "apply_corr"), "branch")
        num(rec["component"], 0, 16, True)
        num(rec["alloc_seq"], prev_seq + 1, 1 << 30, True)
        prev_seq = rec["alloc_seq"]
        for k in ("requested", "capacity", "live", "free", "pending", "persistent", "alloc_bytes", "resident"):
            num(rec[k], 0, 8192 * MIB, True)
        check(0 < rec["requested"] <= rec["capacity"] <= rec["resident"], "node-peak-order")
        check(rec["live"] <= rec["capacity"], "live-gt-cap")
        check(rec["live"] + rec["free"] + rec["pending"] + rec["persistent"] <= rec["resident"], "snapshot-overflow")
        num(rec["batch_serial"], 0, 1 << 30, True)
        num(rec["submit_serial"], 0, 1 << 30, True)
        check(isinstance(rec["tied_set"], list) and rec["site"] in rec["tied_set"], "tied-set")
        seen_sites.add(rec["site"])
        if rec["requested"] > max_req:
            max_req = rec["requested"]
            max_sites = [rec["site"]]
        elif rec["requested"] == max_req:
            max_sites.append(rec["site"])
    check(seen_sites == set(REQUIRED_SITES), "incomplete-sites")
    f_bytes = plane_bytes(dims)
    return {
        "maxRequestedBytes": max_req,
        "maxRequestedPlanes": round(max_req / f_bytes, 4),
        "peakSites": sorted(set(max_sites)),
        "kernel": "FIR" if same_sigma(dims) < 3.0 else "IIR",
    }


def evaluate_attribution_gate(records, dims, film_stage_peak_bytes, external_max_bytes=0):
    """Gate before permitting single-change FIR consume-input candidate."""
    info = validate_node_records(records, dims)
    if external_max_bytes > info["maxRequestedBytes"]:
        return {"allowFirConsume": False, "reason": "external-stage-dominates", **info}
    check(info["maxRequestedBytes"] <= film_stage_peak_bytes, "node-exceeds-stage")
    if info["maxRequestedBytes"] < film_stage_peak_bytes:
        return {"allowFirConsume": False, "reason": "unprobed-higher-node", **info}
    if info["kernel"] == "FIR":
        same_only = set(info["peakSites"]) <= {"r1_same", "r2_same"}
        expected = 8 * plane_bytes(dims) + fir_coeff_bytes(dims)
        at_8f = abs(info["maxRequestedBytes"] - expected) <= 4096
        allow = same_only and at_8f
        return {"allowFirConsume": allow, "reason": "ok" if allow else "peak-not-same-fir-8f", **info}
    # IIR target tier: check tied 7F set; single-site reduction cannot drop frame peak if another 7F remains
    tied_iir = set(info["peakSites"]) & TIED_7F_IIR_SITES
    return {
        "allowFirConsume": False,
        "reason": "iir-no-fir-vertical-temp",
        "tiedIirCount": len(tied_iir),
        "singleSiteDropsFramePeak": len(tied_iir) <= 1,
        **info,
    }


def evaluate_6562_6563_switch(rec_6562, rec_6563):
    """Normalize by F = 12WH; never compare raw pixels across different dimensions."""
    i_fir = validate_node_records(rec_6562, DIMS_6562)
    i_iir = validate_node_records(rec_6563, DIMS_6563)
    check(i_fir["kernel"] == "FIR" and i_iir["kernel"] == "IIR", "switch-kernels")
    norm_drop = i_fir["maxRequestedPlanes"] - i_iir["maxRequestedPlanes"]
    return {"normalizedPlaneDrop": round(norm_drop, 4), "confirmedSwitch": norm_drop >= 0.95}


# --- 3. DT/TD/DT/TD observer safety & perturbation oracle ---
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


def validate_dt_group(group, dims, floor, reserve=1536):
    check(group.get("arm") == "A" and group.get("allowBR") is False, "arm-a-only")
    check(group.get("parentEnvClean") is True and group.get("locksHeld") is True, "isolation")
    check(group.get("clean") is True and group.get("rawAccess") is False, "clean")
    num(group["groupElapsedSec"], 0.001, 900.0)
    check(group["groupElapsedSec"] < 900.0, "group-deadline")
    samples = group.get("samples", [])
    check(len(samples) == 8 and "".join(s["mode"] for s in samples) == ORDER_DT, "order")
    max_heap_diff = max_pid_diff = 0.0
    demands = []
    for idx in range(0, 8, 2):
        pair = {samples[idx]["mode"]: samples[idx], samples[idx + 1]["mode"]: samples[idx + 1]}
        check(set(pair) == {"D", "T"}, "pair-modes")
        d, t = pair["D"], pair["T"]
        check(d["envFlag"] is False and t["envFlag"] is True, "env-flag")
        check(d["nodeRecords"] == [] and len(t["nodeRecords"]) >= len(REQUIRED_SITES), "trace-presence")
        check(t["vkSubmits"] == d["vkSubmits"] and t["vkFlushes"] == d["vkFlushes"], "observer-sync-perturbation")
        for r in (d, t):
            validate_prechecks(r["checks"], floor, r["preflightFree"])
            check(r["arm"] == "A" and r["printCached"] is False and r["orientation"] == 1, "run-flags")
            num(r["free"], reserve, r["preflightFree"], True)
            num(r["peak"], 0.001, 6144.0)
            num(r["working"], 0.001, 6144.0)
            num(r["shared"], 0.0, 2048.0)
            num(r["heapPeak"], 0.001, 8192.0)
            check(abs(r["peak"] - (r["preflightFree"] - r["free"])) <= 512, "pid-counter")
            check(r["heapPeak"] <= r["peak"] + 512, "heap-counter")
            num(r["gapMs"], 0.001, 1000.0)
            num(r["elapsedSec"], 0.001, 240.0)
            demands.append(max(r["peak"], r["preflightFree"] - r["free"]))
        for sig in ("maskSha", "previewSha", "exportRgbSha", "iccSha", "orientedDims"):
            check(d[sig] == t[sig], f"parity:{sig}")
        validate_node_records(t["nodeRecords"], dims)
        max_heap_diff = max(max_heap_diff, abs(t["heapPeak"] - d["heapPeak"]))
        max_pid_diff = max(max_pid_diff, abs(t["peak"] - d["peak"]))
    check(max_heap_diff <= 64.0 and max_pid_diff <= 128.0, "observer-overhead")
    return {
        "pairs": 4,
        "maxDemand": max(demands),
        "maxHeapDiff": round(max_heap_diff, 3),
        "maxPidDiff": round(max_pid_diff, 3),
        "baselineFrom": "D-only",
    }


# --- 4. Candidate preconditions, instrumented & uninstrumented benefit gates ---
def validate_fir_consume_preconditions(spec):
    check(spec["components"] == 1, "multi-component-forbidden")
    check(spec["sigma"] < 3.0, "iir-not-applicable")
    check(spec["refcountBeforeReset"] == 1, "alias-present")
    check(spec["hasLaterReader"] is False, "later-reader-exists")
    check(spec["accAliasesInput"] is False, "acc-aliases-input")
    check(spec["releaseSeq"] < spec["horizAllocSeq"], "alloc-before-release")
    return True


def evaluate_candidate_instrumented(ctrl_t, cand_t, dims):
    """Same-instrumentation T_ctrl vs T_cand check (AB/BA)."""
    check(ctrl_t["instrumented"] is True and cand_t["instrumented"] is True, "must-match-instrumentation")
    c_info = validate_node_records(ctrl_t["nodeRecords"], dims)
    k_info = validate_node_records(cand_t["nodeRecords"], dims)
    drop_bytes = c_info["maxRequestedBytes"] - k_info["maxRequestedBytes"]
    expected_1f = plane_bytes(dims)
    check(drop_bytes >= expected_1f - 4096, "no-1f-request-drop")
    return {"requestDropMiB": round(drop_bytes / MIB, 2), "expected1FMiB": round(expected_1f / MIB, 2)}


def evaluate_candidate_uninstrumented(pairs_ab, max_tail_regression_pct=5.0):
    """Uninstrumented D_ctrl (A) vs D_cand (B) benefit gate (ABBAABBA, 4 pairs)."""
    check(len(pairs_ab) == 4, "need-4-pairs")
    orders = "".join(p["order"] for p in pairs_ab)
    check(orders == ORDER_AB, "ab-order")
    heap_deltas, pid_deltas, free_deltas, ctrl_exports, cand_exports = [], [], [], [], []
    for p in pairs_ab:
        a, b = p["A"], p["B"]
        check(a["instrumented"] is False and b["instrumented"] is False, "must-be-uninstrumented")
        for sig in ("maskSha", "previewSha", "exportRgbSha", "iccSha", "orientedDims"):
            check(a[sig] == b[sig], f"candidate-parity:{sig}")
        heap_deltas.append(b["heapPeak"] - a["heapPeak"])
        pid_deltas.append(b["peak"] - a["peak"])
        free_deltas.append(b["free"] - a["free"])
        ctrl_exports.append(a["exportMs"])
        cand_exports.append(b["exportMs"])
    # Strict monotonic benefit without order inversion: heap down, PID down, free up across pairs
    heap_better = all(d < 0 for d in heap_deltas)
    pid_better = all(d < 0 for d in pid_deltas)
    free_better = all(d > 0 for d in free_deltas)
    # Tail latency check (max / P95 proxy on n=4)
    tail_pct = 100.0 * (max(cand_exports) - max(ctrl_exports)) / max(ctrl_exports)
    tail_ok = tail_pct <= max_tail_regression_pct
    benefit = heap_better and pid_better and free_better and tail_ok
    return {
        "deviceBenefit": benefit,
        "retainDefault": not benefit,
        "medianHeapDelta": round(statistics.median(heap_deltas), 2),
        "medianPidDelta": round(statistics.median(pid_deltas), 2),
        "medianFreeDelta": round(statistics.median(free_deltas), 2),
        "tailExportDeltaPct": round(tail_pct, 2),
    }


# --- 5. Sync, reuse, execution modes & quality/imaging veto oracle ---
def validate_sync_and_reuse(mode, persistent, refs, queued, action, has_barrier=True,
                            fill_without_barrier=False, device_lost=False):
    check(mode in EXEC_MODES, "exec-mode")
    if fill_without_barrier:
        raise ValueError("missing-transfer-write-barrier")
    if action == "reuse":
        if device_lost or persistent or refs > 0:
            raise ValueError("invalid-reuse")
        if queued and mode == "sync_dispatch":
            raise ValueError("sync-forbids-queued-reuse")
        if queued and not has_barrier:
            raise ValueError("missing-same-batch-barrier")
        return True
    if action == "destroy":
        if refs > 0 or queued:
            raise ValueError("cannot-destroy-live-or-queued")
        return True
    raise ValueError("unknown-action")


def validate_quality_gate(report, require_generalization=False):
    check(set(report["modesTested"]) == EXEC_MODES, "missing-exec-modes")
    check(report["deviceLostRefusalTested"] is True, "missing-device-lost-test")
    check(report["maskMatch"] is True and report["iccMatch"] is True, "mask-or-icc")
    check(report["orientation"] == 1 and report["dimsMatch"] is True and report["printCached"] is False, "export-meta")
    check(report["rgb16MaxLsbDiff"] == 0, "rgb16-lsb-diff")
    num(report["fp32MaxAbs"], 0.0, FP32_MAX_ABS)
    num(report["fp32OutlierFrac"], 0.0, FP32_OUTLIER_FRAC)
    if require_generalization:
        for k in ("grainDeterministic", "halationGlobalOk", "glareOk", "globalMeterOk", "seamBoundaryOk"):
            check(report.get(k) is True, f"generalization:{k}")
    return True


# --- Synthetic Fixtures & Executable Positive/Negative Tests ---
def _node_set(dims, fir_peak=True, reduced_same=False):
    f = plane_bytes(dims)
    coeff = fir_coeff_bytes(dims)
    is_fir = same_sigma(dims) < 3.0
    same_n = 7 if (reduced_same or not is_fir) else (8 if fir_peak else 7)
    specs = [
        ("apply_corr_1", 1, "apply_corr", 7 * f),
        ("r1_same", 1, "same", same_n * f + (coeff if is_fir else 0)),
        ("r1_inter", 1, "inter", 7 * f),
        ("apply_corr_2", 2, "apply_corr", 6 * f),
        ("r2_same", 2, "same", same_n * f + (coeff if is_fir else 0)),
        ("r2_inter", 2, "inter", 7 * f),
        ("apply_corr_3", 2, "apply_corr", 6 * f),
    ]
    top = max(x[3] for x in specs)
    tied = [x[0] for x in specs if x[3] == top]
    out = []
    for idx, (site, rnd, branch, req) in enumerate(specs, 1):
        cap = req + 64 * MIB
        res = cap + 400 * MIB
        out.append({
            "site": site, "frame": 0, "round": rnd, "branch": branch, "component": 0,
            "alloc_seq": idx, "requested": req, "capacity": cap,
            "live": req, "free": 64 * MIB, "pending": 0, "persistent": 264 * MIB,
            "alloc_bytes": res, "resident": res, "batch_serial": 1, "submit_serial": 1,
            "tied_set": tied if req == top else [site],
        })
    return out


def _sample(mode, dims, floor, peak=1523.0, heap=1514.0):
    checks = [[t, floor + 200, 5, 55, True, True, True, 15.0] for t in (500, 6000, 11500, 12000)]
    return {
        "mode": mode, "arm": "A", "envFlag": mode == "T", "printCached": False, "orientation": 1,
        "checks": checks, "preflightFree": floor + 200, "free": floor + 200 - int(peak),
        "peak": peak, "heapPeak": heap, "working": 730.0, "shared": 380.0,
        "gapMs": 170.0, "elapsedSec": 15.0, "vkSubmits": 120, "vkFlushes": 40,
        "maskSha": "m", "previewSha": "p", "exportRgbSha": "e", "iccSha": "i",
        "orientedDims": list(dims),
        "nodeRecords": _node_set(dims) if mode == "T" else [],
    }


def _dt_group(dims=DIMS_12, floor=4096):
    return {
        "arm": "A", "allowBR": False, "parentEnvClean": True, "locksHeld": True,
        "clean": True, "rawAccess": False, "groupElapsedSec": 210.0,
        "samples": [_sample(m, dims, floor) for m in ORDER_DT],
    }


def _quality_report():
    return {
        "modesTested": list(EXEC_MODES),
        "deviceLostRefusalTested": True,
        "maskMatch": True,
        "iccMatch": True,
        "orientation": 1,
        "dimsMatch": True,
        "printCached": False,
        "rgb16MaxLsbDiff": 0,
        "fp32MaxAbs": FP32_MAX_ABS,
        "fp32OutlierFrac": FP32_OUTLIER_FRAC,
        "grainDeterministic": True,
        "halationGlobalOk": True,
        "glareOk": True,
        "globalMeterOk": True,
        "seamBoundaryOk": True,
    }


class DirOracleControls(unittest.TestCase):
    def test_floors_and_sequence(self):
        self.assertEqual(phase12_floor(), 4096)
        self.assertEqual(phase24_floor(1524), 4488)
        self.assertEqual(phase24_floor(2696.01), 4489)
        self.assertEqual(high_tier_floor(1524, 2715), 5496)
        self.assertGreater(high_tier_floor(1524, 2800), 5496)
        self.assertEqual(dng_floor(3500, 140), 5804)
        self.assertEqual(raw_a_floor(3700, 140, DIMS_33, DIMS_33), 5748)
        self.assertRaisesRegex(ValueError, "target-dims-mismatch", raw_a_floor, 3700, 140, DIMS_33, DIMS_24)
        self.assertRaises(ValueError, phase12_floor, 4095)
        self.assertRaises(ValueError, phase24_floor, 1524, 4487)
        self.assertRaises(ValueError, high_tier_floor, 1524, 2715, 5495)
        self.assertTrue(validate_sequence(["phase12_dt", "phase24_dt", "node_attribution"]))
        self.assertRaisesRegex(ValueError, "out-of-order", validate_sequence, ["phase12_dt", "fir_consume_instrumented"])
        self.assertRaisesRegex(ValueError, "br-forbidden", validate_sequence, ["phase12_dt"], allow_br=True)

    def test_dt_perturbation_and_isolation(self):
        g = _dt_group()
        out = validate_dt_group(g, DIMS_12, 4096)
        self.assertEqual(out["pairs"], 4)
        self.assertEqual(out["baselineFrom"], "D-only")
        # Edge overhead pass: +64 heap, +128 PID
        g_edge = _dt_group()
        g_edge["samples"][1]["heapPeak"] += 64.0
        g_edge["samples"][1]["peak"] += 128.0
        self.assertEqual(validate_dt_group(g_edge, DIMS_12, 4096)["maxHeapDiff"], 64.0)
        # Rejections
        mutations = [
            lambda x: x.update(allowBR=True),
            lambda x: x.update(parentEnvClean=False),
            lambda x: x.update(locksHeld=False),
            lambda x: x.update(groupElapsedSec=900.0),
            lambda x: x["samples"].__setitem__(slice(0, 2), [x["samples"][1], x["samples"][0]]),
            lambda x: x["samples"][1].update(vkSubmits=121),
            lambda x: x["samples"][1].update(vkFlushes=41),
            lambda x: x["samples"][1].update(heapPeak=1514.0 + 64.01),
            lambda x: x["samples"][1].update(peak=1523.0 + 128.01),
            lambda x: x["samples"][1].update(exportRgbSha="drift"),
            lambda x: x["samples"][1].update(iccSha="drift"),
            lambda x: x["samples"][1].update(free=1535),
            lambda x: x["samples"][0].update(nodeRecords=_node_set(DIMS_12)),
            lambda x: x["samples"][1].update(preflightFree=4095),
        ]
        for mut in mutations:
            bad = copy.deepcopy(g)
            mut(bad)
            self.assertRaises(ValueError, validate_dt_group, bad, DIMS_12, 4096)

    def test_node_attribution_and_tied_peaks(self):
        # 12 MP FIR: 8F lands on r1_same / r2_same -> allows FIR consume-input candidate
        rec12 = _node_set(DIMS_12)
        stage12 = 8 * plane_bytes(DIMS_12) + fir_coeff_bytes(DIMS_12)
        gate12 = evaluate_attribution_gate(rec12, DIMS_12, stage12)
        self.assertTrue(gate12["allowFirConsume"])
        self.assertEqual(gate12["peakSites"], ["r1_same", "r2_same"])
        # Veto if an unprobed node or external stage is higher
        self.assertFalse(evaluate_attribution_gate(rec12, DIMS_12, stage12 + 1)["allowFirConsume"])
        self.assertFalse(evaluate_attribution_gate(rec12, DIMS_12, stage12, external_max_bytes=stage12 + 1)["allowFirConsume"])
        # Veto if 8F actually occurs at apply_corr_1 instead of same
        rec_wrong = copy.deepcopy(rec12)
        rec_wrong[0]["requested"] = stage12 + 4096
        rec_wrong[0]["capacity"] = rec_wrong[0]["requested"] + 64 * MIB
        rec_wrong[0]["resident"] = rec_wrong[0]["capacity"] + 400 * MIB
        self.assertFalse(evaluate_attribution_gate(rec_wrong, DIMS_12, rec_wrong[0]["requested"])["allowFirConsume"])
        # 33 MP IIR: 5 tied 7F sites -> single-site fix cannot drop frame peak; FIR consume not applicable
        rec33 = _node_set(DIMS_33)
        gate33 = evaluate_attribution_gate(rec33, DIMS_33, 7 * plane_bytes(DIMS_33))
        self.assertFalse(gate33["allowFirConsume"])
        self.assertEqual(gate33["tiedIirCount"], 5)
        self.assertFalse(gate33["singleSiteDropsFramePeak"])
        # 6562/6563 normalized switch control
        sw = evaluate_6562_6563_switch(_node_set(DIMS_6562), _node_set(DIMS_6563))
        self.assertTrue(sw["confirmedSwitch"])
        # Snapshot overflow rejected
        bad_snap = copy.deepcopy(rec12)
        bad_snap[0]["live"] = bad_snap[0]["capacity"] + 1
        self.assertRaisesRegex(ValueError, "live-gt-cap", validate_node_records, bad_snap, DIMS_12)

    def test_fir_consume_candidate_and_benefit_gates(self):
        good_spec = dict(components=1, sigma=2.743, refcountBeforeReset=1, hasLaterReader=False,
                         accAliasesInput=False, releaseSeq=10, horizAllocSeq=11)
        self.assertTrue(validate_fir_consume_preconditions(good_spec))
        for key, val in (("components", 2), ("sigma", 3.0), ("refcountBeforeReset", 2),
                         ("hasLaterReader", True), ("accAliasesInput", True), ("releaseSeq", 11)):
            self.assertRaises(ValueError, validate_fir_consume_preconditions, good_spec | {key: val})

        # Same-instrumentation check (24 MP: 8F -> 7F drops 274.66 MiB)
        ctrl_t = {"instrumented": True, "nodeRecords": _node_set(DIMS_24, reduced_same=False)}
        cand_t = {"instrumented": True, "nodeRecords": _node_set(DIMS_24, reduced_same=True)}
        res_t = evaluate_candidate_instrumented(ctrl_t, cand_t, DIMS_24)
        self.assertEqual(res_t["requestDropMiB"], 274.66)
        self.assertRaises(ValueError, evaluate_candidate_instrumented, ctrl_t, ctrl_t, DIMS_24)
        self.assertRaises(ValueError, evaluate_candidate_instrumented, ctrl_t | {"instrumented": False}, cand_t, DIMS_24)

        # Uninstrumented benefit gate (ABBAABBA)
        def mk_pair(order, heap_b=2450.0, pid_b=2460.0, free_b=2190, exp_b=505.0, inst_b=False, rgb_b="e"):
            a = dict(instrumented=False, heapPeak=2704.0, peak=2712.0, free=1940, exportMs=500.0,
                     maskSha="m", previewSha="p", exportRgbSha="e", iccSha="i", orientedDims=list(DIMS_24))
            b = dict(instrumented=inst_b, heapPeak=heap_b, peak=pid_b, free=free_b, exportMs=exp_b,
                     maskSha="m", previewSha="p", exportRgbSha=rgb_b, iccSha="i", orientedDims=list(DIMS_24))
            return {"order": order, "A": a, "B": b}

        good_pairs = [mk_pair(o) for o in ("AB", "BA", "AB", "BA")]
        ben = evaluate_candidate_uninstrumented(good_pairs)
        self.assertTrue(ben["deviceBenefit"])
        self.assertFalse(ben["retainDefault"])
        # Request dropped, but device heap/PID/free did not improve -> retain default!
        no_dev = [mk_pair(o, heap_b=2704.0, pid_b=2712.0, free_b=1940) for o in ("AB", "BA", "AB", "BA")]
        self.assertTrue(evaluate_candidate_uninstrumented(no_dev)["retainDefault"])
        # Tail latency regression >5% -> retain default!
        slow_tail = [mk_pair(o, exp_b=530.0) for o in ("AB", "BA", "AB", "BA")]
        self.assertTrue(evaluate_candidate_uninstrumented(slow_tail)["retainDefault"])
        # Instrumented candidate smuggled into uninstrumented gate or RGB mismatch -> hard reject
        self.assertRaises(ValueError, evaluate_candidate_uninstrumented, [mk_pair(o, inst_b=True) for o in ("AB", "BA", "AB", "BA")])
        self.assertRaises(ValueError, evaluate_candidate_uninstrumented, [mk_pair(o, rgb_b="diff") for o in ("AB", "BA", "AB", "BA")])

    def test_sync_reuse_modes_and_quality_vetoes(self):
        # Valid batched queued reuse with barrier; sync forbids queued reuse; destroy forbids queued
        self.assertTrue(validate_sync_and_reuse("default_batched", False, 0, True, "reuse", has_barrier=True))
        self.assertTrue(validate_sync_and_reuse("varied_submit_budget", False, 0, True, "reuse", has_barrier=True))
        self.assertTrue(validate_sync_and_reuse("sync_dispatch", False, 0, False, "reuse"))
        self.assertTrue(validate_sync_and_reuse("default_batched", False, 0, False, "destroy"))
        for args in (
            ("sync_dispatch", False, 0, True, "reuse", True, False, False),
            ("default_batched", False, 0, True, "reuse", False, False, False),
            ("default_batched", False, 0, True, "destroy", True, False, False),
            ("default_batched", True, 0, False, "reuse", True, False, False),
            ("default_batched", False, 1, False, "reuse", True, False, False),
            ("default_batched", False, 0, False, "reuse", True, True, False),
            ("default_batched", False, 0, False, "reuse", True, False, True),
        ):
            self.assertRaises(ValueError, validate_sync_and_reuse, *args)

        rep = _quality_report()
        self.assertTrue(validate_quality_gate(rep, require_generalization=True))
        for bad in (
            dict(modesTested=["default_batched", "sync_dispatch"]),
            dict(deviceLostRefusalTested=False),
            dict(maskMatch=False),
            dict(iccMatch=False),
            dict(orientation=6),
            dict(dimsMatch=False),
            dict(printCached=True),
            dict(rgb16MaxLsbDiff=1),
            dict(fp32MaxAbs=3.0001e-5),
            dict(fp32OutlierFrac=1.0001e-5),
            dict(grainDeterministic=False),
            dict(halationGlobalOk=False),
            dict(glareOk=False),
            dict(globalMeterOk=False),
            dict(seamBoundaryOk=False),
        ):
            self.assertRaises(ValueError, validate_quality_gate, rep | bad, require_generalization=True)


if __name__ == "__main__":
    unittest.main()
