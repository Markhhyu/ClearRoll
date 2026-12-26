"""Pure CPU controls. No host, LibRaw, private input or GPU access."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import dcp_path as d
    import dcp_rpc as rpc
    from dcp_evidence import load, PROPHOTO
    from dcp_fixture import H, W, canonical, digest, fixture, ifd, inputs_at, parse
finally:
    del sys.path[0]

# These are fabricated control arrays. They deliberately include opposing effects.
CPU = np.full((H, W, 3), [.25, .5, .125], dtype="<f4")
CPU[2, 1] = [.75, .6, .4]
CPU[0, 0, 0] = .0
GPU = CPU.copy()
GPU[2, 1] = [.375, .55, .43]
GPU[0, 0, 1] = .9
PARAMETERS = {**rpc.PARAMS, "input_color_space": PROPHOTO, "input_cctf_decoding": False,
              "output_color_space": PROPHOTO, "output_cctf_encoding": True}
SESSION = "s1"


def hello(mode, resources):
    version = "spektrafilm-native 0.1.0 (Dec 26 2026 01:00:0" + str(int(mode == "T")) + ", math=probed)"
    backend = {"gpu": "synthetic", "math_mode": "sim", "vulkan_api_version": "1.2",
               "working_precision": "float32", "render_core": "native-vulkan", "gpu_available": True}
    return {"protocol": 1, "host_version": "unit", "build_info": version,
            "resources_dir": str(resources), "export_pipeline": False, "process_versions": [1, 2],
            "methods": ["open", "redecode", "get_params", "render_linear_print", "render_view",
                        "render_source", "memory_report", "close", "shutdown"],
            "capabilities": {"engine": "spektrafilm.native", "version": version, "backend": backend},
            "backend": {"device_name": "synthetic", "api": "vulkan", "available": True,
                        "math_mode": "sim", "render_core": "native-vulkan"}}


def make_open(profile, inputs, gpu):
    p = {"requested": bool(profile), "present": bool(profile), "source": "file" if profile else "embedded",
         "applied": profile in ("active.dcp", "wrong.dcp"), "encoding_ignored_for_2_5d": False,
         "ignored": [], "weight_g": 1, "white_point_k": 5600 if profile else 0,
         "unique_camera_model": "Synthetic OTHER" if profile == "wrong.dcp" else "Synthetic WP3I"}
    if profile:
        p.update(name="RAW04", path=str(inputs / profile), calibration_signature="com.synthetic.raw04",
                 look_table={"hue": 2, "sat": 2, "val": 1, "encoding": "linear"})
        if not p["applied"]:
            p["reason"] = "camera profile tables leave colors unchanged"
    else:
        p["reason"] = "DNG has no profile tables"
    meta = {"make": "Synthetic", "model": "WP3I Fixture", "orientation": 1, "profile": p,
            "lens_correction": {"applied": False}, "color_calibration": {"requested": "decoder",
                                                                          "available": False},
            "lens_opcodes": {"requested": "ignore", "present": False, "applied": False,
                             "lists": {"1": 0, "2": 0, "3": 0}, "applied_ids": [],
                             "skipped_optional": [], "skipped_unsupported": [], "deferred_full_size": False}}
    return {"session": SESSION, "metadata": meta, "width": W, "height": H, "full_resolution": True,
            "process_version": 2, "kind": "raw", "params": dict(PARAMETERS),
            "detected_input": {"input_color_space": PROPHOTO, "input_cctf_decoding": False,
                               "input_color_space_source": "caller"}, "output_color_space": PROPHOTO,
            "timings_ms": {"prefetch_hit": False, "raw": {
                "fused_pack": not gpu, "openmp_enabled": True, "workers": 2}}}


def render(req, a):
    method = req["method"]
    image = {"width": W, "height": H, "color_space": "sRGB"}
    r = {"image": image, "process_version": 2, "generation": req["params"]["generation"]}
    if method != "render_source":
        r.update(print_cached=False, optical_dodge_burn={"active": False, "bytes": 0, "uploaded": False})
        image.update(source_width=W, source_height=H)
    if method == "render_linear_print":
        image.update(format="rgb32f", color_space=PROPHOTO, row_bytes=1536, linear=True)
        return r, a.tobytes()
    if method == "render_view":
        r["tier"] = "full"
        image.update(format="rgba16", processed=True, geometry={}, row_bytes=1024)
        data = np.full((H, W, 4), 65535, dtype="<u2")
    else:
        r["source"] = "decoded"
        image.update(format="rgba8", row_bytes=512)
        data = np.full((H, W, 4), 255, dtype="u1")
    data[..., :3] = np.rint(a * np.iinfo(data.dtype).max)
    return r, data.tobytes()


def observation(out, arm, i, profile, a, gpu, active):
    matrix = [[.93, .05, .02], [.1, .7, .2], [.2, .1, .7]]
    if not gpu:
        matrix = [row + [0.] for row in matrix]
        (out / f"{i}.pre.f32").write_bytes(CPU.tobytes())
        (out / f"{i}.post.f32").write_bytes(a.tobytes())
        if active:
            (out / f"{i}.look.f32").write_bytes(struct.pack("<12f", *([0., 1., .5] * 4)))
    t = {"i": i, "source_revision": i, "gpu_enabled": not arm.startswith("C"),
         "profile": profile, "w": 128, "h": 96, "pv": 2, "headroom": False, "half": False,
         "bayer": gpu, "rcd": int(gpu), "malvar": 0, "cpu": int(not gpu),
         "algorithm": "" if gpu else "ahd", "interpolations": int(not gpu),
         "prepared": int(bool(profile)), "changes": active, "hue_pixels": 0, "dual": 0,
         "lens": 0, "opcodes": 0, "wb": [1., 1., 1., 1.], "matrix": sum(matrix, []),
         "prepared_at": ("lazy" if arm == "Cplus" else "staged") if profile else "",
         "look_pixels": W * H if active else 0}
    (out / f"{i}.json").write_bytes(canonical(t))


def mock_arm(output, inputs, mode, arm, staged):
    output.mkdir(parents=True)
    trace = output / "T"
    if mode == "T":
        trace.mkdir()
    rows, n = [], 0
    for req, step, name in rpc.requests(arm, inputs, SESSION):
        result, payload = {}, b""
        method = req["method"]
        missing = method == "redecode" and step == 2
        if method == "hello":
            result = hello(mode, staged)
        elif missing:
            if mode == "T":
                (trace / "missing.json").write_bytes(canonical({
                    "before": 1, "after": 1, "installed_before": 2, "installed_after": 2,
                    "staged_before": 2, "staged_after": 2}))
        elif method in ("open", "redecode"):
            profile = rpc.ARMS[arm][step]
            active = profile in ("active.dcp", "wrong.dcp")
            gpu = not arm.startswith("C") and not active
            result = make_open(profile, inputs, gpu)
            a = CPU * .5 if active else GPU if gpu else CPU
            if mode == "T":
                observation(trace, arm, n, profile, a, gpu, active)
            n += 1
        elif method == "get_params":
            result = {"params": dict(PARAMETERS)}
        elif name:
            result, payload = render(req, a)
            (output / name).write_bytes(payload)
        elif method == "memory_report":
            result = {"pool": {"pending_bytes": 0, "pending_buffers": 0},
                      "persistent": {"sessions": []}, "prefetch": {"hits": 0, "cache_entries": 0,
                                                                   "cache_bytes": 0},
                      "pressure": {"critical_pending": False, "warn_events": 0, "critical_events": 0}}
        reply = {"id": req["id"], "ok": True, "result": result}
        if missing:
            reply = {"id": req["id"], "ok": False, "error": {
                "code": "not_found", "message": "camera profile not found: " + str(inputs / "missing.dcp")}}
        rows.append({"request": req, "reply": reply, "payload": digest(payload)})
    proc = {"timeout": False, "exit": 0, "stdout_drained": True, "stderr_drained": True,
            "stderr_lines": 0, "stderr_sha256": digest(b""), "stderr_faults": 0, "stdout_faults": 0,
            "events": 0}
    record = {"mode": mode, "arm": arm, "inputs": inputs_at(inputs), "rpc": rows, "process": proc,
              "command": rpc.command_for(staged / f"{mode}.test", staged),
              "gpu_allowed": not arm.startswith("C")}
    (output / "stage").write_bytes(b"drained")
    (output / "stderr.bin").write_bytes(b"")
    (output / "receipt.json").write_bytes(canonical(record))


@contextlib.contextmanager
def change(path, raw):
    original = path.read_bytes()
    try:
        path.write_bytes(raw)
        yield
    finally:
        path.write_bytes(original)


def mutate(path, route, value):
    root = parse(path.read_bytes())
    obj = root
    for k in route[:-1]:
        obj = obj[k]
    obj[route[-1]] = value
    return change(path, canonical(root))


def frame(header, data=b""):
    raw = canonical(header)
    return struct.pack("<II", len(raw), len(data)) + raw + data


class FakeProcess:
    def __init__(self, stdout, stderr):
        self.stdin, self.stdout, self.stderr = io.BytesIO(), io.BytesIO(stdout), io.BytesIO(stderr)
        self.status = None

    def kill(self):
        self.status = -1

    def poll(self):
        return self.status

    def wait(self):
        self.status = self.status or 0
        return self.status


class TestDcpPath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="raw04-synthetic-")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        cls.inputs, cls.root = cls.base / "inputs", cls.base / "results"
        fixture(cls.inputs)
        for mode in ("X", "T"):
            for arm in rpc.ARMS:
                mock_arm(cls.root / mode / arm, cls.inputs, mode, arm, cls.base)

    def test_fixture_tag_identity_and_drift(self):
        a, z, w = [ifd((self.inputs / (s + ".dcp")).read_bytes()) for s in ("active", "identity", "wrong")]
        self.assertEqual({k for k in a if a[k] != z[k]}, {50982})
        self.assertEqual({k for k in a if a[k] != w[k]}, {50708})
        self.assertEqual(struct.unpack("<12f", a[50982][1]), tuple([0., 1., .5] * 4))
        self.assertNotIn(50779, a)
        self.assertRaises(FileExistsError, fixture, self.inputs)
        self.assertRaises(ValueError, parse, b'{"k":3,"k":4}')
        for name in ("source.dng", "identity.dcp", "active.dcp", "wrong.dcp"):
            path = self.inputs / name
            blob = path.read_bytes()
            with change(path, blob[:-1] + bytes([blob[-1] ^ 1])):
                self.assertRaises(ValueError, inputs_at, self.inputs)

    def test_full_mock_not_a_device_result(self):
        report = d.verify(self.inputs, self.root)
        self.assertEqual(report["frames_per_build"], 33)
        self.assertEqual(report["observations"]["observed_look_pixels"], 4 * W * H)
        self.assertEqual(report["observations"]["max_half_error"], 0)
        linear = report["outputs"]["render_linear_print"]
        self.assertGreater(linear["fully_cancelled_channels"], 0)
        self.assertEqual(linear["residual"]["nonzero_channels"], 0)
        self.assertEqual(linear["direct_table"]["worst_ties"], [[2, 1, "R", 0., .375, -.375, 0.]])
        self.assertLess(report["outputs"]["render_view"]["direct_table"]["min"], -20000)
        self.assertGreater(len(canonical(report)), 0)

    def test_one_trace_field_at_a_time(self):
        for arm, key, wrong in (("Gplus", "prepared_at", "lazy"), ("Cplus", "prepared_at", "staged"),
                                ("C0", "interpolations", 0), ("Cplus", "algorithm", "callback"),
                                ("C0", "cpu", True), ("Gplus", "bayer", True), ("Cplus", "cpu", 2),
                                ("G0", "rcd", 0), ("G0", "malvar", 1), ("Gz", "look_pixels", 1),
                                ("Gz", "changes", True), ("Gw", "profile", "active.dcp"),
                                ("Gplus", "hue_pixels", 1), ("Gplus", "look_pixels", W * H - 1),
                                ("Gplus", "prepared", 2), ("Cplus", "opcodes", 1), ("Cplus", "lens", 1),
                                ("Cplus", "dual", 1), ("Cplus", "wb", [1, 1, 0, 1]),
                                ("G0", "matrix", list(np.eye(3).ravel())), ("Cplus", "matrix", [0] * 12),
                                ("G0", "pv", 1), ("G0", "half", True), ("G0", "headroom", True)):
            root = self.root / "T" / arm
            with self.subTest(arm=arm, key=key), mutate(root / "T/0.json", (key,), wrong):
                self.assertRaises(ValueError, load, "T", arm, self.inputs, root)

    def test_fp32_effective_camera_operands(self):
        # The 9-digit trace values are independent as decimal numbers. In the
        # actual FP32 matrix row 2 equals four times row 1 exactly.
        rounded = [[.100000001, .5, 0], [.400000006, 2, 0], [0, 0, 1]]
        self.assertEqual(np.linalg.matrix_rank(rounded), 3)
        self.assertEqual(np.linalg.matrix_rank(np.array(rounded, "<f4").astype(np.float64)), 2)
        for arm in ("G0", "C0"):
            out = self.root / "T" / arm
            tap = out / "T/0.json"
            pad = [] if arm == "G0" else [0]
            for rows in (rounded, np.diag([1e-46] * 3).tolist(),
                         np.diag([1, 1.000000001, 1]).tolist(), np.diag([1e40, 1, 1]).tolist()):
                with self.subTest(arm=arm, matrix=rows), \
                        mutate(tap, ("matrix",), sum([r + pad for r in rows], [])):
                    self.assertRaises(ValueError, load, "T", arm, self.inputs, out)
            for invalid in (1e-46, 1e40, -1.):
                with mutate(tap, ("wb", 3), invalid):
                    self.assertRaisesRegex(ValueError, "FP32 WB", load, "T", arm, self.inputs, out)
            valid = np.diag([1., 1e-8, 1.]).tolist()
            with mutate(tap, ("matrix",), sum([r + pad for r in valid], [])), \
                    mutate(tap, ("wb", 0), 1e-8):
                load("T", arm, self.inputs, out)

    def test_all_metadata_outputs_and_exit(self):
        for arm, index, route, wrong in (
                ("Gw", 1, ("metadata", "profile", "unique_camera_model"), "Synthetic WP3I"),
                ("G0", 1, ("metadata", "model"), "other"), ("G0", 1, ("kind",), "tiff"),
                ("Gz", 1, ("metadata", "profile", "reason"), "inactive"),
                ("Cplus", 1, ("metadata", "profile", "applied"), False),
                ("Gz", 1, ("metadata", "profile", "applied"), True),
                ("Gplus", 1, ("metadata", "profile", "ignored"), ["ProfileToneCurve"]),
                ("Cplus", 1, ("metadata", "profile", "look_table", "encoding"), "sRGB"),
                ("Gplus", 1, ("metadata", "color_calibration", "gain"), []),
                ("G0", 1, ("timings_ms", "prefetch_hit"), True),
                ("G0", 1, ("timings_ms", "raw", "fused_pack"), True),
                ("C0", 1, ("timings_ms", "raw", "fused_pack"), "yes"),
                ("C0", 1, ("timings_ms", "raw", "workers"), -1),
                ("C0", 1, ("timings_ms", "raw", "workers"), True),
                ("C0", 1, ("timings_ms", "raw", "openmp_enabled"), 1),
                ("G0", 1, ("params", "auto_exposure"), 0), ("G0", 2, ("params", "camera_ssf_profile"), "auto"),
                ("G0", 3, ("image", "row_bytes"), 1024), ("G0", 3, ("image", "linear"), False),
                ("G0", 4, ("image", "geometry"), {"crop": {}}), ("G0", 4, ("generation",), 9),
                ("G0", 5, ("source",), "processed"), ("G0", 5, ("image", "format"), "rgba16"),
                ("G0", 7, ("pool", "pending_bytes"), 1), ("G0", 7, ("persistent", "sessions"), [1]),
                ("G0", 0, ("backend", "device_name"), "other"),
                ("G0", 0, ("capabilities", "backend", "working_precision"), "half")):
            out = self.root / "X" / arm
            target = ("rpc", index, "reply", "result", *route)
            with self.subTest(arm=arm, path=route), mutate(out / "receipt.json", target, wrong):
                self.assertRaises(ValueError, d.check, "X", arm, self.inputs, out)
        out = self.root / "X/G0"
        for key, value in (("timeout", True), ("stderr_faults", 1), ("exit", 1), ("stdout_drained", False),
                           ("events", 1), ("events", True), ("events", False)):
            with mutate(out / "receipt.json", ("process", key), value):
                self.assertRaises(ValueError, d.check, "X", "G0", self.inputs, out)

    def test_path_specific_config(self):
        config = {"fused_pack": False, "openmp_enabled": False, "workers": 1}
        path = ("rpc", 1, "reply", "result", "timings_ms", "raw")
        with mutate(self.root / "X/Cplus/receipt.json", path, config), \
                mutate(self.root / "T/Cplus/receipt.json", path, config):
            self.assertRaisesRegex(ValueError, "within path", d.verify, self.inputs, self.root)
        with mutate(self.root / "X/R/receipt.json", ("rpc", 6, *path[2:]), config):
            self.assertRaisesRegex(ValueError, "same-session", d.verify, self.inputs, self.root)
        with contextlib.ExitStack() as stack:
            for arm in rpc.ARMS:
                stack.enter_context(mutate(self.root / "T" / arm / "receipt.json",
                                           ("command", 0), str(self.base / "X.test")))
            self.assertRaisesRegex(ValueError, "X/T mismatched", d.verify, self.inputs, self.root)

    def test_missing_and_recovery(self):
        out = self.root / "T/R"
        for key in ("before", "after", "installed_before", "installed_after", "staged_before", "staged_after"):
            with mutate(out / "T/missing.json", (key,), 3):
                self.assertRaises(ValueError, d.check, "T", "R", self.inputs, out)
        with mutate(out / "T/3.json", ("source_revision",), 4):
            self.assertRaises(ValueError, d.check, "T", "R", self.inputs, out)
        for route, value in ((("rpc", 11, "reply", "error", "code"), "decode_failed"),
                             (("rpc", 11, "reply", "error", "message"), "not found"),
                             (("rpc", 12, "request", "params", "session"), "s2"),
                             (("rpc", 21, "reply", "result", "metadata", "profile", "present"), True),
                             (("rpc", 23, "request", "method"), "redecode"),
                             (("rpc", 26, "reply", "id"), 9)):
            with mutate(out / "receipt.json", route, value):
                self.assertRaises(ValueError, d.check, "T", "R", self.inputs, out)
        with self.drift(out, 2, "source.u8", 0):
            self.assertRaisesRegex(ValueError, "failed request", d.check, "T", "R", self.inputs, out)

    @contextlib.contextmanager
    def drift(self, out, step, file, pos):
        path = out / f"{step}.{file}"
        blob = bytearray(path.read_bytes())
        blob[pos] ^= 1
        index = 3 + 5 * step + list(rpc.OUTPUTS.values()).index(file)
        with change(path, blob), mutate(out / "receipt.json", ("rpc", index, "payload"), digest(blob)):
            yield

    def test_signed_zero_tiny_channel_and_cross_arm(self):
        out = self.root / "T/Cplus"
        pre = out / "T/0.pre.f32"
        with change(pre, b"\0\0\0\x80" + pre.read_bytes()[4:]):
            self.assertRaisesRegex(ValueError, "pre-sidecar drift", d.verify, self.inputs, self.root)
        for key, value in ((("algorithm",), "vng"), (("matrix", 0), .93000001), (("wb", 2), 1.00001)):
            with mutate(out / "T/0.json", key, value):
                self.assertRaisesRegex(ValueError, "interpolation changed", d.verify, self.inputs, self.root)
        for name in rpc.OUTPUTS.values():
            with self.drift(self.root / "X/C0", 0, name, 0):
                self.assertRaisesRegex(ValueError, "X/T drift", d.verify, self.inputs, self.root)
        with self.drift(self.root / "X/G0", 0, "view.u16", 6):
            self.assertRaisesRegex(ValueError, "alpha", d.verify, self.inputs, self.root)

    def test_repeated_or_absent_application_with_consistent_output(self):
        out = self.root / "T/Cplus"
        for factor in (.25, 1.):
            raw = (CPU * factor).tobytes()
            with change(out / "T/0.post.f32", raw), change(out / "0.linear.f32", raw), \
                    mutate(out / "receipt.json", ("rpc", 3, "payload"), digest(raw)):
                self.assertRaisesRegex(ValueError, "single LookTable", d.check, "T", "Cplus", self.inputs, out)
        with change(out / "T/0.look.f32", struct.pack("<12f", *([0., 1., 1.] * 4))):
            self.assertRaisesRegex(ValueError, "actual table", d.check, "T", "Cplus", self.inputs, out)

    def test_transport_has_no_device(self):
        self.assertRaises(ValueError, rpc.frame_from, io.BytesIO(b"short"))
        self.assertRaises(ValueError, rpc.frame_from, io.BytesIO(struct.pack("<II", 8, 9) + b"{}"))
        self.assertTrue(rpc.faulty({"event": {"VkResult": -4}}))
        self.assertTrue(rpc.faulty({"message": "device\tlost"}))
        self.assertTrue(rpc.faulty("OUT OF MEMORY"))
        self.assertFalse(rpc.faulty("memory_report"))
        host = self.base / "X.test"
        host.write_bytes(b"never executed")
        out = self.root / "X/G0"
        rows = parse((out / "receipt.json").read_bytes())["rpc"]
        data = b""
        for row, (_, _, name) in zip(rows, rpc.requests("G0", self.inputs, SESSION)):
            data += frame(row["reply"], (out / name).read_bytes() if name else b"")
        for n, (extra, error) in enumerate(((b"", b""), (frame({"event": "ok"}), b""),
                                           (frame({"event": "engine_lost", "ok": False,
                                                   "error": "driver stopped"}), b""),
                                           (frame({"event": None}), b""),
                                           (frame({"event": "progress", "ok": True, "result": {}}), b""),
                                           (frame({"event": {"VkResult": -4}}), b""),
                                           (b"", b"VK_ERROR_DEVICE_LOST\n" + b"ok\n" * 50),
                                           (frame({"id": 17}), b""))):
            fake = FakeProcess(data + extra, error)
            folder = self.base / f"transport-{n}"
            with self.subTest(n=n), patch.object(rpc.subprocess, "Popen", return_value=fake):
                if n == 0:
                    rpc.capture("X", "G0", host, self.base, self.inputs, folder)
                    d.check("X", "G0", self.inputs, folder)
                else:
                    with self.assertRaises(ValueError):
                        rpc.capture("X", "G0", host, self.base, self.inputs, folder)
                        d.check("X", "G0", self.inputs, folder)


if __name__ == "__main__":
    unittest.main()
