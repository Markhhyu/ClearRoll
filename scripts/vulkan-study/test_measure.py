"""Offline controls for the Vulkan study report. No graphics driver required."""

import unittest

import measure as study
import numpy as np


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
        version = (1 << 22) + (4 << 12)
        self.row = {
            "header_version": 371,
            "api": 4,
            "mode": 2,
            "depth": 2,
            "device": "A GPU",
            "loader": version,
            "supported": version,
            "timeline": 1,
            "frames": 10,
            "sync2": 1,
            "map2": 1,
            "arithmetic16": 1,
            "storage16": 1,
            "scratch_bytes": 36,
            "allocated": 256,
            "gpu_us": [10] * 10,
            "timestamp_bits": 64,
            "batch_us_per_frame": 2.5,
        }

    def validate(self, **changes):
        study.validate(self.row | changes, 4, 2, 2, 8, "a gpu")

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

    def test_no_gpu_timer_is_not_zero_time(self):
        self.validate(timestamp_bits=0, gpu_us=[])
        with self.assertRaises(ValueError):
            self.validate(timestamp_bits=0)
        with self.assertRaises(ValueError):
            self.validate(gpu_us=[float("inf")] * 10)

    def test_skip_requires_missing_capability(self):
        row = self.row.copy()
        del row["frames"]
        with self.assertRaisesRegex(ValueError, "headers"):
            study.validate(dict(row, skip="loader", loader=0, header_version=363), 4, 2, 2, 8, "a gpu")
        for reason in (
            "loader",
            "device_api",
            "timeline",
            "storage16",
            "arithmetic16",
            "sync2",
            "device_lost",
        ):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                study.validate(dict(row, skip=reason), 4, 2, 2, 8, "a gpu")
        study.validate(dict(row, skip="device_api", supported=row["supported"] - 1), 4, 2, 2, 8, "a gpu")
        study.validate(dict(row, skip="sync2", sync2=0), 4, 2, 2, 8, "a gpu")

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


if __name__ == "__main__":
    unittest.main()
