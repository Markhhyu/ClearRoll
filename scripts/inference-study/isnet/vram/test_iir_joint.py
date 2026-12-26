"""Pure synthetic tests for iir_joint (no device, I/O or network)."""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import iir_joint as j  # noqa: E402


P = 392896512
MIB = 1 << 20


class IirJointTest(unittest.TestCase):
    def test_target_geometry_source_branches_and_boundary_6562_6563(self):
        geom = j.frame_geometry(7008, 4672)
        self.assertEqual(j.TARGET_P_BYTES, P)
        self.assertEqual(geom["p_bytes"], P)
        self.assertEqual(geom["p_mib"], 374.6953125)
        self.assertEqual(geom["q_bytes"], 92452800)
        self.assertEqual(geom["m_bytes"], 20467200)
        self.assertEqual(geom["bayer_bytes"], 65482752)
        self.assertEqual(geom["same_kernels"], ("IIR",))
        self.assertEqual(geom["inter_kernels"], ("IIR", "IIR", "IIR", "IIR"))
        self.assertAlmostEqual(geom["same_sigma"], 3.203657142857143, places=9)
        self.assertEqual(geom["nonpersistent_peak_planes"], 7)
        self.assertEqual(geom["nonpersistent_peak_bytes"], 7 * P)
        self.assertEqual(geom["persistent_retained_bytes"],
                         P + 92452800 + 20467200)
        self.assertEqual(geom["dir_overlap_bytes"],
                         8 * P + 92452800 + 20467200)
        self.assertEqual(geom["raw_overlap_bytes"],
                         8 * P + 92452800 + 20467200 + 65482752)
        self.assertAlmostEqual(geom["dir_overlap_mib"], 3105.25, places=2)
        self.assertAlmostEqual(geom["raw_overlap_mib"], 3167.70, places=2)

        self.assertEqual(j.kernel_for(j.same_sigma(6562, 4374)), "FIR")
        self.assertEqual(j.kernel_for(j.same_sigma(6563, 4374)), "IIR")
        self.assertEqual(
            j.frame_geometry(6562, 4374)["nonpersistent_peak_planes"], 8)
        self.assertEqual(
            j.frame_geometry(6563, 4374)["nonpersistent_peak_planes"], 7)

    def test_baseline_has_five_co_high_7p_nodes(self):
        base = j.evaluate_lifecycle(transforms=())
        self.assertEqual(base["stage"]["requested_live_peak_planes"], 7)
        self.assertEqual(base["stage"]["live_capacity_peak_planes"], 7)
        self.assertEqual(base["stage"]["pool_total_capacity_peak_planes"], 7)
        self.assertEqual(base["stage"]["co_high_nodes"], list(j.CO_HIGH_NODES))
        self.assertEqual(base["stage"]["requested_drop_bytes"], 0)
        for node in j.CO_HIGH_NODES:
            row = base["nodes"][node]
            self.assertEqual(row["peak_planes"], 7, node)
            self.assertEqual(row["baseline_planes"], 7, node)
            self.assertEqual(row["peak_bytes"], 7 * P, node)
            self.assertEqual(row["local_drop_bytes"], 0, node)
        self.assertEqual(base["model_benefit"]["local_nodes_reduced"], [])
        self.assertEqual(base["model_benefit"]["local_reductions"], [])
        self.assertTrue(
            base["model_benefit"]["local_differences_are_non_simultaneous"])
        self.assertEqual(base["model_benefit"]["stage_peak_drop_bytes"], 0)
        self.assertNotIn("sum_local_drop_bytes", base["model_benefit"])
        self.assertNotIn("sum_local_drop_mib", base["model_benefit"])
        self.assertEqual(base["pool"]["persistent_retained_bytes"],
                         P + 92452800 + 20467200)
        self.assertEqual(base["pool"]["idle_or_pending_excess_planes"], 0)
        self.assertEqual(
            base["nodes"]["mix_same_1"]["dominant"],
            "zero plane + output plane")
        self.assertEqual(
            base["nodes"]["mix_inter_1"]["dominant"],
            "intermediate component old accumulator + forward/result plane")

    def test_minimal_candidate_two_lifecycle_moves_and_falsifiers(self):
        cand = j.minimal_candidate()
        self.assertEqual(cand["name"], "M1_joint_lifecycle_rawtot0_cmy")
        self.assertEqual([item["id"] for item in cand["transforms"]],
                         [j.EARLY_TOT0, j.EARLY_CMY])
        self.assertIn("P2024", cand["transforms"][0]["requires"])
        self.assertIn("P2084", cand["transforms"][1]["source"])
        self.assertEqual(cand["predicted_local_peak_planes"], {
            "apply_corr1": 6,
            "mix_same_1": 7,
            "mix_inter_1": 7,
            "mix_same_2": 6,
            "mix_inter_2": 6,
        })
        self.assertEqual(cand["predicted_stage_request_peak_planes"], 7)
        self.assertEqual(cand["predicted_stage_live_capacity_peak_planes"], 7)
        self.assertEqual(cand["predicted_pool_total_peak_planes"], 7)
        self.assertEqual(cand["predicted_stage_request_drop_bytes"], 0)
        self.assertEqual(cand["predicted_local_drop_mib"]["apply_corr1"],
                         374.6953125)
        self.assertEqual(cand["predicted_local_drop_mib"]["mix_same_2"],
                         374.6953125)
        self.assertEqual(cand["predicted_local_drop_mib"]["mix_inter_2"],
                         374.6953125)
        ev = cand["evaluation"]
        self.assertEqual(ev["stage"]["co_high_nodes"],
                         ["mix_same_1", "mix_inter_1"])
        self.assertEqual(ev["model_benefit"]["local_nodes_reduced"],
                         ["apply_corr1", "mix_same_2", "mix_inter_2"])
        benefit = ev["model_benefit"]
        self.assertEqual([row["node"] for row in benefit["local_reductions"]],
                         ["apply_corr1", "mix_same_2", "mix_inter_2"])
        for row in benefit["local_reductions"]:
            self.assertEqual(row["baseline_planes"], 7)
            self.assertEqual(row["candidate_planes"], 6)
            self.assertEqual(row["drop_bytes"], P)
            self.assertEqual(row["drop_mib"], 374.6953125)
        self.assertTrue(benefit["local_differences_are_non_simultaneous"])
        self.assertEqual(benefit["stage_peak_drop_bytes"], 0)
        self.assertNotIn("sum_local_drop_bytes", benefit)
        self.assertNotIn("sum_local_drop_mib", benefit)
        self.assertNotIn("sum_local_drop", json.dumps(cand))
        self.assertFalse(cand["device_claim"])
        self.assertFalse(cand["admission_changed"])
        self.assertFalse(cand["product_changed"])
        self.assertEqual(len(cand["falsifiers"]), 9)
        self.assertTrue(any("mix_same_1" in f and "mix_inter_1" in f
                            for f in cand["falsifiers"]))
        self.assertTrue(any("P2084" in f for f in cand["falsifiers"]))
        self.assertTrue(any("alias" in f for f in cand["falsifiers"]))
        self.assertTrue(any("V2062" in f and "queued" in f
                            for f in cand["falsifiers"]))
        self.assertTrue(any("through round-1 7P" in f and "8P" in f
                            for f in cand["falsifiers"]))
        self.assertTrue(any("alias held through round-1 peak" in f and "8P" in f
                            for f in cand["falsifiers"]))
        self.assertTrue(cand["normal_path_assumptions"])

    def test_kernel_assisted_bound_still_has_mix_inter1_floor(self):
        bound = j.kernel_assisted_bound()
        self.assertTrue(bound["non_minimal"])
        self.assertEqual(bound["predicted_local_peak_planes"], {
            "apply_corr1": 6,
            "mix_same_1": 5,
            "mix_inter_1": 7,
            "mix_same_2": 4,
            "mix_inter_2": 6,
        })
        self.assertEqual(bound["predicted_stage_request_peak_planes"], 7)
        self.assertEqual(bound["predicted_stage_request_drop_bytes"], 0)
        self.assertTrue(any("signed-zero" in text
                            for text in bound["requirements"]))
        self.assertTrue(any("refs==1" in text for text in bound["requirements"]))
        self.assertEqual(
            bound["evaluation"]["stage"]["co_high_nodes"], ["mix_inter_1"])

    def test_mix_inter1_base_dependency_and_two_plane_floor(self):
        floor = j.mix_inter1_floor()
        self.assertEqual(floor["base_live_planes"], 5)
        self.assertEqual(len(floor["base_live"]), 5)
        self.assertIn("cmy/d_in", floor["base_live"])
        self.assertIn("P2084", floor["base_live"]["cmy/d_in"])
        self.assertIn("P2081", floor["base_live"]["d1_flat"])
        self.assertIn("P2071", floor["base_live"]["diff_same_0"])
        self.assertEqual(floor["components"], 4)
        self.assertEqual(floor["first_component_min_extra"], 1)
        self.assertEqual(floor["intermediate_component_min_extra"], 2)
        self.assertEqual(floor["last_component_min_extra"], 1)
        self.assertEqual(floor["predicted_node_peak_planes"], 7)
        self.assertFalse(floor["can_lifecycle_or_transient_alias_reduce_below_7"])
        self.assertEqual(len(floor["to_break_requires"]), 3)
        self.assertIn("spk_iir_df_acc.comp", floor["why_intermediate_needs_two"])

    def test_alias_sync_and_pool_reuse_constraints(self):
        cases = j.early_release_cases()
        batch = cases["last_ref_reusable_batch"]
        self.assertEqual(batch["requested_delta_bytes"], -P)
        self.assertEqual(batch["live_capacity_delta_bytes"], -P)
        self.assertEqual(batch["pool_total_peak_delta_bytes"], -P)
        self.assertEqual(batch["requested_delta_planes"], -1)
        self.assertTrue(batch["reusable_for_next_request"])
        self.assertEqual(batch["block_state"], "reusable_zero_ref")
        self.assertTrue(batch["sync_finish_clears_queued"])
        self.assertFalse(batch["queued_alone_blocks_reuse"])
        self.assertTrue(batch["persistent_blocking_is_conditional"])

        blocked = cases["last_ref_nonreusable_queued_sync"]
        self.assertEqual(blocked["requested_delta_bytes"], -P)
        self.assertEqual(blocked["live_capacity_delta_bytes"], -P)
        self.assertEqual(blocked["pool_total_peak_delta_bytes"], 0)
        self.assertFalse(blocked["reusable_for_next_request"])
        self.assertEqual(blocked["block_state"], "pending_nonreusable_sync")

        sync_done = cases["last_ref_reusable_sync_finished"]
        self.assertTrue(sync_done["reusable_for_next_request"])
        self.assertEqual(sync_done["pool_total_peak_delta_bytes"], -P)

        bad_fit = cases["last_ref_nonreusable_nonfit"]
        self.assertEqual(bad_fit["requested_delta_bytes"], -P)
        self.assertEqual(bad_fit["pool_total_peak_delta_bytes"], 0)
        self.assertEqual(bad_fit["block_state"], "blocked_nonfitting")

        alias = cases["alias_retained"]
        self.assertEqual(alias["requested_delta_bytes"], 0)
        self.assertEqual(alias["live_capacity_delta_bytes"], 0)
        self.assertEqual(alias["pool_total_peak_delta_bytes"], 0)
        self.assertFalse(alias["reusable_for_next_request"])
        self.assertEqual(alias["block_state"], "alias_live_refs_remaining")

        self.assertTrue(j.pool_reuse_eligible(
            refs=0, queued=True, sync_dispatch=False, persistent=False, fits=True))
        self.assertFalse(j.pool_reuse_eligible(
            refs=0, queued=True, sync_dispatch=True, persistent=False, fits=True))
        self.assertTrue(j.pool_reuse_eligible(
            refs=0, queued=False, sync_dispatch=True, persistent=False, fits=True))
        self.assertFalse(j.pool_reuse_eligible(
            refs=1, queued=False, sync_dispatch=False, persistent=False, fits=True))
        self.assertFalse(j.pool_reuse_eligible(
            refs=0, queued=False, sync_dispatch=False, persistent=True, fits=True))
        self.assertFalse(j.pool_reuse_eligible(
            refs=0, queued=False, sync_dispatch=False, persistent=False, fits=False))
        self.assertTrue(j.capacity_fits(P, P))
        self.assertTrue(j.capacity_fits(P + 64 * MIB, P))
        self.assertFalse(j.capacity_fits(2 * P + 1, P))

        alias_tot0 = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY), alias_tot0=True)
        self.assertEqual(alias_tot0["nodes"]["apply_corr1"]["peak_planes"], 7)
        self.assertEqual(alias_tot0["nodes"]["mix_same_2"]["peak_planes"], 6)
        self.assertEqual(alias_tot0["nodes"]["mix_inter_2"]["peak_planes"], 6)
        alias_cmy = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY), alias_cmy=True)
        self.assertEqual(alias_cmy["nodes"]["apply_corr1"]["peak_planes"], 6)
        self.assertEqual(alias_cmy["nodes"]["mix_same_2"]["peak_planes"], 7)
        self.assertEqual(alias_cmy["nodes"]["mix_inter_2"]["peak_planes"], 7)
        nonreuse = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY), tot0_nonreusable=True)
        self.assertEqual(nonreuse["nodes"]["apply_corr1"]["peak_planes"], 6)
        self.assertEqual(
            nonreuse["nodes"]["apply_corr1"]["pool_total_planes_at_node"], 7)
        self.assertEqual(
            nonreuse["stage"]["pool_total_capacity_peak_planes"], 7)

        duration = j.release_duration_cases()
        brief = duration["brief_nonreusable"]
        persistent = duration["persistent_nonreusable_round1"]
        alias_local = duration["alias_released_before_round1"]
        alias_persistent = duration["alias_persistent_round1"]
        self.assertEqual(brief["apply_corr1_peak_planes"], 6)
        self.assertEqual(brief["apply_corr1_pool_total_planes"], 7)
        self.assertEqual(brief["mix_same_1_peak_planes"], 7)
        self.assertEqual(brief["mix_inter_1_peak_planes"], 7)
        self.assertEqual(brief["mix_same_2_peak_planes"], 6)
        self.assertEqual(brief["mix_inter_2_peak_planes"], 6)
        self.assertEqual(brief["stage_request_peak_planes"], 7)
        self.assertEqual(brief["stage_pool_total_peak_planes"], 7)
        self.assertEqual(
            brief["condition_note"]["tot0_zero_ref_duration"],
            "brief_nonreusable_at_release")

        self.assertEqual(persistent["apply_corr1_peak_planes"], 6)
        self.assertEqual(persistent["apply_corr1_pool_total_planes"], 7)
        self.assertEqual(persistent["mix_same_1_peak_planes"], 7)
        self.assertEqual(persistent["mix_inter_1_peak_planes"], 7)
        self.assertEqual(persistent["mix_same_2_peak_planes"], 6)
        self.assertEqual(persistent["mix_inter_2_peak_planes"], 6)
        self.assertEqual(persistent["stage_request_peak_planes"], 7)
        self.assertEqual(persistent["stage_pool_total_peak_planes"], 8)
        self.assertEqual(
            persistent["condition_note"]["tot0_zero_ref_duration"],
            "through_round1_peak")

        self.assertEqual(alias_local["apply_corr1_peak_planes"], 7)
        self.assertEqual(alias_local["mix_same_1_peak_planes"], 7)
        self.assertEqual(alias_local["mix_inter_1_peak_planes"], 7)
        self.assertEqual(alias_local["mix_same_2_peak_planes"], 6)
        self.assertEqual(alias_local["mix_inter_2_peak_planes"], 6)
        self.assertEqual(alias_local["stage_request_peak_planes"], 7)
        self.assertEqual(alias_local["stage_pool_total_peak_planes"], 7)
        self.assertEqual(
            alias_local["condition_note"]["alias_tot0_release_point"],
            "after_apply_corr1_before_round1_peak")

        self.assertEqual(alias_persistent["apply_corr1_peak_planes"], 7)
        self.assertEqual(alias_persistent["mix_same_1_peak_planes"], 8)
        self.assertEqual(alias_persistent["mix_inter_1_peak_planes"], 8)
        self.assertEqual(alias_persistent["mix_same_2_peak_planes"], 6)
        self.assertEqual(alias_persistent["mix_inter_2_peak_planes"], 6)
        self.assertEqual(alias_persistent["stage_request_peak_planes"], 8)
        self.assertEqual(alias_persistent["stage_pool_total_peak_planes"], 8)
        self.assertEqual(
            alias_persistent["condition_note"]["alias_tot0_release_point"],
            "through_round1_peak")
        for case in (brief, persistent, alias_local, alias_persistent):
            self.assertTrue(
                case["condition_note"]["default_batch_queued_reusable"])
            self.assertTrue(
                case["condition_note"]["sync_finish_clears_queued"])
            self.assertTrue(
                case["condition_note"]["persistent_blocking_is_conditional"])

        with self.assertRaises(ValueError):
            j.evaluate_lifecycle(transforms=("unknown",))
        with self.assertRaises(ValueError):
            j.evaluate_lifecycle(
                transforms=(j.EARLY_TOT0,), tot0_nonreusable_round1=True)
        with self.assertRaises(ValueError):
            j.evaluate_lifecycle(
                transforms=(j.EARLY_TOT0,), alias_tot0_round1=True)
        with self.assertRaises(ValueError):
            j.evaluate_lifecycle(
                transforms=(j.EARLY_TOT0,), alias_tot0=True,
                tot0_nonreusable=True)
        with self.assertRaises(ValueError):
            j.early_release_accounting(alias_refs=-1)
        with self.assertRaises(ValueError):
            j.pool_reuse_eligible(
                refs=True, queued=False, sync_dispatch=False,
                persistent=False, fits=True)
        with self.assertRaises(ValueError):
            j.capacity_fits(-1, P)

    def test_transient_reuse_cannot_lower_live_stage_peak(self):
        tr = j.transient_reuse_assessment()
        self.assertTrue(tr["all_five_nodes_have_overlapping_live_buffers"])
        self.assertEqual(tr["apply_corr1_live_planes"], 7)
        self.assertEqual(tr["mixture_first_component_live_planes"], 7)
        self.assertEqual(tr["mixture_intermediate_component_live_planes"], 7)
        self.assertFalse(tr["can_lower_model_stage_peak"])
        self.assertGreaterEqual(len(tr["why_not"]), 4)
        self.assertTrue(tr["constraints"]["refs_zero_required"])
        self.assertIn("current engine VkBuffer/VMA",
                      tr["constraints"]["scope"])
        self.assertTrue(
            tr["constraints"]["persistent_blocking_is_conditional"])
        self.assertTrue(any("not a general claim" in text
                            for text in tr["why_not"]))
        self.assertTrue(any("arithmetically dead" in text
                            for text in tr["why_not"]))
        self.assertFalse(any("every live plane is needed" in text
                             for text in tr["why_not"]))
        self.assertTrue(any("not every live plane" in text
                            for text in tr["why_not"]))
        self.assertTrue(any("dead-held" in text for text in tr["why_not"]))
        self.assertIn("dead-held", tr["apply_corr1_peak_composition"])
        self.assertIn("concurrently required", tr["mixture_peak_composition"])
        self.assertIn("VkBuffer", tr["api_surface"])
        self.assertIn("2038-2079", tr["pool_already_reuses_whole_blocks"])
        self.assertFalse(tr["device_claim"])

    def test_tiling_rejected_by_current_executor_and_quality_gates(self):
        ta = j.tiling_assessment(256)
        self.assertEqual(ta["strip_rows_example"], 256)
        self.assertAlmostEqual(ta["height_ratio"], 256 / 4672.0, places=12)
        self.assertFalse(ta["current_executor"]["film_couplers_band_able"])
        self.assertEqual(ta["current_executor"]["resolution"], "swept")
        self.assertTrue(ta["current_executor"]["carried"])
        self.assertIn("blur.cpp:204-211", ta["current_executor"]["why"])
        self.assertEqual(ta["memory"]["base_full_planes_at_mix_inter_1"], 5)
        self.assertEqual(ta["memory"]["full_forward_or_result_plane_floor"], 1)
        self.assertEqual(ta["memory"]["old_accumulator_floor"], 1)
        self.assertGreater(
            ta["memory"]["hypothetical_scratch_only_saving_mib_at_example"], 0)
        self.assertIn("NOT achievable",
                      ta["memory"]["hypothetical_saving_note"])
        self.assertGreaterEqual(len(ta["quality_vetoes"]), 4)
        self.assertIn("not_minimal", ta["verdict"])
        self.assertFalse(ta["device_claim"])
        for bad in (0, -1, 4673, True):
            with self.assertRaises(ValueError):
                j.tiling_assessment(bad)

    def test_historical_budget_phase12_staged_and_target_envelope(self):
        budget = j.historical_budget()
        target = budget["target_geometry"]
        self.assertEqual(target["p_bytes"], P)
        self.assertEqual(target["raw_overlap_bytes"],
                         8 * P + 92452800 + 20467200 + 65482752)
        self.assertEqual(budget["staged"]["12MP"]["heap_peak_mib"],
                         1514.2011108398438)
        self.assertEqual(budget["staged"]["24MP"]["pid_peak_mib"],
                         2712.5859375)
        self.assertEqual(budget["staged"]["12MP"]["nonpersistent_peak_planes"], 8)
        self.assertEqual(budget["staged"]["24MP"]["nonpersistent_peak_planes"], 8)
        self.assertAlmostEqual(
            budget["staged"]["12MP"]["heap_minus_dir_overlap_mib"],
            157.05, places=1)
        self.assertAlmostEqual(
            budget["staged"]["24MP"]["heap_minus_dir_overlap_mib"],
            124.48, places=1)

        scenario = budget["target_scenario_mib"]
        self.assertAlmostEqual(scenario["raw_overlap"], 3167.70, places=2)
        self.assertAlmostEqual(scenario["heap_range"][0], 3292.18, places=1)
        self.assertAlmostEqual(scenario["heap_range"][1], 3324.75, places=1)
        self.assertAlmostEqual(scenario["pid_range"][0], 3300.67, places=1)
        self.assertAlmostEqual(scenario["pid_range"][1], 3333.44, places=1)

        film = budget["phase12"]["film"]
        self.assertEqual(film["requested_live_peak_bytes"], 1152000144)
        self.assertEqual(film["live_capacity_peak_bytes"], 1152017408)
        self.assertEqual(film["resident_peak_bytes"], 1507935520)
        self.assertEqual(film["begin_persistent_bytes"], 276302464)
        self.assertEqual(film["residual_bytes"], 79615648)
        self.assertTrue(film["requested_equals_8p_plus_144"])
        self.assertEqual(film["requested_minus_8p_bytes"], 144)
        self.assertEqual(film["live_capacity_minus_8p_bytes"], 17408)
        self.assertEqual(film["live_capacity_minus_requested_bytes"], 17264)
        pr = budget["phase12"]["print"]
        self.assertTrue(pr["requested_equals_3p_plus_72"])
        self.assertEqual(pr["requested_minus_3p_bytes"], 72)
        self.assertEqual(pr["live_capacity_minus_3p_bytes"], 17408)
        self.assertEqual(pr["live_capacity_minus_requested_bytes"], 17336)
        self.assertEqual(pr["residual_bytes"], 655617936)
        out = budget["phase12"]["output-export"]
        self.assertEqual(out["requested_live_peak_bytes"], 288184332)
        self.assertEqual(out["live_capacity_peak_bytes"], 297442304)
        self.assertEqual(out["resident_peak_bytes"], 931937808)
        self.assertEqual(out["payload_bytes"], 72000000)
        self.assertEqual(out["residual_bytes"], 70190772)
        self.assertTrue(out["requested_equals_2p_plus_cmax_stats"])
        self.assertEqual(out["requested_minus_2p_bytes"], 184332)
        self.assertEqual(out["live_capacity_minus_requested_bytes"], 9257972)
        self.assertTrue(out["payload_equals_6wh"])
        self.assertEqual(budget["phase12"]["after"], {
            "total_bytes": 184843336,
            "live_bytes": 0,
            "idle_bytes": 184843336,
            "pending_bytes": 0,
            "persistent_bytes": 564304732,
            "sum_check": True,
        })
        evidence = budget["evidence"]
        self.assertEqual(evidence["target_state"], "unadmitted")
        self.assertEqual(evidence["phase12_state"], "passed")
        self.assertEqual(evidence["phase24_state"], "stopped")
        self.assertEqual(evidence["target_floor_mib"], 5496)
        self.assertEqual(evidence["target_points"], 108)
        self.assertEqual(evidence["target_min_free_mib"], 4271)
        self.assertEqual(evidence["target_max_free_mib"], 4722)
        self.assertTrue(budget["admission"]["free_below_floor"])
        self.assertTrue(budget["admission"]["unchanged_by_this_model"])

    def test_liveness_is_not_arithmetic_dependency_and_vma_scope(self):
        live = j.liveness_vs_dependency()
        self.assertIn("not mathematical shader readers", live["rule"])
        raw = live["raw_tot_0"]
        self.assertIn("P2013-2022", raw["arithmetic_last_use"])
        self.assertIn("P2056", raw["baseline_original"]["handle_last_use"])
        self.assertTrue(raw["baseline_original"]["dead_held_after_subtract"])
        self.assertEqual(
            raw["baseline_original"]["requested_live_at_curve_peak_planes"], 7)
        self.assertFalse(
            raw["early_release_last_reference"]["dead_held_after_subtract"])
        self.assertIn("early",
                      raw["early_release_last_reference"]["handle_last_use"])
        self.assertEqual(
            raw["early_release_last_reference"][
                "requested_live_at_curve_peak_planes"], 6)
        self.assertIn("alias refs>0",
                      raw["early_release_alias_retained"]["held_by"])
        self.assertEqual(
            raw["early_release_alias_retained"][
                "requested_live_at_curve_peak_planes"], 7)
        self.assertTrue(raw["counts_requested_live_while_held"])
        self.assertIn("not a shader read", raw["m1_meaning"])
        self.assertIn("release point", live["alias"]["meaning"])
        self.assertIn("not a general claim", live["vulkan_alias_scope"])
        base = j.evaluate_lifecycle(transforms=())
        liveness = base["nodes"]["apply_corr1"]["arithmetic_vs_liveness"]
        self.assertTrue(liveness["arithmetically_dead_after_subtract"])
        self.assertTrue(liveness["dead_held_after_subtract"])
        self.assertTrue(liveness["dead_held_through_curve_peak"])
        self.assertEqual(liveness["requested_live_at_curve_peak_planes"], 7)
        self.assertIn("local handle", liveness["held_by"])
        self.assertTrue(liveness["live_requested_counts_refs_not_math_readers"])
        self.assertIn("P2056", liveness["raw_tot_0_handle_last_use"])
        self.assertIn("P2116",
                      base["conditions"]["alias_cmy_release_point"])
        self.assertIn("after round-2 peak",
                      base["conditions"]["alias_cmy_release_point"])

        early = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY))
        early_live = early["nodes"]["apply_corr1"]["arithmetic_vs_liveness"]
        self.assertTrue(early_live["arithmetically_dead_after_subtract"])
        self.assertFalse(early_live["dead_held_after_subtract"])
        self.assertFalse(early_live["dead_held_through_curve_peak"])
        self.assertEqual(
            early_live["requested_live_at_curve_peak_planes"], 6)
        self.assertIn("early release", early_live["raw_tot_0_handle_last_use"])
        self.assertIn("P2084", early["conditions"]["alias_cmy_release_point"])
        self.assertIn("before round-2 peak",
                      early["conditions"]["alias_cmy_release_point"])

        early_alias = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY), alias_tot0=True)
        alias_live = early_alias["nodes"]["apply_corr1"][
            "arithmetic_vs_liveness"]
        self.assertTrue(alias_live["dead_held_after_subtract"])
        self.assertTrue(alias_live["dead_held_through_curve_peak"])
        self.assertEqual(
            alias_live["requested_live_at_curve_peak_planes"], 7)
        self.assertEqual(alias_live["held_by"], "alias refs>0")
        self.assertIn("alias", alias_live["raw_tot_0_handle_last_use"])

        nonreuse = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY), tot0_nonreusable=True)
        nonreuse_live = nonreuse["nodes"]["apply_corr1"][
            "arithmetic_vs_liveness"]
        self.assertFalse(nonreuse_live["dead_held_after_subtract"])
        self.assertTrue(
            nonreuse_live["zero_ref_nonreusable_block_remains_pool_total"])
        self.assertEqual(
            nonreuse_live["requested_live_at_curve_peak_planes"], 6)

        cmy_alias = j.evaluate_lifecycle(
            transforms=(j.EARLY_TOT0, j.EARLY_CMY), alias_cmy=True)
        self.assertIn("through_round2_peak",
                      cmy_alias["conditions"]["alias_cmy_release_point"])
        self.assertIn("alias kept",
                      cmy_alias["conditions"]["alias_cmy_release_point"])
        self.assertIn("raw_tot_0 is not among them",
                      j.mix_inter1_floor()["liveness_note"])
        self.assertTrue(any(
            "not a general claim" in text
            for text in j.transient_reuse_assessment()["why_not"]))

    def test_full_assessment_is_json_and_separates_model_from_device(self):
        result = j.analyze()
        encoded = json.dumps(result, allow_nan=False)
        self.assertIn("minimal_candidate", encoded)
        self.assertIn("release_duration_cases", result)
        self.assertIn("liveness_vs_dependency", result)
        self.assertNotIn("sum_local_drop", encoded)
        self.assertEqual(result["scope"], {
            "baseline": "e8e238a",
            "offline_only": True,
            "device_verified": False,
            "admission_changed": False,
            "product_changed": False,
            "generated_evidence": "synthetic model + repository de-identified "
                                  "numbers only",
        })
        self.assertEqual(
            result["minimal_candidate"]["predicted_local_peak_planes"], {
                "apply_corr1": 6, "mix_same_1": 7, "mix_inter_1": 7,
                "mix_same_2": 6, "mix_inter_2": 6})
        self.assertEqual(
            result["model_vs_device"]["model"][
                "minimal_candidate_stage_request_peak_planes"], 7)
        self.assertEqual(
            result["model_vs_device"]["model"][
                "minimal_candidate_stage_request_drop_bytes"], 0)
        self.assertFalse(result["model_vs_device"]["device"]["claimed"])
        self.assertFalse(result["model_vs_device"]["device"]["measured"])
        self.assertTrue(result["model_vs_device"]["admission_unchanged"])
        self.assertFalse(result["model_vs_device"]["product_change"])
        self.assertGreaterEqual(len(result["unverified"]), 4)
        refs = result["source_refs"]
        self.assertIn("pipeline.cpp:2052-2056", refs["dir_lifecycle"])
        self.assertIn("blur.cpp:204-211", refs["blur_demand"])
        self.assertIn("vulkan_gpu.cpp:2038-2079", refs["pool"])
        self.assertIn("spk_iir_df_acc.comp", refs["iir_shaders"])


if __name__ == "__main__":
    unittest.main()
