"""CPU tests for RAW-03D static plan and chunked-output space estimate."""
from __future__ import annotations

import json
import re
import unittest

import raw03d_plan as plan


class PlanTest(unittest.TestCase):
    def test_full_frame_space_estimate(self):
        est = plan.estimate_peak_space(7028, 4688, plan.STAGES_DEFAULT, 3, 256)
        self.assertEqual(est["pixels"], 32947264)
        self.assertEqual(est["per_stage_bytes"]["linear_in"], 395367168)
        self.assertEqual(est["per_stage_bytes"]["grade"], 395367168)
        self.assertEqual(est["per_stage_bytes"]["convert"], 395367168)
        self.assertEqual(est["per_stage_bytes"]["out16"], 197683584)
        self.assertEqual(est["disk_bytes"], 1383785088)
        self.assertAlmostEqual(est["disk_gib"], 1.2887, delta=0.002)
        self.assertEqual(est["host_chunk_bytes"], 21590016)
        self.assertAlmostEqual(est["host_chunk_mib"], 20.59, delta=0.02)
        self.assertEqual(est["extra_gpu_planes"], 0)
        self.assertGreater(est["recommended_free_disk_mib"], est["disk_mib"])
        film = plan.estimate_peak_space(7028, 4688, plan.STAGES_FILM, 3, 256)
        self.assertEqual(film["disk_bytes"], 2174519424)
        self.assertAlmostEqual(film["disk_gib"], 2.0252, delta=0.002)
        rgba = plan.estimate_peak_space(7028, 4688, plan.STAGES_DEFAULT, 4, 256)
        self.assertEqual(rgba["per_stage_bytes"]["out16"], 263578112)
        half = plan.estimate_peak_space(7028, 4688, plan.STAGES_DEFAULT, 3, 128)
        self.assertEqual(half["host_chunk_bytes"] * 2, est["host_chunk_bytes"])
        clamped = plan.estimate_peak_space(256, 32, plan.STAGES_DEFAULT, 3, 256)
        self.assertEqual(clamped["chunk_rows"], 32)

    def test_synthetic_plan_shape_and_no_real_data(self):
        p = plan.synthetic_plan()
        self.assertEqual(p["schema"], "raw03d-synthetic-plan-v1")
        self.assertTrue(p["synthetic_only"])
        self.assertEqual(p["run_count"], len(p["runs"]))
        self.assertEqual(p["schedule"], "synchronous-1M")
        self.assertEqual(p["cpu_window_ms"], 50)
        cov = p["coverage"]
        self.assertAlmostEqual(cov["dng_min_positive_raw_linear"], 1.0 / 65535.0, delta=1e-15)
        self.assertAlmostEqual(cov["ratio_raw_min_to_zero_grade_threshold"], 25.83, delta=0.1)
        self.assertEqual(cov["raw_transition_coverage"]["restore4"]["d2_raw_approx"], 42)
        self.assertEqual(cov["raw_transition_coverage"]["pure15"]["a_raw_approx"], 1806)
        self.assertEqual(tuple(p["sequence"]), ("preview", "proof", "preview", "export", "export"))
        self.assertEqual(set(p["recipes"]), {"zero", "restore4", "pure15", "film50d2383"})
        self.assertEqual(set(p["arms"]), {"A", "D2"})
        self.assertGreaterEqual(p["run_count"], 30)
        film_runs = [r for r in p["runs"]
                     if r["recipe"] == "film50d2383" and r["host"] == "probe"
                     and not r["expect_error"]]
        self.assertTrue(film_runs)
        for r in film_runs:
            self.assertIn("film_in", r["stages"])
            self.assertIn("film_negative", r["stages"])
            self.assertIn("out16", r["stages"])
            self.assertTrue(r["first_only"])
            self.assertEqual(r["sequence"],
                             ["preview", "proof", "preview", "export", "export"])
        self.assertGreaterEqual(len(p["zero_pairs"]), 4)
        for pair in p["zero_pairs"]:
            self.assertTrue(pair["expect_exact"])
        self.assertTrue(p["exact_pairs"])
        self.assertTrue(any(pair.get("kind") == "pv1_a_isolation" for pair in p["exact_pairs"]))
        self.assertIn("probe_A_zero_lowlight_ramp_first_only_off", [r["label"] for r in p["runs"]])
        self.assertIn("probe_A_zero_lowlight_ramp_nostage", [r["label"] for r in p["runs"]])
        errors = [r for r in p["runs"] if r["expect_error"]]
        self.assertEqual(len(errors), len(p["error_cases"]))
        self.assertTrue(any("FIRST_ONLY" in key for r in errors
                            for key in (r.get("extra_env") or {})))
        text = json.dumps(p)
        self.assertIsNone(re.search(r"\b[0-9a-fA-F]{64}\b", text))
        self.assertNotIn("C:\\", text)
        self.assertNotIn("E:\\", text)
        self.assertNotIn("D3", p["arms"])


if __name__ == "__main__":
    unittest.main()
