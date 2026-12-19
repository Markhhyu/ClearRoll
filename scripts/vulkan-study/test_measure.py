"""Offline controls for the Vulkan study report. No graphics driver required."""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import measure as study
import numpy as np

VERSION = (1 << 22) + (4 << 12)


def make_row(
    api=4,
    mode=0,
    depth=2,
    prefer=1,
    push=False,
    count=8,
    device="A GPU",
    **changes,
):
    version = (1 << 22) + (api << 12)
    n = count + 1
    expected = depth * n * (2 if mode else 4)
    allocated = expected + depth * n * 12
    row = {
        "header_version": 371,
        "api": api,
        "mode": mode,
        "depth": depth,
        "prefer_cached": prefer,
        "map2": int(api == 4),
        "loader": version,
        "supported": version,
        "timeline": 1,
        "sync2": int(api >= 3),
        "storage16": 1,
        "arithmetic16": 1,
        "frames": 10,
        "device": device,
        "type": 2,
        "driver": 123,
        "vendor": 0x10DE,
        "device_id": 1,
        "device_uuid": "gpu-uuid",
        "driver_uuid": "driver-uuid",
        "binding": "push" if push else "descriptor_set",
        "descriptor_pools": 0 if push else 1,
        "descriptor_sets": 0 if push else depth,
        "push_calls": 10 if push else 0,
        "bind_calls": 0 if push else 10,
        "scratch_bytes": expected,
        "allocated": allocated,
        "host_type": 0,
        "host_flags": 6,
        "heap": 0,
        "heap_size": 1024,
        "gpu_us": [10.0] * 10,
        "timestamp_bits": 64,
        "period_ns": 1.0,
        "batch_us_per_frame": 2.5,
    }
    if push:
        row.update(push_feature=1, max_push_descriptors=8, push_entry=1)
    row.update(changes)
    return row


def make_skip_row(api=4, mode=0, depth=1, prefer=0, reason="push_feature", push=True, **changes):
    version = (1 << 22) + (api << 12)
    row = {
        "header_version": 371,
        "api": api,
        "mode": mode,
        "depth": depth,
        "prefer_cached": prefer,
        "map2": int(api == 4),
        "loader": version,
        "skip": reason,
    }
    if reason == "loader":
        row["loader"] = version - 1
    else:
        row.update(
            device="A GPU",
            type=2,
            driver=123,
            supported=version - 1 if reason == "device_api" else version,
        )
        if reason != "device_api":
            row.update(
                vendor=0x10DE,
                device_id=1,
                device_uuid="gpu-uuid",
                driver_uuid="driver-uuid",
                timeline=1,
                sync2=int(api >= 3),
                storage16=1,
                arithmetic16=1,
            )
            if reason == "timeline":
                row["timeline"] = 0
            if reason == "sync2":
                row["sync2"] = 0
            if reason == "storage16":
                row["storage16"] = 0
            if reason == "arithmetic16":
                row["arithmetic16"] = 0
            if push:
                row.update(push_feature=0, max_push_descriptors=0)
                if reason == "push_limit":
                    row.update(push_feature=1, max_push_descriptors=1)
                if reason == "compute":
                    row.update(push_feature=1, max_push_descriptors=8)
    row.update(changes)
    return row


def plan_rows(binding, push=False, sha="a"):
    rows = []
    for depth, prefer in study.FP32_PLAN:
        row = make_row(
            api=4,
            mode=0,
            depth=depth,
            prefer=prefer,
            push=push,
            count=8,
            binding=binding if not push else "push",
        )
        row["output_sha256"] = sha
        rows.append(row)
    return rows


class Precision(unittest.TestCase):
    def setUp(self):
        self.ref = study.CONTROLS.copy()
        self.half = self.ref.astype("<f2").astype("<f4")

    def packed(self, values, epsilon=1e-10):
        return np.concatenate([values, np.maximum(values, 0) + np.float32(epsilon)])

    def test_bits_include_signed_zero(self):
        data = self.packed(self.ref)
        study.inspect(self.ref, data, 0)
        data[0] = -0.0
        with self.assertRaisesRegex(ValueError, "bits"):
            study.inspect(self.ref, data, 0)

    def test_missing_or_nonfinite(self):
        data = self.packed(self.ref)
        with self.assertRaisesRegex(ValueError, "readback"):
            study.inspect(self.ref, data[:-1], 0)
        data[-1] = np.nan
        with self.assertRaisesRegex(ValueError, "readback"):
            study.inspect(self.ref, data, 0)

    def test_precision_aliases(self):
        for values, mode, epsilon in [(self.ref, 1, 1e-10), (self.half, 1, 0), (self.half, 2, 1e-10)]:
            with self.subTest(mode=mode, epsilon=epsilon), self.assertRaises(ValueError):
                study.inspect(self.ref, self.packed(values, epsilon), mode)

    def test_log_argument_and_control_accounting(self):
        for mode, epsilon in [(1, 1e-10), (2, 0)]:
            actual, floor = study.inspect(self.ref, self.packed(self.half, epsilon), mode)
            planes = {"controls": self.ref[:3], "stage": self.ref[3:]}
            metrics = study.errors(planes, actual, floor)
            self.assertEqual(metrics["controls"]["to_zero"], 2)
            self.assertEqual(metrics["stage"]["count"], 5)
            self.assertEqual(metrics["stage"]["to_zero"], 0)
            self.assertEqual(metrics["stage"]["invalid_log_input"], int(mode == 2))
            with self.assertRaisesRegex(ValueError, "inventory"):
                study.errors({"stage": self.ref[:3]}, actual, floor)


class Evidence(unittest.TestCase):
    def setUp(self):
        self.row = make_row(api=4, mode=2, depth=2, prefer=1, push=False)
        self.push_row = make_row(api=4, mode=0, depth=2, prefer=1, push=True)

    def validate(self, **changes):
        study.validate(self.row | changes, 4, 2, 2, 8, "a gpu", prefer=1)

    def validate_push(self, **changes):
        study.validate(self.push_row | changes, 4, 0, 2, 8, "a gpu", push=True, prefer=1)

    def test_bad_receipts(self):
        self.validate()
        for k, value in {
            "header_version": 363,
            "api": 3,
            "mode": 1,
            "depth": 1,
            "device": "B",
            "loader": 0,
            "supported": 1,
            "timeline": 0,
            "frames": 9,
            "sync2": 0,
            "map2": 0,
            "arithmetic16": 0,
            "storage16": 0,
            "binding": "push",
            "descriptor_pools": 0,
            "descriptor_sets": 1,
            "push_calls": 1,
            "bind_calls": 9,
            "push_feature": 1,
            "host_type": False,
            "host_flags": 6.0,
            "driver": True,
            "type": 2.0,
            "device_uuid": "",
            "scratch_bytes": 37,
            "allocated": 1,
            "timestamp_bits": 65,
            "gpu_us": [0] * 9,
            "batch_us_per_frame": 0,
        }.items():
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.validate(**{k: value})
        with self.assertRaises(ValueError):
            self.validate(allocated=(32 << 20) + 1)
        with self.assertRaises(ValueError):
            self.validate(loader=-1)
        with self.assertRaises(ValueError):
            self.validate(supported=-1)

    def test_push_receipts(self):
        self.validate_push()
        for k, value in {
            "header_version": 363,
            "api": 3,
            "mode": 1,
            "depth": 1,
            "device": "B",
            "loader": 0,
            "supported": 1,
            "timeline": 0,
            "frames": 9,
            "sync2": 0,
            "map2": 0,
            "push_feature": 0,
            "max_push_descriptors": 1,
            "push_entry": 0,
            "binding": "descriptor_set",
            "descriptor_pools": 1,
            "descriptor_sets": 2,
            "push_calls": 9,
            "bind_calls": 1,
            "device_uuid": "",
            "vendor": True,
            "host_type": 0.0,
            "scratch_bytes": 71,
            "allocated": 1,
            "timestamp_bits": 65,
            "gpu_us": [0] * 9,
            "batch_us_per_frame": 0,
        }.items():
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.validate_push(**{k: value})
        for field, value in (
            ("push_feature", True),
            ("push_entry", True),
            ("max_push_descriptors", True),
            ("descriptor_pools", False),
            ("descriptor_sets", False),
            ("push_calls", 10.0),
            ("bind_calls", 0.0),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.validate_push(**{field: value})

    def test_normal_path_is_not_reported_as_push(self):
        normal = {k: v for k, v in self.push_row.items() if k not in study.PUSH_QUERY_KEYS}
        normal.update(
            binding="descriptor_set", descriptor_pools=1, descriptor_sets=2, push_calls=0, bind_calls=10
        )
        study.validate(normal, 4, 0, 2, 8, "a gpu", prefer=1)
        claimed = normal | {"push_feature": 1, "max_push_descriptors": 8, "push_entry": 1}
        with self.assertRaisesRegex(ValueError, "not actually bound"):
            study.validate(claimed, 4, 0, 2, 8, "a gpu", push=True, prefer=1)
        with self.assertRaisesRegex(ValueError, "push capability"):
            study.validate(self.push_row, 4, 0, 2, 8, "a gpu", prefer=1)
        with self.assertRaisesRegex(ValueError, "allocated descriptors"):
            self.validate_push(descriptor_sets=1)

    def test_no_gpu_timer_is_not_zero_time(self):
        self.validate(timestamp_bits=0, gpu_us=[])
        with self.assertRaises(ValueError):
            self.validate(timestamp_bits=0)
        with self.assertRaises(ValueError):
            self.validate(gpu_us=[float("inf")] * 10)

    def test_default_skip_shape_preserved(self):
        legacy = {"header_version": 371, "loader": VERSION - 1, "skip": "loader"}
        study.validate(legacy, 4, 0, 1, 8, "a gpu", prefer=0)

    def test_skip_stage_and_request_evidence(self):
        for reason, mode, prefer in (
            ("loader", 2, 1),
            ("device_api", 2, 1),
            ("timeline", 2, 1),
            ("sync2", 2, 1),
            ("storage16", 2, 1),
            ("arithmetic16", 2, 1),
        ):
            with self.subTest(reason=reason):
                row = make_skip_row(api=4, mode=mode, depth=2, prefer=prefer, reason=reason, push=False)
                study.validate(row, 4, mode, 2, 8, "a gpu", prefer=prefer)
        study.validate(
            make_skip_row(4, 0, 1, 0, "push_feature", push=True), 4, 0, 1, 8, "a gpu", push=True, prefer=0
        )
        study.validate(
            make_skip_row(4, 0, 1, 0, "push_limit", push=True, max_push_descriptors=1),
            4,
            0,
            1,
            8,
            "a gpu",
            push=True,
            prefer=0,
        )
        study.validate(
            make_skip_row(4, 0, 1, 0, "compute", push=True), 4, 0, 1, 8, "a gpu", push=True, prefer=0
        )
        study.validate(
            make_skip_row(4, 0, 1, 0, "timeline", push=True, timeline=0),
            4,
            0,
            1,
            8,
            "a gpu",
            push=True,
            prefer=0,
        )
        bad_cases = [
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), timeline=0),
            dict(make_skip_row(4, 0, 1, 0, "push_limit", push=True), sync2=0),
            dict(make_skip_row(4, 0, 1, 0, "compute", push=True), timeline=0),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), push_feature=1),
            dict(make_skip_row(4, 0, 1, 0, "push_limit", push=True), max_push_descriptors=2),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), push_entry=1),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), binding="push"),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), scratch_bytes=0),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), api=3),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), mode=2),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), depth=2),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), max_push_descriptors=True),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), device_uuid=""),
            dict(make_skip_row(4, 0, 1, 0, "push_entry")),
            dict(make_skip_row(4, 0, 1, 0, "push_feature", push=True), device="B GPU"),
            dict(make_skip_row(4, 0, 1, 0, "loader"), loader=VERSION),
            dict(make_skip_row(4, 0, 1, 0, "device_api"), supported=VERSION),
            dict(make_skip_row(4, 2, 1, 1, "timeline"), sync2=1, storage16=1),
        ]
        for bad in bad_cases:
            with self.subTest(row=bad), self.assertRaises(ValueError):
                study.validate(bad, 4, 0, 1, 8, "a gpu", push=True, prefer=0)
        for reason in ("loader", "device_api"):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                bad = make_skip_row(4, 0, 1, 0, reason, push=True)
                bad["loader" if reason == "loader" else "supported"] = -1
                study.validate(bad, 4, 0, 1, 8, "a gpu", push=True, prefer=0)

    def test_require_matched_fp32(self):
        control = {"1.2/float32": {"runs": [{"output_sha256": "a"}]}}
        self.assertEqual(study.decide(control | {"1.4/float32": {"skip": "loader"}}), ["1.2/float32"])
        with self.assertRaisesRegex(ValueError, "control"):
            study.decide({})
        with self.assertRaisesRegex(ValueError, "API drift"):
            study.decide(control | {"1.4/float32": {"runs": [{"output_sha256": "b"}]}})
        with self.assertRaisesRegex(ValueError, "unpaired"):
            study.decide(control | {"1.3/storage16": {"runs": [{}]}})
        with self.assertRaisesRegex(ValueError, "sensitivity"):
            study.decide(control | {"1.2/storage16": {"runs": [{}], "summary": {"changed": 0}}})

    def test_require_push_structure_and_skips(self):
        control = {"1.2/float32": {"runs": [{"output_sha256": "a"}]}}
        reference = plan_rows("descriptor_set")
        push = plan_rows("push", push=True)
        push_state = {"runs": push}
        results = control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": push_state}
        self.assertEqual(study.decide(results), ["1.2/float32", "1.4/float32", "1.4-push/float32"])
        with self.assertRaisesRegex(ValueError, "unpaired"):
            study.decide(control | {"1.4-push/float32": push_state})
        for field, value in (
            ("descriptor_sets", False),
            ("descriptor_sets", 2),
            ("descriptor_pools", False),
            ("push_calls", 10.0),
            ("push_calls", 9),
            ("bind_calls", 1),
            ("binding", "descriptor_set"),
        ):
            bad_push = plan_rows("push", push=True)
            bad_push[0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                study.decide(
                    control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": {"runs": bad_push}}
                )
        drifted = plan_rows("push", push=True)
        drifted[2]["output_sha256"] = "b"
        with self.assertRaisesRegex(ValueError, "drift"):
            study.decide(
                control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": {"runs": drifted}}
            )
        swapped = plan_rows("push", push=True)
        swapped[4]["device_uuid"] = "other"
        with self.assertRaisesRegex(ValueError, "identity"):
            study.decide(
                control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": {"runs": swapped}}
            )
        for bad in (
            {"skip": "device_lost"},
            {},
            {"skip": "push_limit", "push_feature": 1, "max_push_descriptors": 2},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                study.decide(control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": bad})
        fake_compute = make_skip_row(4, 0, 1, 0, "compute", push=True)
        with self.assertRaisesRegex(ValueError, "impossible push skip"):
            study.decide(control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": fake_compute})
        wrong_skip = make_skip_row(3, 2, 2, 1, "push_feature", push=True)
        with self.assertRaises(ValueError):
            study.decide(control | {"1.4/float32": {"runs": reference}, "1.4-push/float32": wrong_skip})
        for reason in ("loader", "device_api", "timeline"):
            with self.subTest(reason=reason):
                ref_skip = make_skip_row(4, 0, 1, 0, reason, push=False)
                push_skip = make_skip_row(4, 0, 1, 0, reason, push=True)
                self.assertEqual(
                    study.decide(control | {"1.4/float32": ref_skip, "1.4-push/float32": push_skip}),
                    ["1.2/float32"],
                )
        different = make_skip_row(4, 0, 1, 0, "device_api", push=True, device_uuid="x")
        with self.assertRaises(ValueError):
            study.decide(
                control
                | {
                    "1.4/float32": make_skip_row(4, 0, 1, 0, "device_api", push=False),
                    "1.4-push/float32": different,
                }
            )
        mismatched = make_skip_row(4, 0, 1, 0, "push_feature", push=True)
        with self.assertRaises(ValueError):
            study.decide(
                control
                | {
                    "1.4/float32": make_skip_row(4, 0, 1, 0, "loader", push=False),
                    "1.4-push/float32": mismatched,
                }
            )


class PushComparison(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.gpu = "a gpu"
        self.input_sha = "input-sha"

    def tearDown(self):
        self.tmp.cleanup()

    def evidence(self, push_changes=None, tamper=None, pair_changes=None):
        reference, push = [], []
        for index, (depth, prefer) in enumerate(study.FP32_PLAN):
            left = bytes([7]) * 8
            right = left if tamper != index else bytes([7]) * 7 + bytes([99])
            study.output_path(self.out, 4, 0, index).write_bytes(left)
            study.output_path(self.out, 4, 0, index, True).write_bytes(right)
            left_row = make_row(
                api=4,
                mode=0,
                depth=depth,
                prefer=prefer,
                push=False,
                count=8,
            )
            left_row["output_sha256"] = hashlib.sha256(left).hexdigest()
            right_row = make_row(
                api=4,
                mode=0,
                depth=depth,
                prefer=prefer,
                push=True,
                count=8,
            )
            right_row["output_sha256"] = hashlib.sha256(right).hexdigest()
            if push_changes is not None:
                push_changes(right_row, index, depth, prefer)
            if pair_changes is not None:
                pair_changes(left_row, right_row, index, depth, prefer)
            reference.append(left_row)
            push.append(right_row)
        return {"1.4/float32": {"runs": reference}, "1.4-push/float32": {"runs": push}}

    def test_bytewise_comparison(self):
        record = study.compare_push(self.evidence(), self.out, self.gpu, self.input_sha)
        self.assertEqual(record["status"], "compared")
        self.assertTrue(record["all_identical"])
        self.assertEqual(record["depths"], [1, 2])
        self.assertEqual(len(record["pairs"]), len(study.FP32_PLAN))
        study.verify_push(record)

    def test_identity_and_memory_must_match(self):
        for field, value in (
            ("driver", 124),
            ("type", 3),
            ("host_type", 1),
            ("host_flags", 7),
            ("device", "B GPU"),
            ("device_uuid", "other-uuid"),
            ("driver_uuid", "other-driver"),
            ("vendor", 0x1002),
            ("device_id", 2),
            ("supported", VERSION - 1),
            ("allocated", 1),
            ("scratch_bytes", 1),
        ):

            def mutate(row, index, depth, prefer, field=field, value=value):
                if index == 2:
                    row[field] = value

            with self.subTest(field=field), self.assertRaises(ValueError):
                study.compare_push(self.evidence(mutate), self.out, self.gpu, self.input_sha)

    def test_batch_identity_memory_and_limit(self):
        for field, value in (("device_uuid", "other"), ("driver", 124), ("loader", VERSION + 1)):

            def mutate(left, right, index, depth, prefer, field=field, value=value):
                if index in (2, 3):
                    left[field] = right[field] = value

            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "batch"):
                study.compare_push(self.evidence(pair_changes=mutate), self.out, self.gpu, self.input_sha)

        def limit_drift(left, right, index, depth, prefer):
            if index == 2:
                right["max_push_descriptors"] = 16

        with self.assertRaisesRegex(ValueError, "limit"):
            study.compare_push(self.evidence(pair_changes=limit_drift), self.out, self.gpu, self.input_sha)

        def prefer_memory(left, right, index, depth, prefer):
            left["host_type"] = right["host_type"] = prefer

        record = study.compare_push(
            self.evidence(pair_changes=prefer_memory), self.out, self.gpu, self.input_sha
        )
        study.verify_push(record)

        def memory_drift(left, right, index, depth, prefer):
            if index == 2:
                left["host_type"] = right["host_type"] = 1

        with self.assertRaisesRegex(ValueError, "batch memory"):
            study.compare_push(self.evidence(pair_changes=memory_drift), self.out, self.gpu, self.input_sha)

    def test_mismatch_and_evidence_checks(self):
        with self.assertRaisesRegex(ValueError, "drift"):
            study.compare_push(self.evidence(tamper=3), self.out, self.gpu, self.input_sha)
        record = study.compare_push(self.evidence(), self.out, self.gpu, self.input_sha)
        with self.assertRaisesRegex(ValueError, "empty output digest"):
            study.verify_push(record | {"pairs": [dict(pair, push_sha256="") for pair in record["pairs"]]})
        with self.assertRaisesRegex(ValueError, "identity"):
            study.verify_push(record | {"input_sha256": ""})
        with self.assertRaisesRegex(ValueError, "binding"):
            study.verify_push(record | {"candidate_binding": "descriptor_set"})
        swapped = [dict(pair) for pair in record["pairs"]]
        swapped[0] = dict(swapped[0], push_binding="descriptor_set")
        with self.assertRaisesRegex(ValueError, "binding"):
            study.verify_push(record | {"pairs": swapped})
        bad_counts = [dict(pair) for pair in record["pairs"]]
        bad_counts[2]["push_push_calls"] = True
        with self.assertRaises(ValueError):
            study.verify_push(record | {"pairs": bad_counts})
        single_slot = [dict(pair, depth=1, prefer_cached=0) for pair in record["pairs"]]
        with self.assertRaisesRegex(ValueError, "plan"):
            study.verify_push(record | {"pairs": single_slot, "depths": [1, 2]})
        drifted = [dict(pair) for pair in record["pairs"]]
        drifted[4]["reference_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "drift"):
            study.verify_push(record | {"pairs": drifted})
        bad_bytes = [dict(pair) for pair in record["pairs"]]
        bad_bytes[1]["push_bytes"] = 1
        with self.assertRaisesRegex(ValueError, "bytes"):
            study.verify_push(record | {"pairs": bad_bytes})
        bad_identical = [dict(pair) for pair in record["pairs"]]
        bad_identical[1]["identical"] = False
        with self.assertRaisesRegex(ValueError, "mismatch"):
            study.verify_push(record | {"pairs": bad_identical, "all_identical": False})

    def test_pair_identity_and_invalid_skips(self):
        broken = self.evidence()
        broken["1.4-push/float32"]["runs"][0]["output_sha256"] = "00"
        with self.assertRaisesRegex(ValueError, "drift"):
            study.compare_push(broken, self.out, self.gpu, self.input_sha)
        stale = self.evidence()
        for variant in ("1.4/float32", "1.4-push/float32"):
            stale[variant]["runs"][0]["output_sha256"] = "00"
        with self.assertRaisesRegex(ValueError, "digest"):
            study.compare_push(stale, self.out, self.gpu, self.input_sha)
        missing = self.evidence()
        del missing["1.4/float32"]
        with self.assertRaisesRegex(ValueError, "unpaired"):
            study.compare_push(missing, self.out, self.gpu, self.input_sha)
        wrong_device = self.evidence()
        wrong_device["1.4-push/float32"]["runs"][0]["device"] = "B GPU"
        with self.assertRaisesRegex(ValueError, "device"):
            study.compare_push(wrong_device, self.out, self.gpu, self.input_sha)
        short = self.evidence()
        short["1.4-push/float32"]["runs"].pop()
        with self.assertRaisesRegex(ValueError, "count"):
            study.compare_push(short, self.out, self.gpu, self.input_sha)
        wrong_binding = self.evidence()
        wrong_binding["1.4-push/float32"]["runs"][0]["binding"] = "descriptor_set"
        with self.assertRaisesRegex(ValueError, "bound"):
            study.compare_push(wrong_binding, self.out, self.gpu, self.input_sha)
        results = self.evidence()
        results["1.4/float32"] = make_skip_row(4, 0, 1, 0, "device_api", push=False)
        results["1.4-push/float32"] = make_skip_row(4, 0, 1, 0, "device_lost", push=True)
        with self.assertRaisesRegex(ValueError, "skip"):
            study.compare_push(results, self.out, self.gpu, self.input_sha)
        results["1.4-push/float32"] = {}
        with self.assertRaises(ValueError):
            study.compare_push(results, self.out, self.gpu, self.input_sha)
        results = self.evidence()
        results["1.4-push/float32"] = make_skip_row(4, 0, 1, 0, "compute", push=True)
        with self.assertRaisesRegex(ValueError, "impossible push skip"):
            study.compare_push(results, self.out, self.gpu, self.input_sha)
        results = self.evidence()
        results["1.4-push/float32"] = make_skip_row(4, 0, 1, 0, "push_feature", push=True)
        record = study.compare_push(results, self.out, self.gpu, self.input_sha)
        self.assertEqual(record["status"], "skipped")
        self.assertEqual(record["skip"], "push_feature")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            study.verify_push(record)
        both_skip = {
            "1.4/float32": make_skip_row(4, 0, 1, 0, "device_api", push=False),
            "1.4-push/float32": make_skip_row(4, 0, 1, 0, "device_api", push=True),
        }
        record = study.compare_push(both_skip, self.out, self.gpu, self.input_sha)
        self.assertEqual(record["status"], "skipped")
        self.assertEqual(record["skip"], "device_api")


class Collector(unittest.TestCase):
    """Drive real measure.main with a mocked vk_study subprocess boundary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.saved_env = os.environ.copy()
        self.counter = 0
        self.record = {"gpu": "a gpu"}
        self.planes = {"controls": study.CONTROLS, "stage": study.CONTROLS.copy()}

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)
        self.tmp.cleanup()

    def run_main(
        self, extra, *, skip=None, mutate=None, flip=None, trailing=False, error=None, require_nonzero=False
    ):
        self.counter += 1
        base = self.root / f"run{self.counter}"
        baseline = base / "baseline"
        build = base / "build"
        out = base / "out"
        baseline.mkdir(parents=True)
        build.mkdir()
        (build / ("vk_study.exe" if os.name == "nt" else "vk_study")).write_bytes(b"probe")
        for index in range(3):
            (build / f"pass{index}.spv").write_bytes(b"shader")
        seen_flags = []

        def fake(command, timeout=None, cwd=None, text=None):
            if command and str(command[0]) in ("git", "git.exe"):
                return "deadbeef\n"
            api, mode, depth, prefer = (int(command[i]) for i in (1, 2, 3, 8))
            source, dest = Path(command[5]), Path(command[7])
            flags = [str(value) for value in command[9:]]
            push = any(flag in ("--push", "--require-push") for flag in flags)
            seen_flags.append(flags)
            if error and ("push" if push else "set") == error:
                raise subprocess.CalledProcessError(1, command)
            reason = skip(api, mode, depth, prefer, push) if skip else None
            if reason is not None:
                if require_nonzero and "--require-push" in flags:
                    raise subprocess.CalledProcessError(1, command)
                return json.dumps(make_skip_row(api, mode, depth, prefer, reason, push=push))
            values = np.fromfile(source, dtype="<f4")
            row = make_row(api=api, mode=mode, depth=depth, prefer=prefer, push=push, count=values.size)
            actual = values if mode == 0 else values.astype("<f2").astype("<f4")
            floor = np.maximum(actual, 0) if mode == 2 else np.maximum(actual, 0) + np.float32(1e-10)
            data = np.concatenate([actual, floor]).astype("<f4")
            if flip is not None and flip(api, mode, depth, prefer, push):
                data[0] = np.float32(-0.0) if data[0] != 0 else np.float32(1.0)
            data.tofile(dest)
            if trailing and mode == 0:
                with open(dest, "ab") as handle:
                    handle.write(b"\x00")
            if mutate is not None:
                mutate(row, api, mode, depth, prefer, push)
            return json.dumps(row)

        argv = [
            "measure.py",
            "--baseline",
            str(baseline),
            "--build",
            str(build),
            "--out",
            str(out),
            *extra,
        ]
        with (
            mock.patch.object(study, "load_planes", return_value=(self.record, self.planes)),
            mock.patch.object(study.subprocess, "check_output", side_effect=fake),
            mock.patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                study.main()
            finally:
                os.environ.clear()
                os.environ.update(self.saved_env)
        self.flags = seen_flags
        return json.loads((out / "report.json").read_text(encoding="utf8"))

    def test_default_and_positive_push(self):
        report = self.run_main([])
        self.assertEqual(report["status"], "measured")
        self.assertNotIn(study.PUSH_LABEL, report["variants"])
        self.assertNotIn("push_comparison", report)
        self.assertTrue(all(not any("--push" in flag for flag in flags) for flags in self.flags))
        report = self.run_main(["--push"])
        self.assertEqual(report["status"], "measured")
        self.assertTrue(report["push_comparison"]["all_identical"])
        self.assertIn(study.PUSH_LABEL, report["completed"])
        self.assertIn(study.REFERENCE_LABEL, report["completed"])
        report = self.run_main(["--require-push"])
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["push_experiment"], {"enabled": True, "required": True})
        self.assertTrue(any("--require-push" in flag for flag in self.flags))

    def test_skip_paths_and_force_failures(self):
        def push_skip(api, mode, depth, prefer, push):
            if push:
                return "push_feature"
            return None

        report = self.run_main(["--push"], skip=push_skip)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["push_comparison"]["status"], "skipped")
        self.assertIn(study.PUSH_LABEL, report["skipped"])
        with self.assertRaisesRegex(ValueError, "required push descriptor path unavailable"):
            self.run_main(["--require-push"], skip=push_skip)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_main(["--require-push"], skip=push_skip, require_nonzero=True)
        with self.assertRaisesRegex(ValueError, "required device path unavailable"):
            self.run_main(["--push", "--require", study.PUSH_LABEL], skip=push_skip)

        def api14_skip(reason):
            def skip(api, mode, depth, prefer, push):
                return reason if api == 4 else None

            return skip

        for reason in ("loader", "device_api", "timeline"):
            with self.subTest(reason=reason):
                report = self.run_main(["--push"], skip=api14_skip(reason))
                self.assertEqual(report["status"], "measured")
                self.assertEqual(report["push_comparison"]["status"], "skipped")
                self.assertEqual(report["push_comparison"]["skip"], reason)
                self.assertIn(study.PUSH_LABEL, report["skipped"])

    def test_false_skip_and_runtime_errors(self):
        def false_compute(api, mode, depth, prefer, push):
            if push:
                return "compute"
            return None

        with self.assertRaisesRegex(ValueError, "impossible push skip"):
            self.run_main(["--push"], skip=false_compute)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_main(["--push"], error="push")
        row = make_skip_row(3, 2, 2, 1, "push_feature", push=True)
        with self.assertRaises(ValueError):
            study.validate(row, 4, 0, 1, 8, "a gpu", push=True, prefer=0)
        with self.assertRaisesRegex(ValueError, "readback size"):
            self.run_main(["--push"], trailing=True)

    def test_row_and_output_mutations(self):
        for field, value in (
            ("driver", 124),
            ("type", 3),
            ("host_type", 1),
            ("device_uuid", "other"),
            ("push_entry", True),
            ("descriptor_sets", False),
            ("push_calls", 10.0),
        ):
            state = {"mutated": False}

            def mutate(row, api, mode, depth, prefer, push, field=field, value=value, state=state):
                if push and depth == 2 and not state["mutated"]:
                    row[field] = value
                    state["mutated"] = True

            with self.subTest(field=field), self.assertRaises(ValueError):
                self.run_main(["--push"], mutate=mutate)
        state = {"done": False}

        def flip(api, mode, depth, prefer, push):
            if push and depth == 2 and not state["done"]:
                state["done"] = True
                return True
            return False

        with self.assertRaisesRegex(ValueError, "FP32 copy changed bits"):
            self.run_main(["--push"], flip=flip)


class SourceContract(unittest.TestCase):
    def test_core_entry_and_14_type_names(self):
        root = Path(__file__).resolve().parent
        sources = {
            path.name: path.read_text(encoding="utf8")
            for path in root.iterdir()
            if path.suffix in (".cpp", ".comp", ".h")
        }
        self.assertIn("study.cpp", sources)
        for name, text in sources.items():
            with self.subTest(name=name):
                self.assertNotIn("vkCmdPushDescriptorSetKHR", text)
                self.assertNotIn("VK_KHR_push_descriptor", text)
                self.assertNotIn("VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT_KHR", text)
                self.assertNotIn("vkCmdPushDescriptorSet2", text)
                self.assertNotIn("vkCmdPushDescriptorSetWithTemplate", text)
        source = sources["study.cpp"]
        self.assertIn("vkCmdPushDescriptorSet(s.cmd", source)
        self.assertIn('vkGetDeviceProcAddr(device, "vkCmdPushDescriptorSet")', source)
        self.assertIn("VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT", source)
        self.assertIn("VkPhysicalDeviceVulkan14Features", source)
        self.assertIn("VkPhysicalDeviceVulkan14Properties", source)
        self.assertIn("VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_4_FEATURES", source)
        self.assertIn("VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_4_PROPERTIES", source)
        self.assertNotIn("VULKAN_14_FEATURES", source)
        self.assertNotIn("VULKAN_14_PROPERTIES", source)


if __name__ == "__main__":
    unittest.main()
