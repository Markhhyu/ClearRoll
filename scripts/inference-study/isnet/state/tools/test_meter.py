"""Offline and lightweight live tests for the read-only CPU-state meter."""

from __future__ import annotations

import json
import re
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import meter  # noqa: E402

BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
HIGH_PERFORMANCE = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
POWER_SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
CUSTOM = "11111111-2222-3333-4444-555555555555"


def blank_meter():
    instance = meter.Meter.__new__(meter.Meter)
    instance._closed = False
    instance._observe = None
    instance._pdh = None
    instance._init_error = None
    instance._cpu_set = {}
    instance._topology_error = None
    instance._zone_labels = {}
    instance._zone_names = set()
    instance._last_scheme_guid = None
    instance._scheme_changes = 0
    return instance


class TestMeterHelpers(unittest.TestCase):
    def test_safe_float_and_rounding(self):
        self.assertIsNone(meter._safe_float(True))
        self.assertIsNone(meter._safe_float(float("nan")))
        self.assertIsNone(meter._safe_float(float("inf")))
        self.assertIsNone(meter._safe_float("1"))
        self.assertEqual(meter._safe_float(0), 0.0)
        self.assertEqual(meter._round(None), None)
        self.assertEqual(meter._round(1.23456), 1.235)
        self.assertIsNone(meter._as_flag_int(None))
        self.assertEqual(meter._as_flag_int(4.0), 4)

    def test_temperature_conversion(self):
        self.assertIsNone(meter._temperature_celsius(None))
        self.assertEqual(meter._temperature_celsius(2731.5), 0.0)
        self.assertEqual(meter._temperature_celsius(3432.0), 70.05)

    def test_processor_instance_parsing(self):
        self.assertEqual(meter._parse_processor_instance("0,12"), (0, 12))
        self.assertEqual(meter._parse_processor_instance("2,3"), (2, 3))
        self.assertEqual(meter._parse_processor_instance("7"), (0, 7))
        self.assertIsNone(meter._parse_processor_instance("_Total"))
        self.assertIsNone(meter._parse_processor_instance("0,_Total"))
        self.assertIsNone(meter._parse_processor_instance("bad"))

    def test_power_scheme_categories(self):
        self.assertEqual(meter._power_scheme_category(BALANCED), "balanced")
        self.assertEqual(
            meter._power_scheme_category("{" + HIGH_PERFORMANCE.upper() + "}"),
            "high_performance",
        )
        self.assertEqual(meter._power_scheme_category(POWER_SAVER), "power_saver")
        self.assertEqual(meter._power_scheme_category(ULTIMATE), "ultimate_performance")
        self.assertEqual(meter._power_scheme_category(CUSTOM), "custom")
        self.assertIsNone(meter._power_scheme_category(None))
        self.assertIsNone(meter._power_scheme_category(""))
        self.assertIsNone(meter._power_scheme_category("not-a-guid"))

    def test_summary_ignores_missing(self):
        self.assertEqual(
            meter._summary([None, None]),
            {"mean": None, "min": None, "max": None},
        )
        self.assertEqual(
            meter._summary([None, 2.0, 4.0]),
            {"mean": 3.0, "min": 2.0, "max": 4.0},
        )


class TestMeterGrouping(unittest.TestCase):
    def test_processor_groups_by_efficiency_class_and_keeps_nulls(self):
        instance = blank_meter()
        instance._cpu_set = {(0, 0): 0, (0, 1): 1, (0, 2): 1}
        arrays = {
            "percentProcessorTime": {"0,0": 12.5, "0,1": None, "0,2": 30.0, "0,_Total": 99.0},
            "actualFrequencyMhz": {"0,0": 2000.0, "0,1": 1500.0, "0,2": 1600.0},
            "performanceLimitFlags": {"0,0": 0.0, "0,1": 4.0, "0,2": 0.0},
            "percentPerformanceLimit": {"0,0": 100.0, "0,1": 80.0, "0,2": 90.0},
        }
        result = instance._build_processor(arrays, {}, None, True, None)
        self.assertTrue(result["available"])
        self.assertEqual(result["efficiencyClassSource"], "GetSystemCpuSetInformation")
        self.assertEqual(list(result["classes"]), ["0", "1"])
        class0 = result["classes"]["0"]
        self.assertEqual(class0["logicalProcessorCount"], 1)
        self.assertEqual(class0["cores"][0]["logicalProcessor"], 0)
        self.assertEqual(class0["summary"]["percentProcessorTime"]["mean"], 12.5)
        class1 = result["classes"]["1"]
        self.assertEqual(class1["logicalProcessorCount"], 2)
        self.assertEqual([c["logicalProcessor"] for c in class1["cores"]], [1, 2])
        self.assertIsNone(class1["cores"][0]["percentProcessorTime"])
        self.assertEqual(class1["cores"][0]["performanceLimitFlags"], 4)
        self.assertEqual(class1["summary"]["percentProcessorTime"]["mean"], 30.0)
        self.assertNotIn("errors", [k for k, v in result["errors"].items() if v])

    def test_processor_without_topology_uses_unknown_group(self):
        instance = blank_meter()
        instance._topology_error = "GetSystemCpuSetInformation unavailable"
        arrays = {
            "percentProcessorTime": {"0,0": 50.0},
            "actualFrequencyMhz": {},
            "performanceLimitFlags": {},
            "percentPerformanceLimit": {},
        }
        result = instance._build_processor(
            arrays,
            {"actualFrequencyMhz": "PdhGetFormattedCounterArrayW PDH_STATUS 0x0"},
            None,
            True,
            None,
        )
        self.assertTrue(result["available"])
        self.assertIsNone(result["efficiencyClassSource"])
        self.assertEqual(list(result["classes"]), ["unknown"])
        self.assertIsNone(result["classes"]["unknown"]["efficiencyClass"])
        self.assertEqual(result["classes"]["unknown"]["cores"][0]["logicalProcessor"], 0)
        self.assertIn("PDH_STATUS", result["errors"]["actualFrequencyMhz"])
        self.assertEqual(result["errors"]["efficiencyClass"], "GetSystemCpuSetInformation unavailable")

    def test_processor_all_missing_keeps_topology_structure(self):
        instance = blank_meter()
        instance._cpu_set = {(0, 0): 0, (0, 1): 0}
        result = instance._build_processor({}, {}, "PDH query unavailable", False, None)
        self.assertFalse(result["available"])
        self.assertEqual(result["classes"]["0"]["logicalProcessorCount"], 2)
        for core in result["classes"]["0"]["cores"]:
            self.assertIsNone(core["percentProcessorTime"])
            self.assertIsNone(core["actualFrequencyMhz"])
            self.assertIsNone(core["performanceLimitFlags"])
            self.assertIsNone(core["percentPerformanceLimit"])
        self.assertEqual(result["errors"]["percentProcessorTime"], "PDH query unavailable")

    def test_thermal_anonymizes_zones_and_records_missing(self):
        instance = blank_meter()
        arrays = {
            "highPrecisionTemperatureRaw": {"\\_sb.ectz": 3432.0, "\\_tz.tz00": 3500.0},
            "throttleReasons": {"\\_sb.ectz": 0.0},
            "percentPassiveLimit": {},
        }
        result = instance._build_thermal(
            arrays,
            {"percentPassiveLimit": "PdhGetFormattedCounterArrayW PDH_STATUS 0x0"},
            None,
            True,
            None,
        )
        self.assertTrue(result["available"])
        self.assertEqual([z["zone"] for z in result["zones"]], ["z0", "z1"])
        self.assertEqual(result["zones"][0]["highPrecisionTemperatureRaw"], 3432.0)
        self.assertEqual(result["zones"][0]["temperatureCelsius"], 70.05)
        self.assertEqual(result["zones"][0]["throttleReasons"], 0)
        self.assertIsNone(result["zones"][1]["throttleReasons"])
        self.assertIsNone(result["zones"][1]["percentPassiveLimit"])
        self.assertIn("PDH_STATUS", result["errors"]["percentPassiveLimit"])
        dumped = json.dumps(result, allow_nan=False)
        self.assertNotIn("_sb", dumped)
        self.assertNotIn("tz00", dumped)

    def test_thermal_failure_falls_back_to_null_known_zones(self):
        instance = blank_meter()
        instance._zone_labels = {"alpha": "z0"}
        instance._zone_names = {"alpha"}
        result = instance._build_thermal({}, {}, "PdhCollectQueryData PDH_STATUS 0x0", True, "PdhCollectQueryData PDH_STATUS 0x0")
        self.assertFalse(result["available"])
        self.assertEqual(result["zones"][0]["zone"], "z0")
        self.assertIsNone(result["zones"][0]["highPrecisionTemperatureRaw"])
        self.assertIsNone(result["zones"][0]["throttleReasons"])
        self.assertIsNone(result["zones"][0]["percentPassiveLimit"])
        self.assertIn("PDH_STATUS", result["errors"]["zones"])

    def test_thermal_dynamic_zone_gets_next_label(self):
        instance = blank_meter()
        arrays = {"highPrecisionTemperatureRaw": {"alpha": 3000.0}}
        first = instance._build_thermal(arrays, {}, None, True, None)
        arrays = {"highPrecisionTemperatureRaw": {"alpha": 3010.0, "beta": 3020.0}}
        second = instance._build_thermal(arrays, {}, None, True, None)
        self.assertEqual([z["zone"] for z in first["zones"]], ["z0"])
        self.assertEqual([(z["zone"], z["highPrecisionTemperatureRaw"]) for z in second["zones"]], [("z0", 3010.0), ("z1", 3020.0)])

    def test_power_scheme_change_detection_never_emits_guid(self):
        instance = blank_meter()
        sequence = [BALANCED, BALANCED, CUSTOM, BALANCED]
        with mock.patch.object(meter, "_read_active_power_scheme_guid", side_effect=sequence):
            samples = [instance._sample_power_scheme() for _ in range(4)]
        self.assertEqual([s["changed"] for s in samples], [False, False, True, True])
        self.assertEqual([s["changesSinceStart"] for s in samples], [0, 0, 1, 2])
        self.assertEqual(samples[2]["category"], "custom")
        self.assertEqual(samples[3]["category"], "balanced")
        dumped = json.dumps(samples, allow_nan=False).lower()
        for scheme_guid in (BALANCED, CUSTOM):
            self.assertNotIn(scheme_guid, dumped)

    def test_power_scheme_read_error_is_contained(self):
        instance = blank_meter()
        error = OSError(5, "access denied")
        error.winerror = 5
        with mock.patch.object(meter, "_read_active_power_scheme_guid", side_effect=error):
            result = instance._sample_power_scheme()
        self.assertFalse(result["available"])
        self.assertIsNone(result["category"])
        self.assertIsNone(result["changed"])
        self.assertIn("5", result["error"])


@unittest.skipUnless(sys.platform == "win32", "live Meter is Windows only")
class TestMeterLive(unittest.TestCase):
    def test_short_interval_and_closed_behavior(self):
        with meter.Meter() as live:
            # Deterministic clock: 0.01 s after the priming collect, so the
            # first sample is short-interval regardless of scheduler latency.
            with mock.patch.object(
                meter.time,
                "monotonic",
                return_value=live._pdh.last_collect + 0.01,
            ):
                first = live.sample()
            self.assertFalse(first["processor"]["available"])
            self.assertFalse(first["energy"]["available"])
            self.assertIsNone(first["energy"]["powerMilliwatts"])
            self.assertIn("sample interval below", first["energy"]["error"])
            # Wait on the real interval instead of assuming sleep duration.
            deadline = time.monotonic() + 5.0
            while (
                live._pdh.elapsed_since_collect() < meter.MIN_COLLECT_INTERVAL_S
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            self.assertGreaterEqual(
                live._pdh.elapsed_since_collect(), meter.MIN_COLLECT_INTERVAL_S
            )
            second = live.sample()
        closed = live.sample()
        self.assertFalse(closed["processor"]["available"])
        self.assertEqual(closed["energy"]["error"], "meter closed")
        for sample in (first, second, closed):
            json.dumps(sample, allow_nan=False)
        self.assertEqual(second["schema"], meter.SCHEMA)
        for key in ("processor", "thermal", "energy", "powerScheme"):
            self.assertIn(key, second)
        self.assertTrue(second["processor"]["available"])
        self.assertTrue(second["thermal"]["available"])
        self.assertTrue(second["energy"]["available"])
        self.assertTrue(second["powerScheme"]["available"])
        processor = second["processor"]
        self.assertTrue(processor["classes"])
        cores = [
            core
            for block in processor["classes"].values()
            for core in block["cores"]
        ]
        self.assertGreaterEqual(len(cores), 1)
        self.assertTrue(any(core["percentProcessorTime"] is not None for core in cores))
        self.assertTrue(any(core["actualFrequencyMhz"] is not None for core in cores))
        self.assertTrue(any(core["percentPerformanceLimit"] is not None for core in cores))
        self.assertTrue(second["thermal"]["zones"])
        self.assertTrue(
            any(
                zone["highPrecisionTemperatureRaw"] is not None
                for zone in second["thermal"]["zones"]
            )
        )
        self.assertIsInstance(second["energy"]["powerMilliwatts"], (int, float))
        self.assertGreaterEqual(second["energy"]["powerMilliwatts"], 0.0)
        self.assertIn(
            second["powerScheme"]["category"],
            (
                "balanced",
                "high_performance",
                "power_saver",
                "ultimate_performance",
                "custom",
            ),
        )
        dumped = json.dumps(second, allow_nan=False)
        self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", dumped))
        self.assertNotIn("\\\\", dumped)
        self.assertIsNone(re.search(r"\{?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}?", dumped))
        for key, section in second.items():
            self.assertIn(key, ("schema", "processor", "thermal", "energy", "powerScheme"))
            if isinstance(section, dict):
                self.assertIn("available", section)
                self.assertIsInstance(section["available"], bool)


if __name__ == "__main__":
    unittest.main()
