"""Pure in-memory tests for the DIR-07 IIR / budget model."""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import iir07  # noqa: E402

MIB = 1 << 20


class Iir07Test(unittest.TestCase):
    def test_target_7008x4672_all_iir_sizes_and_scenarios(self):
        s = iir07.summary(7008, 4672)
        p = 12 * 7008 * 4672
        q = 12 * 3400 * 2266
        m = 12 * 1600 * 1066
        bayer = 2 * 7008 * 4672
        packed = 6 * 7008 * 4672
        self.assertEqual(p, 392896512)
        self.assertEqual(q, 92452800)
        self.assertEqual(m, 20467200)
        self.assertEqual(bayer, 65482752)
        self.assertEqual(packed, 196448256)
        self.assertEqual(s["p_mib"], p / MIB)
        self.assertEqual(s["q_dims"], (3400, 2266))
        self.assertEqual(s["m_dims"], (1600, 1066))
        self.assertEqual(s["same_kernels"], ("IIR",))
        self.assertEqual(s["inter_kernels"], ("IIR",) * 4)
        self.assertAlmostEqual(s["same_sigma"], 16 * 7008 / 35000, places=12)
        self.assertTrue(all(x >= 3.0 for x in s["inter_sigmas"]))
        self.assertEqual(s["nonpersistent_peak_planes"], 7)
        self.assertEqual(s["nonpersistent_peak_bytes"], 7 * p)
        self.assertEqual(s["dir_overlap_bytes"], 8 * p + q + m)
        self.assertEqual(s["raw_overlap_bytes"], 8 * p + q + m + bayer)
        self.assertEqual(
            s["view_pair_request_mib"], (5 * p + q + m) / MIB
        )
        self.assertEqual(
            s["pack_request_mib"], (4 * p + q + m + packed) / MIB
        )

    def test_boundary_6562_fir_to_6563_iir_and_double_truncation(self):
        a = iir07.summary(6562, 4374)
        b = iir07.summary(6563, 4374)
        self.assertEqual(a["same_kernels"], ("FIR",))
        self.assertEqual(b["same_kernels"], ("IIR",))
        self.assertEqual(a["inter_kernels"], ("IIR",) * 4)
        self.assertEqual(b["inter_kernels"], ("IIR",) * 4)
        self.assertLess(a["same_sigma"], 3.0)
        self.assertGreaterEqual(b["same_sigma"], 3.0)
        self.assertEqual(a["same_sigma"], 16 * 6562 / 35000)
        self.assertEqual(b["same_sigma"], 16 * 6563 / 35000)
        # engine.cpp:636-638 multiplies double(width)*scale then truncates;
        # at 6562/6563 IEEE double lands one pixel below the 3400 target.
        self.assertEqual(a["q_dims"], (3399, 2266))
        self.assertEqual(b["q_dims"], (3399, 2265))
        pa = 12 * 6562 * 4374
        pb = 12 * 6563 * 4374
        self.assertEqual(a["p_bytes"], pa)
        self.assertEqual(b["p_bytes"], pb)
        self.assertEqual(a["nonpersistent_peak_planes"], 8)
        self.assertEqual(b["nonpersistent_peak_planes"], 7)
        self.assertEqual(a["nonpersistent_peak_bytes"], 8 * pa)
        self.assertEqual(b["nonpersistent_peak_bytes"], 7 * pb)
        self.assertGreater(8 * pa, 7 * pb)
        self.assertEqual(a["dir_overlap_bytes"], 9 * pa + a["q_bytes"] + a["m_bytes"])
        self.assertEqual(b["dir_overlap_bytes"], 8 * pb + b["q_bytes"] + b["m_bytes"])
        ta = iir07.trace_dir(6562, 4374)
        tb = iir07.trace_dir(6563, 4374)
        self.assertEqual(ta["request_peak_planes"], 8)
        self.assertEqual(tb["request_peak_planes"], 7)
        self.assertEqual(
            set(ta["co_high_nodes"]), {"mix_same_1", "mix_same_2"}
        )
        self.assertEqual(
            set(tb["co_high_nodes"]),
            {"apply_corr1", "mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2"},
        )
        self.assertEqual(
            iir07.tot0_effect(6562, 4374)["early_stage_peak_planes"], 8
        )
        self.assertEqual(
            iir07.tot0_effect(6563, 4374)["early_stage_peak_planes"], 7
        )

    def test_12mp_24mp_fir_and_preview_tier_mixed_branch(self):
        for dims in ((4000, 3000), (6000, 4000)):
            s = iir07.summary(*dims)
            p = 12 * dims[0] * dims[1]
            self.assertEqual(s["same_kernels"], ("FIR",))
            self.assertEqual(s["inter_kernels"], ("IIR",) * 4)
            self.assertEqual(s["nonpersistent_peak_planes"], 8)
            self.assertEqual(s["nonpersistent_peak_bytes"], 8 * p)
            self.assertEqual(s["nonpersistent_peak_mib"], 8 * p / MIB)
            self.assertEqual(s["dir_overlap_bytes"], 9 * p + s["q_bytes"] + s["m_bytes"])
        prev = iir07.preview_summary(7008, 4672)
        self.assertEqual(prev["same_kernel"], "FIR")
        self.assertEqual(prev["inter_kernels"], ("FIR", "IIR", "IIR", "IIR"))
        self.assertEqual(prev["nonpersistent_peak_planes"], 8)
        self.assertEqual(prev["q_dims"], (3400, 2266))
        q = 12 * 3400 * 2266
        p = 12 * 7008 * 4672
        m = 12 * 1600 * 1066
        self.assertEqual(prev["nonpersistent_peak_bytes"], 8 * q)
        self.assertEqual(prev["preview_request_including_saved_q_mib"], (p + 9 * q + m) / MIB)
        self.assertEqual(prev["raw_preview_request_mib"], (p + 9 * q + m + 2 * 7008 * 4672) / MIB)
        tp = iir07.trace_dir(3400, 2266)
        self.assertEqual(tp["request_peak_planes"], 8)
        self.assertEqual(
            set(tp["co_high_nodes"]),
            {"mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2"},
        )
        self.assertEqual(tp["inter_kernels"], ["FIR", "IIR", "IIR", "IIR"])

    def test_iir_trace_readers_writers_last_use_and_releases(self):
        t = iir07.trace_dir(7008, 4672)
        self.assertEqual(t["request_peak_planes"], 7)
        self.assertEqual(t["live_capacity_peak_planes"], 7)
        self.assertEqual(t["node_peak_planes"]["apply_corr1"], 7)
        self.assertEqual(t["node_peak_planes"]["apply_corr2"], 6)
        self.assertEqual(t["node_peak_planes"]["apply_corr3"], 6)
        self.assertEqual(t["pool_total_capacity_peak_planes"], 7)
        self.assertEqual(
            set(t["co_high_nodes"]),
            {"apply_corr1", "mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2"},
        )
        expected_last = {
            "raw_tot_0": ("apply_corr1", "subtract"),
            "raw_same_0": ("mix_same_1", "iir_h"),
            "raw_inter_0": ("mix_inter_1", "iir_h"),
            "d1_flat": ("lincomb_edge_delta", "lincomb"),
            "corr_1": ("apply_corr2", "subtract"),
            "raw_same_1": ("mix_same_2", "iir_h"),
            "raw_inter_1": ("mix_inter_2", "iir_h"),
            "corr_2": ("apply_corr3", "subtract"),
            "d1": ("lincomb_out", "lincomb"),
            "cmy": ("lincomb_d_eff", "lincomb"),
            "log_raw": ("apply_corr3", "subtract"),
            "d_eff": ("eval_raw_inter_2", "eval_raw"),
        }
        for plane, (node, op) in expected_last.items():
            self.assertEqual(t["last_use"][plane]["node"], node, plane)
            self.assertEqual(t["last_use"][plane]["op"], op, plane)
        # The last read of raw_tot_0 is receiver_sub/lincomb; baseline reset is
        # only at caller line P2056 after apply_corr returns.
        rel = {r["plane"]: r for r in t["releases"]}
        self.assertEqual(rel["raw_tot_0"]["line"], "P2056")
        self.assertEqual(rel["raw_same_0"]["line"], "P2064")
        self.assertEqual(rel["raw_inter_0"]["line"], "P2070")
        self.assertEqual(rel["raw_same_1"]["line"], "P2098")
        self.assertEqual(rel["raw_inter_1"]["line"], "P2104")
        self.assertEqual(rel["d1_flat"]["line"], "P2082")
        self.assertEqual(rel["cmy"]["line"], "P2116")
        self.assertEqual(rel["log_raw"]["line"], "P2117")

        apply1 = [e for e in t["events"] if e["node"] == "apply_corr1"]
        self.assertEqual([e["op"] for e in apply1], ["subtract", "curve"])
        self.assertEqual(apply1[0]["reads"], ["log_raw", "raw_tot_0"])
        self.assertEqual(apply1[0]["math_reads"], ["log_raw", "raw_tot_0"])
        self.assertEqual(apply1[0]["reads_kind"], "conservative_bound_reads")
        self.assertEqual(apply1[0]["requested_live_planes"], 6)
        self.assertEqual(apply1[0]["live_capacity_planes"], 6)
        self.assertEqual(apply1[0]["writes"], ["log_raw_0"])
        self.assertEqual(apply1[1]["reads"], ["log_raw_0"])
        self.assertEqual(apply1[1]["math_reads"], ["log_raw_0"])
        self.assertEqual(apply1[1]["writes"], ["d1_flat"])
        self.assertEqual([e["live_count"] for e in apply1], [6, 7])
        self.assertEqual(t["apply_corr1_request_planes"], 7)
        self.assertEqual(t["apply_corr1_live_capacity_planes"], 7)
        self.assertEqual(t["apply_corr1_pool_total_planes"], 7)
        self.assertEqual(t["last_use_basis"], "conservative_bound_reads")
        self.assertEqual(t["math_last_use"]["raw_same_0"]["op"], "iir_h")

        mix_same = [e for e in t["events"] if e["node"] == "mix_same_1"]
        self.assertEqual([e["op"] for e in mix_same], ["iir_h", "iir_v"])
        for event in mix_same:
            self.assertIn("zero", event["live"])
            self.assertIn("raw_same_0", event["live"])
        self.assertEqual(mix_same[0]["writes"], ["diff_same_0"])
        self.assertEqual(mix_same[0]["math_reads"], ["raw_same_0"])
        self.assertEqual(mix_same[1]["reads"], ["diff_same_0", "zero"])
        self.assertEqual(mix_same[1]["math_reads"], ["diff_same_0", "zero"])
        self.assertEqual(mix_same[1]["writes"], ["diff_same_0"])
        inter_h = [e for e in t["events"]
                   if e["node"] == "mix_inter_1" and e["op"] == "iir_h"]
        self.assertEqual(len(inter_h), 4)
        self.assertEqual(inter_h[0]["math_reads"], ["raw_inter_0"])
        for event in inter_h[1:]:
            self.assertEqual(event["math_reads"], ["raw_inter_0"])
            self.assertEqual(len(event["reads"]), 2)  # src + bound dummy acc
        self.assertEqual(
            sum(1 for b in t["barriers"] if b == "B327"), 10
        )  # 1 + 4 + 1 + 4 components
        self.assertEqual(sum(1 for b in t["barriers"] if b == "P2024"), 3)

        # FIR first-axis vertical binds zero as dummy acc but only src is a
        # mathematical read; horizontal applies acc + weight*conv.
        fir_trace = iir07.trace_dir(6562, 4374)
        fir_events = [e for e in fir_trace["events"]
                      if e["node"] == "mix_same_1"]
        self.assertEqual([e["op"] for e in fir_events], ["fir_v", "fir_h"])
        self.assertEqual(fir_events[0]["reads"], ["raw_same_0", "zero"])
        self.assertEqual(fir_events[0]["math_reads"], ["raw_same_0"])
        self.assertEqual(fir_events[1]["reads"], ["v_tmp", "zero"])
        self.assertEqual(fir_events[1]["math_reads"], ["v_tmp", "zero"])
        self.assertEqual(fir_trace["last_use"]["raw_same_0"]["op"], "fir_v")
        self.assertEqual(fir_trace["math_last_use"]["raw_same_0"]["op"], "fir_v")

    def test_tot0_three_cases_separate_request_live_and_pool_total(self):
        base = iir07.trace_dir(7008, 4672)
        reusable = iir07.trace_dir(
            7008, 4672, release_tot0_early=True, tot0_mode="last_reusable")
        blocked = iir07.trace_dir(
            7008, 4672, release_tot0_early=True, tot0_mode="last_blocked")
        alias = iir07.trace_dir(
            7008, 4672, release_tot0_early=True, tot0_mode="alias_retained")
        self.assertEqual(base["request_peak_planes"], 7)
        self.assertEqual(reusable["request_peak_planes"], 7)
        for trace in (base, reusable, blocked, alias):
            self.assertEqual(trace["live_capacity_peak_planes"], 7)
            self.assertEqual(trace["pool_total_capacity_peak_planes"], 7)
        self.assertEqual(
            (base["apply_corr1_request_planes"],
             base["apply_corr1_live_capacity_planes"],
             base["apply_corr1_pool_total_planes"]), (7, 7, 7))
        self.assertEqual(
            (reusable["apply_corr1_request_planes"],
             reusable["apply_corr1_live_capacity_planes"],
             reusable["apply_corr1_pool_total_planes"]), (6, 6, 6))
        self.assertEqual(
            (blocked["apply_corr1_request_planes"],
             blocked["apply_corr1_live_capacity_planes"],
             blocked["apply_corr1_pool_total_planes"]), (6, 6, 7))
        self.assertEqual(
            (alias["apply_corr1_request_planes"],
             alias["apply_corr1_live_capacity_planes"],
             alias["apply_corr1_pool_total_planes"]), (7, 7, 7))
        early = reusable
        self.assertEqual(early["request_peak_planes"], 7)
        self.assertEqual(early["node_peak_planes"]["apply_corr1"], 6)
        self.assertEqual(
            set(early["co_high_nodes"]),
            {"mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2"},
        )
        self.assertEqual(
            set(alias["co_high_nodes"]),
            {"apply_corr1", "mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2"},
        )
        self.assertEqual(
            [(e["node"], e["op"]) for e in early["events"]],
            [(e["node"], e["op"]) for e in base["events"]],
        )
        self.assertEqual(early["barriers"], base["barriers"])
        self.assertEqual(blocked["barriers"], base["barriers"])
        self.assertEqual(alias["barriers"], base["barriers"])
        # Local event counters distinguish alias (refs>0 kept live) from
        # refs==0 non-reusable (live drops, pool total does not).
        self.assertEqual(
            [(e["op"], e["requested_live_planes"], e["live_capacity_planes"],
              e["pool_total_capacity_planes"])
             for e in alias["events"] if e["node"] == "apply_corr1"],
            [("subtract", 6, 6, 6), ("curve", 7, 7, 7)],
        )
        self.assertEqual(
            [(e["op"], e["requested_live_planes"], e["live_capacity_planes"],
              e["pool_total_capacity_planes"])
             for e in blocked["events"] if e["node"] == "apply_corr1"],
            [("subtract", 6, 6, 6), ("curve", 6, 6, 7)],
        )
        rel = [r for r in early["releases"] if r["plane"] == "raw_tot_0"]
        self.assertEqual(len(rel), 1)
        self.assertIn("moved early", rel[0]["line"])
        self.assertIn("reusable", rel[0]["line"])
        blocked_rel = [r for r in blocked["releases"]
                       if r["plane"] == "raw_tot_0"]
        self.assertEqual(len(blocked_rel), 1)
        self.assertIn("non-reusable", blocked_rel[0]["line"])
        self.assertEqual(len(blocked["retirements"]), 1)
        self.assertEqual(reusable["retirements"], [])
        self.assertTrue(any(r["plane"] == "raw_tot_0_alias"
                            for r in alias["releases"]))
        early_apply1 = [e for e in early["events"] if e["node"] == "apply_corr1"]
        self.assertEqual([e["op"] for e in early_apply1], ["subtract", "curve"])
        self.assertEqual([e["live_count"] for e in early_apply1], [6, 6])
        self.assertEqual(early["last_use"]["raw_tot_0"], base["last_use"]["raw_tot_0"])
        eff = iir07.tot0_effect(7008, 4672)
        self.assertEqual(eff["single_variable_request_drop_bytes"], 392896512)
        self.assertEqual(eff["live_capacity_drop_bytes"], 392896512)
        self.assertEqual(eff["pool_total_drop_bytes"], 392896512)
        self.assertEqual(eff["nonreusable_request_drop_bytes"], 392896512)
        self.assertEqual(eff["nonreusable_pool_total_drop_bytes"], 0)
        self.assertEqual(eff["alias_request_drop_bytes"], 0)
        self.assertEqual(eff["alias_pool_total_drop_bytes"], 0)
        self.assertEqual(eff["stage_request_drop_bytes"], 0)
        self.assertTrue(eff["events_equal"])
        self.assertTrue(eff["barriers_equal"])
        self.assertEqual(eff["early_apply_corr1_planes"], 6)
        self.assertEqual(
            eff["cases"]["last_reusable"]["apply_corr1_live_capacity_planes"], 6)
        self.assertEqual(
            eff["cases"]["last_blocked"]["apply_corr1_pool_total_planes"], 7)
        self.assertEqual(
            eff["cases"]["alias_retained"]["apply_corr1_request_planes"], 7)
        self.assertTrue(eff["queued_default_batch_reusable"])
        self.assertFalse(eff["queued_sync_dispatch_reusable"])
        self.assertFalse(eff["alias_refs_positive_reusable"])

    def test_pool_reuse_and_reclamation_rules(self):
        p = 392896512
        self.assertTrue(iir07.pool_reuse_eligible(
            refs=0, queued=True, sync_dispatch=False, persistent=False, fits=True))
        self.assertFalse(iir07.pool_reuse_eligible(
            refs=0, queued=True, sync_dispatch=True, persistent=False, fits=True))
        self.assertTrue(iir07.pool_reuse_eligible(
            refs=0, queued=False, sync_dispatch=True, persistent=False, fits=True))
        self.assertFalse(iir07.pool_reuse_eligible(
            refs=1, queued=False, sync_dispatch=False, persistent=False, fits=True))
        self.assertFalse(iir07.pool_reuse_eligible(
            refs=0, queued=False, sync_dispatch=False, persistent=True, fits=True))
        self.assertFalse(iir07.pool_reuse_eligible(
            refs=0, queued=False, sync_dispatch=False, persistent=False, fits=False))
        self.assertTrue(iir07.capacity_fits(p, p))
        self.assertTrue(iir07.capacity_fits(p, p // 2))
        self.assertFalse(iir07.capacity_fits(2 * p + 1, p))
        self.assertFalse(iir07.prune_eligible(p, p))
        self.assertTrue(iir07.prune_eligible(p, 100 * MIB, refs=0, queued=False))
        self.assertFalse(iir07.prune_eligible(p, 100 * MIB, refs=0, queued=True))
        self.assertFalse(iir07.prune_eligible(
            p, MIB // 2, refs=0, queued=False))
        self.assertFalse(iir07.prune_eligible(
            p, 100 * MIB, refs=0, queued=False, persistent=True))
        self.assertEqual(iir07.incompatible_trim_floor(144000000), 64 * MIB)
        self.assertEqual(iir07.incompatible_trim_floor(288000000), 4 * MIB)
        self.assertEqual(iir07.incompatible_trim_floor(p), 4 * MIB)
        self.assertFalse(iir07.phase_trim_keep(10 * MIB, p, 0)["runs"])
        keep0 = iir07.phase_trim_keep(p, p, 0)
        self.assertTrue(keep0["runs"])
        self.assertEqual(keep0["idle_budget"], 64 * MIB)
        self.assertEqual(keep0["keep_bytes"], p + 64 * MIB)
        keep_p = iir07.phase_trim_keep(p, p, p)
        self.assertEqual(keep_p["idle_budget"], p)
        self.assertEqual(keep_p["keep_bytes"], 2 * p)
        self.assertTrue(iir07.trim_pool_zero_clears_staging(0))
        self.assertFalse(iir07.trim_pool_zero_clears_staging(1))
        reclaim = iir07.reclaim_summary(p, p)
        self.assertFalse(reclaim["in_node_trim"])
        self.assertTrue(reclaim["heap_peak_historical"])
        self.assertFalse(reclaim["staging_cleared_phase_keep"])
        self.assertTrue(reclaim["staging_cleared_keep_zero"])

    def test_historical_budget_separates_categories_without_double_count(self):
        hist = iir07.historical_budget()
        b12 = hist["scenarios"]["12MP"]
        b24 = hist["scenarios"]["24MP"]
        p12 = 144000000
        p24 = 288000000
        q12 = 104040000
        m12 = 23040000
        q24 = 92452800
        m24 = 20467200
        self.assertEqual(b12["dir_nonpersistent_mib"], 8 * p12 / MIB)
        self.assertEqual(b12["dir_overlap_mib"], (9 * p12 + q12 + m12) / MIB)
        self.assertEqual(b24["dir_nonpersistent_mib"], 8 * p24 / MIB)
        self.assertEqual(b24["dir_overlap_mib"], (9 * p24 + q24 + m24) / MIB)
        self.assertAlmostEqual(b12["heap_peak_mib"], 1514.2011108398438, places=9)
        self.assertAlmostEqual(b12["pid_peak_mib"], 1522.89453125, places=9)
        self.assertAlmostEqual(
            b12["heap_minus_dir_overlap_mib"], 157.0462646484375, places=9)
        self.assertAlmostEqual(b12["pid_minus_heap_mib"], 8.69342041015625, places=9)
        self.assertAlmostEqual(b24["heap_peak_mib"], 2704.0936889648438, places=9)
        self.assertAlmostEqual(b24["pid_peak_mib"], 2712.5859375, places=9)
        self.assertAlmostEqual(
            b24["heap_minus_dir_overlap_mib"], 124.48095703125, places=9)
        self.assertAlmostEqual(b24["pid_minus_heap_mib"], 8.49224853515625, places=9)
        self.assertEqual(b12["card_free_drop_mib"], 1524)
        self.assertEqual(b24["card_free_drop_mib"], 2715)
        self.assertEqual(b12["shared_mib"], 379.65625)
        self.assertEqual(b24["working_set_mib"], 716.23828125)

        tr = hist["phase12_trace"]
        film = tr["film"]
        self.assertEqual(film["requested_live_over_8p_bytes"], 144)
        self.assertEqual(film["live_capacity_over_8p_bytes"], 17408)
        self.assertEqual(
            film["resident_minus_live_capacity_minus_persistent_begin_bytes"],
            79615648,
        )
        self.assertEqual(film["requested_live_peak_mib"], 1152000144 / MIB)
        self.assertEqual(film["live_capacity_peak_mib"], 1152017408 / MIB)
        self.assertEqual(film["end_persistent_mib"], 276302464 / MIB)
        self.assertEqual(film["estimate_additional_live_mib"], 720000000 / MIB)
        self.assertEqual(tr["print"]["requested_live_over_3p_bytes"], 72)
        self.assertEqual(tr["print"]["live_capacity_over_3p_bytes"], 17408)
        self.assertEqual(
            tr["print"]["resident_minus_live_capacity_minus_persistent_begin_bytes"],
            655617936,
        )
        out = tr["output-export"]
        self.assertEqual(out["requested_live_peak_bytes"], 288184332)
        self.assertEqual(out["cmax_bytes"], 46080 * 4)
        self.assertEqual(out["stats_bytes"], 12)
        self.assertEqual(out["cmax_stats_bytes"], 184332)
        self.assertEqual(out["expected_2p_plus_cmax_stats_bytes"],
                         2 * p12 + 184332)
        self.assertEqual(out["requested_live_minus_2p_bytes"], 184332)
        self.assertEqual(
            out["request_at_capacity_peak_bytes"],
            2 * p12 + 46080 * 4 + 12,
        )
        self.assertTrue(out["requested_live_equals_2p_plus_cmax_stats"])
        self.assertEqual(out["payload_bytes"], 72000000)
        self.assertEqual(out["payload_mib"], 72000000 / MIB)
        self.assertTrue(out["payload_equals_align4_6wh"])
        self.assertEqual(
            out["resident_minus_live_capacity_minus_persistent_begin_bytes"],
            70190772,
        )
        after = tr["after"]
        self.assertTrue(after["sum_check"])
        self.assertEqual(after["pool_total_mib"], 184843336 / MIB)
        self.assertEqual(after["pool_pending_mib"], 0)
        self.assertEqual(after["persistent_mib"], 564304732 / MIB)
        self.assertTrue(after["not_a_peak"])

        tgt = hist["target_scenario"]
        self.assertFalse(tgt["measured"])
        self.assertEqual(tgt["dir_raw_overlap_mib"], (8 * 392896512 + 92452800 + 20467200 + 65482752) / MIB)
        self.assertEqual(tgt["historical_residual_range_mib"], [124.48095703125, 157.0462646484375])
        self.assertAlmostEqual(
            tgt["heap_peak_scenario_mib"][0],
            tgt["dir_raw_overlap_mib"] + 124.48095703125, places=9)
        self.assertAlmostEqual(
            tgt["heap_peak_scenario_mib"][1],
            tgt["dir_raw_overlap_mib"] + 157.0462646484375, places=9)
        self.assertEqual(hist["evidence_status"]["target"]["state"], "unadmitted")
        self.assertEqual(hist["evidence_status"]["target"]["floor"], 5496)
        self.assertEqual(hist["evidence_status"]["target"]["min_free"], 4271)
        self.assertEqual(hist["evidence_status"]["target"]["max_free"], 4722)
        self.assertEqual(hist["evidence_status"]["phase12"]["state"], "passed")
        self.assertEqual(hist["evidence_status"]["phase24"]["state"], "stopped")
        self.assertEqual(set(hist["categories_definition"]) - {
            "request", "live_capacity", "persistent", "free_idle", "pending",
            "pool_total", "heap", "extra_overhead",
        }, set())

    def test_hypothesis_and_fallbacks_are_explicit(self):
        h = iir07.hypothesis()
        self.assertEqual(h["name"], "H_tot0_early_release")
        self.assertIn("raw_tot_0", h["single_variable"])
        self.assertIn("P2056", h["single_variable"])
        p = h["predicted"]
        self.assertEqual(p["apply_corr1_last_ref_reusable"], {
            "request_planes": 6, "live_capacity_planes": 6,
            "pool_total_capacity_planes": 6})
        self.assertEqual(p["apply_corr1_last_ref_nonreusable"], {
            "request_planes": 6, "live_capacity_planes": 6,
            "pool_total_capacity_planes": 7})
        self.assertEqual(p["apply_corr1_alias_retained"], {
            "request_planes": 7, "live_capacity_planes": 7,
            "pool_total_capacity_planes": 7})
        self.assertEqual(p["apply_corr1_drop_mib"], 392896512 / MIB)
        self.assertEqual(p["film_stage_request_peak_planes"], 7)
        self.assertEqual(p["film_stage_live_capacity_peak_planes"], 7)
        self.assertEqual(p["film_stage_peak_mib"], 7 * 392896512 / MIB)
        self.assertEqual(p["film_stage_request_drop_bytes"], 0)
        self.assertTrue(p["default_batch_queued_reusable"])
        self.assertTrue(p["events_and_barriers_unchanged"])
        self.assertGreaterEqual(len(h["falsifiers"]), 6)
        self.assertTrue(any("7008x4672" in f for f in h["falsifiers"]))
        self.assertTrue(any("alias retained" in f for f in h["falsifiers"]))
        self.assertTrue(any("queued alone" in f for f in h["falsifiers"]))
        self.assertTrue(any("non-reusable" in f for f in h["falsifiers"]))
        self.assertTrue(any("P2056" in c for c in h["cost"]))
        self.assertTrue(any("2056" in f for f in h["fallback"]))
        self.assertTrue(any("2056" in f or "fallback" in f.lower() for f in h["fallback"]))

    def test_cli_prints_concise_model_without_files(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            iir07.main()
        text = buf.getvalue()
        lines = [line for line in text.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 8)
        self.assertLessEqual(len(lines), 24)
        self.assertIn("6562x4374", text)
        self.assertIn("6563x4374", text)
        self.assertIn("target scenario (unmeasured)", text)
        self.assertIn("H_tot0", text)
        self.assertIn("last_ref_reusable=6/6/6", text)
        self.assertIn("last_ref_nonreusable=6/6/7", text)
        self.assertIn("alias_retained=7/7/7", text)
        self.assertIn("cmax+stats=184332B check=True", text)
        self.assertNotIn("True MiB", text)


if __name__ == "__main__":
    unittest.main()
