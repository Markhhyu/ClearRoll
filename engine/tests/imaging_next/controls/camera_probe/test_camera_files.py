"""Simulated serial wire only. Never construct the production Host or launch a program."""
import copy
import io
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

import b1_evidence as ev
import camera_files as files
import camera_probe as probe
import test_camera_probe as old


FMA = "Vulkan probe passed (precise product + fused fma; full shader parity pending)"
SPLIT = "Vulkan probe passed (exact Dekker split product; forced split for validation; full shader parity pending)"


def frame(header, data=b""):
    raw = header if type(header) is bytes else json.dumps(header).encode()
    return struct.pack("<II", len(raw), len(data)) + raw + data


class Synthetic(files.SerialClient):
    def __init__(self, cmd, env, alter):
        self.arm = Path(cmd[0]).stem
        self.env, self.alter = env, alter
        self.root, self.code = Path(env["TEMP"]).parents[1].name, Path(env["TEMP"]).parent.name
        self.r = old.record(self.arm)
        for reply in ("open", "before", "after"):
            self.r[reply]["params"]["exposure_compensation_ev"] = 0
        self.r["backend"]["render_core"] = "native-vulkan"
        self.r["backend"]["math_mode"] = FMA
        self.r["build_info"] = "spektrafilm-native 0.1.0 (Dec 26 2026 10:33:00, math=probed)"
        self.next_id, self.early, self.stderr = 1, {}, []
        self.finished, self.streams = threading.Event(), probe.stream_stats()
        self.p = mock.Mock(stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=0)
        self.p.poll.return_value = self.p.wait.return_value = 0
        self._drain()
        self.assets = cmd[-1]

    def send(self, method, params=None):
        rid = super().send(method, params)
        value, body, r = {}, b"", self.r
        if method == "hello":
            caps = dict(engine="spektrafilm.native", version=r["build_info"],
                        backend=dict(render_core="native-vulkan", gpu_available=True, gpu="fixture",
                                     math_mode=FMA, working_precision="float32", vulkan_api_version="1.2"))
            value = dict(protocol=1, host_version="test", process_versions=[1, 2],
                         backend=r["backend"], resources_dir=self.assets,
                         build_info=r["build_info"], capabilities=caps)
        elif method == "open":
            assert params["params"]["camera_ssf_profile"] == "off"
            assert "camera_model_hint" not in params["params"]
            assert "exposure_compensation_ev" not in params["params"]
            assert Path(params["path"]).stem == self.code
            self.model = ("ILCE-7M4", "ILCE-7M3", "ILCE-7RM2", "FX3", "ILCE-7M40", "Unknown")[int(self.code)-1]
            meta = dict(make="Sony", model=self.model, orientation=1,
                        profile=dict(source="embedded", unique_camera_model=self.model,
                                     requested=False, present=False, applied=False),
                        lens_correction={"applied": False}, color_calibration=dict(requested="decoder", available=False),
                        lens_opcodes=dict(requested="ignore", applied=False, present=False,
                                          lists={"1": 0, "2": 0, "3": 0}, applied_ids=[]))
            raw = dict(open=1, unpack=1, process=0, convert=1, total=3,
                       fused_pack=False, openmp_enabled=True, workers=8)
            value = dict(r["open"], session="s1", metadata=meta, coupler_scale=1,
                         timings_ms=dict(prefetch_hit=False, open=1, decode=3, raw=raw))
        elif method == "get_params":
            value = copy.deepcopy(r["before"])
            if "b1" in value:
                value["b1"]["camera_to_output"][1] = 0.125
        elif method == "render_source":
            value, body = r["source"], b"\x01\x03\x05\xff" * 6144 + b"\x02\x03\x06\xff" * 6144
        elif method == "render":
            if self.arm in ("T", "N"):
                trace = old.trace(self.arm, hint=("Sony " + self.model).encode())
                Path(self.env["CR_B1_TRACE"]).write_bytes(trace)
            value, body = r["render"], b"".join(bytes([x, 0, 2, 0, 3, 0, 255, 255]) * 6144 for x in (1, 4))
        elif method == "progress":
            value = r["progress"]
        elif method not in ("close", "shutdown"):
            raise AssertionError(method)
        header = dict(id=rid, ok=True, result=value)
        self.alter(self.root, self.code, method, header)
        self.p.stdout = io.BytesIO(frame(header, body))
        return rid


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inputs = self.root / "fixtures"
        files.fixtures(self.inputs, create=True)
        self.batch = self.root / "batch"
        self.assets = self.root / "resources"
        self.assets.mkdir()
        for name in probe.REQUIRED | {"vulkan/" + k + ".spv" for k in probe.SHADERS}:
            path = self.assets / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"fake resource")
        for arm in "XTN":
            (self.root / (arm + ".mock")).write_bytes(arm.encode())
        self.alter = lambda arm, code, method, h: None
        self.client = self.enterContext(mock.patch.object(files, "SerialClient",
            side_effect=lambda cmd, env: Synthetic(cmd, env, self.alter)))

    def run_arm(self, arm, host=None):
        host = host or ("X" if arm == "preflight" else arm)
        return files.capture(arm, self.root / (host + ".mock"), self.assets, self.inputs, self.batch)

    def full(self):
        for arm in ("preflight", "X", "T", "N"):
            self.run_arm(arm)
        self.assertEqual(self.client.call_count, 24)

    def test_exact_input_and_distinct_old_contract(self):
        raw = probe.fixture_bytes()
        self.assertEqual(len(raw), 7)
        self.assertEqual([(self.inputs / f"{i+1:02}.dng").read_bytes() for i in range(6)], raw[:6])
        old_open = old.record("X")["open"]
        ev.check_open(1, old_open)
        old_open["metadata"]["make"] = "Sony"
        self.assertRaises(ValueError, ev.check_open, 1, old_open)
        self.assertRaises(ValueError, ev.check_tap, old.trace("T", hint=b"Sony ILCE-7M4"), "T", 1)
        self.assertRaises(FileNotFoundError, probe.fixtures, self.inputs)
        (self.inputs / "07.dng").write_bytes(raw[6])
        self.assertRaises(ValueError, files.fixtures, self.inputs)
        (self.inputs / "07.dng").unlink()
        (self.inputs / "06.dng").write_bytes(raw[5][:-1]+bytes([raw[5][-1]^1]))
        self.assertRaises(ValueError, self.run_arm, "preflight")
        self.assertEqual(self.client.call_count, 0)

    def test_complete_then_corrupt_and_reseal(self):
        self.full()
        result = files.verify(self.inputs, self.batch)
        self.assertEqual((result["cases"], result["trace_cases"], result["case07"]), (6, 12, "blocked"))
        self.assertEqual(result["components_per_arm"], {"rgba8": 294912, "rgba16": 294912})
        self.assertRaises(ValueError, self.run_arm, "N")
        self.assertRaises(FileExistsError, self.run_arm, "preflight")
        # Corrupt the final *colour* word, keeping alpha fully opaque.
        path = self.batch / "N/06/print.u16"
        data = bytearray(path.read_bytes())
        data[-3] ^= 1
        path.write_bytes(data)
        self.assertRaises(ValueError, files.verify, self.inputs, self.batch)
        (self.batch / "N.sha256").write_text(files.payload_digest(self.batch / "N", "N"), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "pixel"):
            files.verify(self.inputs, self.batch)

    def test_wrong_order_batch_and_host(self):
        self.run_arm("preflight")
        self.assertRaises(ValueError, self.run_arm, "T")
        self.assertEqual(self.client.call_count, 6)
        self.run_arm("X")
        first = self.batch
        self.batch = self.root / "other"
        self.run_arm("preflight")
        self.run_arm("X")
        file = Path("X/03/receipt.json")
        (self.batch / file).write_bytes((first / file).read_bytes())
        (self.batch / "X.sha256").write_text(files.payload_digest(self.batch / "X", "X"), encoding="ascii")
        self.assertRaises(ValueError, self.run_arm, "T")
        self.batch = first
        self.assertRaises(ValueError, self.run_arm, "T", "X")
        self.assertEqual(self.client.call_count, 24)

    def test_failure_blocks_later_phases(self):
        def inject(arm, code, method, header):
            if arm == "preflight" and code == "03" and method == "open":
                header["result"]["metadata"]["model"] = "ILCE-7M4"
        self.alter = inject
        self.assertRaises(ValueError, self.run_arm, "preflight")
        self.assertEqual((self.batch / "preflight/stage").read_bytes(), b"failed03")
        self.assertRaises(ValueError, self.run_arm, "X")
        self.assertEqual(self.client.call_count, 3)

    def test_math_probe_and_hidden_hint(self):
        self.run_arm("preflight")
        case = self.batch / "preflight/01"
        hello = probe.load(case / "hello.json")
        for outer, inner in ((FMA, FMA), (SPLIT, SPLIT), (FMA, SPLIT), (SPLIT, FMA),
                             ("unprobed", "unprobed"), ("Vulkan probe failed", "Vulkan probe failed")):
            with self.subTest(outer=outer, inner=inner):
                hello["backend"]["math_mode"] = outer
                hello["capabilities"]["backend"]["math_mode"] = inner
                if outer == inner and outer in (FMA, SPLIT):
                    self.assertEqual(files.device(hello)["math_mode"], outer)
                else:
                    self.assertRaises(ValueError, files.device, hello)
        opened = probe.load(case / "open.json")
        for leak in ("SONY EXTRA", "Sony ILCE-7M4", "", None):
            with self.subTest(hint=leak):
                opened["params"]["camera_model_hint"] = leak
                self.assertRaises(ValueError, files.public_state, 1, opened)

    def test_zero_exposure_is_observed_not_requested(self):
        self.run_arm("preflight")
        opened = probe.load(self.batch / "preflight/01/open.json")
        self.assertEqual(opened["params"]["exposure_baseline_ev"], 0)
        del opened["params"]["exposure_compensation_ev"]
        with self.subTest(missing=True):
            self.assertRaises(ValueError, files.public_state, 1, opened)
        for gain in (1, -0.125, False, "0", None):
            with self.subTest(gain=gain):
                opened["params"]["exposure_compensation_ev"] = gain
                self.assertRaises(ValueError, files.public_state, 1, opened)

    def test_single_field_counterexamples_after_capture(self):
        self.full()
        _, replay, _ = files.previous(self.batch, self.inputs, 4)
        rows = replay.rows
        for i, row in enumerate(rows[:6]):
            for key, bad in (("make", "SONY"), ("make", "sony"), ("model", "A7 IV"),
                             ("model", "A7M4"), ("model", "Sony Alpha 7 IV"),
                             ("model", files.CAMERAS[(i+1) % 6][1])):
                opened = copy.deepcopy(row["open"])
                opened["metadata"][key] = bad
                self.assertRaises(ValueError, files.public_state, i+1, opened)
        # X/T/N must not agree by collectively reporting meaningless instruments.
        t = rows[12]
        for key, bad in (("restore", 2), ("wb", [1, 1, 1, 0]), ("wb", [2]*4),
                         ("camera_to_output", [0.100000001, .5, 0, 0, .400000006, 2, 0, 0, 0, 0, 1, 0])):
            changed = copy.deepcopy(t)
            changed["before"]["b1"][key] = bad
            self.assertRaises(ValueError, files.witness, changed)
        for matrix in (np.eye(3)*(1+1e-12), np.eye(3)*1e-48):
            start = 36 + len("Sony ILCE-7M4")
            bad = t["tap"][:start] + matrix.astype("<f8").tobytes()*2 + matrix.astype("<f4").tobytes()
            bad += t["tap"][start+180:]
            self.assertRaises(ValueError, files.witness, dict(t, tap=bad))
        for hint in (b"SONY ILCE-7M4", b"Sony ILCE-7M40", b"Sony A7 IV", b"", b"Sony  ILCE-7M4"):
            self.assertRaises(ValueError, ev.check_row, dict(t, tap=old.trace("T", hint=hint)),
                              cameras=files.CAMERAS)
        for update in (lambda r: r.update(case=2),
                       lambda r: r["open"]["timings_ms"]["raw"].update(workers=3),
                       lambda r: r["open"]["metadata"]["color_calibration"].update(gain=[1]*9),
                       lambda r: r["open"]["metadata"]["profile"].update(unique_camera_model="ILCE-7M40"),
                       lambda r: r["open"]["params"].update(grain_seed=True),
                       lambda r: r.update(tap=old.trace("N", hint=b"Sony ILCE-7M4", node=1)),
                       lambda r: r.update(tap=r["tap"][:-1]+bytes([r["tap"][-1]^1])),
                       lambda r: [r[k]["b1"]["camera_to_output"].__setitem__(1, 0.25)
                                  for k in ("before", "after")]):
            row = copy.deepcopy(rows[18])
            update(row)
            trial = copy.copy(replay)
            trial.rows = rows[:18]
            with self.assertRaises(ValueError):
                trial.admit(row, probe.load(self.batch / "N/01/hello.json"))
            self.assertRaises(ValueError, trial.admit, rows[18], probe.load(self.batch / "N/01/hello.json"))

    def test_wire_faults(self):
        good = dict(id=1, ok=True, result={})
        for raw in (frame(dict(good, event="progress")), frame(dict(good, id=True)),
                    frame(dict(good, id=2)), frame(dict(good, result={"VkResult": -4})),
                    frame(b'{"id":1,"id":1,"ok":true,"result":{}}'),
                    frame(good, b"payload"), frame(good)[:-1]):
            client = Synthetic.__new__(Synthetic)
            client.streams = probe.stream_stats()
            client.send = lambda method, params: 1
            client.p = mock.Mock(stdout=io.BytesIO(raw))
            self.assertRaises(ValueError, client.call, "hello")


if __name__ == "__main__":
    unittest.main()
