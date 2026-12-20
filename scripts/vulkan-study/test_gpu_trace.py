"""Synthetic strict-parsing tests for scripts/vulkan-study/gpu_trace.py.

Offline only: no Vulkan driver, compiler, GPU, RAW or network.  No test reads
outside this tree or writes files.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gpu_trace
import raw_pairs

API_12 = (1 << 22) | (2 << 12)


def make_counters(dispatches=2, submits=1, **overrides):
    row = {
        "arm": "C",
        "loader": API_12,
        "api": API_12,
        "device_api": API_12,
        "vendor": 0x10DE,
        "device": 0x1234,
        "driver": 1,
        "feature": 0,
        "limit": 0,
        "entry": 0,
        "enabled": 0,
        "pools": 1,
        "allocs": dispatches,
        "updates": dispatches,
        "binds": dispatches,
        "pushes": 0,
        "dispatches": dispatches,
        "submits": submits,
        "max_bindings": 8,
        "layouts": 5,
        "push_layouts": 0,
        "resets": 0,
    }
    row.update(overrides)
    return row


def make_cap(**overrides):
    cap = {
        "status": "ok",
        "reason": "",
        "queue_family": 0,
        "queue_valid_bits": 36,
        "transfer_family": 1,
        "transfer_valid_bits": 36,
        "period_ns": 1.0,
        "query_capacity": 64,
        "compute_supported": True,
        "transfer_supported": True,
        "transfer_reason": "",
    }
    cap.update(overrides)
    return cap


def make_cal(**overrides):
    cal = {
        "status": "ok",
        "reason": "",
        "host_domain": "qpc",
        "device_domain": "device_timestamp",
        "host_frequency_hz": 10000000.0,
        "samples": 4,
        "max_deviation_ns": 25.0,
        "device_time": 1000,
        "host_time": 2000,
    }
    cal.update(overrides)
    return cal


def make_xfer(**overrides):
    xfer = {kind: {"ops": 0, "bytes": 0} for kind in ("upload", "readback", "fill", "copy")}
    xfer.update(overrides)
    return xfer


_DEFAULT = object()


def make_sub(
    bid=0,
    kind="compute",
    queue="compute",
    dispatches=1,
    threads=128,
    mixed=False,
    xfer=None,
    cpu=None,
    gpu=_DEFAULT,
):
    if cpu is None:
        cpu = {"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000}
    if gpu is _DEFAULT:
        gpu = {"start_tick": 100, "end_tick": 200, "queries": 2 + 2 * dispatches}
    return {
        "t": "sub",
        "i": 0,
        "bid": bid,
        "kind": kind,
        "queue": queue,
        "dispatches": dispatches,
        "threads": threads,
        "mixed": mixed,
        "xfer": make_xfer() if xfer is None else xfer,
        "cpu": cpu,
        "gpu": gpu,
    }


def make_ker(bid=0, name="spk_mul", threads=128, groups=1, gpu=_DEFAULT, qstart=2):
    if gpu is _DEFAULT:
        gpu = {"start_tick": 120, "end_tick": 180, "qstart": qstart, "qend": qstart + 1}
    return {
        "t": "ker",
        "i": 0,
        "bid": bid,
        "name": name,
        "threads": threads,
        "groups": groups,
        "gpu": gpu,
    }


def make_header(events, counters, cap=None, cal=None, err="", totals=None, seq=1, version=1):
    if totals is None:
        totals = {
            "dispatches": counters["dispatches"],
            "submits": counters["submits"],
            "queries": sum(
                event["gpu"]["queries"]
                for event in events
                if event["t"] == "sub" and event["gpu"] is not None
            ),
        }
    return {
        "t": "snap",
        "v": version,
        "seq": seq,
        "events": len(events),
        "err": err,
        "totals": totals,
        "cap": make_cap() if cap is None else cap,
        "cal": make_cal() if cal is None else cal,
    }


def snapshot(counters, events, cap=None, cal=None, err="", totals=None, seq=1, version=1):
    rows = [make_header(events, counters, cap, cal, err, totals, seq, version)]
    for index, event in enumerate(events):
        copied = copy.deepcopy(event)
        copied["i"] = index
        rows.append(copied)
    return rows


def base_case():
    """One compute submit with two kernels, 32-bit ticks, period 1 ns."""
    previous = make_counters(dispatches=2, submits=1)
    counters = make_counters(dispatches=4, submits=2)
    submit = make_sub(
        bid=0,
        dispatches=2,
        threads=200,
        gpu={"start_tick": 100, "end_tick": 300, "queries": 6},
    )
    k1 = make_ker(
        bid=0, name="spk_mul", threads=100, gpu={"start_tick": 120, "end_tick": 180, "qstart": 2, "qend": 3}
    )
    k2 = make_ker(
        bid=0, name="spk_add", threads=100, gpu={"start_tick": 200, "end_tick": 280, "qstart": 4, "qend": 5}
    )
    return previous, counters, snapshot(counters, [submit, k1, k2])


class SnapshotParsingTests(unittest.TestCase):
    def test_initial_and_unsupported_do_not_allow_phantom_queries(self):
        counters = make_counters(dispatches=1, submits=1)
        rows = snapshot(counters, [make_sub(), make_ker()], seq=0)
        gpu_trace.read_snapshot(rows, counters, None, "initial")
        rows[0]["totals"]["queries"] += 1
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, None, "initial")
        cap = make_cap(
            status="unsupported",
            reason="queue_family_query_missing",
            queue_valid_bits=0,
            transfer_valid_bits=0,
            compute_supported=False,
            transfer_supported=False,
            transfer_reason="queue_family_query_missing",
        )
        previous = make_counters(dispatches=1, submits=1)
        counters = make_counters(dispatches=2, submits=2)
        rows = snapshot(counters, [make_sub(gpu=None), make_ker(gpu=None)], cap=cap)
        gpu_trace.read_snapshot(rows, counters, previous, "warm")
        rows[0]["totals"]["queries"] = 2
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, previous, "warm")
        rows[0]["totals"]["queries"] = 0
        rows[0]["cap"]["period_ns"] = 0
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, previous, "warm")

    def test_pure_transfer_direction_must_match_bytes(self):
        before = make_counters(dispatches=1, submits=1)
        after = make_counters(dispatches=1, submits=2)
        sub = make_sub(
            kind="upload", dispatches=0, threads=0, xfer=make_xfer(readback={"ops": 1, "bytes": 32})
        )
        with self.assertRaisesRegex(raw_pairs.Reject, "direction"):
            gpu_trace.read_snapshot(snapshot(after, [sub]), after, before, "set")

    def test_supported_snapshot_reports_separate_domains_and_units(self):
        previous, counters, rows = base_case()
        result = gpu_trace.read_snapshot(rows, counters, previous, "switch")
        self.assertEqual(result["phase"], "switch")
        self.assertTrue(result["capability"]["supported"])
        self.assertTrue(result["calibration"]["available"])
        self.assertEqual(result["calibration"]["host_domain"], "qpc")
        self.assertEqual(result["calibration"]["max_deviation_ns"], 25.0)
        self.assertEqual(result["cpu"]["submit_ns"], 100)
        self.assertEqual(result["cpu"]["wait_ns"], 900)
        self.assertEqual(result["cpu"]["span_ns"], 1000)
        gpu = result["gpu"]
        self.assertTrue(gpu["supported"])
        self.assertEqual(gpu["submits"]["count"], 1)
        self.assertAlmostEqual(gpu["submits"]["gpu_ns"], 200.0)
        self.assertEqual(gpu["stages"]["compute"]["submits"], 1)
        self.assertAlmostEqual(gpu["stages"]["compute"]["gpu_ns"], 200.0)
        self.assertEqual(gpu["kernels"]["by_name"]["spk_mul"]["calls"], 1)
        self.assertAlmostEqual(gpu["kernels"]["by_name"]["spk_mul"]["gpu_ns"], 60.0)
        self.assertAlmostEqual(gpu["kernels"]["by_name"]["spk_add"]["gpu_ns"], 80.0)
        self.assertAlmostEqual(gpu["kernels"]["total"]["gpu_ns"], 140.0)
        self.assertEqual(gpu["kernels"]["total"]["calls"], 2)
        self.assertEqual(result["counts"]["crvk_delta"]["dispatches"], 2)
        self.assertEqual(result["counts"]["crvk_delta"]["submits"], 1)
        self.assertEqual(set(result["counts"]["crvk_delta"]), set(gpu_trace.COUNT_FIELDS))
        self.assertEqual(result["counts"]["trace"]["queries"], 6)
        self.assertEqual(result["units"]["time"], "ns")
        json.dumps(result, allow_nan=False)

    def test_first_snapshot_previous_none_and_zero_delta_snapshot(self):
        counters = make_counters(dispatches=2, submits=1)
        submit = make_sub(
            bid=0,
            dispatches=2,
            threads=200,
            gpu={"start_tick": 100, "end_tick": 300, "queries": 6},
        )
        k1 = make_ker(
            bid=0,
            name="spk_mul",
            threads=100,
            gpu={"start_tick": 120, "end_tick": 180, "qstart": 2, "qend": 3},
        )
        k2 = make_ker(
            bid=0,
            name="spk_add",
            threads=100,
            gpu={"start_tick": 200, "end_tick": 280, "qstart": 4, "qend": 5},
        )
        rows = snapshot(counters, [submit, k1, k2], seq=0)
        first = gpu_trace.read_snapshot(rows, counters, None, "initial")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, None, "switch")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(snapshot(counters, [submit, k1, k2], seq=5), counters, None, "initial")
        self.assertEqual(first["counts"]["crvk_delta"]["submits"], 1)
        # A set_params-like report with no GPU work still validates.
        quiet = snapshot(
            counters,
            [],
            totals={
                "dispatches": counters["dispatches"],
                "submits": counters["submits"],
                "queries": 1,
            },
        )
        result = gpu_trace.read_snapshot(quiet, counters, counters, "set")
        self.assertEqual(result["gpu"]["submits"]["count"], 0)
        self.assertEqual(result["cpu"]["span_ns"], 0)
        self.assertEqual(result["counts"]["crvk_delta"]["dispatches"], 0)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(quiet, counters, counters, "open")

    def test_all_phases_accepted(self):
        previous, counters, rows = base_case()
        for phase in gpu_trace.PHASES[1:]:
            result = gpu_trace.read_snapshot(rows, counters, previous, phase)
            self.assertEqual(result["phase"], phase)

    def test_calibration_unavailable_is_explicit_and_not_attributed(self):
        previous, counters, rows = base_case()
        cal = make_cal(
            status="unavailable",
            reason="extension_unavailable",
            host_domain="",
            device_domain="",
            host_frequency_hz=0.0,
            samples=0,
            max_deviation_ns=0.0,
            device_time=0,
            host_time=0,
        )
        rows[0]["cal"] = cal
        result = gpu_trace.read_snapshot(rows, counters, previous, "warm")
        self.assertFalse(result["calibration"]["available"])
        self.assertEqual(result["calibration"]["reason"], "extension_unavailable")
        self.assertEqual(result["calibration"]["host_frequency_hz"], 0.0)
        # GPU timestamps remain in their own domain and are still reported.
        self.assertAlmostEqual(result["gpu"]["submits"]["gpu_ns"], 200.0)

    def test_unsupported_queue_timestamps_degrade_without_fake_timings(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=2)
        cap = make_cap(
            status="unsupported",
            reason="queue_timestamp_bits_zero",
            queue_valid_bits=0,
            transfer_valid_bits=0,
            compute_supported=False,
            transfer_supported=False,
            transfer_reason="queue_timestamp_bits_zero",
        )
        submit = make_sub(dispatches=1, threads=128, gpu=None)
        kernel = make_ker(gpu=None)
        rows = snapshot(counters, [submit, kernel], cap=cap)
        result = gpu_trace.read_snapshot(rows, counters, previous, "warm")
        self.assertFalse(result["capability"]["supported"])
        self.assertEqual(result["capability"]["reason"], "queue_timestamp_bits_zero")
        self.assertFalse(result["gpu"]["supported"])
        self.assertEqual(result["gpu"]["reason"], "queue_timestamp_bits_zero")
        self.assertNotIn("gpu_ns", result["gpu"]["kernels"]["by_name"]["spk_mul"])
        self.assertEqual(result["gpu"]["kernels"]["by_name"]["spk_mul"]["calls"], 1)
        self.assertEqual(result["gpu"]["transfers"]["upload"]["ops"], 0)
        self.assertEqual(result["cpu"]["wait_ns"], 900)
        self.assertEqual(result["counts"]["trace"]["dispatches"], 1)

    def test_transfer_queue_without_timestamp_bits_is_untimed_but_counted(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=3)
        cap = make_cap(
            transfer_valid_bits=0,
            transfer_supported=False,
            transfer_reason="queue_timestamp_bits_zero",
        )
        compute = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            gpu={"start_tick": 100, "end_tick": 180, "queries": 4},
        )
        kernel = make_ker(bid=0, gpu={"start_tick": 110, "end_tick": 160, "qstart": 2, "qend": 3})
        transfer = make_sub(
            bid=1,
            queue="transfer",
            kind="upload",
            dispatches=0,
            threads=0,
            xfer=make_xfer(upload={"ops": 1, "bytes": 4096}),
            cpu={"submit_ns": 50, "wait_ns": 550, "start_ns": 1100, "end_ns": 1700},
            gpu=None,
        )
        rows = snapshot(counters, [compute, kernel, transfer], cap=cap)
        result = gpu_trace.read_snapshot(rows, counters, previous, "export")
        self.assertTrue(result["gpu"]["supported"])
        self.assertEqual(result["gpu"]["submits"]["timed"], 1)
        self.assertEqual(result["gpu"]["submits"]["untimed"], 1)
        self.assertEqual(result["gpu"]["stages"]["upload"]["untimed_submits"], 1)
        self.assertEqual(result["gpu"]["transfers"]["upload"]["ops"], 1)
        self.assertEqual(result["gpu"]["transfers"]["upload"]["bytes"], 4096)
        self.assertEqual(result["gpu"]["transfers"]["upload"]["timed_submits"], 0)

    def test_transfer_queue_uses_its_own_valid_bits(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=3)
        cap = make_cap(transfer_valid_bits=40)
        compute = make_sub(
            bid=0,
            dispatches=1,
            threads=128,
            gpu={"start_tick": 100, "end_tick": 180, "queries": 4},
        )
        kernel = make_ker(bid=0, gpu={"start_tick": 110, "end_tick": 160, "qstart": 2, "qend": 3})
        transfer = make_sub(
            bid=1,
            queue="transfer",
            kind="upload",
            dispatches=0,
            threads=0,
            xfer=make_xfer(upload={"ops": 1, "bytes": 4096}),
            cpu={"submit_ns": 50, "wait_ns": 450, "start_ns": 2000, "end_ns": 2500},
            gpu={"start_tick": 100, "end_tick": 300, "queries": 2},
        )
        rows = snapshot(counters, [compute, kernel, transfer], cap=cap)
        result = gpu_trace.read_snapshot(rows, counters, previous, "export")
        self.assertAlmostEqual(result["gpu"]["transfers"]["upload"]["gpu_ns"], 200.0)
        bad = copy.deepcopy(rows)
        bad[3]["gpu"]["start_tick"] = 1 << 40
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "export")

    def test_mixed_batch_keeps_transfer_bytes_out_of_attributed_gpu_time(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=2)
        submit = make_sub(
            dispatches=1,
            threads=64,
            mixed=True,
            xfer=make_xfer(upload={"ops": 1, "bytes": 1024}),
            gpu={"start_tick": 100, "end_tick": 300, "queries": 4},
        )
        kernel = make_ker(threads=64, gpu={"start_tick": 120, "end_tick": 220, "qstart": 2, "qend": 3})
        rows = snapshot(counters, [submit, kernel])
        result = gpu_trace.read_snapshot(rows, counters, previous, "switch")
        gpu = result["gpu"]
        self.assertEqual(gpu["stages"]["mixed"]["submits"], 1)
        self.assertAlmostEqual(gpu["stages"]["mixed"]["gpu_ns"], 200.0)
        self.assertNotIn("compute", gpu["stages"])
        self.assertEqual(gpu["transfers"]["upload"]["ops"], 1)
        self.assertEqual(gpu["transfers"]["upload"]["bytes"], 1024)
        self.assertEqual(gpu["transfers"]["upload"]["timed_submits"], 0)
        self.assertEqual(gpu["transfers"]["mixed_ops"], 1)
        self.assertEqual(gpu["transfers"]["mixed_bytes"], 1024)
        self.assertAlmostEqual(gpu["transfers"]["mixed_gpu_ns"], 200.0)
        self.assertAlmostEqual(gpu["kernels"]["total"]["gpu_ns"], 100.0)
        self.assertAlmostEqual(gpu["submits"]["gpu_ns"], 200.0)

    def test_overlapping_kernel_intervals_are_unioned_not_summed(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=4, submits=2)
        submit = make_sub(dispatches=2, threads=200, gpu={"start_tick": 100, "end_tick": 500, "queries": 6})
        k1 = make_ker(
            name="spk_a", threads=100, gpu={"start_tick": 120, "end_tick": 300, "qstart": 2, "qend": 3}
        )
        k2 = make_ker(
            name="spk_b", threads=100, gpu={"start_tick": 200, "end_tick": 420, "qstart": 4, "qend": 5}
        )
        result = gpu_trace.read_snapshot(snapshot(counters, [submit, k1, k2]), counters, previous, "switch")
        gpu = result["gpu"]
        self.assertAlmostEqual(gpu["kernels"]["total"]["gpu_ns"], 300.0)
        self.assertAlmostEqual(gpu["kernels"]["by_name"]["spk_a"]["gpu_ns"], 180.0)
        self.assertAlmostEqual(gpu["kernels"]["by_name"]["spk_b"]["gpu_ns"], 220.0)

    def test_modulo_wrap_is_computed_with_integer_ticks(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=3, submits=2)
        top = (1 << 36) - 16
        submit = make_sub(
            dispatches=1,
            threads=64,
            gpu={"start_tick": top, "end_tick": 16, "queries": 4},
        )
        kernel = make_ker(
            threads=64,
            gpu={"start_tick": top + 8, "end_tick": 8, "qstart": 2, "qend": 3},
        )
        rows = snapshot(counters, [submit, kernel])
        result = gpu_trace.read_snapshot(rows, counters, previous, "warm")
        self.assertAlmostEqual(result["gpu"]["submits"]["gpu_ns"], 32.0)
        self.assertAlmostEqual(result["gpu"]["kernels"]["total"]["gpu_ns"], 16.0)

    def test_second_snapshot_deltas_and_cumulative_header_totals(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=4, submits=3)
        submit1 = make_sub(
            bid=4,
            dispatches=2,
            threads=200,
            gpu={"start_tick": 1000, "end_tick": 1200, "queries": 6},
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 3000, "end_ns": 4000},
        )
        k1 = make_ker(
            bid=4,
            name="spk_mul",
            threads=100,
            gpu={"start_tick": 1020, "end_tick": 1080, "qstart": 2, "qend": 3},
        )
        k2 = make_ker(
            bid=4,
            name="spk_add",
            threads=100,
            gpu={"start_tick": 1100, "end_tick": 1180, "qstart": 4, "qend": 5},
        )
        transfer = make_sub(
            bid=5,
            queue="transfer",
            kind="readback",
            dispatches=0,
            threads=0,
            xfer=make_xfer(readback={"ops": 1, "bytes": 8192}),
            cpu={"submit_ns": 50, "wait_ns": 450, "start_ns": 4200, "end_ns": 4700},
            gpu={"start_tick": 1300, "end_tick": 1500, "queries": 2},
        )
        rows = snapshot(counters, [submit1, k1, k2, transfer])
        result = gpu_trace.read_snapshot(rows, counters, previous, "export")
        self.assertEqual(result["counts"]["crvk_delta"]["dispatches"], 2)
        self.assertEqual(result["counts"]["crvk_delta"]["submits"], 2)
        self.assertEqual(result["gpu"]["transfers"]["readback"]["bytes"], 8192)
        self.assertAlmostEqual(result["gpu"]["transfers"]["readback"]["gpu_ns"], 200.0)
        self.assertAlmostEqual(result["gpu"]["submits"]["gpu_ns"], 400.0)

    def test_validation_errors_raise_reject(self):
        previous, counters, rows = base_case()

        def reject(mutator, phase="warm", prev=previous, cnt=counters, data=rows):
            mutated = copy.deepcopy(data)
            new_prev, new_cnt = mutator(mutated)
            with self.assertRaises(raw_pairs.Reject):
                gpu_trace.read_snapshot(mutated, new_cnt, new_prev, phase)

        # Invalid phase / rows.
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, previous, "unknown")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, previous, "initial")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, None, "warm")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot((), counters, previous, "warm")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot([], counters, previous, "warm")

        # Malformed header/rows.
        reject(lambda r: (previous, counters), data=[dict(rows[0], v=2), *rows[1:]])
        reject(lambda r: (previous, counters), data=[rows[0], dict(rows[1], t="other")])
        reject(lambda r: (previous, counters), data=[rows[0], rows[1], dict(rows[0], t="snap")])
        reject(lambda r: (previous, counters), data=[rows[0], rows[1]])
        bad = copy.deepcopy(rows)
        bad[1]["i"] = 9
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["unknown"] = 1
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["dispatches"] = True
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["xfer"]["upload"]["ops"] = -1
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["name"] = "bad name!"
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")

        # Header totals / error token.
        bad = copy.deepcopy(rows)
        bad[0]["err"] = "query_results_failed"
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["err"] = "some_future_token"
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        for token in (
            "query_unavailable",
            "query_availability_invalid",
            "transfer_drain_failed",
            "transfer_readback_failed",
        ):
            bad = copy.deepcopy(rows)
            bad[0]["err"] = token
            with self.assertRaises(raw_pairs.Reject):
                gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["totals"]["dispatches"] = 1
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["totals"]["submits"] = 7
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")

        # CRVK drift and wrong arm.
        bad_prev = make_counters(dispatches=5, submits=1)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, bad_prev, "warm")
        bad_prev = make_counters(dispatches=2, submits=1, layouts=9)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, counters, bad_prev, "warm")
        bad_cnt = make_counters(dispatches=2, submits=1, vendor=0x1002)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, bad_cnt, previous, "warm")
        bad_cnt = make_counters(dispatches=2, submits=1, arm="B")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, bad_cnt, previous, "warm")
        bad_cnt = make_counters(dispatches=3, submits=1)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(rows, bad_cnt, previous, "warm")

        # Capability rejection / invalid fields.
        for cap in (
            make_cap(status="rejected", reason="invalid_timestamp_period", compute_supported=False),
            make_cap(status="failed", reason="query_pool_create_failed", compute_supported=False),
            make_cap(queue_valid_bits=65),
            make_cap(queue_valid_bits=32),
            make_cap(queue_valid_bits=35),
            make_cap(transfer_valid_bits=35, transfer_supported=True),
            make_cap(transfer_valid_bits=8, transfer_supported=True),
            make_cap(period_ns=0.0),
            make_cap(period_ns=float("inf")),
            make_cap(transfer_valid_bits=0, transfer_supported=True, transfer_reason=""),
            make_cap(transfer_supported=False, transfer_reason=""),
            make_cap(
                status="unsupported",
                reason="",
                queue_valid_bits=0,
                compute_supported=False,
                transfer_supported=False,
                transfer_reason="x",
            ),
        ):
            bad = copy.deepcopy(rows)
            bad[0]["cap"] = cap
            if cap["status"] in ("rejected", "failed") or cap["queue_valid_bits"] > 64:
                with self.assertRaises(raw_pairs.Reject):
                    gpu_trace.read_snapshot(bad, counters, previous, "warm")
            else:
                # In the unsupported cases the GPU fields must be absent.
                with self.assertRaises(raw_pairs.Reject):
                    gpu_trace.read_snapshot(bad, counters, previous, "warm")
        unsupported = make_cap(
            status="unsupported",
            reason="queue_timestamp_bits_zero",
            queue_valid_bits=0,
            transfer_valid_bits=0,
            compute_supported=False,
            transfer_supported=False,
            transfer_reason="queue_timestamp_bits_zero",
        )
        bad = copy.deepcopy(rows)
        bad[0]["cap"] = unsupported
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")

        # Calibration rejection.
        bad = copy.deepcopy(rows)
        bad[0]["cal"] = make_cal(status="rejected", reason="bad")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["cal"] = make_cal(host_domain="gpu_clock")
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["cal"] = make_cal(host_frequency_hz=0.0)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["cal"] = make_cal(max_deviation_ns=0.0)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[0]["cal"] = make_cal(max_deviation_ns=-1.0)
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")

        # Missing/duplicate/unsubmitted events and workload mismatch.
        bad = copy.deepcopy(rows)
        bad[1]["bid"] = 9
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[3]["bid"] = 5
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["dispatches"] = 1
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["threads"] = 50
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["mixed"] = True
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        duplicate_previous = make_counters(dispatches=2, submits=1)
        duplicate_counters = make_counters(dispatches=3, submits=4)
        dup_rows = snapshot(
            duplicate_counters,
            [
                make_sub(dispatches=1, threads=128, gpu={"start_tick": 100, "end_tick": 180, "queries": 4}),
                make_ker(threads=128, gpu={"start_tick": 110, "end_tick": 160, "qstart": 2, "qend": 3}),
                make_sub(
                    bid=1,
                    queue="transfer",
                    kind="upload",
                    dispatches=0,
                    threads=0,
                    xfer=make_xfer(upload={"ops": 1, "bytes": 64}),
                    cpu={"submit_ns": 50, "wait_ns": 450, "start_ns": 2000, "end_ns": 2500},
                    gpu={"start_tick": 200, "end_tick": 260, "queries": 2},
                ),
                make_sub(
                    bid=1,
                    queue="transfer",
                    kind="upload",
                    dispatches=0,
                    threads=0,
                    xfer=make_xfer(upload={"ops": 1, "bytes": 64}),
                    cpu={"submit_ns": 50, "wait_ns": 450, "start_ns": 2600, "end_ns": 3100},
                    gpu={"start_tick": 300, "end_tick": 360, "queries": 2},
                ),
            ],
        )
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(dup_rows, duplicate_counters, duplicate_previous, "warm")
        bad_transfer = copy.deepcopy(rows)
        bad_transfer[1]["queue"] = "transfer"
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad_transfer, counters, previous, "warm")

        # Timestamp presence, capacity, ordering, stale window, wrap ambiguity.
        bad = copy.deepcopy(rows)
        bad[1]["gpu"] = None
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["gpu"] = None
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["gpu"]["queries"] = 8
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["gpu"]["queries"] = 65
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["gpu"]["qend"] = 5
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["gpu"]["qstart"] = 1
        bad[2]["gpu"]["qend"] = 2
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["gpu"]["qstart"] = 4
        bad[2]["gpu"]["qend"] = 5
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["gpu"]["start_tick"] = 90
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[2]["gpu"]["end_tick"] = 350
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["gpu"]["start_tick"] = 1 << 36
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["cpu"] = {"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 1500}
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        bad = copy.deepcopy(rows)
        bad[1]["gpu"]["start_tick"] = 100
        bad[1]["gpu"]["end_tick"] = 500_000
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        # 36-bit ticks wrap in 68.7 s: a 100 s host window is ambiguous.
        cap_small = make_cap(queue_valid_bits=36, transfer_valid_bits=36)
        bad_cpu = {
            "submit_ns": 100,
            "wait_ns": 99_999_999_900,
            "start_ns": 0,
            "end_ns": 100_000_000_000,
        }
        bad = snapshot(
            counters,
            [
                make_sub(
                    dispatches=2,
                    threads=200,
                    cpu=bad_cpu,
                    gpu={"start_tick": 10, "end_tick": 20, "queries": 6},
                ),
                make_ker(threads=100, gpu={"start_tick": 12, "end_tick": 16, "qstart": 2, "qend": 3}),
                make_ker(
                    name="spk_add",
                    threads=100,
                    gpu={"start_tick": 16, "end_tick": 18, "qstart": 4, "qend": 5},
                ),
            ],
            cap=cap_small,
        )
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        # 64-bit timestamps also reject ambiguous wraps (18.4 s wrap, 20 s window).
        cap_64_tiny = make_cap(queue_valid_bits=64, transfer_valid_bits=64, period_ns=1e-9)
        bad_64_cpu = {
            "submit_ns": 100,
            "wait_ns": 19_999_999_900,
            "start_ns": 0,
            "end_ns": 20_000_000_000,
        }
        bad = snapshot(
            counters,
            [
                make_sub(
                    dispatches=2,
                    threads=200,
                    cpu=bad_64_cpu,
                    gpu={"start_tick": 10, "end_tick": 20, "queries": 6},
                ),
                make_ker(threads=100, gpu={"start_tick": 12, "end_tick": 16, "qstart": 2, "qend": 3}),
                make_ker(
                    name="spk_add",
                    threads=100,
                    gpu={"start_tick": 16, "end_tick": 18, "qstart": 4, "qend": 5},
                ),
            ],
            cap=cap_64_tiny,
        )
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        # 64-bit timestamps must be monotonic.
        cap_64 = make_cap(queue_valid_bits=64, transfer_valid_bits=64)
        bad = snapshot(
            counters,
            [
                make_sub(dispatches=2, threads=200, gpu={"start_tick": 500, "end_tick": 400, "queries": 6}),
                make_ker(threads=100, gpu={"start_tick": 450, "end_tick": 480, "qstart": 2, "qend": 3}),
                make_ker(
                    name="spk_add",
                    threads=100,
                    gpu={"start_tick": 460, "end_tick": 490, "qstart": 4, "qend": 5},
                ),
            ],
            cap=cap_64,
        )
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(bad, counters, previous, "warm")

    def test_concurrent_queues_report_union_only_with_calibration(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=2, submits=3)
        first = make_sub(
            bid=0,
            queue="transfer",
            kind="readback",
            dispatches=0,
            threads=0,
            xfer=make_xfer(readback={"ops": 1, "bytes": 64}),
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000},
            gpu={"start_tick": 100, "end_tick": 300, "queries": 2},
        )
        second = make_sub(
            bid=1,
            kind="upload",
            dispatches=0,
            threads=0,
            xfer=make_xfer(upload={"ops": 1, "bytes": 64}),
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 1500, "end_ns": 2500},
            gpu={"start_tick": 150, "end_tick": 350, "queries": 2},
        )
        result = gpu_trace.read_snapshot(snapshot(counters, [first, second]), counters, previous, "warm")
        gpu = result["gpu"]
        self.assertAlmostEqual(gpu["submits"]["gpu_ns"], 250.0)
        self.assertAlmostEqual(gpu["submits"]["sum_ns"], 400.0)
        self.assertAlmostEqual(gpu["submits"]["overlap_ns"], 150.0)
        self.assertAlmostEqual(gpu["submits"]["max_queue_ns"], 200.0)
        self.assertAlmostEqual(gpu["submits"]["by_queue"]["compute"]["gpu_ns"], 200.0)
        self.assertAlmostEqual(gpu["submits"]["by_queue"]["transfer"]["gpu_ns"], 200.0)
        self.assertAlmostEqual(gpu["stages"]["upload"]["gpu_ns"], 200.0)
        self.assertAlmostEqual(gpu["stages"]["readback"]["gpu_ns"], 200.0)
        self.assertAlmostEqual(gpu["transfers"]["upload"]["gpu_ns"], 200.0)
        self.assertAlmostEqual(gpu["transfers"]["readback"]["gpu_ns"], 200.0)
        missing = make_cal(
            status="unavailable",
            reason="extension_unavailable",
            host_domain="",
            device_domain="",
            host_frequency_hz=0,
            samples=0,
            max_deviation_ns=0,
            device_time=0,
            host_time=0,
        )
        result = gpu_trace.read_snapshot(
            snapshot(counters, [first, second], cal=missing), counters, previous, "warm"
        )
        submits = result["gpu"]["submits"]
        self.assertIsNone(submits["gpu_ns"])
        self.assertIsNone(submits["overlap_ns"])
        self.assertEqual(submits["by_queue"]["compute"]["gpu_ns"], 200)

    def test_duplicate_or_backward_same_queue_submits_are_rejected(self):
        previous = make_counters(dispatches=2, submits=1)
        counters = make_counters(dispatches=2, submits=3)
        first = make_sub(
            bid=0,
            kind="upload",
            dispatches=0,
            threads=0,
            xfer=make_xfer(upload={"ops": 1, "bytes": 64}),
            cpu={"submit_ns": 100, "wait_ns": 900, "start_ns": 1000, "end_ns": 2000},
            gpu={"start_tick": 100, "end_tick": 300, "queries": 2},
        )
        duplicate = copy.deepcopy(first)
        duplicate["bid"] = 1
        duplicate["cpu"] = {"submit_ns": 100, "wait_ns": 900, "start_ns": 5000, "end_ns": 6000}
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(snapshot(counters, [first, duplicate]), counters, previous, "warm")
        backward = copy.deepcopy(duplicate)
        backward["gpu"] = {"start_tick": 50, "end_tick": 250, "queries": 2}
        with self.assertRaises(raw_pairs.Reject):
            gpu_trace.read_snapshot(snapshot(counters, [first, backward]), counters, previous, "warm")

    def test_no_input_objects_are_mutated(self):
        previous, counters, rows = base_case()
        before_rows = copy.deepcopy(rows)
        before_counters = copy.deepcopy(counters)
        before_previous = copy.deepcopy(previous)
        gpu_trace.read_snapshot(rows, counters, previous, "warm")
        self.assertEqual(rows, before_rows)
        self.assertEqual(counters, before_counters)
        self.assertEqual(previous, before_previous)

    def test_reject_messages_are_fixed_and_do_not_echo_values(self):
        previous, counters, rows = base_case()
        bad = copy.deepcopy(rows)
        bad[2]["name"] = "secret path /home/user/private.spv!"
        with self.assertRaises(raw_pairs.Reject) as caught:
            gpu_trace.read_snapshot(bad, counters, previous, "warm")
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("/home", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
