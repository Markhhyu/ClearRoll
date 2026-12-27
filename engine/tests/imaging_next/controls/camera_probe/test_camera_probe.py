"""Pre-registered CPU controls. Hand-created records are never capture results."""

import copy
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import camera_probe as probe
import b1_evidence as ev
import b1_source

REAL_CLIENT = probe.Client


def trace(arm, *, hint=b"SONY ILCE-7M4", node=2, applications=0, identity=False):
    # Native witness layout, constructed independently of the parser.
    matrix = np.eye(3, dtype="<f8")
    if not identity:
        matrix[0, 1] = .125
    linear = (np.arange(128 * 96 * 3, dtype="<f4") / 65536).tobytes()
    return (struct.pack("<4s8I", b"CB1" + arm.encode(), 128, 96, 3, node, applications,
                        1, 1, len(hint)) + hint + matrix.tobytes() * 2
            + matrix.astype("<f4").tobytes() + linear * 2)


def record(arm):
    settings = {
        "decode": {"raw_mode": "compatible16", "half_size": False, "lens_correction": False,
                   "input_color_space_override": "auto"},
        "color_calibration": "decoder", "camera_profile_requested": False,
        "lens_opcodes": False, "custom_white_balance": False, "headroom": False,
        "bayer_version": 2, "wb": [1, 1, 1, 1], "restore": 1,
        "camera_to_output": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0],
    }
    params = copy.deepcopy(ev.PARAMS)
    before = {"params": params}
    if arm != "X":
        before["b1"] = settings
    image = {"width": 128, "height": 96, "row_bytes": 512, "format": "rgba8",
             "color_space": "sRGB"}
    streams = probe.stream_stats()
    for stats in streams.values():
        stats.update(lines=10, eof=True)
    return {
        "case": 1, "arm": arm, "input": "1" * 64, "host": arm.encode().hex() * 32,
        "resources": "2" * 64, "build_info": "fixture",
        "backend": {"available": True, "api": "vulkan", "device_name": "fixture",
                    "math_mode": "strict", "render_core": "fixture"},
        "open": {"kind": "raw", "width": 128, "height": 96, "process_version": 2,
                 "full_resolution": True, "metadata": {"make": "SONY", "model": "ILCE-7M4"},
                 "params": copy.deepcopy(params), "output_color_space": "ProPhoto RGB",
                 "timings_ms": {"prefetch_hit": False},
                 "detected_input": {"input_color_space": "ProPhoto RGB",
                                    "input_cctf_decoding": False, "input_color_space_source": "caller"}},
        "before": before, "after": copy.deepcopy(before),
        "source": {"process_version": 2, "source": "decoded", "image": image},
        "render": {"tier": "full", "reprinted": False, "negative_was_cached": False,
                   "engine_progress_id": "p1", "image": dict(image, format="rgba16",
                     row_bytes=1024, color_space="ProPhoto RGB")},
        "progress": {"pct": 100, "progress_id": "p1", "auto_exposure_ev": None,
                     "memory_pressure_critical": False,
                     "node_times": {name: 0.25 for name in ("filming.expose.upsample",
                          "filming.develop.curves", "printing.minilab", "scanning.scan_spectral")}},
        "exit": 0, "drained": True, "timeout": False, "pending": 0, "returncode": 0,
        "streams": streams, "source_bytes": bytes(range(256)) * 192,
        "pixels": bytes(range(256)) * 384, "tap": None if arm == "X" else trace(arm),
    }


def triplet():
    return [record(arm) for arm in "XTN"]


class EvidenceTest(unittest.TestCase):
    def test_faults_survive_truncation_and_are_counted_once_per_line(self):
        client = probe.Client.__new__(probe.Client)
        client.finished = threading.Event()
        client.streams = probe.stream_stats()
        client.stderr = []
        client.p = mock.Mock()
        client.p.stderr = io.BytesIO(b"VK_ERROR_DEVICE_LOST\nVkResult = -4\n" +
                                     b"x" * 2200 + b" out of memory\n" + b"clean\n" * 50)
        client._drain()
        self.assertEqual(client.stderr, ["clean"] * 32)
        stats = client.streams["stderr"]
        self.assertEqual((stats["lines"], stats["error_lines"]), (53, 3))
        self.assertEqual([stats[k] for k in probe.FAULTS], [1, 1, 1, 1])
        header = json.dumps({"event": "device\tlost", "error": [{"VkResult": -4}]}).encode()
        payload = b"VK_ERROR"
        client.p.stdout = io.BytesIO(struct.pack("<II", len(header), len(payload))
                                     + header + payload + b"VkResult -4\ntrailing")
        self.assertEqual(client.read_frame()[1], payload)
        client.drain_tail()
        stdout = client.streams["stdout"]
        self.assertEqual(stdout["vk_error"], 0)
        self.assertEqual(stdout["result_minus4"], 2)
        self.assertEqual(stdout["device_lost"], 1)
        self.assertEqual(stdout["error_lines"], 2)
        self.assertGreater(stdout["tail_bytes"], 0)
        self.assertTrue(stdout["eof"])

    def test_incomplete_drain_or_ambiguous_counts(self):
        for name in ("stdout", "stderr"):
            for k in record("X")["streams"][name]:
                r = record("X")
                del r["streams"][name][k]
                with self.subTest(name=name, field=k), self.assertRaises(ValueError):
                    ev.check_io(r)
        for k, v in (("pending", 1), ("timeout", True), ("returncode", -1)):
            with self.subTest(k=k), self.assertRaises(ValueError):
                ev.check_io(dict(record("X"), **{k: v}))
        for k in ("error_lines", "tail_bytes", *probe.FAULTS):
            r = record("X")
            r["streams"]["stdout"][k] = 1
            with self.subTest(k=k), self.assertRaises(ValueError):
                ev.check_io(r)

    def test_both_dispatch_kinds_and_order(self):
        for node in (1, 2):
            rows = triplet()
            for r in rows[1:]:
                r["tap"] = trace(r["arm"], node=node)
            self.assertEqual(ev.check_triplet(rows[::-1]), node)

    def test_arm_device_and_case_binding(self):
        rows = triplet()
        for bad in ([], rows[1:], rows + [rows[0]], [rows[0], rows[0], rows[2]]):
            with self.assertRaises(ValueError):
                ev.check_triplet(bad)
        for key, value in (("case", 2), ("resources", "3" * 64), ("input", "4" * 64),
                           ("exit", 1), ("drained", 0), ("host", rows[0]["host"]),
                           ("tap", trace("N")), ("tap", None)):
            rows = triplet()
            rows[1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                ev.check_triplet(rows)

    def test_cannot_pass_by_equal_but_inactive_or_misidentified_observations(self):
        for path, value in (
            (("backend", "available"), False), (("open", "metadata", "model"), "ILCE-7M40"),
            (("open", "timings_ms", "prefetch_hit"), True),
            (("open", "params", "camera_ssf_profile"), "auto"),
            (("open", "params", "film_stock"), "ilford_hp5_plus_400"),
            (("render", "negative_was_cached"), True), (("render", "reprinted"), True),
            (("progress", "node_times"), {}), (("progress", "pct"), 99),
            (("progress", "progress_id"), "stale"), (("progress", "memory_pressure_critical"), True),
            (("pixels",), bytes(128 * 96 * 8)), (("source_bytes",), b""),
        ):
            rows = triplet()
            for r in rows:
                for part in path[:-1]:
                    r = r[part]
                r[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                ev.check_triplet(rows)

    def test_last_bit_source_print_and_probe(self):
        for arm in range(3):
            for key in (("source_bytes", "pixels") if arm == 0 else ("source_bytes", "pixels", "tap")):
                rows = triplet()
                b = rows[arm][key]
                rows[arm][key] = b[:-1] + bytes([b[-1] ^ 1])
                with self.subTest(arm=arm, key=key), self.assertRaises(ValueError):
                    ev.check_triplet(rows)

    def test_actual_config_drift_and_false_witness(self):
        for key, value in (("headroom", 0), ("bayer_version", 1), ("color_calibration", "dng-dual"),
                           ("camera_profile_requested", True), ("wb", [2, 1, 1, 1])):
            rows = triplet()
            for time in ("before", "after"):
                rows[2][time]["b1"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                ev.check_triplet(rows)
        for change in (dict(hint=b""), dict(applications=1), dict(applications=2),
                       dict(identity=True), dict(node=0)):
            rows = triplet()
            for r in rows[1:]:
                r["tap"] = trace(r["arm"], **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                ev.check_triplet(rows)

    def test_mismatched_device_or_actual_matrix(self):
        for change in ("device", "post", "matrix", "upload", "trailing", "missing", "node"):
            rows = triplet()
            r = rows[2]
            if change == "device":
                r["backend"]["device_name"] += "x"
            elif change == "post":
                r["after"]["b1"]["wb"][0] = 1.01
            elif change in ("matrix", "upload"):
                pos = 36 + len("SONY ILCE-7M4") + (72 if change == "matrix" else 144)
                b = bytearray(r["tap"])
                b[pos] ^= 1
                r["tap"] = bytes(b)
            elif change == "node":
                r["tap"] = trace("N", node=1)
            elif change == "trailing":
                r["tap"] += b"\0"
            else:
                del r["before"]["b1"]["decode"]
            with self.subTest(change=change), self.assertRaises(ValueError):
                ev.check_triplet(rows)


class SourceAndFixtureTest(unittest.TestCase):
    def test_seven_real_ifd_pairs_and_single_sensor_pattern(self):
        images = probe.fixture_bytes()
        self.assertEqual(len(images), 7)
        self.assertEqual(len(set(images)), 7)
        self.assertEqual(len({image[-128*96*2:] for image in images}), 1)
        for image, (make, model) in zip(images, ev.CASES, strict=True):
            entries = struct.unpack_from("<H", image, 8)[0]
            tags = {}
            for j in range(entries):
                at = 10 + j * 12
                tag, typ, size, offset = struct.unpack_from("<HHII", image, at)
                if tag in (271, 272, 50708):
                    self.assertEqual(typ, 2)
                    start = at + 8 if size <= 4 else offset
                    tags[tag] = image[start:start+size]
                if tag == 273:
                    self.assertEqual(offset, len(image) - 128 * 96 * 2)
            self.assertEqual(tags, {271: make.encode() + b"\0", 272: model.encode() + b"\0",
                                    50708: model.encode() + b"\0"})

    def test_export_guard_and_instrumentation(self):
        for arm in ("T", "N"):
            with tempfile.TemporaryDirectory() as temp:
                export = Path(temp)
                for rel in b1_source.SOURCES:
                    (export / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(HERE.parents[4] / rel, export / rel)
                (export / ".git").mkdir()
                with self.assertRaises(ValueError):
                    b1_source.build_source(arm, export)
                (export / ".git").rmdir()
                b1_source.build_source(arm, export)
                p = (export / "engine/src/pipeline/pipeline.cpp").read_text(encoding="utf8")
                self.assertEqual(p.count("match_camera_ssf_from_exif("), int(arm == "T"))
                self.assertEqual(p.count("m = m * m_ssf;"), int(arm == "T"))
                self.assertEqual(p.count("tc_b_host_ = m;"), 1)
                self.assertIn("baked_.tc_b_matrix = gpu_->upload_persistent_f32", p)
                with self.assertRaises(ValueError):
                    b1_source.build_source(arm, export)


class DriverTest(unittest.TestCase):
    """Exercise the serial client and file replay with no executable host."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inputs = self.root / "inputs"
        probe.fixtures(self.inputs, create=True)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        for rel in probe.REQUIRED | {"vulkan/" + k + ".spv" for k in probe.SHADERS}:
            path = self.assets / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        self.preflight = self.root / "preflight"
        for arm in "XTN":
            (self.root / (arm + ".mock")).write_bytes(arm.encode())
        self.bad_label = False
        self.tail = b""
        self.n = 0
        client_patch = mock.patch.object(probe, "Client", self.fake)
        client_patch.start()
        self.addCleanup(client_patch.stop)

    def fake(self, cmd, env):
        self.n += 1
        arm = Path(cmd[0]).stem
        r = record(arm)
        client = mock.Mock()
        client.early = {}
        client.stderr = []
        client.streams = r["streams"]
        client.drain_tail.side_effect = lambda: REAL_CLIENT.drain_tail(client)
        self.last = client
        p = client.p
        p.stdin, p.stdout, p.stderr = io.BytesIO(), io.BytesIO(), io.BytesIO()
        p.stdout = io.BytesIO(self.tail)
        p.wait.return_value = p.returncode = 0
        p.poll.return_value = 0
        client.finished.wait.return_value = True

        def reply(method, request):
            result, data = {}, b""
            if method == "hello":
                result = dict(backend=r["backend"], resources_dir=str(self.assets),
                              process_versions=[1, 2], build_info="fixture")
            elif method == "open":
                self.assertEqual(request["params"]["camera_ssf_profile"], "off")
                make, model = ev.CASES[int(Path(request["path"]).stem) - 1]
                if self.bad_label:
                    model += "0"
                result = dict(r["open"], session="s1",
                              metadata={"make": make, "model": model} if make else {})
                r["hint"] = (make + " " + model).encode() if make else b""
            elif method == "get_params":
                result = r["before"]
            elif method == "render_source":
                result, data = r["source"], r["source_bytes"]
            elif method == "render":
                if arm != "X":
                    Path(env["CR_B1_TRACE"]).write_bytes(trace(arm, hint=r["hint"]))
                result, data = r["render"], r["pixels"]
            elif method == "progress":
                result = r["progress"]
            elif method not in ("close", "shutdown"):
                self.fail(method)
            return {"ok": True, "result": result}, data

        client.call.side_effect = reply
        return client

    def run_arm(self, arm):
        host = self.root / (("X" if arm == "preflight" else arm) + ".mock")
        return probe.capture(arm, host, self.assets, self.inputs, self.root / arm, self.preflight)

    def test_serial_protocol_then_corrupt_last_pixel(self):
        for arm in ("preflight", "X", "T", "N"):
            self.run_arm(arm)
        self.assertEqual(self.n, 28)
        dirs = [self.root / a for a in "XTN"]
        self.assertEqual(probe.verify(self.inputs, *dirs, self.preflight)["cases"], 7)
        path = dirs[-1] / "07/print.u16"
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with self.assertRaises(ValueError):
            probe.verify(self.inputs, *dirs, self.preflight)

    def test_label_failure_stops_before_first_render(self):
        self.bad_label = True
        with self.assertRaises(ValueError):
            self.run_arm("preflight")
        self.assertEqual((self.preflight / "stage").read_text(), "failed01")
        with self.assertRaises(ValueError):
            self.run_arm("X")
        self.assertEqual(self.n, 1)

    def test_unconsumed_reply_blocks_preflight(self):
        self.tail = b"unexpected reply\n"
        with self.assertRaises(ValueError):
            self.run_arm("preflight")
        self.assertEqual((self.preflight / "stage").read_text(), "failed01")
        r = probe.load(self.preflight / "01/receipt.json")
        self.assertEqual(r["streams"]["stdout"]["tail_bytes"], len(self.tail))
        self.assertEqual(self.n, 1)

    def test_watchdog_reaps_and_preserves_failure(self):
        def stuck(cmd, env):
            client = self.fake(cmd, env)
            client.p.poll.return_value = None
            client.p.returncode = -1
            client.call.side_effect = TimeoutError
            return client

        with mock.patch.object(probe, "Client", stuck), self.assertRaises(TimeoutError):
            self.run_arm("preflight")
        self.last.p.kill.assert_called_once()
        self.last.p.wait.assert_called_once_with(timeout=15)
        self.assertEqual((self.preflight / "stage").read_text(), "failed01")
