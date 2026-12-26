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
        self.assertGreaterEqual(p["run_count"], 24)
        self.assertEqual(set(p["recipes"]), {"zero", "restore4", "pure15", "film50d2383"})
        self.assertEqual(set(p["arms"]), {"A", "D2"})
        film_runs = [r for r in p["runs"]
                     if r["recipe"] == "film50d2383" and r["host"] == "probe"]
        for r in film_runs:
            self.assertIn("film_in", r["stages"])
            self.assertIn("film_negative", r["stages"])
            self.assertIn("out16", r["stages"])
        probe_runs = [r for r in p["runs"] if r["host"] == "probe" and "expect_error" not in r]
        self.assertEqual(len(probe_runs), 2 * 4 * 2 + 1)
        for r in probe_runs:
            self.assertIn(r["arm"], ("A", "D2"))
        text = json.dumps(p)
        self.assertIsNone(re.search(r"\b[0-9a-fA-F]{64}\b", text))
        self.assertNotIn("C:\\", text)
        self.assertNotIn("E:\\", text)
        self.assertNotIn("D3", p["arms"])


if __name__ == "__main__":
    unittest.main()
