"""Pure synthetic tests for iir09c1 streaming/checkpoint dataflow model."""

from __future__ import annotations

import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import iir09c1  # noqa: E402


P = 392896512
MIB = 1 << 20


class Iir09c1Test(unittest.TestCase):
    def test_target_context_and_storage_256(self):
        target = iir09c1.target_context()
        self.assertEqual(target["p_bytes"], P)
        self.assertEqual(target["row_bytes"], 84096)
        self.assertEqual(target["line_channels"], 21024)
        self.assertEqual(target["state_bytes_per_boundary"], 504576)
        self.assertEqual(target["bottom_forward_bytes"], 84096)
        self.assertEqual(target["baseline_stage_peak_planes"], 7)
        self.assertEqual(target["baseline_stage_peak_bytes"], 7 * P)
        self.assertEqual(target["persistent_retained_bytes"],
                         P + 92452800 + 20467200)
        self.assertEqual(target["dir_overlap_baseline_bytes"],
                         8 * P + 92452800 + 20467200)
        self.assertEqual(target["raw_overlap_baseline_bytes"],
                         8 * P + 92452800 + 20467200 + 65482752)
        self.assertEqual(target["admission"]["floor_mib"], 5496)
        self.assertEqual(target["admission"]["target_state"], "unadmitted")
        self.assertTrue(target["admission"]["free_below_floor"])
        self.assertTrue(target["admission"]["unchanged"])
        s = iir09c1.streaming_storage(256)
        self.assertEqual(s["strip_count"], 19)
        self.assertEqual(s["last_strip_rows"], 64)
        self.assertEqual(s["strip_buffer_bytes"], 21528576)
        self.assertEqual(s["forward_checkpoint_count"], 18)
        self.assertEqual(s["backward_state_buffers"], 1)
        self.assertEqual(s["forward_checkpoint_storage"]["count"], 18)
        self.assertEqual(s["forward_checkpoint_storage"]["bytes_each"], 504576)
        self.assertTrue(
            s["forward_checkpoint_storage"]["distinct_per_strip_top"])
        self.assertEqual(s["backward_carry_physical_slot"]["name"],
                         "backward_carry_slot")
        self.assertEqual(s["backward_carry_physical_slot"]["count"], 1)
        self.assertEqual(s["backward_carry_physical_slot"]["bytes"], 504576)
        self.assertTrue(s["backward_carry_physical_slot"][
            "reused_sequentially_bottom_up"])
        self.assertEqual(s["state_buffer_bytes"], 9586944)
        self.assertEqual(s["total_scratch_bytes"], 31199616)
        self.assertEqual(s["total_scratch_bytes"],
                         21528576 + 9586944 + 84096)
        self.assertEqual(s["scratch_fraction_of_p"],
                         31199616 / P)
        self.assertEqual(s["state_checkpoint_and_seed_traffic_bytes"],
                         5 * 18 * 504576 + 2 * 84096)
        self.assertEqual(s["state_checkpoint_and_seed_traffic_bytes"],
                         45580032)
        self.assertEqual(s["dispatches"], 95)
        self.assertEqual(s["dependency_barriers_min"], 94)
        for bad in (0, -1, 4673, True):
            with self.assertRaises(ValueError):
                iir09c1.streaming_storage(bad)

    def test_optimize_strip_rows_minimizes_scratch(self):
        opt = iir09c1.optimize_strip_rows()
        self.assertEqual(opt["strip_rows"], 167)
        self.assertEqual(opt["strip_count"], 28)
        self.assertEqual(opt["total_scratch_bytes"], 28256256)
        self.assertEqual(opt["total_scratch_bytes"],
                         opt["strip_buffer_bytes"]
                         + opt["state_buffer_bytes"]
                         + opt["bottom_forward_bytes"])
        self.assertEqual(opt["strip_buffer_bytes"], 167 * 84096)
        self.assertEqual(opt["state_buffer_bytes"], 28 * 504576)
        self.assertEqual(opt["dispatches"], 140)
        self.assertEqual(opt["dependency_barriers_min"], 139)
        self.assertEqual(opt["state_checkpoint_and_seed_traffic_bytes"],
                         5 * 27 * 504576 + 2 * 84096)
        self.assertEqual(opt["state_checkpoint_and_seed_traffic_bytes"],
                         68285952)
        self.assertLess(opt["total_scratch_bytes"], P)
        for rows in (168, 256, 4672):
            self.assertGreater(
                iir09c1.streaming_storage(rows)["total_scratch_bytes"],
                opt["total_scratch_bytes"])
        self.assertEqual(iir09c1.optimize_strip_rows(), opt)

    def test_streaming_traffic_and_extra_compute(self):
        traffic = iir09c1.streaming_component_traffic(256)
        baseline = traffic["baseline_intermediate_component"]
        streaming = traffic["streaming_intermediate_component"]
        self.assertEqual([p["total_planes"] for p in baseline["phases"]],
                         [4, 5])
        self.assertEqual(baseline["read_planes"], 5)
        self.assertEqual(baseline["write_planes"], 4)
        self.assertEqual(baseline["logical_shader_total_planes"], 9)
        self.assertEqual([p["total_planes"] for p in streaming["phases"]],
                         [4, 1, 4, 2, 3])
        self.assertEqual(streaming["read_planes"], 8)
        self.assertEqual(streaming["write_planes"], 6)
        self.assertEqual(streaming["logical_shader_total_planes"], 14)
        self.assertTrue(streaming["result_aliases_old_accumulator"])
        self.assertTrue(streaming["full_forward_plane_eliminated"])
        self.assertEqual(streaming["node_peak_bytes"], 6 * P + 31199616)
        self.assertEqual(streaming["state_traffic_bytes"], 45580032)
        comparison = traffic["comparison"]
        self.assertEqual(comparison["logical_plane_extra"], 5)
        self.assertAlmostEqual(comparison["logical_plane_ratio"], 14 / 9)
        self.assertEqual(comparison["extra_breakdown"], {
            "extra_horizontal_pass_planes": 4,
            "extra_vertical_forward_planes": 1,
        })
        self.assertEqual(comparison["dispatches_streaming"], 95)
        self.assertEqual(comparison["extra_dispatches"], 93)
        self.assertEqual(comparison["dependency_barriers_min"], 94)
        self.assertTrue(comparison["all_channels_active_full_frame"])

    def test_streaming_plan_dependency_and_strip_order(self):
        plan = iir09c1.streaming_plan(256)
        steps = plan["steps"]
        self.assertEqual(plan["step_count"], 95)
        self.assertEqual(len(steps), 95)
        counts = {}
        for step in steps:
            counts[step["phase"]] = counts.get(step["phase"], 0) + 1
        self.assertEqual(counts, {
            "A1_horizontal_strip": 19,
            "A2_vertical_forward_checkpoint": 19,
            "B1_horizontal_recompute": 19,
            "B2_vertical_forward_recompute": 19,
            "B3_vertical_backward_accumulate": 19,
        })
        a1 = [s["strip"] for s in steps if s["phase"] == "A1_horizontal_strip"]
        a2 = [s["strip"] for s in steps
              if s["phase"] == "A2_vertical_forward_checkpoint"]
        b1 = [s["strip"] for s in steps if s["phase"] == "B1_horizontal_recompute"]
        b3 = [s["strip"] for s in steps
              if s["phase"] == "B3_vertical_backward_accumulate"]
        self.assertEqual(a1, list(range(19)))
        self.assertEqual(a2, list(range(19)))
        self.assertEqual(b1, list(range(18, -1, -1)))
        self.assertEqual(b3, list(range(18, -1, -1)))
        for index, step in enumerate(steps):
            self.assertEqual(step["step"], index)
            for dep in step["depends_on"]:
                self.assertLess(dep, index, step)
            self.assertEqual(step["barrier_before"], index > 0)
        self.assertEqual(steps[-1]["phase"],
                         "B3_vertical_backward_accumulate")
        self.assertEqual(steps[-1]["strip"], 0)
        self.assertIn("old_acc_result_inplace", steps[-1]["writes"])
        self.assertEqual(steps[-1]["output_aliases_old_acc"], True)
        a2_last = [s for s in steps if s["phase"].startswith("A2")][-1]
        self.assertFalse(a2_last["writes_full_forward_plane"])
        self.assertEqual(a2_last["writes"], ["bottom_forward_xn"])
        b3_bottom = [s for s in steps if s["phase"].startswith("B3")][0]
        self.assertEqual(b3_bottom["strip"], 18)
        self.assertEqual(b3_bottom["backward_seed"], "bottom_forward_xn")
        self.assertIn("bottom_forward_xn", b3_bottom["uses"])
        self.assertEqual(b3_bottom["backward_state_read"], "bottom_forward_xn")
        self.assertEqual(plan["dependency_barriers_min"], 94)
        self.assertIn("sequentially ordered", plan["cross_group_note"])

    def test_endpoint_state_layout_dependencies_and_sync(self):
        endpoint = iir09c1.endpoint_state_model()
        self.assertIn("24 bytes", endpoint["forward_state"])
        self.assertIn("504576", endpoint["forward_state"])
        self.assertIn("global first row", endpoint["top_seed"])
        self.assertIn("never re-seeds", endpoint["top_seed"])
        self.assertIn("bottom_forward", endpoint["bottom_forward"])
        self.assertIn("vec2(xn,0)", endpoint["bottom_forward"])
        self.assertIn("no backward re-seed", endpoint["backward_carry"])
        self.assertIn("x0/xn", endpoint["horizontal_per_row"])
        self.assertIn("remaining rows", endpoint["partial_last_strip"])
        self.assertIn("no out-of-range reads", endpoint["partial_last_strip"])
        self.assertIn("exact", endpoint["state_restore_exactness"])
        self.assertIn("reads old_acc once per pixel", endpoint["old_accumulator"])
        self.assertIn("never old_acc", endpoint["old_accumulator"])
        self.assertIn("5*(N-1)*state", endpoint["state_traffic"])

        layout = iir09c1.layout_dependency_model(256)
        self.assertIn("interleaved", layout["storage_layout"])
        self.assertIn("not planar", layout["storage_layout"])
        self.assertIn("84096", layout["storage_layout"])
        self.assertIn("strip_rows", layout["strip_buffer"])
        self.assertIn("state boundary 504576", layout["state_layout"])
        cg = layout["cross_group_dependencies"]
        self.assertIn("row-local", cg["horizontal"])
        self.assertIn("column-local", cg["vertical"])
        self.assertIn("separate dispatch", cg["horizontal_to_vertical"])
        self.assertIn("none", cg["cross_column"])
        sync = layout["sync"]
        self.assertIn("unchanged", sync["existing_per_component_node_barrier"])
        self.assertIn("barriers", sync["new_strip_barriers"])
        self.assertIn("finish_batch clears queued", sync["batched_vs_sync"])
        self.assertIn("old_acc in-place write", sync["scratch_lifetime"])
        self.assertIn("refs==0 and queued", sync["scratch_lifetime"])
        self.assertIn("program order", sync["scratch_lifetime"])
        self.assertIn("V2062", sync["scratch_lifetime"])
        self.assertEqual(len(layout["required_kernel_changes"]), 4)
        self.assertIn("carried/swept", layout["current_executor"])
        self.assertIn("64MiB", layout["pool_fit"])
        self.assertIn("below 64MiB", layout["pool_fit"])
        self.assertIn("separate small allocation", layout["pool_fit"])
        huge_layout = iir09c1.layout_dependency_model(4672)
        self.assertIn("exceeds P", huge_layout["pool_fit"])
        self.assertIn("scratch veto", huge_layout["pool_fit"])
        self.assertNotIn("below 64MiB", huge_layout["pool_fit"])

    def test_plan_validation_cross_strip_tail_and_negative_cases(self):
        plan = iir09c1.streaming_plan(256)
        val = plan["validation"]
        self.assertTrue(val["ok"], val["errors"])
        self.assertEqual(val["errors"], [])
        self.assertEqual(val["step_count"], 95)
        self.assertTrue(val["row_coverage"]["contiguous"])
        self.assertEqual(val["row_coverage"]["covered_rows"], 4672)
        self.assertEqual(val["row_coverage"]["cursor_end"], 4672)
        self.assertEqual(val["tail"], {
            "strip": 18, "y0": 4608, "y1": 4672,
            "rows": 64, "expected_rows": 64,
        })
        self.assertTrue(val["tail_ok"])
        self.assertTrue(val["producer_consumer_ok"])
        self.assertTrue(val["dependency_ok"])
        self.assertTrue(val["phase_io_ok"])
        self.assertTrue(val["producer_step_ok"])
        self.assertTrue(val["physical_slot_ok"])
        self.assertTrue(val["capacity_metadata_ok"])
        self.assertTrue(val["state_traffic_ok"])
        self.assertEqual(val["state_traffic_bytes"], 45580032)
        self.assertEqual(val["state_traffic_expected_bytes"], 45580032)
        tracked = iir09c1.state_traffic_from_plan(plan)
        self.assertEqual(tracked["state_traffic_bytes"], 45580032)
        self.assertEqual(tracked["formula_bytes"], 45580032)
        self.assertTrue(tracked["matches_formula"])
        self.assertEqual(tracked["state_writes_occurrences"], 37)
        self.assertEqual(tracked["state_uses_occurrences"], 55)
        self.assertEqual(tracked["state_writes_bytes"],
                         18 * 504576 + 18 * 504576 + 84096)
        self.assertEqual(tracked["state_uses_bytes"],
                         36 * 504576 + 18 * 504576 + 84096)
        self.assertEqual(tracked["state_traffic_bytes"],
                         5 * 18 * 504576 + 2 * 84096)
        self.assertEqual(val["backward_carry_slot"], {
            "name": "backward_carry_slot",
            "count": 1,
            "bytes": 504576,
            "tokens_are_versions_of_same_slot": True,
        })
        self.assertEqual(plan["physical_state_slots"]["forward_checkpoints"],
                         plan["storage"]["forward_checkpoint_storage"])
        self.assertEqual(plan["physical_state_slots"]["backward_carry"],
                         plan["storage"]["backward_carry_physical_slot"])
        # Substantive remainder-row check: last strip is 64 rows, not full 256.
        tail_steps = [s for s in plan["steps"] if s["strip"] == 18]
        self.assertEqual({(s["y0"], s["y1"], s["rows"]) for s in tail_steps},
                         {(4608, 4672, 64)})
        self.assertNotEqual(val["tail"]["rows"], 256)
        opt_plan = iir09c1.streaming_plan()
        self.assertTrue(opt_plan["validation"]["ok"],
                        opt_plan["validation"]["errors"])
        self.assertEqual(
            opt_plan["validation"]["state_traffic_bytes"], 68285952)
        self.assertEqual(
            iir09c1.state_traffic_from_plan(opt_plan)["state_traffic_bytes"],
            5 * 27 * 504576 + 2 * 84096)
        self.assertEqual(opt_plan["validation"]["tail"], {
            "strip": 27, "y0": 4509, "y1": 4672,
            "rows": 163, "expected_rows": 163,
        })
        opt_tail = [s for s in opt_plan["steps"] if s["strip"] == 27]
        self.assertEqual({(s["y0"], s["y1"], s["rows"]) for s in opt_tail},
                         {(4509, 4672, 163)})

        # Unified token names and real producer->consumer dependency edges.
        self.assertIn("checkpoint_top_1", val["state_producers"])
        self.assertIn("bottom_forward_xn", val["state_producers"])
        self.assertIn("backward_carry_to_strip_0", val["state_producers"])
        a2_0 = [s for s in plan["steps"]
                if s["phase"] == "A2_vertical_forward_checkpoint"
                and s["strip"] == 0][0]
        a2_1 = [s for s in plan["steps"]
                if s["phase"] == "A2_vertical_forward_checkpoint"
                and s["strip"] == 1][0]
        a2_2 = [s for s in plan["steps"]
                if s["phase"] == "A2_vertical_forward_checkpoint"
                and s["strip"] == 2][0]
        b2_2 = [s for s in plan["steps"]
                if s["phase"] == "B2_vertical_forward_recompute"
                and s["strip"] == 2][0]
        self.assertEqual(a2_0["forward_state_read"], "top_seed_x0")
        self.assertIn("top_seed_x0", a2_0["uses"])
        self.assertIn("top_seed_x0", a2_0["forward_state_source"])
        self.assertIsNone(a2_0["forward_state_producer_step"])
        self.assertEqual(a2_2["forward_state_read"], "checkpoint_top_2")
        self.assertIn("previous strip A2 checkpoint",
                      a2_2["forward_state_source"])
        self.assertEqual(a2_2["forward_state_producer_step"], a2_1["step"])
        self.assertEqual(b2_2["forward_state_read"], "checkpoint_top_2")
        self.assertEqual(b2_2["forward_state_producer_step"], a2_1["step"])
        self.assertIn(a2_1["step"], a2_2["depends_on"])
        self.assertIn(a2_1["step"], b2_2["depends_on"])
        b3_17 = [s for s in plan["steps"]
                 if s["phase"] == "B3_vertical_backward_accumulate"
                 and s["strip"] == 17][0]
        b3_16 = [s for s in plan["steps"]
                 if s["phase"] == "B3_vertical_backward_accumulate"
                 and s["strip"] == 16][0]
        self.assertIn("backward_carry_to_strip_16", b3_17["writes"])
        self.assertEqual(b3_17["backward_state_write"],
                         "backward_carry_to_strip_16")
        self.assertEqual(b3_17["backward_carry_physical_slot"],
                         "backward_carry_slot")
        self.assertEqual(b3_17["backward_state_write_token"],
                         "backward_carry_to_strip_16")
        self.assertEqual(b3_16["backward_state_read"],
                         "backward_carry_to_strip_16")
        self.assertEqual(b3_16["backward_carry_physical_slot"],
                         "backward_carry_slot")
        self.assertIn("backward_carry_to_strip_16", b3_16["uses"])
        self.assertIn(b3_17["step"], b3_16["depends_on"])
        b3_bottom = [s for s in plan["steps"]
                     if s["phase"] == "B3_vertical_backward_accumulate"
                     and s["strip"] == 18][0]
        a2_last = [s for s in plan["steps"]
                   if s["phase"] == "A2_vertical_forward_checkpoint"][-1]
        self.assertIn("bottom_forward_xn", b3_bottom["uses"])
        self.assertIn(a2_last["step"], b3_bottom["depends_on"])

        # Counterexample: wrong tail rows / edge out of bounds.
        wrong_tail = copy.deepcopy(plan)
        for step in wrong_tail["steps"]:
            if step["strip"] == 18:
                step["y1"] = 4673
                step["rows"] = 65
        bad_tail = iir09c1.validate_streaming_plan(wrong_tail)
        self.assertFalse(bad_tail["ok"])
        self.assertTrue(any("strip_range_mismatch" in e
                            for e in bad_tail["errors"]))
        self.assertFalse(bad_tail["row_coverage"]["contiguous"])

        # Counterexample: broken strip edge/gap (strip 1 starts at 257).
        broken_edge = copy.deepcopy(plan)
        for step in broken_edge["steps"]:
            if step["strip"] == 1:
                step["y0"] = 257
                if step["phase"] == "A1_horizontal_strip":
                    step["y1"] = 512
                    step["rows"] = 255
        bad_edge = iir09c1.validate_streaming_plan(broken_edge)
        self.assertFalse(bad_edge["ok"])
        self.assertTrue(any("row_coverage_gap_or_overlap" in e
                            for e in bad_edge["errors"]))

        # Counterexample: dropped state dependency from B2 strip 2.
        broken_dep = copy.deepcopy(plan)
        b2_2_copy = [s for s in broken_dep["steps"]
                     if s["phase"] == "B2_vertical_forward_recompute"
                     and s["strip"] == 2][0]
        a2_1_step = a2_1["step"]
        b2_2_copy["depends_on"] = [
            d for d in b2_2_copy["depends_on"] if d != a2_1_step]
        bad_dep = iir09c1.validate_streaming_plan(broken_dep)
        self.assertFalse(bad_dep["ok"])
        self.assertTrue(any(
            "dependency_mismatch" in e or "missing_producer_dependency" in e
            for e in bad_dep["errors"]))

        # Counterexample: old asymmetric backward-state token naming.
        broken_token = copy.deepcopy(plan)
        b3_17_copy = [s for s in broken_token["steps"]
                      if s["phase"] == "B3_vertical_backward_accumulate"
                      and s["strip"] == 17][0]
        b3_17_copy["writes"] = [
            "backward_state_for_strip_16"
            if t == "backward_carry_to_strip_16" else t
            for t in b3_17_copy["writes"]
        ]
        bad_token = iir09c1.validate_streaming_plan(broken_token)
        self.assertFalse(bad_token["ok"])
        self.assertTrue(any("state_token_without_producer" in e
                            for e in bad_token["errors"]))
        self.assertTrue(any("state_token_without_consumer" in e
                            for e in bad_token["errors"]))
        self.assertFalse(bad_token["producer_consumer_ok"])

        # J4 exact per-phase reads/writes, flags, slot, alias and metadata.
        def mutated_validation(mutator):
            copy_plan = copy.deepcopy(plan)
            mutator(copy_plan)
            return iir09c1.validate_streaming_plan(copy_plan)

        def b3_bottom_step(copy_plan):
            return [s for s in copy_plan["steps"]
                    if s["phase"] == "B3_vertical_backward_accumulate"
                    and s["strip"] == 18][0]

        def a2_strip0_step(copy_plan):
            return [s for s in copy_plan["steps"]
                    if s["phase"] == "A2_vertical_forward_checkpoint"
                    and s["strip"] == 0][0]

        def a2_strip2_step(copy_plan):
            return [s for s in copy_plan["steps"]
                    if s["phase"] == "A2_vertical_forward_checkpoint"
                    and s["strip"] == 2][0]

        bad = mutated_validation(lambda p: b3_bottom_step(p)["uses"].remove(
            "old_acc"))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("phase_io_mismatch" in e for e in bad["errors"]))
        self.assertFalse(bad["phase_io_ok"])
        bad = mutated_validation(lambda p: b3_bottom_step(p)["uses"].remove(
            "strip_F"))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("phase_io_mismatch" in e for e in bad["errors"]))
        bad = mutated_validation(lambda p: b3_bottom_step(p).__setitem__(
            "accumulates_precise", False))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("precise_flag_mismatch" in e
                            for e in bad["errors"]))
        bad = mutated_validation(lambda p: b3_bottom_step(p).__setitem__(
            "backward_carry_physical_slot", "wrong_slot"))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("physical_slot_mismatch" in e
                            for e in bad["errors"]))
        self.assertFalse(bad["physical_slot_ok"])
        bad = mutated_validation(lambda p: a2_strip0_step(p).__setitem__(
            "writes_full_forward_plane", True))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("forward_plane_flag_mismatch" in e
                            for e in bad["errors"]))
        bad = mutated_validation(lambda p: a2_strip2_step(p).__setitem__(
            "forward_state_producer_step", 999))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("producer_step_mismatch" in e
                            for e in bad["errors"]))
        self.assertFalse(bad["producer_step_ok"])
        bad = mutated_validation(lambda p: b3_bottom_step(p).__setitem__(
            "output_aliases_old_acc", False))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("alias_flag_mismatch" in e
                            for e in bad["errors"]))
        bad = mutated_validation(lambda p: b3_bottom_step(p).__setitem__(
            "old_acc_read", "other"))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("alias_flag_mismatch" in e
                            for e in bad["errors"]))
        bad = mutated_validation(lambda p: p["storage"].__setitem__(
            "total_scratch_bytes",
            p["storage"]["total_scratch_bytes"] + 1))
        self.assertFalse(bad["ok"])
        self.assertTrue(any("capacity_metadata_mismatch" in e
                            for e in bad["errors"]))
        self.assertFalse(bad["capacity_metadata_ok"])

    def test_rounding_barrier_and_endpoint_vetoes(self):
        rb = iir09c1.rounding_barrier_model()
        self.assertIn("horizontal forward/backward first", rb["axis_order"])
        self.assertIn("double-float", rb["precision"])
        self.assertIn("identical recurrence", rb["checkpoint_arithmetic"])
        self.assertIn("old_acc + weight*v.x", rb["accumulation"])
        self.assertIn("signed-zero", rb["zero_free_first"])
        self.assertIn("forward plane must never alias old_acc",
                      rb["old_acc_alias"])
        self.assertIn("existing per-component node_barrier", rb["barriers"])
        self.assertIn("refs==0 && queued", rb["barriers"])
        self.assertIn("V2062", rb["barriers"])
        self.assertIn("global endpoints", rb["tiling_endpoint"])
        self.assertEqual(len(rb["vetoes"]), 5)
        self.assertTrue(any("old_acc overwritten" in v for v in rb["vetoes"]))
        self.assertTrue(any("strip boundary state reset" in v
                            for v in rb["vetoes"]))

    def test_joint_peak_avoids_other_7p_and_scratch_veto(self):
        opt = iir09c1.optimize_strip_rows()
        scratch = opt["total_scratch_bytes"]
        joint = iir09c1.joint_peak_model()
        base = joint["baseline"]
        streaming = joint["streaming_only"]
        minimal = joint["minimal_joint"]
        early = joint["optional_early_cmy"]
        self.assertEqual(base["stage_peak_bytes"], 7 * P)
        self.assertFalse(base["stage_improves_below_7p"])
        self.assertEqual(len(base["co_high_remaining"]), 5)

        self.assertEqual(streaming["stage_peak_bytes"], 7 * P)
        self.assertFalse(streaming["stage_improves_below_7p"])
        self.assertEqual(streaming["remaining_7p_nodes"],
                         list(iir09c1.FIVE_CO_HIGH))
        self.assertFalse(streaming["other_7p_avoided"])
        self.assertIn("stage remains 7P", streaming["note"])
        self.assertIn("all five nodes <7P", minimal["note"])
        self.assertIn("scratch < P", minimal["note"])

        self.assertEqual(minimal["node_peak_bytes"], {
            "apply_corr1": 6 * P,
            "mix_same_1": 6 * P,
            "mix_inter_1": 6 * P + scratch,
            "mix_same_2": 6 * P,
            "mix_inter_2": 6 * P + scratch,
        })
        self.assertEqual(minimal["stage_peak_bytes"], 6 * P + scratch)
        self.assertEqual(minimal["stage_drop_bytes"], P - scratch)
        self.assertTrue(minimal["stage_improves_below_7p"])
        self.assertTrue(minimal["other_7p_avoided"])
        self.assertEqual(minimal["remaining_7p_nodes"], [])
        self.assertEqual(minimal["co_high_remaining"],
                         ["mix_inter_1", "mix_inter_2"])
        self.assertEqual(early["node_peak_bytes"], {
            "apply_corr1": 6 * P,
            "mix_same_1": 6 * P,
            "mix_inter_1": 6 * P + scratch,
            "mix_same_2": 5 * P,
            "mix_inter_2": 5 * P + scratch,
        })
        self.assertEqual(early["stage_peak_bytes"], 6 * P + scratch)
        self.assertEqual(early["co_high_remaining"], ["mix_inter_1"])
        self.assertTrue(early["other_7p_avoided"])
        self.assertTrue(joint["local_differences_non_simultaneous"])
        diffs = joint["local_node_differences"]
        self.assertEqual(diffs["mix_inter_1"]["difference_bytes"],
                         P - scratch)
        self.assertEqual(diffs["apply_corr1"]["difference_bytes"], P)
        self.assertIn("not summed", diffs["note"])

        budget = joint["budget"]
        self.assertEqual(budget["baseline_stage_peak_bytes"], 7 * P)
        self.assertEqual(budget["minimal_candidate_stage_peak_bytes"],
                         6 * P + scratch)
        self.assertEqual(budget["stage_peak_difference_bytes"], P - scratch)
        self.assertEqual(budget["persistent_retained_bytes"],
                         P + 92452800 + 20467200)
        self.assertEqual(budget["candidate_dir_overlap_bytes"],
                         6 * P + scratch + P + 92452800 + 20467200)
        self.assertEqual(budget["candidate_raw_overlap_bytes"],
                         6 * P + scratch + P + 92452800 + 20467200
                         + 65482752)
        self.assertEqual(budget["admission_floor_mib"], 5496)
        self.assertTrue(budget["admission_unchanged"])
        self.assertTrue(budget["target_unadmitted"])
        self.assertTrue(budget["local_gains_must_not_be_added"])
        self.assertIn("already-retained 7P", budget["pool_caveat"])
        self.assertIn("not subtracted",
                      joint["budget"]["note"])
        self.assertNotIn("sum_local", json.dumps(joint))

        cost = joint["cost_traffic"]
        self.assertEqual(cost["same_layer_zero_free_traffic_planes"], 8)
        self.assertEqual(cost["inter_layer_traffic_planes"], 45)
        self.assertEqual(cost["first_round_pair_traffic_planes"], 53)
        self.assertEqual(cost["baseline_first_round_pair_traffic_planes"], 45)
        self.assertEqual(cost["extra_traffic_planes"], 8)
        self.assertEqual(cost["extra_traffic_bytes"], 8 * P)
        self.assertEqual(cost["intermediate_extra_planes_each"], 5)
        self.assertEqual(cost["state_traffic_two_intermediates_bytes"],
                         2 * opt["state_checkpoint_and_seed_traffic_bytes"])
        self.assertEqual(cost["dispatches_two_intermediates"],
                         2 * opt["dispatches"])
        self.assertEqual(cost["baseline_dispatches_two_intermediates"], 4)
        self.assertEqual(cost["extra_dispatches"],
                         2 * opt["dispatches"] - 4)
        self.assertEqual(cost["dependency_barriers_two_intermediates"],
                         2 * opt["dependency_barriers_min"])
        self.assertIn("unmeasured", cost["extra_compute_note"])
        self.assertFalse(joint["model_vs_device"]["device_measured"])
        self.assertFalse(joint["model_vs_device"]["device_claim"])

        # Scratch veto: a full-height single strip exceeds P and peaking >7P.
        huge = iir09c1.joint_peak_model(4672)
        huge_scratch = huge["storage"]["total_scratch_bytes"]
        self.assertGreater(huge_scratch, P)
        self.assertEqual(
            huge["streaming_only"]["node_peak_bytes"]["mix_inter_1"],
            max(7 * P, 6 * P + huge_scratch))
        self.assertEqual(
            huge["streaming_only"]["node_peak_bytes"]["mix_inter_2"],
            max(7 * P, 6 * P + huge_scratch))
        self.assertEqual(
            huge["streaming_only"]["node_peak_bytes"]["mix_inter_1"],
            6 * P + huge_scratch)
        self.assertEqual(
            huge["streaming_only"]["node_peak_bytes"]["mix_inter_2"],
            6 * P + huge_scratch)
        self.assertEqual(
            huge["streaming_only"]["stage_peak_bytes"],
            6 * P + huge_scratch)
        self.assertGreater(huge["streaming_only"]["stage_peak_bytes"], 7 * P)
        self.assertFalse(
            huge["streaming_only"]["stage_improves_below_7p"])
        self.assertGreater(huge["minimal_joint"]["stage_peak_bytes"], 7 * P)
        self.assertFalse(huge["minimal_joint"]["stage_improves_below_7p"])
        self.assertIn("scratch >= P veto", huge["minimal_joint"]["note"])
        self.assertNotIn("all five nodes <7P", huge["minimal_joint"]["note"])

    def test_applicability_falsifiers_and_assess_json(self):
        ap = iir09c1.applicability_constraints()
        self.assertIn("intermediate components 1,2",
                      ap["target_scope"]["first_round_inter"])
        self.assertIn("raw_tot0", ap["target_scope"]["apply_corr1"])
        self.assertIn("otherwise stage remains7P",
                      ap["target_scope"]["other_7p_nodes"])
        self.assertGreaterEqual(len(ap["required_conditions"]), 7)
        self.assertGreaterEqual(len(ap["out_of_scope"]), 4)
        self.assertGreaterEqual(len(ap["not_measured"]), 4)
        self.assertIn("FIR", ap["out_of_scope"][0])
        joint = iir09c1.joint_peak_model()
        self.assertGreaterEqual(len(joint["falsifiers"]), 10)
        joined = " ".join(joint["falsifiers"])
        self.assertIn("bit-identical", joined)
        self.assertIn("Old accumulator", joined)
        self.assertIn("Streaming-only", joined)
        self.assertIn("53P vs45P", joined)
        self.assertIn("strip_rows=height", joined)
        result = iir09c1.assess()
        encoded = json.dumps(result, allow_nan=False)
        self.assertIn("streaming_plan", encoded)
        self.assertIn("joint_peak", encoded)
        self.assertNotIn("sum_local", encoded)
        self.assertEqual(result["scope"]["baseline"], "4e757fe")
        self.assertTrue(result["scope"]["offline_only"])
        self.assertFalse(result["scope"]["device_verified"])
        self.assertFalse(result["scope"]["admission_changed"])
        self.assertFalse(result["scope"]["product_changed"])
        self.assertEqual(result["optimized_storage"]["strip_rows"], 167)
        self.assertEqual(result["storage_256_example"]["strip_count"], 19)
        self.assertEqual(result["streaming_plan"]["step_count"], 140)
        self.assertIn("pipeline.cpp:2059-2070",
                      result["scope"]["source_refs"]["first_round"])
        self.assertIn("interleaved", result["scope"]["source_refs"]["layout"])
        self.assertGreaterEqual(len(result["unverified"]), 4)


if __name__ == "__main__":
    unittest.main()
