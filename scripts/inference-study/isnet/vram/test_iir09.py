"""Pure synthetic tests for the DIR-09 IIR fusion/layout/budget model."""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import iir09  # noqa: E402


P = 392896512


class Iir09Test(unittest.TestCase):
    def test_geometry_first_round_branches_layout_and_admission(self):
        g = iir09.target_geometry()
        self.assertEqual(g["dims"], (7008, 4672))
        self.assertEqual(g["p_bytes"], P)
        self.assertEqual(g["p_mib"], 374.6953125)
        self.assertEqual(g["q_bytes"], 92452800)
        self.assertEqual(g["m_bytes"], 20467200)
        self.assertEqual(g["bayer_bytes"], 65482752)
        self.assertAlmostEqual(g["same_sigma"], 3.203657142857143, places=9)
        self.assertEqual(g["same_kernel"], "IIR")
        self.assertEqual(g["inter_kernels"], ("IIR", "IIR", "IIR", "IIR"))
        self.assertEqual(g["first_round_nodes"],
                         ["mix_same_1", "mix_inter_1"])
        self.assertEqual(g["baseline_first_round_peak_planes"],
                         {"mix_same_1": 7, "mix_inter_1": 7})
        self.assertEqual(g["baseline_all_five_peak_planes"], 7)
        self.assertEqual(g["seven_p_bytes"], 7 * P)
        self.assertEqual(g["seven_p_mib"], 7 * 374.6953125)
        self.assertEqual(g["persistent_retained_bytes"],
                         P + 92452800 + 20467200)
        self.assertEqual(g["dir_overlap_bytes"],
                         8 * P + 92452800 + 20467200)
        self.assertEqual(g["raw_overlap_bytes"],
                         8 * P + 92452800 + 20467200 + 65482752)
        self.assertAlmostEqual(g["dir_overlap_mib"], 3105.25, places=2)
        self.assertAlmostEqual(g["raw_overlap_mib"], 3167.70, places=2)
        row = g["row_layout"]
        self.assertEqual(row["row_bytes"], 84096)
        self.assertEqual(row["row_mod_128"], 0)
        self.assertEqual(row["row_mod_256"], 128)
        self.assertEqual(row["pad_to_256_adds_per_plane_bytes"], 598016)
        self.assertEqual(row["pad_to_256_adds_per_plane_mib"], 0.5703125)
        self.assertIn("not a candidate", row["note"])
        admission = g["admission"]
        self.assertEqual(admission["floor_mib"], 5496)
        self.assertEqual(admission["target_state"], "unadmitted")
        self.assertTrue(admission["free_below_floor"])
        self.assertTrue(admission["unchanged"])

    def test_mixture_planes_zero_free_inplace_and_inter_floor(self):
        mp = iir09.mixture_plane_assessment()
        same = mp["first_round_nodes"]["mix_same_1"]
        inter = mp["first_round_nodes"]["mix_inter_1"]
        self.assertEqual(same["baseline_peak_planes"], 7)
        self.assertEqual(same["base_live_planes"], 5)
        self.assertEqual(same["local_floor_planes"], 5)
        variants = same["variants"]
        self.assertEqual(
            (variants["baseline"]["peak_planes"],
             variants["baseline"]["extra_planes"],
             variants["baseline"]["axis_interface_lower_bound_planes"],
             variants["baseline"]["logical_shader_traffic_planes"]),
            (7, 2, 5, 9))
        self.assertEqual(
            (variants["zero_free_first"]["peak_planes"],
             variants["zero_free_first"]["extra_planes"],
             variants["zero_free_first"]["axis_interface_lower_bound_planes"],
             variants["zero_free_first"]["logical_shader_traffic_planes"]),
            (6, 1, 4, 8))
        self.assertEqual(
            (variants["inplace_input_only"]["peak_planes"],
             variants["inplace_input_only"]["extra_planes"],
             variants["inplace_input_only"]["axis_interface_lower_bound_planes"],
             variants["inplace_input_only"]["logical_shader_traffic_planes"]),
            (6, 1, 5, 9))
        self.assertEqual(
            (variants["zero_free_plus_inplace_input"]["peak_planes"],
             variants["zero_free_plus_inplace_input"]["extra_planes"],
             variants["zero_free_plus_inplace_input"][
                 "axis_interface_lower_bound_planes"],
             variants["zero_free_plus_inplace_input"][
                 "logical_shader_traffic_planes"]),
            (5, 0, 4, 8))
        self.assertIn("signed-zero", variants["zero_free_first"]["requires"])
        self.assertIn("last reference",
                      variants["zero_free_plus_inplace_input"]["requires"])
        self.assertEqual(inter["baseline_peak_planes"], 7)
        self.assertEqual(inter["floor_planes_with_current_layout"], 7)
        self.assertEqual(inter["components"], 4)
        self.assertEqual(inter["first_component_min_extra"], 1)
        self.assertEqual(inter["intermediate_component_min_extra"], 2)
        self.assertEqual(inter["last_component_min_extra"], 1)
        self.assertFalse(inter["intermediate_plane_elimination"])
        self.assertIn("old accumulator", inter["why_intermediate_needs_two"])
        self.assertEqual(inter["axis_interface_traffic_baseline_planes"], 20)
        self.assertEqual(
            inter["axis_interface_traffic_zero_free_first_planes"], 19)
        self.assertEqual(inter["logical_shader_traffic_baseline_planes"], 36)
        self.assertEqual(
            inter["logical_shader_traffic_zero_free_first_planes"], 35)
        strong = mp["strongest_local_variant"]
        self.assertEqual(strong["mix_same_1_planes"], 5)
        self.assertEqual(strong["mix_inter_1_planes"], 7)
        self.assertEqual(strong["first_round_stage_peak_planes"], 7)
        self.assertEqual(strong["co_high_remaining"], ["mix_inter_1"])
        self.assertTrue(strong["local_differences_are_non_simultaneous"])

    def test_bandwidth_component_and_mixture_traffic(self):
        base = iir09.component_traffic_planes(0, 1)
        zero = iir09.component_traffic_planes(
            0, 1, zero_free_first=True)
        later = iir09.component_traffic_planes(1, 4)
        later_inplace = iir09.component_traffic_planes(
            1, 4, input_inplace=True)
        self.assertEqual(
            (base["horizontal_read_planes"], base["horizontal_write_planes"],
             base["vertical_read_planes"], base["vertical_write_planes"]),
            (2, 2, 3, 2))
        self.assertEqual((base["logical_shader_read_planes"],
                          base["logical_shader_write_planes"],
                          base["logical_shader_total_planes"]), (5, 4, 9))
        self.assertEqual(base["logical_shader_total_planes"],
                         base["horizontal_read_planes"]
                         + base["horizontal_write_planes"]
                         + base["vertical_read_planes"]
                         + base["vertical_write_planes"])
        self.assertEqual((base["axis_interface_read_planes"],
                          base["axis_interface_write_planes"],
                          base["axis_interface_lower_bound_planes"]),
                         (3, 2, 5))
        self.assertEqual(base["forward_sweep_writeback_planes"], 2)
        self.assertEqual(base["backward_reread_planes"], 2)
        self.assertEqual(base["omitted_by_axis_interface_planes"], 4)
        self.assertEqual(base["logical_shader_total_planes"],
                         base["axis_interface_lower_bound_planes"] + 4)
        self.assertEqual(base["accumulator_read_planes"], 1)
        self.assertEqual(base["zero_allocation_planes"], 1)
        self.assertTrue(base["zero_fill_not_in_logical_traffic"])
        self.assertTrue(base["logical_shader_access_only"])
        self.assertTrue(base["not_dram_measurement"])
        self.assertIn("x0/xn", base["endpoint_seed_reads_note"])
        self.assertIn("not a full plane",
                      base["endpoint_seed_reads_note"])
        self.assertEqual(
            (zero["horizontal_read_planes"], zero["horizontal_write_planes"],
             zero["vertical_read_planes"], zero["vertical_write_planes"]),
            (2, 2, 2, 2))
        self.assertEqual((zero["logical_shader_read_planes"],
                          zero["logical_shader_write_planes"],
                          zero["logical_shader_total_planes"]), (4, 4, 8))
        self.assertEqual(zero["axis_interface_lower_bound_planes"], 4)
        self.assertEqual(zero["logical_shader_total_planes"],
                         zero["axis_interface_lower_bound_planes"] + 4)
        self.assertEqual(zero["omitted_by_axis_interface_planes"], 4)
        self.assertEqual(zero["accumulator_read_planes"], 0)
        self.assertEqual(zero["zero_allocation_planes"], 0)
        self.assertEqual(later["logical_shader_total_planes"], 9)
        self.assertEqual(later["axis_interface_lower_bound_planes"], 5)
        self.assertEqual(later["zero_allocation_planes"], 0)
        self.assertEqual(later_inplace["logical_shader_total_planes"], 9)
        self.assertEqual(later_inplace["axis_interface_lower_bound_planes"], 5)

        same_base = iir09.mixture_traffic(1)
        same_zero = iir09.mixture_traffic(1, zero_free_first=True)
        same_both = iir09.mixture_traffic(
            1, zero_free_first=True, consume_same_inplace=True)
        self.assertEqual(same_base["logical_shader_total_planes"], 9)
        self.assertEqual(same_base["axis_interface_lower_bound_planes"], 5)
        self.assertEqual(same_base["zero_allocation_planes"], 1)
        self.assertEqual(same_zero["logical_shader_total_planes"], 8)
        self.assertEqual(same_zero["axis_interface_lower_bound_planes"], 4)
        self.assertEqual(same_both["logical_shader_total_planes"], 8)
        self.assertEqual(same_both["axis_interface_lower_bound_planes"], 4)
        inter_base = iir09.mixture_traffic(4)
        inter_zero = iir09.mixture_traffic(4, zero_free_first=True)
        inter_both = iir09.mixture_traffic(
            4, zero_free_first=True, consume_last_inplace=True)
        self.assertEqual([row["logical_shader_total_planes"]
                          for row in inter_base["components_detail"]],
                         [9, 9, 9, 9])
        self.assertEqual([row["logical_shader_total_planes"]
                          for row in inter_zero["components_detail"]],
                         [8, 9, 9, 9])
        self.assertEqual(inter_base["logical_shader_total_planes"], 36)
        self.assertEqual(inter_base["axis_interface_lower_bound_planes"], 20)
        self.assertEqual(inter_zero["logical_shader_total_planes"], 35)
        self.assertEqual(inter_zero["axis_interface_lower_bound_planes"], 19)
        self.assertEqual(inter_both["logical_shader_total_planes"], 35)
        self.assertEqual(inter_both["axis_interface_lower_bound_planes"], 19)
        self.assertEqual(inter_base["zero_allocation_planes"], 1)

        bw = iir09.bandwidth_budget()
        pair = bw["first_round_pair"]
        self.assertEqual(pair["baseline_total_planes"], 45)
        self.assertEqual(pair["zero_free_both_total_planes"], 43)
        self.assertEqual(pair["logical_shader_traffic_difference_planes"], 2)
        self.assertEqual(pair["logical_shader_traffic_difference_bytes"], 2 * P)
        self.assertEqual(pair["logical_shader_traffic_difference_mib"],
                         2 * P / (1 << 20))
        self.assertEqual(
            pair["axis_interface_lower_bound_baseline_planes"], 25)
        self.assertEqual(
            pair["axis_interface_lower_bound_zero_free_both_planes"], 23)
        self.assertEqual(
            pair["axis_interface_lower_bound_difference_planes"], 2)
        self.assertEqual(
            pair["omitted_by_axis_interface_per_component_planes"], 4)
        self.assertIn("25P->23P", bw["axis_interface_lower_bound_note"])
        self.assertIn("45P->43P", bw["logical_shader_access_note"])
        self.assertIn("x0/xn", bw["endpoint_seed_reads_note"])
        self.assertTrue(bw["logical_shader_access_only"])
        self.assertTrue(bw["not_dram_measurement"])
        self.assertTrue(bw["allocation_zero_fill_not_included"])
        self.assertIn("forward writeback", pair["note"])
        self.assertIn("not a peak or device claim", pair["note"])
        for args in (
            (-1, 1), (1, 1), (0, 0), (0, 2, {"zero_free_first": 1}),
        ):
            with self.assertRaises(ValueError):
                iir09.component_traffic_planes(*args[:2],
                                               **(args[2] if len(args) > 2 else {}))
        with self.assertRaises(ValueError):
            iir09.mixture_traffic(0)

    def test_stage_peak_budget_no_local_gain_summation(self):
        stage = iir09.stage_peak_budget()
        self.assertEqual(stage["target"]["baseline_first_round_peak_planes"], 7)
        self.assertEqual(stage["target"]["baseline_first_round_peak_mib"],
                         7 * 374.6953125)
        self.assertEqual(stage["target"]["baseline_co_high_nodes"],
                         ["mix_same_1", "mix_inter_1"])
        variants = {item["name"]: item for item in stage["variants"]}
        self.assertEqual(variants["zero_free_first"]["stage_peak_planes"], 7)
        self.assertEqual(
            variants["zero_free_plus_inplace_same"]["mix_same_1_planes"], 5)
        self.assertEqual(
            variants["zero_free_plus_inplace_same"]["mix_inter_1_planes"], 7)
        for item in stage["variants"]:
            self.assertEqual(item["stage_peak_planes"], 7)
            self.assertEqual(item["stage_drop_bytes"], 0)
            self.assertEqual(item["co_high_remaining"], ["mix_inter_1"])
        self.assertEqual(stage["strongest_variant_stage_peak_planes"], 7)
        self.assertEqual(
            stage["strongest_variant_stage_difference_bytes"], 0)
        self.assertTrue(stage["local_differences_are_non_simultaneous"])
        local = stage["local_node_differences"]
        self.assertEqual(local["mix_same_1"]["difference_planes"], 2)
        self.assertEqual(local["mix_same_1"]["difference_bytes"], 2 * P)
        self.assertEqual(local["mix_same_1"]["difference_mib"],
                         2 * 374.6953125)
        self.assertEqual(local["mix_inter_1"]["difference_planes"], 0)
        self.assertIn("not summed", local["note"])
        budget = stage["budget"]
        self.assertEqual(budget["seven_p_bytes"], 7 * P)
        self.assertEqual(budget["seven_p_mib"], 7 * 374.6953125)
        self.assertEqual(budget["persistent_retained_bytes"],
                         P + 92452800 + 20467200)
        self.assertEqual(budget["dir_overlap_bytes"],
                         8 * P + 92452800 + 20467200)
        self.assertEqual(budget["raw_overlap_bytes"],
                         8 * P + 92452800 + 20467200 + 65482752)
        self.assertEqual(budget["admission_floor_mib"], 5496)
        self.assertTrue(budget["admission_unchanged"])
        self.assertTrue(budget["target_unadmitted"])
        self.assertTrue(budget["local_benefits_must_not_be_added_to_budget"])
        self.assertIn("not subtracted", budget["note"])
        mvd = stage["model_vs_device"]
        self.assertEqual(mvd["model_stage_peak_planes"], 7)
        self.assertEqual(mvd["model_stage_difference_bytes"], 0)
        self.assertFalse(mvd["device_claimed"])
        self.assertFalse(mvd["device_measured"])
        self.assertNotIn("sum_local", json.dumps(stage))

    def test_fusion_layout_axes_workgroups_and_no_2d_fusion(self):
        fl = iir09.fusion_layout_assessment()
        axes = fl["axes"]
        self.assertIn("horizontal first, then vertical", axes["order"])
        self.assertIn("spk_iir_h_tiled", axes["horizontal"])
        self.assertIn("spk_iir_df_acc", axes["vertical"])
        self.assertIn("width*3 = 21024", axes["vertical"])
        layout = fl["layout"]
        self.assertIn("interleaved", layout["storage"])
        self.assertIn("not planar", layout["storage"])
        self.assertIn("y*width*3 + x*3 + c", layout["storage"])
        self.assertEqual(layout["row_bytes"], 84096)
        self.assertEqual(layout["row_mod_128"], 0)
        self.assertEqual(layout["row_mod_256"], 128)
        self.assertEqual(layout["horizontal_workgroup_rows"], 32)
        self.assertEqual(layout["horizontal_workgroups"], 146)
        self.assertEqual(layout["horizontal_chunks_16px"], 438)
        self.assertEqual(layout["horizontal_threads"], 18688)
        self.assertEqual(layout["vertical_invocations"], 21024)
        self.assertEqual(layout["shared_tile_bytes"], 6272)
        self.assertIn("598016", layout["padding_verdict"])
        fusion = fl["fusion"]
        self.assertFalse(fusion["single_kernel_fuses_horizontal_and_vertical"])
        self.assertIn("full forward/result plane", fusion["why_not"])
        self.assertFalse(fusion["old_accumulator_alias_safe"])
        self.assertIn("vertical_inplace_input", fusion)
        self.assertIn("transpose_layout", fusion)

    def test_accumulator_bidirectional_boundaries_and_tiling_limit(self):
        ab = iir09.accumulator_boundary_assessment()
        h = ab["horizontal"]
        self.assertIn("left-to-right", h["forward"])
        self.assertIn("w1=w2=w3=x0", h["forward"])
        self.assertIn("right-to-left", h["backward"])
        self.assertIn("y1=y2=y3=xn", h["backward"])
        self.assertIn("16-pixel chunks", h["chunk_boundary"])
        self.assertIn("restarting", h["chunk_boundary"])
        v = ab["vertical"]
        self.assertIn("top-to-bottom", v["forward"])
        self.assertIn("bottom-to-top", v["backward"])
        self.assertIn("accumulator binding must remain separate",
                      v["output_alias"])
        acc = ab["accumulation"]
        self.assertIn("accumulator + weight * v.x", acc["site"])
        self.assertIn("after the complete 2D blur", acc["order"])
        self.assertIn("unsafe", acc["old_acc_alias"])
        self.assertIn("96-100", acc["old_acc_alias"])
        self.assertIn("111", acc["old_acc_alias"])
        tiling = ab["tiling"]
        self.assertFalse(tiling["independent_tile_possible"])
        self.assertIn("no finite halo", tiling["reason"])
        self.assertIn("boundary pixels differ",
                      tiling["boundary_counterexample"])

    def test_rounding_barriers_and_sync_unchanged(self):
        rb = iir09.rounding_barrier_assessment()
        self.assertIn("horizontal first, vertical second", rb["axis_order"])
        self.assertIn("double-float", rb["arithmetic"])
        self.assertIn("precise", rb["arithmetic"])
        self.assertIn("0.0f + weight*v.x", rb["zero_free_first"])
        self.assertIn("signed-zero", rb["zero_free_first"])
        self.assertIn("plain weight*v.x is not automatically equivalent",
                      rb["zero_free_first"])
        self.assertIn("no reassociation", rb["accumulation"])
        self.assertIn("one node_barrier after each component",
                      rb["barriers"])
        self.assertIn("not a wait", rb["sync_modes"])
        self.assertIn("finish_batch clears queued", rb["sync_modes"])
        self.assertGreaterEqual(len(rb["vetoes"]), 5)
        self.assertTrue(any("axis reorder" in text for text in rb["vetoes"]))
        self.assertTrue(any("old-acc/output alias" in text
                            for text in rb["vetoes"]))

    def test_applicability_falsifiers_and_full_assessment_json(self):
        ap = iir09.applicability_conditions()
        self.assertEqual(ap["target"]["same_kernel"], "IIR")
        self.assertEqual(ap["target"]["inter_kernels"],
                         ("IIR", "IIR", "IIR", "IIR"))
        self.assertIn("last component", " ".join(
            ap["in_place_input_requires"]))
        self.assertIn("refs==0", " ".join(ap["in_place_input_requires"]))
        self.assertIn("signed-zero", " ".join(ap["zero_free_first_requires"]))
        self.assertIn("horizontal-first then vertical",
                      " ".join(ap["fusion_or_layout_requires"]))
        self.assertIn("combining local node drops",
                      " ".join(ap["out_of_scope"]))
        self.assertGreaterEqual(len(ap["falsifiers"]), 8)
        joined = " ".join(ap["falsifiers"])
        self.assertIn("mix_inter_1 drops below 7P", joined)
        self.assertIn("forward-sweep overwrite", joined)
        self.assertIn("barrier/wait/queued/sync", joined)
        self.assertIn("non-simultaneous", joined)
        self.assertIn("45P->43P", joined)
        self.assertIn("25P->23P", joined)
        self.assertIn("axis-interface", joined)
        result = iir09.assess()
        encoded = json.dumps(result, allow_nan=False)
        self.assertIn("stage_peak_budget", encoded)
        self.assertNotIn("sum_local", encoded)
        self.assertEqual(result["scope"], {
            "baseline": "765ac5a",
            "offline_only": True,
            "device_verified": False,
            "admission_changed": False,
            "product_changed": False,
        })
        self.assertEqual(
            result["stage_peak_budget"]["strongest_variant_stage_peak_planes"],
            7)
        self.assertEqual(
            result["stage_peak_budget"]["strongest_variant_stage_difference_bytes"],
            0)
        self.assertFalse(
            result["stage_peak_budget"]["model_vs_device"]["device_claimed"])
        self.assertGreaterEqual(len(result["unverified"]), 5)
        self.assertIn("pipeline.cpp:2059-2070",
                      result["source_refs"]["first_round"])
        self.assertIn("spk_iir_df_acc.comp",
                      result["source_refs"]["shader_v"])


if __name__ == "__main__":
    unittest.main()
