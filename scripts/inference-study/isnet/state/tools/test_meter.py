"""Offline and lightweight live tests for the read-only CPU-state meter."""

from __future__ import annotations

import json
import math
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


ALLOWED_CATEGORIES = (
    "balanced",
    "high_performance",
    "power_saver",
    "ultimate_performance",
    "custom",
)
PROCESSOR_METRICS = (
    "percentProcessorTime",
    "actualFrequencyMhz",
    "performanceLimitFlags",
    "percentPerformanceLimit",
)


def _is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _valid_arrays():
    return {
        "percentProcessorTime": {"0,0": 25.0, "0,1": 75.0},
        "actualFrequencyMhz": {"0,0": 3000.0, "0,1": 2000.0},
        "performanceLimitFlags": {"0,0": 0.0, "0,1": 4.0},
        "percentPerformanceLimit": {"0,0": 100.0, "0,1": 90.0},
        "highPrecisionTemperatureRaw": {"zoneA": 3432.0, "zoneB": 3300.0},
        "throttleReasons": {"zoneA": 0.0, "zoneB": 2.0},
        "percentPassiveLimit": {"zoneA": 100.0, "zoneB": 90.0},
        "energyPower": {"rapl_package0_pkg": 23509.39, "other": 1.0},
    }


class _FakePdh:
    """Independent deterministic stand-in for meter._PdhQuery."""

    def __init__(self, elapsed=0.01):
        self.query = object()
        self.closed = False
        self.error = None
        self.elapsed = elapsed
        self.collect_calls = 0
        self.read_keys = []
        self.collect_error = None
        self.read_errors = {}
        self.arrays = {}

    def elapsed_since_collect(self):
        return self.elapsed

    def collect(self):
        self.collect_calls += 1
        return self.collect_error

    def read_array(self, key):
        self.read_keys.append(key)
        if key in self.read_errors:
            return {}, self.read_errors[key]
        return dict(self.arrays.get(key, {})), None

    def close(self):
        self.closed = True
        self.query = None


class _DeadPdh:
    query = None
    closed = False
    error = "PdhOpenQueryW PDH_STATUS 0xC0000BBC"

    def close(self):
        self.closed = True


class TestMeterSimulation(unittest.TestCase):
    def _simulated_meter(self, fake):
        instance = blank_meter()
        instance._pdh = fake
        instance._cpu_set = {(0, 0): 0, (0, 1): 1}
        return instance

    def _assert_degraded_sections(self, sample):
        json.dumps(sample, allow_nan=False)
        self.assertEqual(sample["schema"], meter.SCHEMA)
        processor = sample["processor"]
        self.assertFalse(processor["available"])
        for metric in PROCESSOR_METRICS:
            self.assertTrue(
                isinstance(processor["errors"][metric], str)
                and processor["errors"][metric]
            )
        for block in processor["classes"].values():
            for core in block["cores"]:
                for metric in PROCESSOR_METRICS:
                    self.assertIsNone(core[metric])
        thermal = sample["thermal"]
        self.assertFalse(thermal["available"])
        self.assertTrue(
            isinstance(thermal["errors"]["zones"], str)
            and thermal["errors"]["zones"]
        )
        for metric in (
            "highPrecisionTemperatureRaw",
            "throttleReasons",
            "percentPassiveLimit",
        ):
            self.assertTrue(
                isinstance(thermal["errors"][metric], str)
                and thermal["errors"][metric]
            )
        for zone in thermal["zones"]:
            self.assertIsNone(zone["highPrecisionTemperatureRaw"])
            self.assertIsNone(zone["temperatureCelsius"])
            self.assertIsNone(zone["throttleReasons"])
            self.assertIsNone(zone["percentPassiveLimit"])
        energy = sample["energy"]
        self.assertFalse(energy["available"])
        self.assertIsNone(energy["powerMilliwatts"])
        self.assertTrue(isinstance(energy["error"], str) and energy["error"])

    def _assert_scheme_shape(self, scheme):
        self.assertEqual(
            set(scheme),
            {"available", "category", "changed", "changesSinceStart", "error"},
        )
        self.assertIsInstance(scheme["available"], bool)
        self.assertIsInstance(scheme["changesSinceStart"], int)
        self.assertGreaterEqual(scheme["changesSinceStart"], 0)
        if scheme["available"]:
            self.assertIn(scheme["category"], ALLOWED_CATEGORIES)
            self.assertIsInstance(scheme["changed"], bool)
            self.assertIsNone(scheme["error"])
        else:
            self.assertIsNone(scheme["category"])
            self.assertIsNone(scheme["changed"])
            self.assertTrue(isinstance(scheme["error"], str) and scheme["error"])

    def test_short_interval_deterministic_then_readback(self):
        fake = _FakePdh(elapsed=0.01)
        fake.arrays = _valid_arrays()
        instance = self._simulated_meter(fake)
        with mock.patch.object(
            meter, "_read_active_power_scheme_guid", return_value=BALANCED
        ):
            short = instance.sample()
            self._assert_degraded_sections(short)
            reason = f"sample interval below {meter.MIN_COLLECT_INTERVAL_S:g} s"
            self.assertEqual(
                short["processor"]["errors"]["percentProcessorTime"], reason
            )
            self.assertEqual(short["thermal"]["errors"]["zones"], reason)
            self.assertEqual(short["energy"]["error"], reason)
            self.assertEqual(short["thermal"]["zones"], [])
            self.assertEqual(list(short["processor"]["classes"]), ["0", "1"])
            self.assertEqual(fake.collect_calls, 0)
            self.assertEqual(fake.read_keys, [])
            self.assertTrue(short["powerScheme"]["available"])
            self.assertEqual(short["powerScheme"]["category"], "balanced")
            self.assertFalse(short["powerScheme"]["changed"])

            fake.elapsed = 0.2
            full = instance.sample()
        json.dumps(full, allow_nan=False)
        self.assertEqual(fake.collect_calls, 1)
        self.assertEqual(len(fake.read_keys), 8)
        processor = full["processor"]
        self.assertTrue(processor["available"])
        self.assertEqual(
            processor["efficiencyClassSource"], "GetSystemCpuSetInformation"
        )
        class0 = processor["classes"]["0"]
        class1 = processor["classes"]["1"]
        self.assertEqual(class0["logicalProcessorCount"], 1)
        self.assertEqual(
            class0["cores"][0],
            {
                "logicalProcessor": 0,
                "percentProcessorTime": 25.0,
                "actualFrequencyMhz": 3000.0,
                "performanceLimitFlags": 0,
                "percentPerformanceLimit": 100.0,
            },
        )
        self.assertEqual(class1["cores"][0]["logicalProcessor"], 1)
        self.assertEqual(class1["cores"][0]["percentProcessorTime"], 75.0)
        self.assertEqual(class1["cores"][0]["performanceLimitFlags"], 4)
        self.assertEqual(
            class1["summary"]["percentProcessorTime"]["mean"], 75.0
        )
        thermal = full["thermal"]
        self.assertTrue(thermal["available"])
        self.assertEqual([zone["zone"] for zone in thermal["zones"]], ["z0", "z1"])
        self.assertNotIn("zoneA", json.dumps(thermal, allow_nan=False))
        self.assertEqual(thermal["zones"][0]["highPrecisionTemperatureRaw"], 3432.0)
        self.assertEqual(thermal["zones"][0]["temperatureCelsius"], 70.05)
        self.assertEqual(thermal["zones"][0]["throttleReasons"], 0)
        self.assertEqual(thermal["zones"][0]["percentPassiveLimit"], 100.0)
        self.assertEqual(thermal["zones"][1]["temperatureCelsius"], 56.85)
        self.assertEqual(thermal["zones"][1]["throttleReasons"], 2)
        self.assertEqual(thermal["zones"][1]["percentPassiveLimit"], 90.0)
        energy = full["energy"]
        self.assertTrue(energy["available"])
        self.assertEqual(energy["powerMilliwatts"], 23509.39)
        self.assertIsNone(energy["error"])
        self.assertTrue(full["powerScheme"]["available"])
        self.assertFalse(full["powerScheme"]["changed"])
        self.assertEqual(full["powerScheme"]["changesSinceStart"], 0)

        fake.elapsed = 0.2
        fake.collect_error = "PdhCollectQueryData PDH_STATUS 0xC0000BC6"
        with mock.patch.object(
            meter, "_read_active_power_scheme_guid", return_value=BALANCED
        ):
            failed = instance.sample()
        self._assert_degraded_sections(failed)
        self.assertEqual(failed["energy"]["error"], fake.collect_error)
        self.assertEqual(
            [zone["zone"] for zone in failed["thermal"]["zones"]], ["z0", "z1"]
        )
        self.assertEqual(fake.collect_calls, 2)
        self.assertEqual(len(fake.read_keys), 8)

        fake.collect_error = None
        fake.elapsed = 0.2
        with mock.patch.object(
            meter, "_read_active_power_scheme_guid", return_value=BALANCED
        ):
            recovered = instance.sample()
        self.assertTrue(recovered["processor"]["available"])
        self.assertTrue(recovered["thermal"]["available"])
        self.assertTrue(recovered["energy"]["available"])
        self.assertEqual(
            [zone["zone"] for zone in recovered["thermal"]["zones"]], ["z0", "z1"]
        )

        fake.elapsed = 0.2
        fake.read_errors = {
            "highPrecisionTemperatureRaw": "PdhGetFormattedCounterArrayW PDH_STATUS 0x0"
        }
        with mock.patch.object(
            meter, "_read_active_power_scheme_guid", return_value=BALANCED
        ):
            partial = instance.sample()
        self.assertTrue(partial["thermal"]["available"])
        self.assertEqual(
            partial["thermal"]["errors"]["highPrecisionTemperatureRaw"],
            fake.read_errors["highPrecisionTemperatureRaw"],
        )
        self.assertEqual(
            [zone["zone"] for zone in partial["thermal"]["zones"]], ["z0", "z1"]
        )
        self.assertIsNone(partial["thermal"]["zones"][0]["highPrecisionTemperatureRaw"])
        self.assertIsNone(partial["thermal"]["zones"][0]["temperatureCelsius"])
        self.assertEqual(partial["thermal"]["zones"][0]["throttleReasons"], 0)
        self.assertEqual(partial["thermal"]["zones"][0]["percentPassiveLimit"], 100.0)

    def test_real_construction_degrades_when_observe_unavailable(self):
        with mock.patch.object(
            meter,
            "_load_observe",
            side_effect=RuntimeError("observe bindings unavailable (ImportError)"),
        ):
            instance = meter.Meter()
            sample = instance.sample()
            instance.close()
        self._assert_degraded_sections(sample)
        expected = (
            "observe bindings unavailable"
            if sys.platform == "win32"
            else "Windows only"
        )
        self.assertIn(expected, sample["energy"]["error"])
        self._assert_scheme_shape(sample["powerScheme"])

    def test_real_construction_degrades_when_pdh_query_unavailable(self):
        with mock.patch.object(meter, "_PdhQuery", return_value=_DeadPdh()):
            instance = meter.Meter()
            sample = instance.sample()
            instance.close()
        self._assert_degraded_sections(sample)
        expected = _DeadPdh.error if sys.platform == "win32" else "Windows only"
        self.assertEqual(sample["energy"]["error"], expected)
        self.assertEqual(
            sample["processor"]["errors"]["percentProcessorTime"], expected
        )
        self._assert_scheme_shape(sample["powerScheme"])


class TestMeterLive(unittest.TestCase):
    """Low-overhead live readback or missing semantics (never load/sensor-gated)."""

    def _check_processor(self, section):
        self.assertEqual(
            set(section),
            {"available", "efficiencyClassSource", "classes", "errors"},
        )
        self.assertIsInstance(section["available"], bool)
        self.assertIsInstance(section["classes"], dict)
        self.assertEqual(
            set(section["errors"]),
            {"efficiencyClass", *PROCESSOR_METRICS},
        )
        for value in section["errors"].values():
            self.assertTrue(value is None or isinstance(value, str))
        cores = []
        for key, block in section["classes"].items():
            self.assertTrue(key == "unknown" or key.isdigit())
            self.assertEqual(
                set(block),
                {"efficiencyClass", "logicalProcessorCount", "summary", "cores"},
            )
            self.assertEqual(block["logicalProcessorCount"], len(block["cores"]))
            self.assertTrue(
                block["efficiencyClass"] is None
                or (
                    isinstance(block["efficiencyClass"], int)
                    and not isinstance(block["efficiencyClass"], bool)
                )
            )
            for metric in (
                "percentProcessorTime",
                "actualFrequencyMhz",
                "percentPerformanceLimit",
            ):
                summary = block["summary"][metric]
                self.assertEqual(set(summary), {"mean", "min", "max"})
                for value in summary.values():
                    self.assertTrue(value is None or _is_number(value))
            for core in block["cores"]:
                self.assertEqual(
                    set(core),
                    {"logicalProcessor", *PROCESSOR_METRICS},
                )
                self.assertIsInstance(core["logicalProcessor"], int)
                self.assertGreaterEqual(core["logicalProcessor"], 0)
                for metric in (
                    "percentProcessorTime",
                    "actualFrequencyMhz",
                    "percentPerformanceLimit",
                ):
                    self.assertTrue(
                        core[metric] is None or _is_number(core[metric])
                    )
                flags = core["performanceLimitFlags"]
                self.assertTrue(
                    flags is None
                    or (isinstance(flags, int) and not isinstance(flags, bool))
                )
                cores.append(core)
        if section["available"]:
            if cores:
                self.assertTrue(
                    any(
                        core[metric] is not None
                        for core in cores
                        for metric in PROCESSOR_METRICS
                    )
                )
        else:
            for metric in PROCESSOR_METRICS:
                self.assertTrue(
                    isinstance(section["errors"][metric], str)
                    and section["errors"][metric]
                )
            for core in cores:
                for metric in PROCESSOR_METRICS:
                    self.assertIsNone(core[metric])

    def _check_thermal(self, section):
        self.assertEqual(set(section), {"available", "zones", "errors"})
        self.assertIsInstance(section["available"], bool)
        self.assertIsInstance(section["zones"], list)
        thermal_metrics = (
            "highPrecisionTemperatureRaw",
            "throttleReasons",
            "percentPassiveLimit",
        )
        self.assertEqual(set(section["errors"]), {"zones", *thermal_metrics})
        for value in section["errors"].values():
            self.assertTrue(value is None or isinstance(value, str))
        labels = []
        for zone in section["zones"]:
            self.assertEqual(
                set(zone),
                {
                    "zone",
                    "highPrecisionTemperatureRaw",
                    "temperatureCelsius",
                    "throttleReasons",
                    "percentPassiveLimit",
                },
            )
            self.assertRegex(zone["zone"], r"^z\d+$")
            labels.append(zone["zone"])
            raw = zone["highPrecisionTemperatureRaw"]
            self.assertTrue(raw is None or _is_number(raw))
            self.assertTrue(
                zone["temperatureCelsius"] is None
                or _is_number(zone["temperatureCelsius"])
            )
            if raw is None:
                self.assertIsNone(zone["temperatureCelsius"])
            else:
                self.assertAlmostEqual(
                    zone["temperatureCelsius"],
                    meter._temperature_celsius(raw),
                    places=6,
                )
            throttle = zone["throttleReasons"]
            self.assertTrue(
                throttle is None
                or (isinstance(throttle, int) and not isinstance(throttle, bool))
            )
            self.assertTrue(
                zone["percentPassiveLimit"] is None
                or _is_number(zone["percentPassiveLimit"])
            )
        self.assertEqual(len(labels), len(set(labels)))
        if not section["available"]:
            self.assertTrue(
                isinstance(section["errors"]["zones"], str)
                and section["errors"]["zones"]
            )
            for metric in thermal_metrics:
                self.assertTrue(
                    isinstance(section["errors"][metric], str)
                    and section["errors"][metric]
                )
            for zone in section["zones"]:
                self.assertIsNone(zone["highPrecisionTemperatureRaw"])
                self.assertIsNone(zone["temperatureCelsius"])
                self.assertIsNone(zone["throttleReasons"])
                self.assertIsNone(zone["percentPassiveLimit"])

    def _check_energy(self, section):
        self.assertEqual(set(section), {"available", "powerMilliwatts", "error"})
        if section["available"]:
            self.assertTrue(_is_number(section["powerMilliwatts"]))
            self.assertGreaterEqual(section["powerMilliwatts"], 0.0)
            self.assertIsNone(section["error"])
        else:
            self.assertIsNone(section["powerMilliwatts"])
            self.assertTrue(isinstance(section["error"], str) and section["error"])

    def _check_scheme(self, scheme):
        self.assertEqual(
            set(scheme),
            {"available", "category", "changed", "changesSinceStart", "error"},
        )
        self.assertIsInstance(scheme["available"], bool)
        self.assertIsInstance(scheme["changesSinceStart"], int)
        self.assertGreaterEqual(scheme["changesSinceStart"], 0)
        if scheme["available"]:
            self.assertIn(scheme["category"], ALLOWED_CATEGORIES)
            self.assertIsInstance(scheme["changed"], bool)
            self.assertIsNone(scheme["error"])
        else:
            self.assertIsNone(scheme["category"])
            self.assertIsNone(scheme["changed"])
            self.assertTrue(isinstance(scheme["error"], str) and scheme["error"])

    def test_live_sample_readback_or_missing_semantics(self):
        with meter.Meter() as live:
            warmup = live.sample()
            json.dumps(warmup, allow_nan=False)
            time.sleep(0.1)
            sample = live.sample()
        closed = live.sample()
        for value in (sample, closed):
            json.dumps(value, allow_nan=False)
        self.assertEqual(sample["schema"], meter.SCHEMA)
        self.assertEqual(
            set(sample),
            {"schema", "processor", "thermal", "energy", "powerScheme"},
        )
        self._check_processor(sample["processor"])
        self._check_thermal(sample["thermal"])
        self._check_energy(sample["energy"])
        self._check_scheme(sample["powerScheme"])
        self.assertEqual(closed["schema"], meter.SCHEMA)
        for key in ("processor", "thermal", "energy", "powerScheme"):
            self.assertFalse(closed[key]["available"])
        self.assertEqual(closed["processor"]["classes"], {})
        self.assertEqual(
            closed["processor"]["errors"]["percentProcessorTime"], "meter closed"
        )
        self.assertEqual(closed["thermal"]["zones"], [])
        self.assertEqual(closed["thermal"]["errors"]["zones"], "meter closed")
        self.assertIsNone(closed["energy"]["powerMilliwatts"])
        self.assertEqual(closed["energy"]["error"], "meter closed")
        self.assertIsNone(closed["powerScheme"]["category"])
        self.assertEqual(closed["powerScheme"]["error"], "meter closed")
        dumped = json.dumps(sample, allow_nan=False)
        self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", dumped))
        self.assertNotIn("\\\\", dumped)
        self.assertIsNone(
            re.search(
                r"\{?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}?",
                dumped,
            )
        )


if __name__ == "__main__":
    unittest.main()
