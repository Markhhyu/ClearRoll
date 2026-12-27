"""Pure CPU counterexamples for the B1 linear-input replay. No native execution."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import verify_linear as v


def invented(folder, arm, i):
    folder.mkdir()
    models = ("ILCE-7M4", "ILCE-7M3", "ILCE-7RM2", "FX3", "ILCE-7M40", "Unknown", "")
    hint = "SONY " + models[i-1] if i < 7 else ""
    samples = np.empty((96, 128, 3), dtype="<f4")
    y, x = np.indices((96, 128))
    samples[..., 0] = (128 + x*11 + y*2) / 4096
    samples[..., 1] = (256 + x*3 + y*8) / 4096
    samples[..., 2] = (96 + x*6 + y*5) / 4096
    samples.tofile(folder / "input.f32")
    pixels = np.full((96, 128, 4), 65535, dtype="<u2")
    pixels[..., :3] = samples * 32768
    pixels.tofile(folder / "print.u16")
    if arm != "X":
        base = np.eye(3, dtype="<f8")
        base[1, 0] = .25
        words = np.array([128, 96, 3, 2, 0, 1, 1, len(hint)], dtype="<u4")
        (folder / "trace.bin").write_bytes(b"CB1" + arm.encode() + words.tobytes()
                                            + hint.encode() + base.tobytes()*2
                                            + base.astype("<f4").tobytes() + samples.tobytes()*2)
    params = dict(v.PARAMS)
    data = {
        "request": dict(params, camera_model_hint=hint),
        "capabilities": {"engine": "spektrafilm.native", "version": "fixture (" + arm + ")",
                         "backend": {"gpu_available": True, "gpu": "fake",
                                     "render_core": "native-vulkan", "working_precision": "float32",
                                     "vulkan_api_version": "1.2", "math_mode": "test"}},
        "open": {"meta": {"width": 128, "height": 96, "source": "<in-process>"},
                 "detected_input": {"input_color_space": "ProPhoto RGB", "input_cctf_decoding": False,
                                    "input_color_space_source": "caller"},
                 "coupler_monotone_scale": 1, "params": params},
        "before": params, "after": params,
        "result": {"case": f"{i:02}", "tier": "full", "width": 128, "height": 96,
                   "row_stride_px": 128, "negative_was_cached": 0, "reprint": 0,
                   "progress_id": "p2", "device_lost": 0},
        "progress": {"progress_id": "p2", "pct": 100, "auto_exposure_ev": None,
                     "memory_pressure_critical": False,
                     "node_times": {name: 0.1 for name in v.NODES}},
        "memory": {"pool": {"pending_bytes": 0}, "persistent": {"sessions": []},
                   "pressure": {"warn_events": 0, "critical_events": 0, "critical_pending": False}},
    }
    for key, value in data.items():
        (folder / (key + ".json")).write_text(json.dumps(value), encoding="utf8")
    (folder / "complete").write_text(f"{i:02}", encoding="ascii")


class LinearReplayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dirs = [Path(temp.name) / a for a in "XTN"]
        for root in self.dirs:
            root.mkdir()
            for i in range(1, 8):
                invented(root / f"{i:02}", root.name, i)

    def test_positive_and_inventory(self):
        report = v.verify(*self.dirs)
        self.assertEqual(report["cases"], 7)
        self.assertFalse(report["c1_executed"])
        self.assertEqual(report["rgba16_components_per_arm"], 344064)
        with self.assertRaises(ValueError):
            v.verify(self.dirs[0], self.dirs[2], self.dirs[1])
        (self.dirs[-1] / "07").rename(self.dirs[-1] / "08")
        with self.assertRaises(ValueError):
            v.verify(*self.dirs)

    def test_same_case_all_arms_still_compared_across_hints(self):
        for root in self.dirs:
            path = root / "07/print.u16"
            data = bytearray(path.read_bytes())
            data[-4] ^= 1
            path.write_bytes(data)
        with self.assertRaises(ValueError):
            v.verify(*self.dirs)

    def test_common_wrong_stride(self):
        for root in self.dirs:
            for path in root.glob("*/result.json"):
                obj = json.loads(path.read_bytes())
                obj["row_stride_px"] = 144
                path.write_text(json.dumps(obj), encoding="utf8")
        with self.assertRaises(ValueError):
            v.verify(*self.dirs)

    def test_all_traces_unexpectedly_unfused(self):
        for root in self.dirs[1:]:
            for path in root.glob("*/trace.bin"):
                blob = bytearray(path.read_bytes())
                blob[16] = 1
                path.write_bytes(blob)
        with self.assertRaises(ValueError):
            v.verify(*self.dirs)

    def test_common_degenerate_float32_binding(self):
        traces = [p for root in self.dirs[1:] for p in root.glob("*/trace.bin")]
        self.assertEqual(len(traces), 14)
        # All double matrices are finite, nonzero and non-identity. Only the
        # actual float32 binding collapses or overflows, identically in T and N.
        for name, diagonal, bound in (
            ("identity", [1 + 2.0**-40, 1, 1], [1, 1, 1]),
            ("zero", [2.0**-170]*3, [0, 0, 0]),
            ("overflow", [2.0**130, 1, 1], [np.inf, 1, 1]),
        ):
            base = np.diag(diagonal).astype("<f8").tobytes()
            upload = np.diag(bound).astype("<f4").tobytes()
            for path in traces:
                blob = bytearray(path.read_bytes())
                start = 36 + int.from_bytes(blob[32:36], "little")
                blob[start:start+180] = base*2 + upload
                path.write_bytes(blob)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "T case 1 invalid bound TC-B"):
                v.verify(*self.dirs)

    def test_live_gate_stops_on_mismatch_or_duplicate(self):
        x, t, n = self.dirs
        replay = v.Replay()
        with self.assertRaises(ValueError):
            replay.accept("N", 1, n / "01")
        replay = v.Replay()
        self.assertEqual(replay.accept("X", 1, x / "01"), {
            "arm": "X", "case": 1, "accepted": 1, "rgba16_components": 49152,
            "node": None, "ssf_right_multiply_count": None})
        self.assertEqual(replay.accept("T", 1, t / "01")["node"], "fused")
        with self.assertRaises(ValueError):
            replay.report()
        with self.assertRaises(ValueError):
            replay.accept("X", 1, x / "01")
        with self.assertRaises(ValueError):
            replay.accept("N", 1, n / "01")

    def test_original_pixels_and_trace_inputs_are_not_interchangeable(self):
        for root in self.dirs:
            for key in ("input.f32", "print.u16", "trace.bin"):
                if root.name == "X" and key == "trace.bin":
                    continue
                path = root / "01" / key
                original = path.read_bytes()
                # Tag, hit count, hint, matrix, uploaded float, film input, node input.
                offsets = [3, 20, 36, 50, 194, -147460, -1] if key == "trace.bin" else [-4]
                for i in offsets:
                    data = bytearray(original)
                    data[i] ^= 1
                    path.write_bytes(data)
                    with self.subTest(root=root.name, key=key, i=i), self.assertRaises(ValueError):
                        v.verify(*self.dirs)
                path.write_bytes(original)

    def test_settings_path_and_shutdown_controls(self):
        for key, fields, value in (
            ("request", ("camera_model_hint",), "Sony ILCE-7M4"),
            ("request", ("camera_ssf_profile",), "auto"),
            ("open", ("meta", "source"), "raw"),
            ("after", ("auto_exposure",), 0),
            ("capabilities", ("backend", "gpu"), "other"),
            ("result", ("case",), "01"), ("result", ("device_lost",), 1),
            ("result", ("row_stride_px",), 127), ("result", ("reprint",), 1),
            ("progress", ("node_times",), {}), ("progress", ("pct",), 99),
            ("memory", ("pool", "pending_bytes"), 4), ("memory", ("persistent", "sessions"), [{}]),
        ):
            path = self.dirs[0] / "07" / (key + ".json")
            old = path.read_bytes()
            obj = target = json.loads(old)
            for field in fields[:-1]:
                target = target[field]
            target[fields[-1]] = value
            path.write_text(json.dumps(obj), encoding="utf8")
            with self.subTest(key=key, fields=fields), self.assertRaises(ValueError):
                v.verify(*self.dirs)
            path.write_bytes(old)

    def test_explicit_empty_hint_and_completion_are_required(self):
        path = self.dirs[0] / "07/request.json"
        old = path.read_bytes()
        obj = json.loads(old)
        del obj["camera_model_hint"]
        path.write_text(json.dumps(obj), encoding="utf8")
        with self.assertRaises(ValueError):
            v.verify(*self.dirs)
        path.write_bytes(old)
        (self.dirs[-1] / "07/complete").write_text("06")
        with self.assertRaises(ValueError):
            v.verify(*self.dirs)
