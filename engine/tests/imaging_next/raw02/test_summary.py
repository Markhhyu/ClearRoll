"""Internal consistency only. This does not reconstruct or authenticate photos."""
import json
import unittest
from pathlib import Path

from index_page import REGIONS, ROWS


class Summary(unittest.TestCase):
    def setUp(self):
        doc = Path(__file__).resolve().parents[4] / "docs/imaging-next/RAW02B.json"
        self.report = json.loads(doc.read_text(encoding="utf8"))
        self.batches = self.report["batches"]

    def test_scope(self):
        self.assertEqual(self.report["campaign_kind"], "quality_only")
        self.assertIs(self.report["no_ground_truth"], True)
        for flag in ("ranking_allowed", "timing_claims_allowed", "product_eligible"):
            self.assertIs(self.report[flag], False)
        self.assertIs(self.report["separate_film_section"], True)
        self.assertCountEqual(self.report["prohibited_claims"], (
            "quality_superiority", "external_ranking", "full_replacement", "B5_signoff", "performance_claim"))
        self.assertEqual(len(self.batches), 22)
        self.assertEqual(sum(b["processes"] for b in self.batches.values()), 116)
        photos = [b for b in self.batches.values() if "recipe" in b]
        self.assertCountEqual([b["recipe"] for b in photos], ROWS.keys())
        for batch in photos:
            self.assertEqual(batch["processes"], 4)
        self.assertEqual(self.report["external"], dict.fromkeys(
            ("capture_one", "lightroom_classic", "dxo_photolab"), "DEFERRED_EXTERNAL"))

    def test_batches(self):
        for label, batch in self.batches.items():
            with self.subTest(batch=label):
                self.assertLess(batch["temperature_max"], 85)
                self.assertTrue(0 < batch["gap_max"] <= 1)
                self.assertLess(batch["device_peak_mib"], 8188 * .78)
                self.assertLessEqual(batch["max_end_delta_mib"], 128)
                self.assertGreater(batch["min_memory_mib"], 6144)
                pv2, pv1 = batch["values"]
                self.assertEqual([pv2["pv"], pv1["pv"]], [2, 1])
                self.assertEqual([pv2[k] for k in ("l1", "over", "peak")], [0, 0, 0])
                self.assertEqual(pv2["size"], pv1["size"])
                for item in (pv2, pv1):
                    self.assertEqual(item["proof_peak"], 0)
                    if "recipe" in batch:
                        self.check_frame(item, batch["recipe"])

    def check_frame(self, item, recipe):
        self.assertEqual(item["size"], [7028, 4688])
        self.assertEqual(item["pixels"], 7028 * 4688)
        self.assertTrue(0 <= item["clip"] + item["black"] <= item["pixels"])
        self.assertEqual(set(item["regions"]), set(REGIONS))
        ncc = item["registration"]
        self.assertGreater(ncc["zero"], max(.25, ncc["alternative"], ncc["reversed"] + .05))
        levels = item["target_levels"]
        self.assertEqual(levels, sorted(levels))
        if recipe in ("recover", "match", "lift"):
            matched = all(abs(x-y) <= .03 for x, y in zip(levels, (.10, .46, .90), strict=True))
            self.assertIs(item["in_target"], matched)
        if item["pv"] == 1:
            total, count, peak = item["cross"]
            self.assertTrue(514 * count <= total <= peak * 3 * item["pixels"])
