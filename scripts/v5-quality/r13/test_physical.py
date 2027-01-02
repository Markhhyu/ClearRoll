"""Quality admission differs from a benchmark. No hardware access here."""
import unittest
from unittest.mock import patch

from capture import Monitor, QualityWatch, idle
from physical import select


class PhysicalContracts(unittest.TestCase):
    def test_discrete_only(self):
        device = """GPU1:
    deviceName = adapter
    apiVersion = 1.3.1
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
"""
        self.assertEqual(select(device, "adapter"), "1")
        for bad in (device*2, device.replace("DISCRETE_GPU", "CPU"), device.replace("1.3", "1.0"),
                    device.replace("adapter", "another")):
            with self.assertRaises(ValueError):
                select(bad, "adapter")

    def test_new_profile_keeps_legacy(self):
        self.assertIsNone(QualityWatch.idle_cpu_limit)
        self.assertEqual(Monitor.idle_cpu_limit, 40)
        class Probe:
            def tick(self, stage, budget_mib):
                return {"vram_used_mib": next(self.levels)}

            def _record(self, stage, flags):
                raise ValueError(flags[0])

        with patch("capture.time.sleep"):
            probe = Probe()
            for span in (64, 96):
                probe.levels = iter([3081, 3251])
                with self.assertRaisesRegex(ValueError, "idle_variation"):
                    idle(probe, 0, 2, span)
            probe.levels = iter([3081, 3251])
            idle(probe, 0, 2, None)
