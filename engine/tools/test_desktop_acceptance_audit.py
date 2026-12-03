import unittest

from desktop_acceptance_audit import audit

SYSTEM = {"os": "Windows 11", "gpu": "NVIDIA GeForce RTX 4070 Laptop GPU",
          "width": 7028, "height": 4688, "source_format": "ARW"}
SOURCE = {"commit": "a" * 40, "patch_sha256": "b" * 64}


class AuditTest(unittest.TestCase):
    def test_measured_under_budget_and_skipped_other_metrics(self):
        got = audit(SOURCE, SYSTEM, {
            "open_to_live_ms": {"value": 1700, "evidence": "app.log:160-173",
                                "scope": "installed-ui"},
            "tiff16_export_ms": {"value": 200, "evidence": "host.log", "scope": "native-host"},
        })
        self.assertEqual(got["metrics"]["open_to_live_ms"]["verdict"], "meets_budget")
        self.assertEqual(got["metrics"]["tiff16_export_ms"]["verdict"], "not_comparable")
        self.assertFalse(got["all_budgets_met"])

    def test_host_only_or_different_device_does_not_pass_gui_budget(self):
        for system, scope in [({**SYSTEM, "gpu": "llvmpipe"}, "installed-ui"), (SYSTEM, "native-host")]:
            got = audit(SOURCE, system, {"open_to_live_ms": {"value": 100, "evidence": "log.txt", "scope": scope}})
            self.assertEqual(got["metrics"]["open_to_live_ms"]["verdict"], "not_comparable")

    def test_installer_size_is_hardware_independent(self):
        got = audit(SOURCE, {}, {
            "installer_bytes": {"value": 230_000_000, "evidence": "installer SHA-256 and byte count",
                                "scope": "installer-file"},
        })
        self.assertEqual(got["metrics"]["installer_bytes"]["verdict"], "exceeds_budget")

    def test_no_value_or_evidence_is_not_a_measurement(self):
        got = audit(SOURCE, SYSTEM, {"slider_fit_ms": {"value": float("nan"), "scope": "installed-ui"}})
        self.assertEqual(got["metrics"]["slider_fit_ms"]["verdict"], "not_measured")


if __name__ == "__main__":
    unittest.main()
