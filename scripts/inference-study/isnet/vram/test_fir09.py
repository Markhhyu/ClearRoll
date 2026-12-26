"""Pure in-memory tests for the DIR-09 FIR source transform and model."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))

import dir_candidate  # noqa: E402
import fir09  # noqa: E402


def read_source(relative: str) -> str:
    return (ROOT / relative).read_bytes().decode("utf-8")


class Fir09Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipeline = read_source("engine/src/pipeline/pipeline.cpp")
        cls.blur = read_source("engine/src/pipeline/blur.cpp")
        cls.header = read_source("engine/src/pipeline/blur.hpp")
        cls.ref_out = dir_candidate.apply_candidate(
            cls.pipeline, cls.blur, cls.header)
        cls.pipeline_out, cls.blur_out, cls.header_out = (
            fir09.apply_candidate(cls.pipeline, cls.blur, cls.header))
        cls.audit = fir09.audit_candidate(
            cls.pipeline, cls.blur, cls.header)

    def test_reuses_dir_candidate_and_keeps_three_text_interface(self):
        self.assertEqual(
            (self.pipeline_out, self.blur_out, self.header_out),
            self.ref_out)
        for text in self.ref_out:
            self.assertIsInstance(text, str)
            self.assertNotIn("\r", text)
        self.assertIn("// DIR-06 research candidate", self.blur_out)
        self.assertEqual(
            self.pipeline_out.count("blur_.mixture_single_fir_consume("), 2)

    def test_audit_checks_all_pass_and_policy_is_explicit(self):
        self.assertTrue(self.audit["all_passed"])
        self.assertEqual(self.audit["failed"], [])
        for name, ok in self.audit["checks"].items():
            self.assertIs(ok, True, name)
        self.assertIn("only the two same-layer mixture calls",
                      fir09.policy_summary()["scope"])
        ownership = fir09.policy_summary()["ownership_and_reuse"]
        self.assertIn("vertical FIR dispatch", ownership["last_read"])
        self.assertIn("refs>0", ownership["extra_alias"])
        self.assertIn("alloc_zeroed", ownership["zero_accumulator"])
        barriers = fir09.policy_summary()["barriers"]
        self.assertIn("consume_barrier=false", barriers["between_axes"])
        self.assertIn("one gpu_->node_barrier", barriers["post_component"])
        self.assertIn("budget check", barriers["sync_mode"])
        arithmetic = fir09.policy_summary()["arithmetic"]
        self.assertIn("vertical FIR first, horizontal second",
                      arithmetic["passes"])
        self.assertIn("no gaussian_consume", arithmetic["precision"])
        sync = fir09.policy_summary()["sync_modes"]
        self.assertIn("V2062", sync["default_batch"])
        self.assertIn("finish_batch", sync["sync_dispatch"])
        self.assertEqual(json.loads(json.dumps(self.audit)), self.audit)

    def test_only_two_same_layer_fir_calls_and_barriers_unchanged(self):
        self.assertEqual(
            self.pipeline_out.count("mixture_single_fir_consume("), 2)
        self.assertEqual(
            self.pipeline_out.count("diff_same.size() == 1"), 2)
        for index in range(3):
            self.assertEqual(
                self.pipeline_out.count(
                    f"Blur::is_fir(diff_same[0].sigma[{index}])"), 2)
        self.assertIn(
            "raw_same_0.buf.get() != diff_same_0.buf.get();", self.pipeline_out)
        self.assertIn(
            "raw_same_1.buf.get() != diff_same_1.buf.get();", self.pipeline_out)
        self.assertNotIn(
            "mixture_single_fir_consume(std::move(raw_inter", self.pipeline_out)
        self.assertEqual(
            self.pipeline_out.count("blur_.mixture("),
            self.pipeline.count("blur_.mixture("))
        self.assertEqual(
            self.pipeline_out.count("gpu_->node_barrier"),
            self.pipeline.count("gpu_->node_barrier"))
        self.assertEqual(
            self.pipeline_out.count("gaussian_consume"),
            self.pipeline.count("gaussian_consume"))
        self.assertEqual(
            self.pipeline_out.count("raw_same_0.buf.reset();"),
            self.pipeline.count("raw_same_0.buf.reset();"))
        self.assertEqual(
            self.pipeline_out.count("raw_same_1.buf.reset();"),
            self.pipeline.count("raw_same_1.buf.reset();"))
        self.assertEqual(
            self.blur_out.count("gpu_->node_barrier(error)"),
            self.blur.count("gpu_->node_barrier(error)") + 1)
        self.assertEqual(
            self.blur_out.count("gpu_->dispatch("),
            self.blur.count("gpu_->dispatch("))
        self.assertEqual(
            self.blur_out.count("gaussian_consume"),
            self.blur.count("gaussian_consume"))
        self.assertEqual(
            self.blur_out.count("bool Blur::mixture_single_fir_consume("), 1)
        self.assertEqual(
            self.header_out.count("bool mixture_single_fir_consume("), 1)
        self.assertEqual(
            self.header_out.count("bool consume_barrier = true);"), 1)

    def test_vertical_last_read_then_reset_before_horizontal_allocation(self):
        start = self.blur_out.index("bool Blur::fir(")
        end = self.blur_out.index("bool Blur::iir(", start)
        body = self.blur_out[start:end]
        v = body.index("gpu_->dispatch(kernel_v")
        consume = body.index("if (consume_input) {")
        reset = body.index("img.buf.reset();")
        branch = body.index("if (consume_barrier) {")
        alloc = body.index("alloc_like(tmp, out, error)", branch)
        horiz = body.index("gpu_->dispatch(kernel_h")
        self.assertLess(v, consume)
        self.assertLess(consume, reset)
        self.assertLess(reset, branch)
        self.assertLess(branch, alloc)
        self.assertLess(alloc, horiz)
        self.assertIn(
            "} else if (!alloc_like(tmp, out, error)) {\n            return false;\n        }",
            body)
        self.assertIn(
            "const uint32_t meta_v[6] = {img.h, img.w, uint32_t(R), 0, 0, 0};",
            body)
        self.assertIn(
            "const uint32_t meta_h[6] = {img.h, img.w, uint32_t(R), 1, "
            "acc ? 1u : 0u, 0};", body)
        cstart = self.blur_out.index("bool Blur::mixture_single_fir_consume(")
        cend = self.blur_out.index("bool Blur::lincomb(", cstart)
        candidate = self.blur_out[cstart:cend]
        self.assertIn("alloc_zeroed", candidate)
        self.assertIn("&zero, comp.weight", candidate)
        self.assertIn("true, false", candidate)
        self.assertNotIn("gaussian_consume", candidate)
        self.assertEqual(candidate.count("gpu_->node_barrier(error)"), 1)
        self.assertIn(
            "if (components.size() != 1) return mixture(img, components, out, error, truncate);",
            candidate)
        self.assertIn(
            "if (!(is_fir(comp.sigma[0]) && is_fir(comp.sigma[1]) && is_fir(comp.sigma[2])))",
            candidate)
        self.assertIn(
            "if (img.buf && out.buf && img.buf.get() == out.buf.get())",
            candidate)

    def test_drift_duplicate_crlf_and_double_apply_are_rejected(self):
        pipeline_drift = self.pipeline.replace(
            "raw_same_0, diff_same, diff_same_0",
            "raw_same_x, diff_same, diff_same_0", 1)
        blur_drift = self.blur.replace(
            "bool consume_input) {", "bool consume_input) { // drift", 1)
        header_drift = self.header.replace(
            "bool mixture(const Image& img", "bool mixture_x(const Image& img", 1)
        for args in (
            (pipeline_drift, self.blur, self.header),
            (self.pipeline, blur_drift, self.header),
            (self.pipeline, self.blur, header_drift),
        ):
            with self.assertRaisesRegex(fir09.CandidateTransformError,
                                        "drift|missing"):
                fir09.apply_candidate(*args)
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.apply_candidate(
                self.pipeline_out, self.blur_out, self.header_out)
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.apply_candidate(
                self.pipeline.replace("\n", "\r\n"), self.blur, self.header)
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.apply_candidate(None, self.blur, self.header)
        block = (
            "        if (!diff_same.empty()) {\n"
            "            if (!blur_.mixture(raw_same_0, diff_same, diff_same_0, error)) return false;\n"
            "        } else {\n"
            "            diff_same_0 = std::move(raw_same_0);\n"
            "        }\n"
        )
        with self.assertRaisesRegex(fir09.CandidateTransformError, "duplicated"):
            fir09.apply_candidate(
                self.pipeline + "\n" + block, self.blur, self.header)
        consume_anchor = (
            "        img.buf.reset();\n"
            "        if (!gpu_->node_barrier(error) || !alloc_like(tmp, out, error)) return false;\n"
        )
        with self.assertRaisesRegex(fir09.CandidateTransformError, "duplicated"):
            fir09.apply_candidate(
                self.pipeline, self.blur + "\n" + consume_anchor, self.header)
        declaration = (
            "    bool mixture(const Image& img, const std::vector<Component>& components, Image& out,\n"
            "                 std::string& error, double truncate = 3.0);\n"
        )
        with self.assertRaisesRegex(fir09.CandidateTransformError, "duplicated"):
            fir09.apply_candidate(
                self.pipeline, self.blur, self.header + "\n" + declaration)
        # Audit itself rejects a synthetic output drift without touching files.
        drifted = self.pipeline_out + "\n// gpu_->node_barrier\n"
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.audit_candidate(self.pipeline, self.blur, self.header,
                                  drifted, self.blur_out, self.header_out,
                                  raise_on_fail=True)
        audit = fir09.audit_candidate(self.pipeline, self.blur, self.header,
                                      drifted, self.blur_out, self.header_out)
        self.assertFalse(audit["all_passed"])
        self.assertIn("pipeline_barriers_unchanged", audit["failed"])

    def test_partial_outputs_and_canonical_tampering_are_rejected(self):
        canonical = (self.pipeline_out, self.blur_out, self.header_out)
        for name in ("canonical_pipeline_exact", "canonical_blur_exact",
                     "canonical_header_exact"):
            self.assertIs(self.audit["checks"][name], True, name)
        full = fir09.audit_candidate(
            self.pipeline, self.blur, self.header, *canonical,
            raise_on_fail=True)
        self.assertTrue(full["all_passed"])
        for outputs in (
            (self.pipeline_out, None, None),
            (self.pipeline_out, self.blur_out, None),
            (None, self.blur_out, self.header_out),
        ):
            with self.assertRaisesRegex(
                    fir09.CandidateTransformError, "all three outputs"):
                fir09.audit_candidate(
                    self.pipeline, self.blur, self.header, *outputs)
        weight = self.blur_out.replace(
            "&zero, comp.weight", "&zero, nullptr", 1)
        self.assertNotEqual(weight, self.blur_out)
        arithmetic = self.blur_out.replace(
            "const float wtf[3] = {float(wt[0]), float(wt[1]), float(wt[2])};",
            "const float wtf[3] = {float(wt[0]) + 0.0f, float(wt[1]), float(wt[2])};",
            1)
        self.assertNotEqual(arithmetic, self.blur_out)
        for tampered in (weight, arithmetic):
            audit = fir09.audit_candidate(
                self.pipeline, self.blur, self.header,
                self.pipeline_out, tampered, self.header_out)
            self.assertFalse(audit["all_passed"])
            self.assertIn("canonical_blur_exact", audit["failed"])
            with self.assertRaises(fir09.CandidateTransformError):
                fir09.audit_candidate(
                    self.pipeline, self.blur, self.header,
                    self.pipeline_out, tampered, self.header_out,
                    raise_on_fail=True)

    def test_scope_and_reuse_synthetic_counterexamples(self):
        ok = fir09.candidate_path_decision(
            components=1, sigmas=(1.5, 2.5, 2.9), output_alias=False,
            extra_alias_refs=0, sync_dispatch=False, queued=True, fits=True)
        self.assertTrue(ok["takes_candidate_path"])
        self.assertEqual(ok["fallback_reasons"], [])
        self.assertEqual(ok["refs_after_local_reset"], 0)
        self.assertTrue(ok["queued_input_after_vertical"])
        self.assertTrue(ok["input_block_reusable_for_horizontal_out"])
        self.assertTrue(ok["arithmetic_unchanged"])
        self.assertTrue(ok["precision_unchanged"])
        self.assertTrue(ok["algorithm_unchanged"])
        self.assertIn("vertical FIR dispatch", ok["input_last_read"])

        sync = fir09.candidate_path_decision(
            components=1, sigmas=(1.0, 1.0, 1.0), sync_dispatch=True,
            queued=True)
        self.assertTrue(sync["takes_candidate_path"])
        self.assertTrue(sync["sync_finish_clears_queued"])
        self.assertFalse(sync["queued_input_after_vertical"])
        self.assertTrue(sync["input_block_reusable_for_horizontal_out"])
        pre_finish = fir09.candidate_path_decision(
            components=1, sigmas=(1.0, 1.0, 1.0), sync_dispatch=True,
            queued=True, queued_cleared_by_sync=False)
        self.assertTrue(pre_finish["queued_input_after_vertical"])
        self.assertFalse(
            pre_finish["input_block_reusable_for_horizontal_out"])

        alias = fir09.candidate_path_decision(
            components=1, sigmas=(1.0, 1.0, 1.0), extra_alias_refs=2)
        self.assertTrue(alias["takes_candidate_path"])
        self.assertEqual(alias["refs_after_local_reset"], 2)
        self.assertTrue(alias["extra_alias_blocks_reuse"])
        self.assertFalse(alias["input_block_reusable_for_horizontal_out"])
        self.assertIn("last reference", alias["peak_benefit_condition"])
        self.assertIn("no peak drop", alias["peak_benefit_condition"])
        self.assertTrue(ok["peak_benefit_condition"].startswith(
            "takes_candidate_path and extra_alias_refs == 0"))
        nonfit = fir09.candidate_path_decision(
            components=1, sigmas=(1.0, 1.0, 1.0), fits=False)
        self.assertTrue(nonfit["takes_candidate_path"])
        self.assertFalse(nonfit["input_block_reusable_for_horizontal_out"])

        cases = [
            (dict(components=2), "components_not_one"),
            (dict(sigmas=(3.0, 1.0, 1.0)), "not_all_three_fir_positive_lt3"),
            (dict(sigmas=(0.0, 1.0, 1.0)), "not_all_three_fir_positive_lt3"),
            (dict(sigmas=(1.0, 3.2, 1.0)), "not_all_three_fir_positive_lt3"),
            (dict(output_alias=True), "output_aliases_input"),
        ]
        for kwargs, reason in cases:
            decision = fir09.candidate_path_decision(**kwargs)
            self.assertFalse(decision["takes_candidate_path"], kwargs)
            self.assertIn(reason, decision["fallback_reasons"], kwargs)
        multi = fir09.candidate_path_decision(
            components=4, sigmas=(1.0, 1.0, 3.1), output_alias=True)
        self.assertEqual(multi["fallback_reasons"], [
            "components_not_one", "not_all_three_fir_positive_lt3",
            "output_aliases_input"])
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.candidate_path_decision(components=True)
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.candidate_path_decision(sigmas=(1.0, 1.0))
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.candidate_path_decision(output_alias=1)
        with self.assertRaises(fir09.CandidateTransformError):
            fir09.candidate_path_decision(extra_alias_refs=-1)

    def test_policy_summary_is_json_and_keeps_source_limits(self):
        summary = fir09.policy_summary()
        self.assertEqual(json.loads(json.dumps(summary)), summary)
        self.assertIn("pipeline.cpp", summary["source_refs"]["pipeline_same"])
        self.assertIn("V2062", summary["source_refs"]["pool"])
        self.assertIn("V2062", summary["sync_modes"]["default_batch"])
        self.assertIn("queued&&sync", summary["sync_modes"]["counterexample"])
        self.assertIn("does not change output arithmetic",
                      summary["sync_modes"]["counterexample"])


if __name__ == "__main__":
    unittest.main()
