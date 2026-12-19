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
        self.assertIsNone(meter._safe_float(10**400))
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


ALLOWED_CATEGORIES = ("balanced", "high_performance", "power_saver", "ultimate_performance", "custom")
PROCESSOR_METRICS = ("percentProcessorTime", "actualFrequencyMhz", "performanceLimitFlags", "percentPerformanceLimit")
SUMMARY_METRICS = ("percentProcessorTime", "actualFrequencyMhz", "percentPerformanceLimit")
THERMAL_METRICS = ("highPrecisionTemperatureRaw", "throttleReasons", "percentPassiveLimit")

def _pick(obj, keys): return tuple(obj[key] for key in keys)

def _is_number(value): return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def _int_or_none(value): return value is None or (isinstance(value, int) and not isinstance(value, bool))

def _valid_arrays():
    return {
        "percentProcessorTime": {"0,0": 25.0, "0,1": 75.0}, "actualFrequencyMhz": {"0,0": 3000.0, "0,1": 2000.0},
        "performanceLimitFlags": {"0,0": 0.0, "0,1": 4.0}, "percentPerformanceLimit": {"0,0": 100.0, "0,1": 90.0},
        "highPrecisionTemperatureRaw": {"zoneA": 3432.0, "zoneB": 3300.0}, "throttleReasons": {"zoneA": 0.0, "zoneB": 2.0},
        "percentPassiveLimit": {"zoneA": 100.0, "zoneB": 90.0}, "energyPower": {"rapl_package0_pkg": 23509.39, "other": 1.0},
    }

class _FakePdh:
    def __init__(self, elapsed=0.01):
        self.query, self.closed, self.elapsed = object(), False, elapsed
        self.collect_calls, self.read_keys, self.collect_error, self.read_errors, self.arrays = 0, [], None, {}, {}
    def elapsed_since_collect(self): return self.elapsed
    def collect(self):
        self.collect_calls += 1
        return self.collect_error
    def read_array(self, key):
        self.read_keys.append(key)
        return ({}, self.read_errors[key]) if key in self.read_errors else (dict(self.arrays.get(key, {})), None)
    def close(self): self.closed, self.query = True, None

def _check_sections(tc, sample):
    tc.assertEqual((sample["schema"], set(sample)), (meter.SCHEMA, {"schema", "processor", "thermal", "energy", "powerScheme"}))
    for name, check in (("processor", _check_processor), ("thermal", _check_thermal), ("energy", _check_energy), ("powerScheme", _check_scheme)): check(tc, sample[name])
    json.dumps(sample, allow_nan=False)

def _check_processor(tc, section):
    tc.assertEqual((set(section), set(section["errors"])), ({"available", "efficiencyClassSource", "classes", "errors"}, {"efficiencyClass", *PROCESSOR_METRICS}))
    tc.assertTrue(isinstance(section["available"], bool) and isinstance(section["classes"], dict))
    tc.assertTrue(all(v is None or isinstance(v, str) for v in section["errors"].values()))
    cores = []
    for key, block in section["classes"].items():
        tc.assertTrue(key == "unknown" or key.isdigit())
        tc.assertTrue(set(block) == {"efficiencyClass", "logicalProcessorCount", "summary", "cores"} and block["logicalProcessorCount"] == len(block["cores"]) and _int_or_none(block["efficiencyClass"]))
        for name in SUMMARY_METRICS:
            tc.assertTrue(set(block["summary"][name]) == {"mean", "min", "max"} and all(v is None or _is_number(v) for v in block["summary"][name].values()))
        for core in block["cores"]:
            tc.assertEqual(set(core), {"logicalProcessor", *PROCESSOR_METRICS})
            tc.assertTrue(isinstance(core["logicalProcessor"], int) and core["logicalProcessor"] >= 0 and _int_or_none(core["performanceLimitFlags"]) and all(core[n] is None or _is_number(core[n]) for n in SUMMARY_METRICS))
            cores.append(core)
    if section["available"]:
        tc.assertTrue(not cores or any(c[n] is not None for c in cores for n in PROCESSOR_METRICS))
    else:
        for name in PROCESSOR_METRICS:
            tc.assertTrue(isinstance(section["errors"][name], str) and section["errors"][name])
        tc.assertTrue(all(c[n] is None for c in cores for n in PROCESSOR_METRICS))

def _check_thermal(tc, section):
    tc.assertEqual((set(section), set(section["errors"])), ({"available", "zones", "errors"}, {"zones", *THERMAL_METRICS}))
    tc.assertTrue(isinstance(section["available"], bool) and isinstance(section["zones"], list))
    tc.assertTrue(all(v is None or isinstance(v, str) for v in section["errors"].values()))
    tc.assertEqual([zone["zone"] for zone in section["zones"]], [f"z{i}" for i in range(len(section["zones"]))])
    for zone in section["zones"]:
        tc.assertEqual(set(zone), {"zone", "highPrecisionTemperatureRaw", "temperatureCelsius", "throttleReasons", "percentPassiveLimit"})
        raw, celsius = zone["highPrecisionTemperatureRaw"], zone["temperatureCelsius"]
        tc.assertTrue((raw is None or _is_number(raw)) and (celsius is None or _is_number(celsius)) and celsius == (None if raw is None else meter._temperature_celsius(raw)))
        tc.assertTrue(_int_or_none(zone["throttleReasons"]) and (zone["percentPassiveLimit"] is None or _is_number(zone["percentPassiveLimit"])))
    if not section["available"]:
        tc.assertTrue(isinstance(section["errors"]["zones"], str) and section["errors"]["zones"])
        for name in THERMAL_METRICS:
            tc.assertTrue(isinstance(section["errors"][name], str) and section["errors"][name])
            tc.assertTrue(all(zone[name] is None for zone in section["zones"]))
        tc.assertTrue(all(zone["temperatureCelsius"] is None for zone in section["zones"]))

def _check_energy(tc, section):
    tc.assertEqual(set(section), {"available", "powerMilliwatts", "error"})
    if section["available"]:
        tc.assertTrue(_is_number(section["powerMilliwatts"]) and section["powerMilliwatts"] >= 0.0 and section["error"] is None)
    else:
        tc.assertIsNone(section["powerMilliwatts"])
        tc.assertTrue(isinstance(section["error"], str) and section["error"])

def _check_scheme(tc, scheme):
    tc.assertEqual(set(scheme), {"available", "category", "changed", "changesSinceStart", "error"})
    tc.assertTrue(isinstance(scheme["available"], bool) and isinstance(scheme["changesSinceStart"], int) and scheme["changesSinceStart"] >= 0)
    if scheme["available"]:
        tc.assertTrue(scheme["category"] in ALLOWED_CATEGORIES and isinstance(scheme["changed"], bool) and scheme["error"] is None)
    else:
        tc.assertTrue(scheme["category"] is None and scheme["changed"] is None and isinstance(scheme["error"], str) and scheme["error"])

def _sample_with_patch(target, **kwargs):
    with mock.patch.object(meter, target, **kwargs):
        instance = meter.Meter()
        sample = instance.sample()
        instance.close()
    return sample

class TestMeterSimulation(unittest.TestCase):
    def test_read_array_retry_resets_size_and_count(self):
        import ctypes as c

        class Fmt(c.Structure):
            _fields_ = [("CStatus", c.c_uint32), ("doubleValue", c.c_double)]

        class Item(c.Structure):
            _fields_ = [("szName", c.c_wchar_p), ("FmtValue", Fmt)]

        query = meter._PdhQuery.__new__(meter._PdhQuery)
        query.observe = mock.Mock(PDH_CSTATUS_VALID_DATA=0, PDH_CSTATUS_NEW_DATA=1)
        query.observe._pdh_hex.side_effect = lambda s: f"0x{int(s) & 0xFFFFFFFF:08X}"
        query.query, query.closed, query.error = object(), False, None
        query.counters, query.errors, query._fmt, query._item_type = {"k": object()}, {}, 0x8200, Item
        calls, name = [], c.create_unicode_buffer("0,0")

        def fake_get_array(counter, fmt, size, count, buffer):
            calls.append((size._obj.value, count._obj.value, buffer is None))
            if len(calls) == 1:
                size._obj.value, count._obj.value = 8, 1
                return meter._PDH_MORE_DATA
            if len(calls) == 2:
                size._obj.value, count._obj.value = 64, 1
                return meter._PDH_MORE_DATA
            if buffer is None:
                size._obj.value, count._obj.value = 64, 1
                return meter._PDH_MORE_DATA
            item = c.cast(buffer.value, c.POINTER(Item))[0]
            item.szName = c.cast(name, c.c_wchar_p)
            item.FmtValue.CStatus, item.FmtValue.doubleValue = 0, 42.5
            return 0

        query._get_array = fake_get_array
        self.assertEqual(query.read_array("k"), ({"0,0": 42.5}, None))
        self.assertEqual(calls, [(0, 0, True), (8, 1, False), (0, 0, True), (64, 1, False)])

    def test_short_interval_deterministic_then_readback(self):
        fake = _FakePdh(0.01)
        fake.arrays = _valid_arrays()
        instance = blank_meter()
        instance._pdh, instance._cpu_set = fake, {(0, 0): 0, (0, 1): 1}
        with mock.patch.object(meter, "_read_active_power_scheme_guid", return_value=BALANCED):
            short = instance.sample()
            reason = f"sample interval below {meter.MIN_COLLECT_INTERVAL_S:g} s"
            _check_sections(self, short)
            self.assertEqual(
                ([short["processor"]["errors"]["percentProcessorTime"], short["thermal"]["errors"]["zones"], short["energy"]["error"]], short["thermal"]["zones"], list(short["processor"]["classes"]), fake.collect_calls, fake.read_keys, _pick(short["powerScheme"], ("available", "category", "changed"))),
                ([reason] * 3, [], ["0", "1"], 0, [], (True, "balanced", False)),
            )
            fake.elapsed = 0.2
            full = instance.sample()
            _check_sections(self, full)
            processor, thermal, energy, scheme = (full[k] for k in ("processor", "thermal", "energy", "powerScheme"))
            self.assertEqual(
                (fake.collect_calls, len(fake.read_keys), processor["efficiencyClassSource"], [processor["classes"][k]["logicalProcessorCount"] for k in ("0", "1")], processor["classes"]["1"]["summary"]["percentProcessorTime"]["mean"], [_pick(c, ("logicalProcessor", *PROCESSOR_METRICS)) for k in ("0", "1") for c in processor["classes"][k]["cores"]], thermal["available"], [_pick(z, ("zone", "highPrecisionTemperatureRaw", "temperatureCelsius", "throttleReasons", "percentPassiveLimit")) for z in thermal["zones"]], _pick(energy, ("available", "powerMilliwatts", "error")), _pick(scheme, ("available", "changed", "changesSinceStart"))),
                (1, 8, "GetSystemCpuSetInformation", [1, 1], 75.0, [(0, 25.0, 3000.0, 0, 100.0), (1, 75.0, 2000.0, 4, 90.0)], True, [("z0", 3432.0, 70.05, 0, 100.0), ("z1", 3300.0, 56.85, 2, 90.0)], (True, 23509.39, None), (True, False, 0)),
            )
            self.assertNotIn("zoneA", json.dumps(thermal, allow_nan=False))
            fake.elapsed, fake.collect_error = 0.2, "PdhCollectQueryData PDH_STATUS 0xC0000BC6"
            failed = instance.sample()
            _check_sections(self, failed)
            self.assertEqual((failed["energy"]["error"], [z["zone"] for z in failed["thermal"]["zones"]], fake.collect_calls, len(fake.read_keys)), (fake.collect_error, ["z0", "z1"], 2, 8))
            fake.collect_error = None
            recovered = instance.sample()
            self.assertEqual([recovered[k]["available"] for k in ("processor", "thermal", "energy")] + [z["zone"] for z in recovered["thermal"]["zones"]], [True, True, True, "z0", "z1"])
            fake.elapsed = 0.2
            fake.read_errors = {"highPrecisionTemperatureRaw": "PdhGetFormattedCounterArrayW PDH_STATUS 0x0"}
            partial = instance.sample()
            self.assertEqual((partial["thermal"]["available"], partial["thermal"]["errors"]["highPrecisionTemperatureRaw"], [z["zone"] for z in partial["thermal"]["zones"]], _pick(partial["thermal"]["zones"][0], THERMAL_METRICS), partial["thermal"]["zones"][0]["temperatureCelsius"]), (True, fake.read_errors["highPrecisionTemperatureRaw"], ["z0", "z1"], (None, 0, 100.0), None))

    def test_real_construction_degrades_when_observe_unavailable(self):
        sample = _sample_with_patch("_load_observe", side_effect=RuntimeError("observe bindings unavailable (ImportError)"))
        _check_sections(self, sample)
        self.assertIn("observe bindings unavailable" if sys.platform == "win32" else "Windows only", sample["energy"]["error"])

    def test_real_construction_degrades_when_pdh_query_unavailable(self):
        dead = mock.Mock(query=None, closed=False, error="PdhOpenQueryW PDH_STATUS 0xC0000BBC")
        sample = _sample_with_patch("_PdhQuery", return_value=dead)
        _check_sections(self, sample)
        expected = dead.error if sys.platform == "win32" else "Windows only"
        self.assertEqual(_pick(sample["energy"], ("error",)) + _pick(sample["processor"]["errors"], ("percentProcessorTime",)), (expected, expected))

class TestMeterLive(unittest.TestCase):
    def test_live_sample_readback_or_missing_semantics(self):
        with meter.Meter() as live:
            json.dumps(live.sample(), allow_nan=False)
            time.sleep(0.1)
            sample = live.sample()
        closed = live.sample()
        _check_sections(self, sample)
        _check_sections(self, closed)
        self.assertEqual(
            ([closed[k]["available"] for k in ("processor", "thermal", "energy", "powerScheme")], closed["processor"]["classes"], closed["thermal"]["zones"], closed["processor"]["errors"]["percentProcessorTime"], closed["thermal"]["errors"]["zones"], closed["energy"]["error"], closed["powerScheme"]["error"]),
            ([False] * 4, {}, [], "meter closed", "meter closed", "meter closed", "meter closed"),
        )
        dumped = json.dumps(sample, allow_nan=False)
        self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", dumped))
        self.assertNotIn("\\\\", dumped)
        self.assertIsNone(re.search(r"\{?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}?", dumped))
