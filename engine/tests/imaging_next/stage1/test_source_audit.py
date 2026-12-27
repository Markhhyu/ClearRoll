"""Static source-anchor audit tests; read-only, no build or device."""

import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import source_audit as sa


class SourceAudit(unittest.TestCase):
    def test_all_anchors_found_at_baseline(self):
        result = sa.audit()
        self.assertEqual(result["format"], sa.FORMAT)
        self.assertTrue(result["all_found"], result["missing"])
        self.assertEqual(len(result["anchors"]), len(sa.ANCHORS))
        by_key = {item["key"]: item for item in result["anchors"]}
        for key, item in by_key.items():
            self.assertTrue(item["found"], key)
            self.assertTrue(item["path"].startswith(("engine/", "desktop/")), key)
            if item["absent"]:
                self.assertEqual(item["lines"], [])
            else:
                self.assertTrue(item["lines"], key)
                self.assertTrue(all(line >= 1 for line in item["lines"]), key)
        self.assertEqual(by_key["desktop_decode_omits_raw_mode"]["lines"], [])
        self.assertTrue(by_key["pv_default_1"]["lines"])
        self.assertTrue(by_key["headroom_failure_returns"]["lines"])
        self.assertTrue(by_key["raw_scale_uniform_span"]["lines"])
        self.assertTrue(by_key["raw_scale_uses_max_span"]["lines"])
        self.assertTrue(by_key["raw_per_slot_black"]["lines"])
        self.assertTrue(by_key["raw_per_slot_white"]["lines"])
        self.assertTrue(by_key["gpu_lens_plan_path"]["lines"])
        self.assertTrue(by_key["gpu_lens_prepare"]["lines"])
        self.assertTrue(by_key["rcd_strip_halo"]["lines"])
        self.assertTrue(by_key["rcd_mosaic_halo"]["lines"])
        self.assertTrue(by_key["highlight_guided_dispatch"]["lines"])
        self.assertIn(
            "engine/src/io/raw_decoder.cpp",
            by_key["clipped_requires_all_four_sites"]["path"],
        )

    def test_anchor_lines_mapping(self):
        lines = sa.anchor_lines()
        self.assertEqual(set(lines), {item[0] for item in sa.ANCHORS})
        self.assertTrue(lines["print_zero_grid_clears"])
        self.assertTrue(lines["camera_ssf_default_off"])
        self.assertTrue(lines["headroom_source_error_text"])

    def test_missing_root_reports_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = sa.audit(tmp)
            self.assertFalse(result["all_found"])
            self.assertEqual(len(result["missing"]), len(sa.ANCHORS))
            self.assertTrue(all(item["found"] is False for item in result["anchors"]))


if __name__ == "__main__":
    unittest.main()
