#!/usr/bin/env python3
"""Static synthetic tests for DIR-23 diagnostics."""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import unittest

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent

try:
    from . import diag23  # noqa: E402
except ImportError:
    _spec = importlib.util.spec_from_file_location(
        "_diag23_local", _HERE / "diag23.py")
    if _spec is None or _spec.loader is None:
        raise RuntimeError("cannot load diag23")
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    diag23 = _module


def _load_local(name):
    try:
        return __import__("diag23." + name, fromlist=[name])
    except ImportError:
        _spec = importlib.util.spec_from_file_location(
            "_diag23_" + name, _HERE / (name + ".py"))
        if _spec is None or _spec.loader is None:
            raise RuntimeError("cannot load " + name)
        _module = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_module)
        return _module


device_diag = _load_local("device_diag")
device_replay = _load_local("device_replay")

_INITIAL_SYS_PATH = list(sys.path)


def _engine_label(pid, eng, kind, low=0xabcd, phys=0):
    return (
        "pid_%d_luid_0x00000000_0x%08x_phys_%d_eng_%d_engtype_%s"
        % (pid, low, phys, eng, kind)
    )


def _memory_label(pid, low=0xabcd, phys=0):
    return "pid_%d_luid_0x00000000_0x%08x_phys_%d" % (pid, low, phys)


def _node_counters(other=False, missing_old=False, invalid=False,
                   alias=False, low=0xabcd, other_low=0x1234):
    a = _engine_label(100, 1, "Compute", low)
    b = _engine_label(200, 2, "3D", low)
    ma = _memory_label(100, low)
    mb = _memory_label(200, low)
    use = {a: 40.0, b: 10.0}
    ticks = {a: 4_000_000.0, b: 1_000_000.0}
    old = {a: 0.0, b: 0.0}
    dedicated = {ma: 100 << 20, mb: 200 << 20}
    shared = {ma: 5 << 20, mb: 20 << 20}
    groups = {100: "study", 200: "browser"}
    if other:
        oa = _engine_label(900, 3, "Compute", other_low)
        om = _memory_label(900, other_low)
        use[oa] = 99.0
        ticks[oa] = 9_900_000.0
        old[oa] = 0.0
        dedicated[om] = 999 << 20
        shared[om] = 99 << 20
    if missing_old:
        old.pop(b)
    if invalid:
        use[a] = 120.0
        ticks[a] = 12_000_000.0
    if alias:
        c = _engine_label(100, 1, "3D", low)
        use[c] = 5.0
        ticks[c] = 500_000.0
        old[c] = 0.0
    return use, ticks, old, dedicated, shared, groups


def _admission_points(count, free=4507, gpu=14, cpu=29, temp=60,
                      free_list=None):
    rows = []
    for i in range(count):
        value = free_list[i] if free_list is not None else free
        rows.append([
            i * 10 ** 9, value, gpu, temp, True, True, True, cpu, True])
    return rows


def _quiet_points(count, free=5000, gpu=14, cpu=29, temp=60,
                  free_list=None):
    rows = []
    for i in range(count):
        value = free_list[i] if free_list is not None else free
        rows.append([
            i * 5000, value, gpu, temp, True, True, True, cpu, True])
    return rows


def _dense_points(count, free=5000, gpu=14, cpu=29, temp=60,
                  free_list=None):
    rows = []
    for i in range(count):
        value = free_list[i] if free_list is not None else free
        rows.append([
            i * 10 ** 9, value, gpu, temp, True, True, True, cpu, True])
    return rows


def _clock_row(plan=550_000_000, sleep_start=0, wake=560_000_000,
               lock_ms=1, read_ms=1, read_thread_ms=0.2, diag_ms=10):
    lock_start = wake
    lock_end = lock_start + int(lock_ms * 1e6)
    read_start = lock_end
    read_end = read_start + int(read_ms * 1e6)
    diag_start = read_end
    diag_end = diag_start + int(diag_ms * 1e6)
    return {
        "plan": plan,
        "sleepStart": sleep_start,
        "wake": wake,
        "lockStart": lock_start,
        "lockEnd": lock_end,
        "readStart": read_start,
        "readThread": int(read_thread_ms * 1e6),
        "readEnd": read_end,
        "diagStart": diag_start,
        "diagEnd": diag_end,
    }


def _clock_rows(count=24):
    rows = [
        _clock_row(plan=0, sleep_start=0, wake=0, lock_ms=1,
                   read_ms=1, read_thread_ms=0.2, diag_ms=10)
    ]
    for i in range(1, count):
        sleep_start = i * 1_000_000_000
        rows.append(_clock_row(
            plan=550_000_000, sleep_start=sleep_start,
            wake=sleep_start + 550_000_000, lock_ms=1, read_ms=1,
            read_thread_ms=0.2, diag_ms=10 + (i % 3)))
    return rows


def _valid_trace():
    return {
        "firstMs": 1000,
        "gapMs": 300,
        "preOpenMax": 5000,
        "openSettled": 5000,
        "settledRows": [
            [0.0, 5000], [0.2, 5000], [0.4, 5000],
            [0.6, 5000], [0.8, 5000], [1.0, 5000],
        ],
        "settledEnd": 1.0,
        "quietRows": _admission_points(24),
        "quietRowsMs": _quiet_points(6),
        "denseRowsNs": _dense_points(12),
        "clocks": _clock_rows(24),
    }


def _timeline_fixture():
    log = diag23.synthetic_panel()
    trace = _valid_trace()
    rows, clocks = [], []
    last = 0
    gap = 1_500_000_000
    for index, sample in enumerate(log["samples"]):
        end = last + gap
        row = [end, 5000, 25, 60, True, True, True, 5.0, True]
        plan = 550_000_000 if index else 0
        wake = last + plan
        clock = {
            "plan": plan,
            "sleepStart": last,
            "wake": wake,
            "lockStart": wake,
            "lockEnd": wake + 1_000_000,
            "readStart": wake + 1_000_000,
            "readEnd": end - 25_000_000,
            "readThread": 15_625_000,
            "diagStart": end - 25_000_000,
            "diagEnd": end - 25_000_000
            + (10 + (index % 3)) * 1_000_000,
        }
        sample["stage"] = "quiet"
        sample["source"] = row[1:-1]
        sample["stamp"] = end / 1e9 - 0.022
        sample["skew"] = 0.001
        sample["interval"] = gap / 1e9
        rows.append(row)
        clocks.append(clock)
        last = end
    trace["quietRows"] = rows
    trace["clocks"] = clocks
    return log, trace


class TestInterfaceAndHygiene(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        payload = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, diag23.interface_list())
        self.assertEqual(payload["schema"], "diag23-interface-v1")
        self.assertEqual(payload["module"], "diag23")
        self.assertEqual(payload["reused_versions"], ["18", "19", "20"])
        self.assertTrue(payload["no_fourth_version"])
        self.assertFalse(payload["fourth_version"])
        self.assertEqual(payload["fixed_workload_versions"], ["18", "19", "20"])
        self.assertEqual(payload["fixed_workload_mode"], "exact")
        self.assertEqual(payload["expected_group"], "study")
        self.assertEqual(payload["bounds"]["max_points"], 24)
        self.assertEqual(payload["bounds"]["max_attempts"], 1)
        self.assertEqual(payload["bounds"]["workload_units_per_version"], 1)
        self.assertEqual(payload["bounds"]["floor_mib"], 4507)
        self.assertEqual(payload["bounds"]["high_floor_mib"], 5630)
        self.assertEqual(payload["bounds"]["low_frequency_mhz"], 300)
        self.assertEqual(payload["bounds"]["reserve_mib"], 1536)
        self.assertEqual(payload["bounds"]["streaming_budget_bytes"],
                         4 * 1024 * 1024)
        self.assertEqual(payload["bounds"]["resident_cap_bytes"],
                         256 * 1024 * 1024)
        self.assertFalse(payload["admission_authority"])
        self.assertTrue(payload["hard_protections_preserved"])
        self.assertFalse(payload["hard_protections_relaxed"])
        self.assertTrue(payload["no_reconstruction"])
        self.assertTrue(payload["no_app_attribution"])
        self.assertTrue(payload["no_causality_claim"])
        self.assertTrue(payload["static_synthetic_only"])
        self.assertFalse(payload["dynamic_execution"])
        self.assertFalse(payload["network"])
        self.assertFalse(payload["device"])
        self.assertTrue(payload["model_only"])
        self.assertFalse(payload["measured"])
        self.assertFalse(payload["private_material"])
        self.assertFalse(payload["raw_logs"])
        self.assertFalse(payload["process_or_connection_info"])
        self.assertIn("experiment_gate.py", payload["coordinator_gate"])
        self.assertIn("unknown", payload["usage_peak"])
        self.assertIn("blank", payload["usage_peak"])
        self.assertIn(
            "fixed_workload_diagnostic(stats_by_version, telemetry, "
            "trace=None)", payload["api"])
        self.assertIn("device_part_interface()", payload["api"])
        device = payload["device_part"]
        self.assertEqual(device, diag23.device_part_interface())
        self.assertEqual(device["schema"],
                         "diag23-device-part-interface-v1")
        self.assertFalse(device["authorized"])
        self.assertFalse(device["dynamic_execution"])
        self.assertTrue(device["static_only"])
        self.assertEqual(device["preserved_versions"], ["18", "19", "20"])
        self.assertTrue(device["no_fourth_version"])
        self.assertTrue(device["existing_versions_unchanged"])
        self.assertTrue(device["foreground_workload"]["fixed_same_workload"])
        self.assertEqual(device["foreground_workload"]["versions"],
                         ["18", "19", "20"])
        self.assertEqual(device["fixed_bytes"]["output_bytes"], 3145728)
        self.assertEqual(device["arms"]["I"], "idle")
        self.assertIn("legal admission", device["arms"]["N"])
        self.assertIn("second queue", device["arms"]["C"])
        self.assertEqual(device["three_consecutive_points"],
                         {"I": 3, "N": 3})
        self.assertTrue(device["legal_admission_required"])
        self.assertEqual(device["contention"]["scope"], "same_process")
        self.assertTrue(device["contention"]["bounded"])
        self.assertTrue(device["contention"]["second_queue"])
        self.assertTrue(device["contention"]["light_contention"])
        self.assertFalse(device["contention"]["changes_existing_versions"])
        self.assertTrue(device["overlap_rule"]["requires_actual_overlap"])
        self.assertTrue(device["overlap_rule"]["requires_second_queue"])
        self.assertTrue(device["overlap_rule"]["no_overlap_not_counted"])
        self.assertTrue(
            device["overlap_rule"]["missing_timestamps_not_counted"])
        self.assertEqual(
            device["overlap_rule"]["scope"],
            "command_window_top_bottom_timestamp_intersection")
        self.assertFalse(
            device["overlap_rule"]["execution_unit_parallelism_proven"])
        self.assertFalse(
            device["stats_verification"]["handshake_verified_in_stats"])
        self.assertFalse(
            device["stats_verification"]["output_verified_in_stats"])
        for field in ("device_timestamp_span",
                      "foreground_launch_to_complete", "throughput",
                      "actual_queue_latency", "submit_to_reclaim",
                      "nested_wait", "exit_full_path"):
            self.assertIn(field, device["measurement_fields"])
        self.assertIn("never estimated", device["unmeasurable_policy"])
        self.assertEqual(
            device["sampling_policy"]["design_required"], "ABBABAAB")
        self.assertTrue(
            device["sampling_policy"]["independent_on_off_required"])
        self.assertTrue(
            device["sampling_policy"]["legacy_5ms_required"])
        self.assertTrue(
            device["sampling_policy"]["pair_open_interval_5pct_required"])
        self.assertFalse(device["sampling_policy"]["proves_passed"])
        self.assertFalse(device["sampling_policy"]["measured_here"])
        self.assertFalse(
            device["prerequisite_policy"]["proves_passed"])
        self.assertFalse(device["prerequisite_policy"]["measured_here"])
        self.assertIsNone(device["nullable_fields"]["gpu_timestamps"])
        self.assertIsNone(device["nullable_fields"]["queue_latency"])
        self.assertIn("never estimated",
                      device["nullable_fields"]["policy"])
        self.assertFalse(device["admission_authority"])
        self.assertFalse(device["hard_protections_relaxed"])
        self.assertFalse(device["measured"])
        self.assertFalse(device["raw_logs"])
        self.assertFalse(device["process_or_connection_info"])

    def test_hygiene_no_paths_or_forbidden_tokens(self):
        abs_re = re.compile(
            r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|"
            r"(?<![A-Za-z0-9_.:-])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)")
        files = (
            _HERE / "diag23.py", _HERE / "test_diag23.py",
            _HERE / "p0_summary.py", _HERE / "device_diag.py",
            _HERE / "device_replay.py", _HERE / "interface.json",
            _HERE / "README.md",
        )
        for path in files:
            text = path.read_text(encoding="utf-8")
            body = "\n".join(
                line for line in text.splitlines()
                if not line.startswith("#!"))
            self.assertIsNone(abs_re.search(body), path.name)
            for token in ("input" + "_file", "output" + "_file",
                          "device" + "_name"):
                self.assertNotIn(token, text, path.name)
        source = (_HERE / "diag23.py").read_text(encoding="utf-8")
        for token in ("subprocess", "socket", "urllib", "requests",
                      "ctypes", "os.system", "http",
                      ".write_text(", ".write_bytes(", "open("):
            self.assertNotIn(token, source, token)

    def test_imports_do_not_pollute_sys_path(self):
        before = list(sys.path)
        diag23._load_module("load16")
        self.assertEqual(sys.path, before)
        with self.assertRaises(ImportError):
            diag23._load_module("diag23_missing_module_for_test")
        self.assertEqual(sys.path, before)
        self.assertEqual(diag23.load16.__name__, "load16")
        self.assertEqual(diag23.test_oracle19.__name__, "test_oracle19")
        self.assertEqual(diag23.iir22.__name__, "iir22.iir22")
        self.assertEqual(sys.path, _INITIAL_SYS_PATH)

    def test_main_prints_expected_payload(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            diag23.main()
        payload = json.loads(buffer.getvalue())
        self.assertEqual(
            set(payload),
            {"interface", "fixed_workload", "clean_diagnostic",
             "interference_counterexample"})
        self.assertEqual(payload["interface"], diag23.interface_list())
        self.assertEqual(
            payload["clean_diagnostic"]["verdict"], "clean")
        self.assertTrue(
            payload["interference_counterexample"]["expected"][
                "external_telemetry_warning"])


class TestOriginalProtections(unittest.TestCase):
    def test_constants_and_original_floors(self):
        self.assertEqual(diag23.test_oracle19.high_floor(2813), 5630)
        self.assertEqual(diag23.HIGH_FLOOR_MIB, 5630)
        self.assertEqual(diag23.FLOOR_MIB, 4507)
        self.assertEqual(diag23.RESERVE_MIB, 1536)
        self.assertEqual(diag23.iir22.iir21.BUDGET_BYTES, 4 * 1024 * 1024)
        self.assertEqual(
            diag23.iir22.iir21.RESIDENT_CAP_BYTES, 256 * 1024 * 1024)
        self.assertEqual(diag23.MAX_POINTS, 24)
        self.assertEqual(diag23.MAX_ATTEMPTS, 1)

    def test_admission_and_quiet_window_boundaries(self):
        window = diag23.admit18.window
        self.assertEqual(window(_admission_points(24), 4507), "eligible")
        self.assertEqual(
            window(_admission_points(181, gpu=15), 4507), "unadmitted")
        self.assertEqual(
            window(_admission_points(181, free=4506), 4507), "unadmitted")
        self.assertEqual(
            window(_admission_points(181, cpu=30), 4507), "unadmitted")
        self.assertEqual(
            window(_admission_points(1, temp=85), 4507), "stopped")
        self.assertEqual(
            window(_admission_points(
                181, free_list=[4507 + (i % 2) * 129 for i in range(181)]),
                4507),
            "unadmitted")
        for floor in (4506, 8193, True):
            with self.assertRaises(ValueError):
                window(_admission_points(24), floor)
        quiet = diag23.quiet_cont1.quiet
        self.assertEqual(quiet(_quiet_points(6)), "eligible")
        self.assertEqual(
            quiet(_quiet_points(37, gpu=15)), "unadmitted")
        self.assertEqual(
            quiet(_quiet_points(
                37, free_list=[5000 + (i % 2) * 300 for i in range(37)])),
            "unadmitted")
        dense = diag23.quiet_cont1.dense
        self.assertEqual(dense(_dense_points(12)), "eligible")
        self.assertEqual(
            dense(_dense_points(181, gpu=15)), "unadmitted")

    def test_original_telemetry_bounds_reject(self):
        for field, value in (
                ("free", 1535), ("free", 8193), ("temp", 85), ("temp", True),
                ("mhz", 0), ("mw", 0), ("gpu", 101), ("gpu", -1),
                ("wallMs", 250), ("skew", 0.1001), ("stamp", -1),
                ("missing", -1), ("interval", 10.01), ("interval", 0.009)):
            panel = diag23.synthetic_panel()
            panel["samples"][-1][field] = value
            with self.assertRaises(ValueError, msg=field):
                diag23.rates21.diagnostics(panel)
            with self.assertRaises(ValueError, msg=field):
                diag23.analyze_telemetry(panel)
        panel = diag23.synthetic_panel()
        panel["samples"][-1]["engines"][1][0] += 0.0001
        with self.assertRaises(ValueError):
            diag23.rates21.diagnostics(panel)
        panel = diag23.synthetic_panel()
        panel["side"][0]["invalidNodes"] = True
        with self.assertRaises(ValueError):
            diag23.rates21.diagnostics(panel)
        panel = diag23.synthetic_panel()
        panel["side"][0]["detail"][1][2] = 3
        with self.assertRaises(ValueError):
            diag23.rates21.diagnostics(panel)
        panel = diag23.synthetic_panel()
        panel["browser"][0][0][0] += 1
        with self.assertRaises(ValueError):
            diag23.analyze_telemetry(panel)


class TestSameCardNodes(unittest.TestCase):
    def test_clean_same_card_nodes(self):
        use, ticks, old, dedicated, shared, groups = _node_counters()
        result = diag23.same_card_nodes(
            use, ticks, old, dedicated, shared, 0xabcd, 1.0, groups)
        self.assertEqual(result["schema"], "diag23-same-card-nodes-v1")
        self.assertTrue(result["same_adapter_only"])
        self.assertEqual(result["adapter"], 0xabcd)
        self.assertEqual(result["excluded_other_adapter"], {
            "use": 0, "ticks": 0, "old": 0, "dedicated": 0, "shared": 0})
        self.assertEqual(result["missing"], 0)
        self.assertEqual(result["invalidNodes"], 0)
        self.assertEqual(result["engine_types"],
                         list(diag23.load16.TYPES))
        compute = diag23.load16.TYPES.index("compute")
        three_d = diag23.load16.TYPES.index("3d")
        self.assertEqual(result["engine_nodes"][compute],
                         [0.0, 0.0, 0.0, 40.0, 0.0, 40.0, 1])
        self.assertEqual(result["engine_nodes"][three_d],
                         [0.0, 10.0, 0.0, 0.0, 0.0, 10.0, 1])
        self.assertEqual(result["memory_groups"][0], [0, 0, 0])
        self.assertEqual(result["memory_groups"][1],
                         [200 << 20, 20 << 20, 1])
        self.assertEqual(result["memory_groups"][2], [0, 0, 0])
        self.assertEqual(result["memory_groups"][3],
                         [100 << 20, 5 << 20, 1])
        self.assertEqual(result["memory_groups"][4], [0, 0, 0])
        self.assertEqual(result["detail"][1],
                         [200 << 20, 20 << 20, 1])
        self.assertEqual(result["detail"][4],
                         [100 << 20, 5 << 20, 1])
        self.assertTrue(result["static_synthetic_only"])
        self.assertFalse(result["measured"])

    def test_other_adapter_excluded(self):
        clean = _node_counters()
        other = _node_counters(other=True)
        expected = diag23.same_card_nodes(
            *clean[:5], 0xabcd, 1.0, clean[5])
        actual = diag23.same_card_nodes(
            *other[:5], 0xabcd, 1.0, other[5])
        self.assertEqual(actual["excluded_other_adapter"], {
            "use": 1, "ticks": 1, "old": 1, "dedicated": 1, "shared": 1})
        for key in ("engine_nodes", "memory_groups", "missing",
                    "invalidNodes", "detail", "detail_engines"):
            self.assertEqual(actual[key], expected[key], key)

    def test_missing_and_invalid_nodes(self):
        use, ticks, old, dedicated, shared, groups = _node_counters(
            missing_old=True)
        result = diag23.same_card_nodes(
            use, ticks, old, dedicated, shared, 0xabcd, 1.0, groups)
        self.assertEqual(result["missing"], 1)
        self.assertIsNone(result["engine_nodes"][
            diag23.load16.TYPES.index("3d")])
        use, ticks, old, dedicated, shared, groups = _node_counters(
            invalid=True)
        result = diag23.same_card_nodes(
            use, ticks, old, dedicated, shared, 0xabcd, 1.0, groups)
        self.assertEqual(result["invalidNodes"], 1)
        compute = diag23.load16.TYPES.index("compute")
        self.assertEqual(result["engine_nodes"][compute],
                         [0.0, 0.0, 0.0, 120.0, 0.0, 120.0, 1])

    def test_alias_and_bad_counters_rejected(self):
        use, ticks, old, dedicated, shared, groups = _node_counters(
            alias=True)
        with self.assertRaises(ValueError):
            diag23.same_card_nodes(
                use, ticks, old, dedicated, shared, 0xabcd, 1.0, groups)
        use, ticks, old, dedicated, shared, groups = _node_counters()
        bad = dict(dedicated)
        bad[_memory_label(300, 0xabcd, 1)] = 1 << 20
        with self.assertRaises(ValueError):
            diag23.same_card_nodes(
                use, ticks, old, bad, shared, 0xabcd, 1.0, groups)
        bad_engine = dict(use)
        bad_engine[_engine_label(300, 4, "Compute", 0xabcd, 1)] = 1.0
        with self.assertRaises(ValueError):
            diag23.same_card_nodes(
                bad_engine, ticks, old, dedicated, shared, 0xabcd, 1.0,
                groups)
        for value in (-1, float("nan"), float("inf")):
            bad_use = dict(use)
            key = next(iter(bad_use))
            bad_use[key] = value
            with self.assertRaises(ValueError):
                diag23.same_card_nodes(
                    bad_use, ticks, old, dedicated, shared, 0xabcd, 1.0,
                    groups)
        for value in (-1, 1.5, float("nan")):
            bad_mem = dict(dedicated)
            key = next(iter(bad_mem))
            bad_mem[key] = value
            with self.assertRaises(ValueError):
                diag23.same_card_nodes(
                    use, ticks, old, bad_mem, shared, 0xabcd, 1.0, groups)
        for seconds in (0.001, 10.01, 0, -1):
            with self.assertRaises(ValueError):
                diag23.same_card_nodes(
                    use, ticks, old, dedicated, shared, 0xabcd, seconds,
                    groups)
        with self.assertRaises(ValueError):
            diag23.same_card_nodes(
                use, ticks, old, dedicated, shared, 0xabcd, 1.0, [])
        with self.assertRaises(ValueError):
            diag23.same_card_nodes(
                use, ticks, old, dedicated, shared, 0xabcd, 1.0,
                {100: "not-a-group"})
        other_engine = _engine_label(900, 3, "Compute", 0x1234)
        other_memory = _memory_label(900, 0x1234)
        with self.assertRaises(ValueError):
            diag23.same_card_nodes(
                {other_engine: 99.0}, {other_engine: 9_900_000.0},
                {other_engine: 0.0}, {other_memory: 999 << 20},
                {other_memory: 99 << 20}, 0xabcd, 1.0, {900: "other"})


class TestTelemetryAnalysis(unittest.TestCase):
    def test_clean_panel_reuses_originals(self):
        log = diag23.synthetic_panel()
        analysis = diag23.analyze_telemetry(log)
        self.assertEqual(analysis["schema"], "diag23-p0-analysis-v1")
        self.assertEqual(analysis["n"], 24)
        self.assertEqual(analysis["original_profile"],
                         diag23.results19.profile(log))
        self.assertEqual(analysis["audit"], diag23.rates21.report(log))
        self.assertEqual(
            analysis["summarize"],
            diag23.test_oracle19.summarize(
                log["samples"], analysis["audit"]["invalid"]))
        self.assertEqual(analysis["dir22_panel_summary"],
                         diag23.browser22.summary(log))
        self.assertEqual(analysis["dir22_panel_summary"]["n"], 24)
        self.assertEqual(analysis["dir22_panel_summary"]["missing"], 0)
        self.assertEqual(analysis["dir22_panel_summary"]["invalidNodes"], 0)
        self.assertEqual(analysis["dir22_panel_summary"]["maxNodeRate"], 40.0)
        self.assertEqual(analysis["dir22_panel_summary"]["winner"], "compute")
        self.assertEqual(analysis["dir22_panel_summary"]["votes"],
                         {"compute": 24})
        self.assertEqual(analysis["dir22_panel_summary"]["groupVotes"],
                         {"study": 24})
        self.assertEqual(analysis["dir22_panel_summary"]["mhz"], 2100)
        self.assertEqual(analysis["dir22_panel_summary"]["watts"], 20.0)
        nodes = analysis["nodes"]
        self.assertEqual(nodes["engine"], "compute")
        self.assertEqual(nodes["votes"], {"compute": 24})
        self.assertEqual(nodes["peaks"], {"study": 24})
        self.assertEqual(nodes["high"], 24)
        self.assertEqual(nodes["highAt"], list(range(1, 25)))
        self.assertEqual(nodes["invalidNodes"], 0)
        self.assertEqual(nodes["overflow"], [])
        self.assertEqual(nodes["incomplete"], [])
        self.assertEqual(nodes["nodeOverLimit"], {})
        self.assertTrue(nodes["sameAdapterOnly"])
        self.assertIn("rejected", nodes["aliasPolicy"])
        missing = analysis["missing_bounds"]
        self.assertEqual(missing["missingTotal"], 0)
        self.assertEqual(missing["missingSamples"], [])
        self.assertEqual(missing["incomplete"], [])
        self.assertEqual(missing["overflow"], [])
        self.assertEqual(missing["invalidNodes"], 0)
        self.assertEqual(missing["checked"], 120)
        self.assertEqual(missing["legacyConflicts"], [])
        self.assertFalse(missing["reconstructed"])
        self.assertIn("never reconstructed", missing["policy"])
        reads = analysis["gpu_reads"]
        self.assertEqual(reads["schema"], "diag23-gpu-reads-v1")
        self.assertEqual(reads["admissionGpu"], [25, 25, 25])
        self.assertEqual(reads["diagnosticGpu"], [25, 25, 25])
        self.assertEqual(reads["admissionHighPoints"], 24)
        self.assertEqual(reads["diagnosticHighPoints"], 24)
        self.assertEqual(reads["counts"], {
            "lowBusy": 0, "lowFrequencyHighBusy": 0,
            "missingOrIncomplete": 0, "outOfRange": 0,
            "oppositeSide": 0, "other": 24})
        self.assertEqual(reads["lowFrequencyThresholdMhz"], 300)
        self.assertIn("two GPU reads", reads["note"])
        self.assertIn("not a sensor internal integration window",
                      reads["note"])
        rates = nodes["nodeRates"]["compute"]
        self.assertEqual(rates["observed"], 24)
        self.assertEqual(rates["rate"], [40.0, 40.0, 40.0])
        self.assertEqual(rates["delta"], [40.0, 40.0, 40.0])
        self.assertEqual(rates["tiesGtOne"], 0)
        self.assertEqual(rates["maxRate"], 40.0)
        self.assertEqual(rates["maxDelta"], 40.0)
        self.assertEqual(nodes["nodeRates"]["3d"]["observed"], 0)
        self.assertIsNone(nodes["nodeRates"]["3d"]["rate"])
        self.assertIn("not summed as whole-card utilization",
                      nodes["nodeRatePolicy"])
        self.assertIn("not a sensor internal integration window",
                      analysis["sampling_self_interference"]["skewNote"])
        frequency = analysis["frequency_power"]
        self.assertEqual(frequency["mhz"], [2100, 2100, 2100])
        self.assertEqual(frequency["watts"], [20.0, 20.0, 20.0])
        self.assertEqual(frequency["busyPct"], [25, 25, 25])
        self.assertEqual(frequency["highPoints"], 24)
        self.assertFalse(frequency["peakThroughputScaled"])
        self.assertFalse(frequency["causalAttribution"])
        self.assertIn("not converted", frequency["note"])
        sampling = analysis["sampling_self_interference"]
        self.assertEqual(sampling["wallMs"], [10.0, 10.0, 10.0])
        self.assertEqual(sampling["threadMs"], [1.0, 1.0, 1.0])
        self.assertEqual(sampling["skewMs"], [1.0, 1.0, 1.0])
        self.assertEqual(sampling["intervalSec"], [1.0, 1.0, 1.0])
        self.assertEqual(sampling["costMsMedian"], 10.0)
        self.assertEqual(sampling["outsideVoteWindow"], [])
        self.assertEqual(sampling["skewOverLimit"], [])
        self.assertEqual(sampling["wallAtOrOverLimit"], [])
        self.assertEqual(sampling["voteEligiblePoints"], 24)
        self.assertEqual(sampling["highWithoutVote"], 0)
        self.assertEqual(sampling["flags"], [])
        self.assertFalse(sampling["causalClaim"])
        self.assertIsNone(analysis["windows"])
        self.assertIsNone(analysis["probe_control"])
        self.assertFalse(analysis["admission_authority"])
        self.assertFalse(analysis["hard_protections_relaxed"])
        self.assertTrue(analysis["static_synthetic_only"])
        self.assertFalse(analysis["measured"])
        self.assertTrue(analysis["no_reconstruction"])
        self.assertTrue(analysis["no_attribution"])
        self.assertIn("probe19.review(control=True)",
                      diag23.analyze_telemetry(log, control=True)[
                          "validated_by"])

    def test_control_and_low_frequency_power(self):
        log = diag23.synthetic_panel()
        control = diag23.analyze_telemetry(log, control=True)
        self.assertEqual(control["probe_control"]["n"], 24)
        self.assertEqual(control["probe_control"]["engine"], "compute")
        self.assertEqual(control["probe_control"]["peaks"], {"study": 24})
        for sample in log["samples"]:
            sample["mhz"] = 210
            sample["mw"] = 8655
        low = diag23.analyze_telemetry(log)
        self.assertEqual(low["frequency_power"]["mhz"], [210, 210, 210])
        self.assertEqual(low["frequency_power"]["watts"],
                         [8.655, 8.655, 8.655])
        self.assertFalse(low["frequency_power"]["peakThroughputScaled"])
        self.assertFalse(low["frequency_power"]["causalAttribution"])
        self.assertEqual(low["gpu_reads"]["counts"]["lowFrequencyHighBusy"],
                         24)
        self.assertEqual(low["gpu_reads"]["lowFrequencyHighBusy"],
                         list(range(1, 25)))
        self.assertEqual(low["gpu_reads"]["counts"]["other"], 0)

    def test_missing_gap_invalid_tie_and_jump(self):
        gap = diag23.analyze_telemetry(
            diag23.synthetic_panel("sampling_gap"))
        self.assertEqual(gap["summarize"]["high"], 24)
        self.assertEqual(gap["summarize"]["votes"], {"compute": 23})
        self.assertEqual(gap["summarize"]["peaks"], {"study": 23})
        self.assertEqual(gap["summarize"]["engine"], "compute")
        self.assertEqual(gap["summarize"]["incomplete"], [11])
        self.assertEqual(gap["missing_bounds"]["missingSamples"], [11])
        self.assertEqual(gap["missing_bounds"]["missingTotal"], 1)
        self.assertEqual(gap["gpu_reads"]["missingOrIncomplete"], [11])
        self.assertEqual(gap["gpu_reads"]["counts"]["other"], 23)
        sampling = gap["sampling_self_interference"]
        self.assertEqual(sampling["outsideVoteWindow"], [11])
        self.assertEqual(sampling["highWithoutVote"], 1)
        for flag in ("interval_outside_vote_window", "missing_readings",
                     "high_points_without_votes"):
            self.assertIn(flag, sampling["flags"])
        self.assertFalse(sampling["causalClaim"])
        with self.assertRaises(ValueError):
            diag23.analyze_telemetry(
                diag23.synthetic_panel("sampling_gap"), control=True)

        invalid = diag23.analyze_telemetry(
            diag23.synthetic_panel("invalid_overflow"))
        self.assertEqual(invalid["audit"]["invalid"], 24)
        self.assertEqual(invalid["summarize"]["invalidNodes"], 24)
        self.assertEqual(len(invalid["summarize"]["overflow"]), 24)
        self.assertEqual(invalid["summarize"]["votes"], {})
        self.assertEqual(invalid["summarize"]["peaks"], {})
        self.assertIsNone(invalid["summarize"]["engine"])
        self.assertEqual(
            invalid["original_profile"]["winners"]["compute"]["both"], 24)
        self.assertEqual(
            invalid["original_profile"]["winners"]["compute"]["maxRate"],
            120.0)
        self.assertEqual(
            invalid["missing_bounds"]["outOfRangeWinners"],
            invalid["original_profile"]["winners"])
        self.assertIn("invalid_node_overflow",
                      invalid["sampling_self_interference"]["flags"])
        self.assertEqual(invalid["gpu_reads"]["counts"]["outOfRange"], 24)
        self.assertEqual(invalid["gpu_reads"]["outOfRange"],
                         list(range(1, 25)))
        self.assertIsNone(invalid["dir22_panel_summary"]["maxNodeRate"])

        tie = diag23.analyze_telemetry(diag23.synthetic_panel("node_tie"))
        self.assertEqual(tie["summarize"]["votes"], {})
        self.assertIsNone(tie["summarize"]["engine"])
        self.assertEqual(tie["summarize"]["high"], 24)
        self.assertEqual(tie["summarize"]["peaks"], {})
        self.assertIn("high_points_without_votes",
                      tie["sampling_self_interference"]["flags"])

        jump = diag23.analyze_telemetry(
            diag23.synthetic_panel("memory_jump"))
        jumps = jump["summarize"]["jumps"]
        self.assertEqual(len(jumps), 1)
        self.assertEqual(jumps[0]["index"], 13)
        self.assertEqual(jumps[0]["free"], 300)
        self.assertFalse(jumps[0]["low"])
        self.assertFalse(jumps[0]["countChanged"])
        self.assertFalse(jumps[0]["incomplete"])
        self.assertEqual(jumps[0]["deltaBytes"][1], [300 << 20, 0])
        self.assertIn("memory_jump_observed",
                      jump["sampling_self_interference"]["flags"])
        self.assertEqual(
            jump["dir22_panel_summary"]["maxCardStep"], 300)
        self.assertEqual(jump["dir22_panel_summary"]["events"][0][0], 13)
        self.assertEqual(jump["dir22_panel_summary"]["events"][0][1], 300)
        self.assertEqual(
            jump["dir22_panel_summary"]["groups"]["chrome"][
                "largestDedicatedStep"]["index"], 13)
        self.assertEqual(
            jump["dir22_panel_summary"]["groups"]["chrome"][
                "largestDedicatedStep"]["dedicated"], 300.0)

    def test_external_workload_dominant_group(self):
        analysis = diag23.analyze_telemetry(
            diag23.synthetic_panel("external_workload"))
        self.assertEqual(analysis["summarize"]["votes"], {"compute": 24})
        self.assertEqual(analysis["summarize"]["peaks"], {"browser": 24})
        self.assertEqual(analysis["summarize"]["engine"], "compute")
        self.assertEqual(
            analysis["dir22_panel_summary"]["groupVotes"], {"browser": 24})
        self.assertEqual(analysis["dir22_panel_summary"]["maxNodeRate"], 65.0)

    def test_trace_windows_and_flags(self):
        log, trace = _timeline_fixture()
        analysis = diag23.analyze_telemetry(log, trace=trace)
        windows = analysis["windows"]
        self.assertEqual(windows["schema"], "diag23-window-checks-v1")
        self.assertEqual(windows["counts"], {
            "expectedSamples": 24, "quietRows": 24,
            "quietRowsMatch": True, "clocks": 24, "clocksMatch": True})
        self.assertEqual(windows["coverage"], (True, True))
        self.assertEqual(windows["calibration"], {
            "gapMs": 300, "preOpenMax": 5000, "openSettled": 5000,
            "gapExceeded": True, "preOpenNotLower": True})
        settled = windows["settled"]
        self.assertEqual(settled["count"], 6)
        self.assertEqual(settled["spanMs"], 1000.0)
        self.assertFalse(settled["insufficientCount"])
        self.assertFalse(settled["insufficientSpan"])
        self.assertEqual(settled["settledMiB"], 5000)
        self.assertEqual(windows["admission_window"], "pending")
        self.assertEqual(windows["quiet_cont1"], "eligible")
        self.assertEqual(windows["dense"], "eligible")
        self.assertEqual(windows["clocks"]["n"], 24)
        self.assertEqual(windows["clocks"]["count"], 24)
        self.assertTrue(windows["clocks"]["crossRowOrderOk"])
        self.assertEqual(windows["clocks"]["flags"], [])
        self.assertEqual(windows["clocks"]["summary"]["diagMs"][0], 10.0)
        self.assertEqual(windows["clocks"]["summary"]["diagMs"][2], 12.0)
        self.assertTrue(analysis["timeline"]["checked"])
        self.assertEqual(analysis["timeline"]["n"], 24)
        self.assertEqual(analysis["timeline"]["flags"], [])
        self.assertIsNotNone(analysis["timeline"]["rows"])
        flags = analysis["sampling_self_interference"]["flags"]
        for flag in ("coverage_first_warning", "coverage_gap_warning",
                     "calibration_gap_exceeded",
                     "calibration_pre_open_not_lower",
                     "admission_window_pending"):
            self.assertIn(flag, flags)
            self.assertIn(flag, analysis["window_flags"])
        self.assertFalse(analysis["sampling_self_interference"]["causalClaim"])

        mismatch_log, mismatch_trace = _timeline_fixture()
        mismatch_trace["quietRows"][0][2] = 26
        mismatch = diag23.analyze_telemetry(
            mismatch_log, trace=mismatch_trace)
        self.assertFalse(mismatch["timeline"]["checked"])
        self.assertIn("timeline_mismatch", mismatch["timeline"]["flags"])
        self.assertIn("timeline_mismatch", mismatch["window_flags"])
        diagnostic = diag23.fixed_workload_diagnostic(
            diag23.synthetic_stats(), mismatch_log, mismatch_trace)
        self.assertEqual(diagnostic["verdict"], "quality_insufficient")
        self.assertIn("timeline_mismatch", diagnostic["quality_reasons"])
        missing_log, missing_trace = _timeline_fixture()
        missing_trace.pop("clocks")
        missing = diag23.analyze_telemetry(
            missing_log, trace=missing_trace)
        self.assertIn("timeline_missing_clocks",
                      missing["window_flags"])

        short = _valid_trace()
        short.update({
            "firstMs": 250, "gapMs": 250,
            "preOpenMax": 4999, "openSettled": 5000,
            "settledRows": [
                [0.0, 5000], [0.2, 5000], [0.4, 5000], [0.6, 5000]],
            "clocks": [_clock_row(diag_ms=300)],
        })
        flags = diag23.analyze_telemetry(log, trace=short)[
            "sampling_self_interference"]["flags"]
        self.assertIn("clock_count_mismatch", flags)
        self.assertIn("settled_insufficient_count", flags)
        self.assertIn("diagnostic_gap_over_limit", flags)
        self.assertNotIn("coverage_gap_warning", flags)
        self.assertNotIn("calibration_gap_exceeded", flags)
        self.assertNotIn("calibration_pre_open_not_lower", flags)
        narrow = _valid_trace()
        narrow["settledRows"] = [
            [0.5, 5000], [0.6, 5000], [0.7, 5000],
            [0.8, 5000], [0.9, 5000],
        ]
        flags = diag23.analyze_telemetry(log, trace=narrow)[
            "sampling_self_interference"]["flags"]
        self.assertIn("settled_insufficient_span", flags)
        self.assertNotIn("settled_insufficient_count", flags)

    def test_window_helper_boundaries(self):
        self.assertEqual(
            diag23.test_oracle19.coverage(250, 250), (False, False))
        self.assertEqual(
            diag23.test_oracle19.coverage(250.001, 250.001), (True, True))
        for values in ((0, 1), (1001, 1), (1, 0), (1, float("nan"))):
            with self.assertRaises(ValueError):
                diag23.test_oracle19.coverage(*values)
        calibration = diag23.dir_windows.calibration
        self.assertEqual(calibration(250, 4999, 5000), {
            "gapMs": 250, "preOpenMax": 4999, "openSettled": 5000,
            "gapExceeded": False, "preOpenNotLower": False})
        self.assertEqual(calibration(250.001, 5000, 5000)["gapExceeded"],
                         True)
        self.assertEqual(calibration(250, 5000, 5000)["preOpenNotLower"],
                         True)
        for values in ((0, 1, 1), (1, 0, 1), (1, 8193, 1), (1, 1, 0)):
            with self.assertRaises(ValueError):
                calibration(*values)
        empty = diag23.window_checks({
            "settledRows": [], "settledEnd": 1.0})
        self.assertTrue(empty["settled"]["insufficientCount"])
        self.assertTrue(empty["settled"]["insufficientSpan"])
        self.assertIsNone(empty["settled"]["settledMiB"])
        with self.assertRaises(ValueError):
            diag23.window_checks([])
        with self.assertRaises(ValueError):
            diag23.window_checks({"gapMs": 300})

    def test_clock_summary_boundaries(self):
        rows = [
            _clock_row(plan=0, sleep_start=0, wake=0, lock_ms=1,
                       read_ms=1, read_thread_ms=0.2, diag_ms=10),
            _clock_row(plan=550_000_000, sleep_start=20_000_000,
                       wake=570_000_000, lock_ms=2, read_ms=3,
                       read_thread_ms=0.5, diag_ms=20),
        ]
        summary = diag23.clock_summary(rows)
        self.assertEqual(summary["schema"], "diag23-clocks-v1")
        self.assertEqual(summary["n"], 2)
        self.assertEqual(summary["count"], 2)
        self.assertTrue(summary["crossRowOrderOk"])
        self.assertEqual(summary["flags"], [])
        self.assertEqual(summary["summary"]["diagMs"], [10.0, 15.0, 20.0])
        self.assertEqual(summary["summary"]["lockMs"], [1.0, 1.5, 2.0])
        self.assertEqual(summary["summary"]["readMs"], [1.0, 2.0, 3.0])
        self.assertFalse(summary["causal_claim"])
        for bad in ([], [dict(rows[0], plan=-1)], [dict(rows[0], wake=-1)],
                    [{k: v for k, v in rows[0].items() if k != "diagEnd"}]):
            with self.assertRaises(ValueError):
                diag23.clock_summary(bad)
        non_monotonic = dict(rows[0], wake=10 ** 9)
        with self.assertRaises(ValueError):
            diag23.clock_summary([non_monotonic])
        bad_read = dict(rows[0], readEnd=rows[0]["readStart"] - 1)
        with self.assertRaises(ValueError):
            diag23.clock_summary([bad_read])
        with self.assertRaises(ValueError):
            diag23.clock_summary([rows[0], copy.deepcopy(rows[0])])
        gap = diag23.clock_summary([_clock_row(diag_ms=300)])
        self.assertIn("diagnostic_gap_over_limit", gap["flags"])


class TestFixedWorkload(unittest.TestCase):
    def test_fixed_workload_model(self):
        model = diag23.fixed_workload_model()
        self.assertEqual(model["schema"], "diag23-fixed-workload-v1")
        self.assertEqual(model["tier"], {
            "width": 512, "height": 512, "strip_rows": 85})
        self.assertEqual(model["mode"], "exact")
        self.assertEqual(model["versions"], ["18", "19", "20"])
        self.assertTrue(model["no_fourth_version"])
        self.assertFalse(model["fourth_version"])
        self.assertTrue(model["same_condition"])
        self.assertEqual(model["expected_group"], "study")
        self.assertEqual(model["bounded"], {
            "max_samples": 24,
            "max_attempts": 1,
            "workload_units_per_version": 1,
            "dynamic_execution": False,
        })
        self.assertFalse(model["admission_authority"])
        self.assertTrue(model["hard_protections_preserved"])
        self.assertFalse(model["hard_protections_relaxed"])
        self.assertTrue(model["static_synthetic_only"])
        self.assertFalse(model["measured"])
        self.assertIn("experiment_gate.py", model["coordinator_gate"])
        iir_model = diag23.iir22.model_512()["iir21_model"]["versions"]
        for version in diag23.VERSIONS:
            for field in diag23.FIXED_WORKLOAD_FIELDS:
                self.assertEqual(
                    model["workload_signature"][version][field],
                    iir_model[version][field],
                    (version, field))
        self.assertEqual(model["iir22_model"]["schema"],
                         "iir22-model-512-v1")
        qualification = model["iir22_qualification"]
        self.assertEqual(qualification["tiers"], [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        self.assertEqual(qualification["streaming_4mib_versions"],
                         ["19", "20"])
        self.assertEqual(qualification["budget_bytes"], 4 * 1024 * 1024)
        self.assertFalse(qualification["dimension_expansion"])
        model["tier_mutation"] = 1
        self.assertNotIn("tier_mutation",
                         diag23.fixed_workload_model())

    def test_clean_diagnostic_and_no_mutation(self):
        stats = diag23.synthetic_stats()
        telemetry = diag23.synthetic_panel()
        before_stats = json.dumps(stats, sort_keys=True)
        before_telemetry = json.dumps(telemetry, sort_keys=True)
        result = diag23.fixed_workload_diagnostic(stats, telemetry)
        self.assertEqual(json.dumps(stats, sort_keys=True), before_stats)
        self.assertEqual(json.dumps(telemetry, sort_keys=True),
                         before_telemetry)
        self.assertEqual(result["schema"],
                         "diag23-fixed-workload-diagnostic-v1")
        self.assertEqual(result["verdict"], "clean")
        self.assertTrue(result["clean"])
        self.assertFalse(result["quality_insufficient"])
        self.assertEqual(result["quality_reasons"], [])
        self.assertFalse(result["telemetry_warning"])
        self.assertEqual(result["telemetry_reasons"], [])
        self.assertFalse(result["measured_interference"])
        self.assertFalse(result["interference_detected"])
        self.assertEqual(result["interference_reasons"], [])
        self.assertTrue(result["workload_observed"])
        self.assertEqual(result["dominance"]["counts"], {
            "expectedDominant": 24, "unexpectedDominant": 0,
            "splitOrUnattributed": 0})
        self.assertTrue(result["sample_count_complete"])
        self.assertEqual(result["votes_total"], 24)
        self.assertEqual(result["window_flags"], [])
        self.assertTrue(result["workload_signature_ok"])
        self.assertEqual(result["workload_signature_mismatches"], [])
        self.assertEqual(result["bounded"], {
            "max_samples": 24, "max_attempts": 1, "n_samples": 24,
            "workload_units_per_version": 1})
        self.assertEqual(result["tier"], {
            "width": 512, "height": 512, "strip_rows": 85})
        self.assertEqual(result["mode"], "exact")
        self.assertEqual(result["versions"], ["18", "19", "20"])
        self.assertTrue(result["no_fourth_version"])
        self.assertTrue(result["same_condition"])
        self.assertEqual(result["expected_group"], "study")
        self.assertEqual(result["engine"], "compute")
        self.assertEqual(result["votes"], {"compute": 24})
        self.assertEqual(result["peaks"], {"study": 24})
        self.assertEqual(result["high"], 24)
        self.assertEqual(result["analysis"]["schema"],
                         "diag23-p0-analysis-v1")
        self.assertEqual(result["stats_summary"]["schema"],
                         "iir22-fair-512-v1")
        self.assertEqual(result["stats_summary"]["unpack_origin"],
                         "research_host_only")
        self.assertFalse(
            result["stats_summary"]["product_path_uses_iir_tile_unpack"])
        self.assertTrue(result["stats_summary"]["no_fourth_version"])
        self.assertTrue(result["stats_summary"]["fairness_all_equal"])
        sync = result["stats_summary"]["sync_transfer_total_cost"]
        self.assertEqual(sync["18"]["commands"], 100)
        self.assertIsNone(sync["18"]["copies"])
        self.assertEqual(sync["18"]["copies_model"], 4)
        self.assertEqual(sync["19"]["copies"], 208)
        self.assertEqual(sync["20"]["copies"], 46)
        self.assertEqual(result["iir22_comparison"]["schema"],
                         "iir22-fair-512-v1")
        self.assertFalse(result["admission_authority"])
        self.assertFalse(result["hard_protections_relaxed"])
        self.assertTrue(result["static_synthetic_only"])
        self.assertFalse(result["measured"])
        self.assertTrue(result["no_reconstruction"])
        self.assertFalse(result["causal_attribution"])

    def test_interference_cases(self):
        stats = diag23.synthetic_stats()
        external = diag23.fixed_workload_diagnostic(
            stats, diag23.synthetic_panel("external_workload"))
        self.assertEqual(external["verdict"], "telemetry_warning")
        self.assertFalse(external["measured_interference"])
        self.assertFalse(external["interference_detected"])
        self.assertFalse(external["quality_insufficient"])
        self.assertTrue(external["telemetry_warning"])
        self.assertIn("unexpected_dominant_group",
                      external["telemetry_reasons"])
        self.assertEqual(external["interference_reasons"], [])
        self.assertFalse(external["workload_observed"])
        self.assertEqual(external["peaks"], {"browser": 24})

        gap = diag23.fixed_workload_diagnostic(
            stats, diag23.synthetic_panel("sampling_gap"))
        self.assertEqual(gap["verdict"], "quality_insufficient")
        self.assertTrue(gap["quality_insufficient"])
        self.assertFalse(gap["measured_interference"])
        self.assertFalse(gap["interference_detected"])
        self.assertEqual(gap["interference_reasons"], [])
        for reason in ("missing_or_incomplete_readings",
                       "interval_outside_vote_window",
                       "high_points_without_votes"):
            self.assertIn(reason, gap["quality_reasons"])
        self.assertTrue(gap["workload_observed"])
        self.assertEqual(gap["votes"], {"compute": 23})
        self.assertEqual(gap["peaks"], {"study": 23})

        invalid = diag23.fixed_workload_diagnostic(
            stats, diag23.synthetic_panel("invalid_overflow"))
        self.assertEqual(invalid["verdict"], "quality_insufficient")
        self.assertTrue(invalid["quality_insufficient"])
        self.assertFalse(invalid["measured_interference"])
        self.assertIn("invalid_node_overflow", invalid["quality_reasons"])
        self.assertIn("high_points_without_votes",
                      invalid["quality_reasons"])
        self.assertFalse(invalid["workload_observed"])
        self.assertIsNone(invalid["engine"])

        tie = diag23.fixed_workload_diagnostic(
            stats, diag23.synthetic_panel("node_tie"))
        self.assertEqual(tie["verdict"], "quality_insufficient")
        self.assertTrue(tie["quality_insufficient"])
        self.assertFalse(tie["measured_interference"])
        self.assertIn("high_points_without_votes", tie["quality_reasons"])
        self.assertFalse(tie["workload_observed"])
        self.assertIsNone(tie["engine"])

        jump = diag23.fixed_workload_diagnostic(
            stats, diag23.synthetic_panel("memory_jump"))
        self.assertEqual(jump["verdict"], "telemetry_warning")
        self.assertTrue(jump["telemetry_warning"])
        self.assertFalse(jump["quality_insufficient"])
        self.assertFalse(jump["measured_interference"])
        self.assertFalse(jump["interference_detected"])
        self.assertEqual(jump["telemetry_reasons"],
                         ["memory_jump_observed"])
        self.assertTrue(jump["workload_observed"])
        self.assertTrue(jump["analysis"]["summarize"]["jumps"])

        missing = diag23.synthetic_panel()
        missing["samples"][4]["missing"] = 1
        result = diag23.fixed_workload_diagnostic(stats, missing)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertIn("missing_or_incomplete_readings",
                      result["quality_reasons"])
        self.assertFalse(result["measured_interference"])

        partial = diag23.synthetic_panel()
        compute = diag23.load16.TYPES.index("compute")
        for i in range(1, 24):
            partial["samples"][i]["engines"][compute] = [
                0.0, 20.0, 0.0, 20.0, 0.0, 40.0, 1]
            partial["side"][i]["detailEngines"][compute][1] = 20.0
            partial["side"][i]["detailEngines"][compute][4] = 20.0
        result = diag23.fixed_workload_diagnostic(stats, partial)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertIn("high_points_without_expected_dominance",
                      result["quality_reasons"])
        self.assertFalse(result["measured_interference"])
        self.assertEqual(result["dominance"]["counts"], {
            "expectedDominant": 1, "unexpectedDominant": 0,
            "splitOrUnattributed": 23})

        stopped = diag23.synthetic_panel()
        trace = {"quietRows": [
            [10 ** 9, 5000, 25, 85, True, True, True, 1, True]]}
        result = diag23.fixed_workload_diagnostic(stats, stopped, trace)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertIn("quiet_row_count_mismatch", result["quality_reasons"])
        self.assertIn("admission_window_stopped", result["quality_reasons"])
        self.assertFalse(result["clean"])

        incomplete = diag23.synthetic_panel()
        for key in ("samples", "side", "browser"):
            del incomplete[key][6:]
        result = diag23.fixed_workload_diagnostic(stats, incomplete)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertIn("incomplete_sample_count", result["quality_reasons"])
        self.assertFalse(result["sample_count_complete"])

        regression = diag23.synthetic_panel()
        clock = dict(
            plan=0, sleepStart=0, wake=0, lockStart=0, lockEnd=1000000,
            readStart=1000000, readEnd=10000000, readThread=1000000,
            diagStart=11000000, diagEnd=21000000)
        with self.assertRaises(ValueError):
            diag23.fixed_workload_diagnostic(
                stats, regression, {"clocks": [clock, copy.deepcopy(clock)]})

        for name in ("external_workload", "sampling_gap",
                     "invalid_overflow", "node_tie", "memory_jump"):
            result = diag23.fixed_workload_diagnostic(
                stats, diag23.synthetic_panel(name))
            self.assertNotEqual(result["verdict"], "clean", name)
            self.assertFalse(result["admission_authority"], name)
            self.assertFalse(result["hard_protections_relaxed"], name)
            self.assertTrue(result["static_synthetic_only"], name)
            self.assertFalse(result["measured"], name)
            self.assertFalse(result["causal_attribution"], name)
            self.assertEqual(result["bounded"]["n_samples"], 24, name)

    def test_bounds_and_forged_stats_rejected(self):
        stats = diag23.synthetic_stats()
        telemetry = diag23.synthetic_panel()
        too_many = copy.deepcopy(telemetry)
        too_many["samples"].append(copy.deepcopy(too_many["samples"][-1]))
        too_many["side"].append(copy.deepcopy(too_many["side"][-1]))
        too_many["browser"].append(copy.deepcopy(too_many["browser"][-1]))
        with self.assertRaises(ValueError):
            diag23.fixed_workload_diagnostic(stats, too_many)
        empty = copy.deepcopy(telemetry)
        empty["samples"] = []
        with self.assertRaises(ValueError):
            diag23.fixed_workload_diagnostic(stats, empty)
        with self.assertRaises(ValueError):
            diag23.fixed_workload_diagnostic(stats, [])
        with self.assertRaises(ValueError):
            diag23.fixed_workload_diagnostic(None, telemetry)
        for mutate in (
                lambda s: s.pop("20"),
                lambda s: s.__setitem__("21", copy.deepcopy(s["20"])),
                lambda s: s["18"].__setitem__("copies", 4),
                lambda s: s["19"].pop("copies"),
                lambda s: s["20"].__setitem__("copies", 45),
                lambda s: s["19"].__setitem__("width", 64),
                lambda s: s["20"].__setitem__("mode", "reset-x"),
                lambda s: s["19"].__setitem__("flags", 7),
                lambda s: s["19"].__setitem__("active_mask", 3),
                lambda s: s["19"].__setitem__("fused_fma", False),
                lambda s: s["19"].__setitem__("output_bytes", 1),
                lambda s: s["20"]["dir21_breakdown"].__setitem__(
                    "host_unpack_bytes", 1)):
            forged = copy.deepcopy(stats)
            mutate(forged)
            with self.assertRaises(ValueError):
                diag23.fixed_workload_diagnostic(forged, telemetry)

    def test_interference_counterexample(self):
        result = diag23.interference_counterexample()
        self.assertEqual(
            result["schema"], "diag23-interference-counterexample-v1")
        self.assertEqual(result["clean"]["verdict"], "clean")
        self.assertFalse(result["clean"]["interference_detected"])
        self.assertTrue(result["clean"]["workload_observed"])
        self.assertEqual(result["external_workload"]["verdict"],
                         "telemetry_warning")
        self.assertFalse(
            result["external_workload"]["interference_detected"])
        self.assertFalse(
            result["external_workload"]["measured_interference"])
        self.assertTrue(result["external_workload"]["telemetry_warning"])
        self.assertIn("unexpected_dominant_group",
                      result["external_workload"]["reasons"])
        self.assertEqual(result["sampling_gap"]["verdict"],
                         "quality_insufficient")
        self.assertFalse(
            result["sampling_gap"]["interference_detected"])
        self.assertTrue(result["sampling_gap"]["quality_insufficient"])
        for reason in ("interval_outside_vote_window",
                       "missing_or_incomplete_readings",
                       "high_points_without_votes"):
            self.assertIn(reason, result["sampling_gap"]["quality_reasons"])
        self.assertEqual(result["memory_jump"]["verdict"],
                         "telemetry_warning")
        self.assertTrue(result["memory_jump"]["telemetry_warning"])
        self.assertFalse(result["memory_jump"]["interference_detected"])
        self.assertEqual(result["memory_jump"]["telemetry_reasons"],
                         ["memory_jump_observed"])
        self.assertTrue(result["stats_forgery_rejected"])
        self.assertTrue(all(result["expected"].values()))
        self.assertFalse(result["admission_authority"])
        self.assertFalse(result["hard_protections_relaxed"])
        self.assertTrue(result["static_synthetic_only"])
        self.assertFalse(result["measured"])

    def test_synthetic_inputs(self):
        stats = diag23.synthetic_stats()
        self.assertEqual(set(stats), {"18", "19", "20"})
        for version in diag23.VERSIONS:
            self.assertEqual((stats[version]["width"],
                              stats[version]["height"],
                              stats[version]["strip_rows"]), (512, 512, 85))
            self.assertEqual(stats[version]["mode"], "exact")
            self.assertIn("dir21_breakdown", stats[version])
        panel = diag23.synthetic_panel()
        self.assertEqual(len(panel["samples"]), 24)
        self.assertEqual(len(panel["side"]), 24)
        self.assertEqual(len(panel["browser"]), 24)
        self.assertTrue(panel["closed"])
        self.assertEqual(panel["retries"], 0)
        for sample in panel["samples"]:
            self.assertEqual(set(sample), set(
                "stage stamp interval skew free gpu temp mhz mw source "
                "wallMs threadMs memory engines missing".split()))
            self.assertEqual(len(sample["memory"]), 5)
            self.assertEqual(len(sample["engines"]), 7)
        with self.assertRaises(ValueError):
            diag23.synthetic_panel("unknown")

    def test_sample_source_validation(self):
        stats = diag23.synthetic_stats()
        clean = diag23.fixed_workload_diagnostic(
            stats, diag23.synthetic_panel())
        self.assertEqual(clean["verdict"], "clean")
        self.assertEqual(clean["source_errors"], [])
        self.assertTrue(clean["analysis"]["source_checks"]["valid"])
        panel = diag23.synthetic_panel()
        panel["samples"][0]["source"] = []
        result = diag23.fixed_workload_diagnostic(stats, panel)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertFalse(result["clean"])
        self.assertIn("invalid_sample_source", result["quality_reasons"])
        self.assertEqual(result["source_errors"], [1])
        self.assertFalse(result["analysis"]["source_checks"]["valid"])
        self.assertIn("invalid_sample_source",
                      result["analysis"]["sampling_self_interference"]["flags"])
        panel = diag23.synthetic_panel()
        panel["samples"][0]["source"][0] = 1
        result = diag23.fixed_workload_diagnostic(stats, panel)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertEqual(result["source_errors"], [1])
        panel = diag23.synthetic_panel()
        panel["samples"][0]["source"][6] = "5"
        result = diag23.fixed_workload_diagnostic(stats, panel)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertEqual(result["source_errors"], [1])
        panel = diag23.synthetic_panel()
        panel["samples"][0]["source"][3] = 1
        result = diag23.fixed_workload_diagnostic(stats, panel)
        self.assertEqual(result["verdict"], "quality_insufficient")
        self.assertEqual(result["source_errors"], [1])


class TestDeviceSource(unittest.TestCase):
    def test_generate_and_validate_isolated_source(self):
        original_path = (
            _VRAM / "iir18" / "iir18_vulkan.cpp")
        before = original_path.read_text(encoding="utf-8")
        generated = device_diag.generate_iir18_source()
        after = original_path.read_text(encoding="utf-8")
        self.assertEqual(before, after)
        self.assertEqual(generated["schema"], "diag23-device-source-v1")
        self.assertEqual(generated["source_name"],
                         "iir18_diag23_vulkan.cpp")
        self.assertTrue(generated["static_synthetic_only"])
        self.assertFalse(generated["measured"])
        self.assertTrue(generated["coordinator_compiles"])
        self.assertFalse(generated["worker_device_authorized"])
        source = generated["source"]
        self.assertIsInstance(source, str)
        self.assertNotEqual(source, before)
        self.assertIn("dir21_breakdown", source)
        self.assertIn("dir21_wait_ms_", source)
        self.assertIn("qci.queueCount = 2u;", source)
        self.assertIn("selected_queue_count < 2u", source)
        self.assertIn("kDiag23ContentionBytes = 1024ULL * 1024ULL;", source)
        self.assertIn("kDiag23OverlapErrorNs = 100000ULL;", source)
        self.assertIn("vkCmdFillBuffer(", source)
        self.assertIn("VK_QUERY_TYPE_TIMESTAMP", source)
        self.assertIn("vkCmdWriteTimestamp(", source)
        self.assertIn("vkGetQueryPoolResults(", source)
        self.assertIn("fixed 512x512 exact mode", source)
        self.assertIn("--diag-contention", source)
        self.assertIn("--diag-no-contention", source)
        self.assertIn("bool diag_contention = false;", source)
        self.assertIn("qprops[q].timestampValidBits", source)
        self.assertIn("selected_timestamp_valid_bits", source)
        self.assertIn("diag_timestamp_valid_bits_", source)
        self.assertIn("diag23_rel_ticks", source)
        self.assertIn("diag23_floor_ns(fg_start_ns)", source)
        self.assertIn("diag23_floor_ns(c_end_ns)", source)
        self.assertIn("diag23_half_range_ok(fg_span_ticks", source)
        self.assertIn("c_end_rel - c_start_rel", source)
        self.assertGreaterEqual(
            source.count("diag23_half_range_ok("), 4)
        self.assertNotIn("phys_props_.limits.timestampValidBits", source)
        self.assertIn("diag_gpu_contention_available_", source)
        self.assertIn("fg_res == VK_SUCCESS", source)
        self.assertNotIn(
            "if (diag_timestamps_available_ && diag_contention_enabled_)",
            source)
        self.assertIn("steady_clock_relative_ns", source)
        self.assertIn("diag_host_origin_ns_", source)
        self.assertIn("gpu_timestamp_valid_bits", source)
        self.assertIn("c_start_rel - min_rel", source)
        self.assertIn("c_end_rel - min_rel", source)
        self.assertNotIn("shift + static_cast<uint64_t>", source)
        self.assertIn(
            "diag_fg_fence_end_ns_ - diag_fg_submit_start_ns_) / 1e6",
            source)
        self.assertIn(r'\"prerequisite_policy\"', source)
        self.assertIn(
            r'\"required_consecutive_same_type_points\": 3', source)
        self.assertIn(r'\"sampling_policy\"', source)
        self.assertIn(r'\"design_required\": \"ABBABAAB\"', source)
        self.assertIn(r'\"legacy_5ms_required\": true', source)
        self.assertIn(r'\"legacy_25ms_required\": true', source)
        self.assertIn(
            r'\"legacy_warning_parity_required\": true', source)
        self.assertIn(
            r'\"pair_open_interval_5pct_required\": true', source)
        self.assertIn(r'\"validation_policy\"', source)
        self.assertIn(r'\"proves_passed\": false', source)
        self.assertIn(r'\"measured_here\": false', source)
        self.assertNotIn(r'\"prerequisite\":', source)
        self.assertNotIn(r'\"sampling\":', source)
        self.assertNotIn(r'\"validation\":', source)
        self.assertIn(
            "out.precision(std::numeric_limits<double>::max_digits10);",
            source)
        self.assertIn(r'\"queue_latency_ns\": null', source)
        self.assertIn(r'\"gpu_time_ms\": ', source)
        self.assertIn(r'\"command_window_overlap_ns\": ', source)
        self.assertIn(
            r'\"command_window_overlap_exceeds_error\": ', source)
        self.assertIn(r'\"execution_unit_parallelism\": null', source)
        self.assertIn(r'\"parallelism_proven\": false', source)
        self.assertIn(r'\"handshake_verification_in_stats\": false', source)
        self.assertIn(r'\"output_verification_in_stats\": false', source)
        self.assertIn(r'\"verification_owner\"', source)
        self.assertNotIn("original_handshake_preserved", source)
        self.assertNotIn("original_output_preserved", source)
        vulkan19 = diag23._load_module("vulkan19")
        instrumented = vulkan19.instrument(source)
        self.assertIn("origin19", instrumented)
        self.assertIn("startup_ms", instrumented)
        self.assertIn('out << "  \\"x_tiles\\": "', instrumented)
        self.assertIn("release_diag_resources", source)
        self.assertIn("both_signaled", source)
        self.assertIn("both_idle", source)
        self.assertIn("contention_reclaimed", source)
        self.assertIn("combined_within_cap", source)
        self.assertIn("diag23-device-run-v1", source)
        self.assertIn("kDir18AllocationCapBytes", source)
        self.assertIn("DIR10_READY", source)
        self.assertIn("DIR10_DRAINED", source)
        validation = device_diag.validate_generated_source(source)
        self.assertTrue(validation["ok"])
        self.assertFalse(validation["compiled"])
        self.assertFalse(validation["measured"])
        self.assertTrue(all(validation["checks"].values()))
        self.assertEqual(validation["schema"],
                         "diag23-device-source-validation-v1")
        with self.assertRaises(ValueError):
            device_diag.validate_generated_source(
                source.replace("kDiag23OverlapErrorNs", "removed"))
        with self.assertRaises(ValueError):
            device_diag.validate_generated_source(source + "\n{")
        with self.assertRaises(ValueError):
            device_diag.validate_generated_source("")

    def test_interface_and_main(self):
        interface = device_diag.device_source_interface()
        self.assertEqual(
            interface["schema"], "diag23-device-source-interface-v1")
        self.assertIn("generate_iir18_source()", interface["api"])
        self.assertEqual(interface["contention"]["bytes"], 1048576)
        self.assertEqual(interface["contention"]["kind"], "single_fill")
        self.assertFalse(interface["contention"]["default_enabled"])
        self.assertEqual(interface["contention"]["enable_flag"],
                         "--diag-contention")
        self.assertEqual(interface["overlap_error_ns"], 100000)
        self.assertTrue(interface["foreground_gpu_readback_all_arms"])
        self.assertEqual(interface["prerequisite_policy"]
                         ["required_consecutive_same_type_points"], 3)
        self.assertFalse(interface["prerequisite_policy"]["proves_passed"])
        self.assertFalse(interface["prerequisite_policy"]["measured_here"])
        self.assertEqual(interface["timestamp_valid_bits_source"],
                         "selected VkQueueFamilyProperties."
                         "timestampValidBits")
        self.assertIn("overlap_normalization", interface)
        self.assertIn("half_range_protection", interface)
        self.assertEqual(
            interface["sampling_policy"]["design_required"], "ABBABAAB")
        self.assertTrue(
            interface["sampling_policy"]["legacy_5ms_required"])
        self.assertFalse(interface["sampling_policy"]["proves_passed"])
        self.assertFalse(interface["validation_policy"]["proves_passed"])
        self.assertTrue(interface["coordinator_compiles"])
        self.assertFalse(interface["worker_device_authorized"])
        self.assertFalse(interface["measured"])
        self.assertEqual(interface["fixed_workload"]["output_bytes"],
                         3145728)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            device_diag.main()
        payload = json.loads(buffer.getvalue())
        self.assertNotIn("source", payload)
        self.assertTrue(payload["validation"]["ok"])


def _seed(prefix):
    value = 0
    for char in prefix:
        value = (value * 31 + ord(char)) % 100000
    return value


def _shift_host(record, offset):
    host = record["timestamps"]["host"]
    for key, value in list(host.items()):
        if value:
            host[key] = value + offset
    return record


def _make_set(prefix, values, gpu=True, overlap_ns=500000,
              n_missing=False):
    blocks = []
    seed = _seed(prefix)
    for index, order in enumerate(device_replay.BLOCK_ORDERS):
        block = {}
        for k, arm in enumerate(order):
            if arm == "N" and n_missing:
                continue
            spec = values.get(arm, 100.0)
            scale = spec[index] if isinstance(spec, list) else spec
            record = device_replay.synthetic_run_record(
                launch_ms=100.0 * scale / 100.0,
                contention=(arm == "C"),
                gpu_available=gpu,
                overlap_ns=overlap_ns,
                tag="%s-%d-%s" % (prefix, index, arm))
            block[arm] = _shift_host(
                record, (seed * 100 + index * 10 + k) * 10 ** 9)
        spec = values.get("return", 100.0)
        scale = spec[index] if isinstance(spec, list) else spec
        record = device_replay.synthetic_run_record(
            launch_ms=100.0 * scale / 100.0, contention=False,
            gpu_available=gpu, tag="%s-%d-return" % (prefix, index))
        block["return"] = _shift_host(
            record, (seed * 100 + index * 10 + 3) * 10 ** 9)
        blocks.append(block)
    return blocks


class TestDeviceReplay(unittest.TestCase):
    def test_run_record_validation(self):
        base = device_replay.synthetic_run_record()
        check = device_replay.validate_run_record(
            base, expect_contention=False)
        self.assertFalse(check["contention_enabled"])
        self.assertTrue(check["gpu_available"])
        self.assertIsNone(check["overlap_ns"])
        self.assertFalse(check["command_window_overlap_exceeds_error"])
        self.assertIsNone(check["execution_unit_parallelism"])
        self.assertFalse(check["parallelism_proven"])
        self.assertFalse(check["queued_only"])
        self.assertEqual(check["gpu_time_ms"], 100.0)
        self.assertTrue(check["policies_checked_only"])
        self.assertFalse(check["policies_prove_passed"])
        self.assertFalse(check["actual_three_points_verified_here"])
        self.assertFalse(check["actual_sampling_verified_here"])
        self.assertTrue(check["recomputed"])
        disabled_no_gpu = device_replay.synthetic_run_record(
            contention=False, gpu_available=False)
        check = device_replay.validate_run_record(
            disabled_no_gpu, expect_contention=False)
        self.assertFalse(check["gpu_available"])
        self.assertIsNone(check["overlap_ns"])
        self.assertFalse(check["queued_only"])
        contention = device_replay.synthetic_run_record(
            contention=True, overlap_ns=500000)
        check = device_replay.validate_run_record(
            contention, expect_contention=True)
        self.assertTrue(check["contention_enabled"])
        self.assertTrue(check["gpu_available"])
        self.assertEqual(check["overlap_ns"], 501000)
        self.assertTrue(check["command_window_overlap_exceeds_error"])
        self.assertFalse(check["parallelism_proven"])
        self.assertFalse(check["queued_only"])
        queued = device_replay.synthetic_run_record(
            contention=True, overlap_ns=1000)
        check = device_replay.validate_run_record(
            queued, expect_contention=True)
        self.assertFalse(check["command_window_overlap_exceeds_error"])
        self.assertTrue(check["queued_only"])
        self.assertEqual(check["overlap_ns"], 2000)
        no_gpu = device_replay.synthetic_run_record(
            contention=True, gpu_available=False)
        check = device_replay.validate_run_record(
            no_gpu, expect_contention=True)
        self.assertFalse(check["gpu_available"])
        self.assertIsNone(check["overlap_ns"])
        self.assertFalse(check["command_window_overlap_exceeds_error"])
        self.assertTrue(check["queued_only"])

        def reject(mutator, record=contention):
            bad = copy.deepcopy(record)
            mutator(bad)
            with self.assertRaises(ValueError):
                device_replay.validate_run_record(bad)

        reject(lambda r: r["fixed_workload"]["tier"].__setitem__(
            "width", 256))
        reject(lambda r: r["fixed_workload"].__setitem__("mode", "reset-x"))
        reject(lambda r: r["fixed_workload"].__setitem__(
            "output_bytes", 1))
        reject(lambda r: r["fixed_workload"].__setitem__(
            "output_words", 786431))
        reject(lambda r: r["queue"].__setitem__("same_family", False))
        reject(lambda r: r["queue"].__setitem__("family_queue_count", 1))
        reject(lambda r: r["queue"].__setitem__(
            "foreground_queue_index", False))
        reject(lambda r: r["queue"].__setitem__(
            "contention_queue_index", True))
        reject(lambda r: r["contention"].__setitem__("bytes", 1))
        reject(lambda r: r["contention"].__setitem__("fill_value", False))
        reject(lambda r: r["contention"].__setitem__(
            "independent_buffer", False))
        reject(lambda r: r["contention"].__setitem__("submissions", True))
        reject(lambda r: r["contention"].__setitem__(
            "added_work_bytes", 1))
        reject(lambda r: r["timestamps"].__setitem__(
            "host_clock", "other"))
        reject(lambda r: r["timestamps"].__setitem__(
            "gpu_timestamp_valid_bits", 0))
        reject(lambda r: r["timestamps"].__setitem__(
            "gpu_timestamp_valid_bits", 65))
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "contention_end_ns", None))
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "contention_start_ns", None))
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "fg_start_ns",
            r["timestamps"]["gpu"]["fg_start_ns"] + 0.5))
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "fg_end_ns",
            r["timestamps"]["gpu"]["fg_end_ns"] + 1.0))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "command_window_overlap_ns",
            r["timestamps"]["overlap"]["command_window_overlap_ns"] + 0.5))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "timestamp_source", "none"))
        reject(lambda r: r["timestamps"]["host"].__setitem__(
            "fg_submit_end_ns", 1))
        reject(lambda r: r["timestamps"]["host"].__setitem__(
            "fg_fence_end_ns",
            r["timestamps"]["host"]["fg_fence_end_ns"] + 5000000))
        reject(lambda r: r["timestamps"]["host"].__setitem__(
            "contention_fence_end_ns", 12), base)
        reject(lambda r: r["timestamps"]["host"].update(
            contention_submit_start_ns=150000000,
            contention_submit_end_ns=152000000,
            contention_fence_end_ns=200000000))
        reject(lambda r: r["timestamps"].__setitem__(
            "gpu_timestamp_valid_bits", 1))
        reject(lambda r: r["timestamps"].__setitem__(
            "gpu_timestamp_valid_bits", 1), base)
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "overlap_error_ns", 1))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "command_window_overlap_exceeds_error", False))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "command_window_overlap_ns", 1))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "execution_unit_parallelism", 1.0))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "parallelism_proven", True))
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "queued_only", True))
        reject(lambda r: r["metrics"].__setitem__(
            "foreground_launch_to_complete_ms", 0))
        reject(lambda r: r["metrics"].__setitem__(
            "foreground_launch_to_complete_ms",
            r["metrics"]["foreground_launch_to_complete_ms"] + 0.001))
        reject(lambda r: r["metrics"].__setitem__(
            "foreground_launch_to_complete_ms",
            r["metrics"]["foreground_launch_to_complete_ms"] + 1e-7))
        reject(lambda r: r["metrics"].__setitem__("gpu_time_ms", 1.0))
        reject(lambda r: r["metrics"].__setitem__(
            "gpu_time_ms", r["metrics"]["gpu_time_ms"] + 1e-6))
        reject(lambda r: r["metrics"].__setitem__("queue_latency_ns", 5))
        reject(lambda r: r["metrics"]["throughput"].__setitem__(
            "bytes_per_ms", 1.0))
        reject(lambda r: r["metrics"]["throughput"].__setitem__(
            "gpu_bytes_per_ms",
            r["metrics"]["throughput"]["gpu_bytes_per_ms"] * 1.000001))
        reject(lambda r: r["fences"].__setitem__("both_signaled", False))
        reject(lambda r: r["fences"].__setitem__("timeout_ns", 1))
        reject(lambda r: r["fences"].__setitem__("fg_wait_ms", 1000))
        reject(lambda r: r["fences"].__setitem__(
            "contention_wait_ms", 1000))
        reject(lambda r: r["drain"].__setitem__("both_idle", False))
        reject(lambda r: r["drain"].__setitem__("contention_idle_ms", 2),
               base)
        reject(lambda r: r["reclaim"].__setitem__(
            "contention_reclaimed", False))
        reject(lambda r: r["resource_caps"].__setitem__(
            "combined_peak_bytes", 256 * 1024 * 1024 + 1))
        reject(lambda r: r["resource_caps"].__setitem__(
            "combined_within_cap", False))
        reject(lambda r: r["resource_caps"].__setitem__(
            "contention_allocated_bytes", 256 * 1024 * 1024))
        reject(lambda r: r["resource_caps"].__setitem__("cap_bytes", 1))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "required_consecutive_same_type_points", 2))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "same_type_required", False))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "aligned_required", False))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "enforced_by", ""))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "enforced_by", "unknown"))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "measured_here", True))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "proves_passed", True))
        reject(lambda r: r["prerequisite_policy"].__setitem__(
            "extra", True))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "design_required", "ABAB"))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "independent_on_off_required", False))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "legacy_5ms_required", False))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "legacy_25ms_required", False))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "legacy_warning_parity_required", False))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "pair_open_interval_5pct_required", False))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "balanced_required", False))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "enforced_by", ""))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "enforced_by", "unknown"))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "measured_here", True))
        reject(lambda r: r["sampling_policy"].__setitem__(
            "proves_passed", True))
        reject(lambda r: r["sampling_policy"].__setitem__("extra", True))
        reject(lambda r: r["validation_policy"].__setitem__(
            "fixed_512_exact_required", False))
        reject(lambda r: r["validation_policy"].__setitem__(
            "original_caps_preserved_required", False))
        reject(lambda r: r["validation_policy"].__setitem__(
            "original_stats_fields_preserved_required", False))
        reject(lambda r: r["validation_policy"].__setitem__(
            "iir21_breakdown_preserved_required", False))
        reject(lambda r: r["validation_policy"].__setitem__(
            "enforced_by", ""))
        reject(lambda r: r["validation_policy"].__setitem__(
            "enforced_by", "unknown"))
        reject(lambda r: r["validation_policy"].__setitem__(
            "measured_here", True))
        reject(lambda r: r["validation_policy"].__setitem__(
            "proves_passed", True))
        reject(lambda r: r["validation_policy"].__setitem__(
            "extra", True))
        reject(lambda r: r.__setitem__(
            "tag", "unregistered/arbitrary/tag"))
        reject(lambda r: r.__setitem__("tag", ""))
        reject(lambda r: r.__setitem__("tag", "sample 0"))
        valid_tag = copy.deepcopy(base)
        valid_tag["tag"] = "sample0"
        self.assertEqual(device_replay.validate_run_record(
            valid_tag, expect_contention=False)["schema"],
            "diag23-device-run-check-v1")
        reject(lambda r: r["expected_handshake"].__setitem__(0, "OTHER"))
        reject(lambda r: r.__setitem__(
            "handshake_verification_in_stats", True))
        reject(lambda r: r.__setitem__(
            "output_verification_in_stats", True))
        reject(lambda r: r.__setitem__("verification_owner", "self"))
        reject(lambda r: r.__setitem__("extra_unregistered_key", True))
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "fg_start_ns", None))
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "fg_start_ns", 1.0), no_gpu)
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "command_window_overlap_ns", 5), base)
        reject(lambda r: r["timestamps"]["overlap"].__setitem__(
            "timestamp_source", "gpu"), base)
        reject(lambda r: r["timestamps"]["gpu"].__setitem__(
            "contention_start_ns", 1.0), base)
        reject(lambda r: r["contention"].__setitem__("enabled", False),
               contention)

    def test_timestamp_overlap_boundaries(self):
        out = device_replay.normalize_gpu_timestamps(
            (300000, 800000), (0, 200000), valid_bits=64, period_ns=1.0)
        self.assertEqual(out["fg_start_ns"], 300000.0)
        self.assertEqual(out["fg_end_ns"], 800000.0)
        self.assertEqual(out["contention_start_ns"], 0.0)
        self.assertEqual(out["contention_end_ns"], 200000.0)
        self.assertEqual(out["command_window_overlap_ns"], 0.0)
        self.assertFalse(
            out["command_window_overlap_exceeds_error"])
        self.assertIsNone(out["execution_unit_parallelism"])
        self.assertFalse(out["parallelism_proven"])

        true_overlap = device_replay.normalize_gpu_timestamps(
            (300000, 800000), (600000, 900000),
            valid_bits=64, period_ns=1.0)
        self.assertEqual(
            true_overlap["command_window_overlap_ns"], 200000.0)
        self.assertTrue(
            true_overlap["command_window_overlap_exceeds_error"])
        exact_error = device_replay.normalize_gpu_timestamps(
            (300000, 800000), (500000, 600000),
            valid_bits=64, period_ns=1.0)
        self.assertEqual(
            exact_error["command_window_overlap_ns"], 100000.0)
        self.assertFalse(
            exact_error["command_window_overlap_exceeds_error"])
        scaled = device_replay.normalize_gpu_timestamps(
            (300000, 800000), (600000, 900000),
            valid_bits=64, period_ns=2.0)
        self.assertEqual(scaled["command_window_overlap_ns"], 400000.0)
        half_ns = device_replay.normalize_gpu_timestamps(
            (0, 500000), (0, 200001),
            valid_bits=64, period_ns=0.5)
        self.assertEqual(half_ns["fg_start_ns"], 0)
        self.assertEqual(half_ns["fg_end_ns"], 250000)
        self.assertEqual(half_ns["contention_start_ns"], 0)
        self.assertEqual(half_ns["contention_end_ns"], 100000)
        self.assertEqual(half_ns["command_window_overlap_ns"], 100000)
        self.assertFalse(
            half_ns["command_window_overlap_exceeds_error"])
        just_above = device_replay.normalize_gpu_timestamps(
            (0, 500000), (0, 200002),
            valid_bits=64, period_ns=0.5)
        self.assertEqual(just_above["contention_end_ns"], 100001)
        self.assertEqual(
            just_above["command_window_overlap_ns"], 100001)
        self.assertTrue(
            just_above["command_window_overlap_exceeds_error"])
        half_ns_round = device_replay.normalize_gpu_timestamps(
            (0, 500000), (0, 200003),
            valid_bits=64, period_ns=0.5)
        self.assertEqual(half_ns_round["contention_end_ns"], 100001)
        self.assertEqual(
            half_ns_round["command_window_overlap_ns"], 100001)
        self.assertTrue(
            half_ns_round["command_window_overlap_exceeds_error"])

        for contention in ((900000, 1000000), (0, 100000),
                           (800000, 900000)):
            out = device_replay.normalize_gpu_timestamps(
                (300000, 800000), contention,
                valid_bits=64, period_ns=1.0)
            self.assertEqual(out["command_window_overlap_ns"], 0.0)
            self.assertFalse(
                out["command_window_overlap_exceeds_error"])

        wrapped = device_replay.normalize_gpu_timestamps(
            (1000000, 100000), (1010000, 200000),
            valid_bits=20, period_ns=1.0)
        self.assertEqual(wrapped["fg_start_ns"], 0.0)
        self.assertEqual(wrapped["fg_end_ns"], 148576.0)
        self.assertEqual(wrapped["contention_start_ns"], 10000.0)
        self.assertEqual(wrapped["contention_end_ns"], 248576.0)
        self.assertEqual(
            wrapped["command_window_overlap_ns"], 138576.0)
        self.assertTrue(
            wrapped["command_window_overlap_exceeds_error"])
        wrapped_negative = device_replay.normalize_gpu_timestamps(
            (100000, 500000), (1030000, 250000),
            valid_bits=20, period_ns=1.0)
        self.assertEqual(wrapped_negative["fg_start_ns"], 118576.0)
        self.assertEqual(wrapped_negative["fg_end_ns"], 518576.0)
        self.assertEqual(
            wrapped_negative["contention_start_ns"], 0.0)
        self.assertEqual(
            wrapped_negative["contention_end_ns"], 268576.0)
        self.assertEqual(
            wrapped_negative["command_window_overlap_ns"], 150000.0)
        self.assertTrue(
            wrapped_negative["command_window_overlap_exceeds_error"])
        wrapped_before = device_replay.normalize_gpu_timestamps(
            (100000, 500000), (1030000, 20000),
            valid_bits=20, period_ns=1.0)
        self.assertEqual(wrapped_before["fg_start_ns"], 118576.0)
        self.assertEqual(wrapped_before["fg_end_ns"], 518576.0)
        self.assertEqual(wrapped_before["contention_start_ns"], 0.0)
        self.assertEqual(
            wrapped_before["contention_end_ns"], 38576.0)
        self.assertEqual(
            wrapped_before["command_window_overlap_ns"], 0.0)
        self.assertFalse(
            wrapped_before["command_window_overlap_exceeds_error"])
        with self.assertRaises(ValueError):
            device_replay.normalize_gpu_timestamps(
                (300000, 800000), (900000, 600000),
                valid_bits=64, period_ns=1.0)
        with self.assertRaises(ValueError):
            device_replay.normalize_gpu_timestamps(
                (0, 1), (0, 1), valid_bits=1, period_ns=1.0)
        with self.assertRaises(ValueError):
            device_replay.normalize_gpu_timestamps(
                (0, 2), (0, 1), valid_bits=2, period_ns=1.0)
        with self.assertRaises(ValueError):
            device_replay.normalize_gpu_timestamps(
                (0, 10), (0, 16), valid_bits=5, period_ns=1.0)
        just_under_half = device_replay.normalize_gpu_timestamps(
            (0, 1), (0, 1), valid_bits=2, period_ns=1.0)
        self.assertEqual(
            just_under_half["command_window_overlap_ns"], 1)
        self.assertFalse(
            just_under_half["command_window_overlap_exceeds_error"])
        no_contention = device_replay.normalize_gpu_timestamps(
            (300000, 800000), None, valid_bits=64, period_ns=1.0)
        self.assertIsNone(no_contention["contention_start_ns"])
        self.assertIsNone(
            no_contention["command_window_overlap_ns"])
        with self.assertRaises(ValueError):
            device_replay.normalize_gpu_timestamps(
                (300000, 800000), (600000, 900000), valid_bits=0)
        normalized = device_replay.synthetic_run_record(
            launch_ms=100.0000004, contention=False)
        self.assertEqual(
            normalized["metrics"]["foreground_launch_to_complete_ms"],
            100.0)
        check = device_replay.validate_run_record(
            normalized, expect_contention=False)
        self.assertTrue(check["gpu_available"])
        self.assertEqual(check["gpu_time_ms"], 100.0)

    def test_diagnostic_recompute(self):
        insensitive = device_replay.recompute_diagnostic([
            _make_set("ins-a", {}),
            _make_set("ins-b", {})])
        self.assertEqual(insensitive["schema"],
                         "diag23-device-diagnostic-v1")
        self.assertEqual(insensitive["verdict"], "insensitive")
        self.assertTrue(insensitive["agreement"])
        self.assertTrue(insensitive["dual_batch_ok"])
        self.assertFalse(insensitive["sets"][0]["positiveControlDetected"])
        self.assertFalse(insensitive["execution_unit_parallelism_proven"])
        self.assertEqual(insensitive["overlap_scope"],
                         device_replay.OVERLAP_SCOPE)
        self.assertFalse(insensitive["admission_authority"])
        self.assertFalse(insensitive["hard_protections_relaxed"])
        self.assertTrue(insensitive["static_synthetic_only"])
        self.assertFalse(insensitive["measured"])
        self.assertTrue(insensitive["no_pooling"])
        self.assertTrue(all(item["recoveryAllOk"]
                            for item in insensitive["sets"]))

        equivalent = device_replay.recompute_diagnostic([
            _make_set("eq-a", {"C": 110.0}),
            _make_set("eq-b", {"C": 110.0})])
        self.assertEqual(equivalent["verdict"], "equivalent")
        self.assertTrue(equivalent["dual_batch_ok"])
        self.assertTrue(
            equivalent["sets"][0]["positiveControlDetected"])
        self.assertEqual(equivalent["sets"][0]["cMinPct"], 10.0)
        self.assertEqual(equivalent["sets"][0]["cMaxPct"], 10.0)
        self.assertEqual(equivalent["sets"][0]["nChangesPct"],
                         [0.0] * 6)
        for block in equivalent["sets"][0]["blocks"]:
            self.assertAlmostEqual(
                block["changes"]["C"]["throughputChangePct"],
                100.0 / 110.0 * 100.0 - 100.0, places=6)

        adverse = device_replay.recompute_diagnostic([
            _make_set("adv-a", {"C": 110.0, "N": 110.0}),
            _make_set("adv-b", {"C": 110.0, "N": 110.0})])
        self.assertEqual(adverse["verdict"], "adverse")
        self.assertTrue(adverse["dual_batch_ok"])

        inconclusive = device_replay.recompute_diagnostic([
            _make_set("inc-a", {
                "C": 110.0,
                "N": [100.0, 110.0, 100.0, 110.0, 100.0, 110.0]}),
            _make_set("inc-b", {
                "C": 110.0,
                "N": [100.0, 110.0, 100.0, 110.0, 100.0, 110.0]})])
        self.assertEqual(inconclusive["verdict"], "inconclusive")
        self.assertFalse(inconclusive["dual_batch_ok"])

        queued = device_replay.recompute_diagnostic([
            _make_set("q-a", {"C": 110.0}, gpu=False),
            _make_set("q-b", {"C": 110.0}, gpu=False)])
        self.assertEqual(queued["verdict"], "queued_only")
        self.assertFalse(queued["dual_batch_ok"])
        self.assertFalse(queued["sets"][0]["cAllOverlap"])
        self.assertTrue(queued["sets"][0]["blocks"][0]["cQueuedOnly"])

        missing = device_replay.recompute_diagnostic([
            _make_set("m-a", {"C": 110.0}, n_missing=True),
            _make_set("m-b", {"C": 110.0}, n_missing=True)])
        self.assertEqual(missing["verdict"], "n_missing")
        self.assertFalse(missing["dual_batch_ok"])
        self.assertTrue(missing["sets"][0]["nMissing"])
        self.assertIsNone(missing["sets"][0]["nChangesPct"])
        with self.assertRaises(ValueError):
            device_replay.recompute_diagnostic([
                _make_set("mix-a", {"C": 110.0}, n_missing=True),
                _make_set("mix-b", {"C": 110.0})])

        with self.assertRaises(ValueError):
            device_replay.recompute_diagnostic([
                _make_set("rec-a", {"C": 110.0, "return": 106.0}),
                _make_set("rec-b", {"C": 110.0})])
        reused = _make_set("reuse-a", {"C": 110.0})
        reused2 = copy.deepcopy(reused)
        for index, block in enumerate(reused2):
            for arm, record in block.items():
                record["tag"] = "duplicate-%d-%s" % (index, arm)
        with self.assertRaises(ValueError):
            device_replay.recompute_diagnostic([reused, reused2])

        discordant = device_replay.recompute_diagnostic([
            _make_set("dis-a", {"C": 110.0}),
            _make_set("dis-b", {"C": 110.0, "N": 110.0})])
        self.assertEqual(discordant["verdict"], "discordant")
        self.assertFalse(discordant["agreement"])
        self.assertFalse(discordant["dual_batch_ok"])

        tie = device_replay.recompute_diagnostic([
            _make_set("tie-a", {"C": 105.0}),
            _make_set("tie-b", {"C": 105.0})])
        self.assertEqual(tie["verdict"], "insensitive")
        self.assertEqual(tie["sets"][0]["thresholdEvents"]["cOver5"], [])
        n_tie = device_replay.recompute_diagnostic([
            _make_set("ntie-a", {"C": 110.0, "N": 105.0}),
            _make_set("ntie-b", {"C": 110.0, "N": 105.0})])
        self.assertEqual(n_tie["verdict"], "inconclusive")
        self.assertFalse(n_tie["dual_batch_ok"])
        with self.assertRaises(ValueError):
            device_replay.recompute_diagnostic(
                [_make_set("bad-a", {"C": 110.0}),
                 _make_set("bad-b", {"C": 110.0})][:1])

    def test_sensitivity_and_interface(self):
        def pairs(prefix, c_ms, return_ms=100.0, gpu=True,
                  include_return=True):
            result = []
            seed = _seed(prefix)
            for index, order in enumerate(
                    device_replay.SENSITIVITY_ORDERS):
                pair = {}
                for k, arm in enumerate(order):
                    ms = 100.0 * (c_ms if arm == "C" else 100.0) / 100.0
                    record = device_replay.synthetic_run_record(
                        launch_ms=ms, contention=(arm == "C"),
                        gpu_available=gpu,
                        overlap_ns=500000,
                        tag="%s-%d-%s" % (prefix, index, arm))
                    pair[arm] = _shift_host(
                        record, (seed * 100 + index * 10 + k) * 10 ** 9)
                if include_return:
                    record = device_replay.synthetic_run_record(
                        launch_ms=100.0 * return_ms / 100.0,
                        contention=False, gpu_available=gpu,
                        tag="%s-%d-return" % (prefix, index))
                    pair["return"] = _shift_host(
                        record, (seed * 100 + index * 10 + 3) * 10 ** 9)
                result.append(pair)
            return result

        sensitive = device_replay.recompute_sensitivity(
            pairs("sens", 110.0))
        self.assertEqual(sensitive["verdict"], "sensitive")
        for value in sensitive["changesPct"]:
            self.assertAlmostEqual(value, 10.0, places=6)
        self.assertTrue(sensitive["recoveryAllOk"])
        self.assertFalse(
            sensitive["execution_unit_parallelism_proven"])
        insensitive = device_replay.recompute_sensitivity(
            pairs("insens", 100.0))
        self.assertEqual(insensitive["verdict"], "insensitive")
        unrecovered = device_replay.recompute_sensitivity(
            pairs("unrec", 110.0, return_ms=106.0))
        self.assertEqual(unrecovered["verdict"], "unrecovered")
        self.assertFalse(unrecovered["recoveryAllOk"])
        queued = device_replay.recompute_sensitivity(
            pairs("qbase", 110.0, gpu=False))
        self.assertEqual(queued["verdict"], "queued_only")
        missing_return = pairs("noret", 110.0, include_return=False)
        with self.assertRaises(ValueError):
            device_replay.recompute_sensitivity(missing_return)
        with self.assertRaises(ValueError):
            device_replay.recompute_sensitivity(pairs("short", 110.0)[:5])
        bad_order = pairs("bad", 110.0)
        bad_order[0] = {
            "C": bad_order[0]["C"], "I": bad_order[0]["I"],
            "return": bad_order[0]["return"]}
        with self.assertRaises(ValueError):
            device_replay.recompute_sensitivity(bad_order)
        reused = pairs("reuse", 110.0)
        reused[1] = copy.deepcopy(reused[0])
        for arm, record in reused[1].items():
            record["tag"] = "dup-%s" % arm
        with self.assertRaises(ValueError):
            device_replay.recompute_sensitivity(reused)
        interface = device_replay.device_replay_interface()
        self.assertEqual(
            interface["schema"], "diag23-device-replay-interface-v1")
        self.assertEqual(interface["block_orders"],
                         list(device_replay.BLOCK_ORDERS))
        self.assertEqual(interface["sensitivity_orders"],
                         list(device_replay.SENSITIVITY_ORDERS))
        self.assertEqual(interface["overlap_scope"],
                         device_replay.OVERLAP_SCOPE)
        self.assertFalse(
            interface["execution_unit_parallelism_proven"])
        self.assertFalse(interface["handshake_verified_in_stats"])
        self.assertFalse(interface["output_verified_in_stats"])
        self.assertTrue(interface["dual_batch_agreement_required"])
        self.assertTrue(interface["no_pooling"])
        self.assertFalse(interface["admission_authority"])
        self.assertFalse(interface["hard_protections_relaxed"])
        self.assertTrue(interface["static_synthetic_only"])
        self.assertFalse(interface["measured"])
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            device_replay.main()
        self.assertEqual(json.loads(buffer.getvalue()), interface)


if __name__ == "__main__":
    unittest.main()
