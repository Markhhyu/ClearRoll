"""Pure in-memory tests for the DIR-06 research source transform."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))

from dir_candidate import CandidateTransformError, apply_candidate  # noqa: E402


def read_source(relative: str) -> str:
    return (ROOT / relative).read_bytes().decode("utf-8")


class DirCandidateTransformTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipeline = read_source("engine/src/pipeline/pipeline.cpp")
        cls.blur = read_source("engine/src/pipeline/blur.cpp")
        cls.header = read_source("engine/src/pipeline/blur.hpp")
        cls.pipeline_out, cls.blur_out, cls.header_out = apply_candidate(
            cls.pipeline, cls.blur, cls.header
        )

    def test_returns_three_lf_texts_in_input_order(self):
        outputs = (self.pipeline_out, self.blur_out, self.header_out)
        for text in outputs:
            self.assertIsInstance(text, str)
            self.assertNotIn("\r", text)
        self.assertIn("Blur::mixture_single_fir_consume", self.blur_out)
        self.assertIn("mixture_single_fir_consume", self.pipeline_out)
        self.assertIn("mixture_single_fir_consume", self.header_out)

    def test_header_adds_only_candidate_and_consume_barrier_external_api(self):
        self.assertEqual(
            self.header_out.count("bool mixture_single_fir_consume("), 1
        )
        self.assertEqual(
            self.header_out.count("bool consume_barrier = true);"), 1
        )
        self.assertEqual(
            self.header_out.count("bool mixture(const Image& img"), 1
        )
        self.assertEqual(
            self.header_out.count("bool fir(Image img"), 1
        )
        # Existing declarations remain otherwise intact.
        self.assertIn("bool gaussian_consume(Image img", self.header_out)

    def test_blur_candidate_is_fallback_guarded_and_barrier_free_between_axes(self):
        start = self.blur_out.index("bool Blur::mixture_single_fir_consume(")
        end = self.blur_out.index("bool Blur::lincomb(", start)
        method = self.blur_out[start:end]
        self.assertEqual(method.count("gpu_->node_barrier(error)"), 1)
        self.assertIn("alloc_zeroed", method)
        self.assertIn("&zero, comp.weight", method)
        self.assertIn("true, false", method)
        self.assertEqual(method.count("gaussian_consume"), 0)
        # All non-candidate shapes fall back to the unmodified mixture path.
        self.assertIn("components.size() != 1", method)
        self.assertIn("is_fir(comp.sigma[0])", method)
        self.assertIn("is_fir(comp.sigma[1])", method)
        self.assertIn("is_fir(comp.sigma[2])", method)
        self.assertIn("img.buf.get() == out.buf.get()", method)
        self.assertGreaterEqual(method.count("return mixture("), 3)
        # No original barrier is deleted; the only added call is the new path's
        # single post-component node_barrier (matching the original mixture).
        self.assertIn(
            "if (!gpu_->node_barrier(error) || !alloc_like(tmp, out, error)) return false;",
            self.blur_out,
        )
        self.assertEqual(
            self.blur_out.count("gpu_->node_barrier(error)"),
            self.blur.count("gpu_->node_barrier(error)") + 1,
        )
        self.assertEqual(
            self.blur_out.count("gaussian_consume"),
            self.blur.count("gaussian_consume"),
        )
        self.assertIn("bool consume_input, bool consume_barrier) {", self.blur_out)
        self.assertEqual(
            self.blur_out.count("bool consume_input, bool consume_barrier) {"), 1
        )

    def test_pipeline_only_two_same_layer_calls_consume_pure_fir(self):
        self.assertEqual(
            self.pipeline_out.count("mixture_single_fir_consume("), 2
        )
        self.assertEqual(
            self.pipeline_out.count("Blur::is_fir(diff_same[0].sigma[0])"), 2
        )
        self.assertIn(
            "raw_same_0.buf.get() != diff_same_0.buf.get();", self.pipeline_out
        )
        self.assertIn(
            "raw_same_1.buf.get() != diff_same_1.buf.get();", self.pipeline_out
        )
        self.assertEqual(
            self.pipeline_out.count("std::move(raw_same_0), diff_same"), 1
        )
        self.assertEqual(
            self.pipeline_out.count("std::move(raw_same_1), diff_same"), 1
        )
        # All original mixture calls and other paths remain, including the
        # multi-component inter-layer ones and the reset lines.
        self.assertEqual(
            self.pipeline_out.count("blur_.mixture("),
            self.pipeline.count("blur_.mixture("),
        )
        self.assertIn(
            "if (!blur_.mixture(raw_inter_0, diff_inter, diff_inter_0, error)) return false;",
            self.pipeline_out,
        )
        self.assertIn(
            "if (!blur_.mixture(raw_inter_1, diff_inter, diff_inter_1, error)) return false;",
            self.pipeline_out,
        )
        self.assertIn(
            "if (!blur_.mixture(raw_same_0, diff_same, diff_same_0, error)) return false;",
            self.pipeline_out,
        )
        self.assertIn(
            "if (!blur_.mixture(raw_same_1, diff_same, diff_same_1, error)) return false;",
            self.pipeline_out,
        )
        self.assertEqual(
            self.pipeline_out.count("raw_same_0.buf.reset();"),
            self.pipeline.count("raw_same_0.buf.reset();"),
        )
        self.assertEqual(
            self.pipeline_out.count("raw_same_1.buf.reset();"),
            self.pipeline.count("raw_same_1.buf.reset();"),
        )
        # No barrier/sync mutation in pipeline.cpp.
        self.assertEqual(
            self.pipeline_out.count("gpu_->node_barrier"),
            self.pipeline.count("gpu_->node_barrier"),
        )
        self.assertEqual(
            self.pipeline_out.count("gaussian_consume"),
            self.pipeline.count("gaussian_consume"),
        )

    def test_double_apply_and_crlf_are_rejected(self):
        with self.assertRaises(CandidateTransformError):
            apply_candidate(self.pipeline_out, self.blur_out, self.header_out)
        with self.assertRaises(CandidateTransformError):
            apply_candidate(
                self.pipeline.replace("\n", "\r\n"), self.blur, self.header
            )

    def test_anchor_drift_rejected(self):
        pipeline_drift = self.pipeline.replace(
            "raw_same_0, diff_same, diff_same_0", "raw_same_x, diff_same, diff_same_0", 1
        )
        blur_drift = self.blur.replace(
            "bool consume_input) {", "bool consume_input) { // drift", 1
        )
        header_drift = self.header.replace(
            "bool mixture(const Image& img", "bool mixture_x(const Image& img", 1
        )
        with self.assertRaisesRegex(CandidateTransformError, "drift|missing"):
            apply_candidate(pipeline_drift, self.blur, self.header)
        with self.assertRaisesRegex(CandidateTransformError, "drift|missing"):
            apply_candidate(self.pipeline, blur_drift, self.header)
        with self.assertRaisesRegex(CandidateTransformError, "drift|missing"):
            apply_candidate(self.pipeline, self.blur, header_drift)

    def test_duplicate_anchors_rejected(self):
        block = (
            "        if (!diff_same.empty()) {\n"
            "            if (!blur_.mixture(raw_same_0, diff_same, diff_same_0, error)) return false;\n"
            "        } else {\n"
            "            diff_same_0 = std::move(raw_same_0);\n"
            "        }\n"
        )
        self.assertEqual(self.pipeline.count(block), 1)
        with self.assertRaisesRegex(CandidateTransformError, "duplicated"):
            apply_candidate(self.pipeline + "\n" + block, self.blur, self.header)
        consume_anchor = (
            "        img.buf.reset();\n"
            "        if (!gpu_->node_barrier(error) || !alloc_like(tmp, out, error)) return false;\n"
        )
        self.assertEqual(self.blur.count(consume_anchor), 1)
        with self.assertRaisesRegex(CandidateTransformError, "duplicated"):
            apply_candidate(self.pipeline, self.blur + "\n" + consume_anchor, self.header)
        declaration = (
            "    bool mixture(const Image& img, const std::vector<Component>& components, Image& out,\n"
            "                 std::string& error, double truncate = 3.0);\n"
        )
        self.assertEqual(self.header.count(declaration), 1)
        with self.assertRaisesRegex(CandidateTransformError, "duplicated"):
            apply_candidate(
                self.pipeline, self.blur, self.header + "\n" + declaration
            )

    def test_non_single_non_fir_and_alias_fallbacks_remain_original_path(self):
        # Synthetic source counterexamples assert the generated guards keep
        # IIR/mixed/multi-component out-of-scope calls on mixture().
        start = self.blur_out.index("bool Blur::mixture_single_fir_consume(")
        end = self.blur_out.index("bool Blur::lincomb(", start)
        method = self.blur_out[start:end]
        self.assertIn(
            "if (components.size() != 1) return mixture(img, components, out, error, truncate);",
            method,
        )
        self.assertIn(
            "if (!(is_fir(comp.sigma[0]) && is_fir(comp.sigma[1]) && is_fir(comp.sigma[2])))",
            method,
        )
        self.assertIn(
            "if (img.buf && out.buf && img.buf.get() == out.buf.get())",
            method,
        )
        self.assertIn(
            "// (IIR, mixed/pass-through channels, identity, multiple components, aliases)",
            self.blur_out,
        )
        self.assertNotIn(
            "blur_.mixture_single_fir_consume(std::move(raw_inter_0)",
            self.pipeline_out,
        )
        self.assertNotIn(
            "blur_.mixture_single_fir_consume(std::move(raw_inter_1)",
            self.pipeline_out,
        )


if __name__ == "__main__":
    unittest.main()
