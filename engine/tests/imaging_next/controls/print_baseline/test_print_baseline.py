"""Synthetic RPCs and images only. No host, device, or C++ grid process.

P-A04 reproduced 9 false accepts on b583c4c1 / 1b2e4bff / d192f2c8.
The original set of progress IDs ignored order, a cold render required only
upsample upstream, preview checked only the crop, and the plain-text stderr
matcher missed escaped words, device-lost and VkResult -1. Keep the same
re-signed counterexamples below, including changes to multiple files at once.
P-A05b (a6bccce2) missed multi-word memory/device errors, spaced JSON arrays,
native error/fatal prefixes, and invalid plain UTF-8. The same injected cases
exercise text, escaped JSON and the framed reply path.
"""

import io
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import print_baseline as pb
from print_baseline import ck, wire

ICC = (ck.old.ENGINE / "resources/io/sRGB.icc").read_bytes()


def encode_tiff(pixels):
    # Independent one-strip TIFF with an ICC, just the fields checked here.
    entries = [(256, 4, 1, 192), (257, 4, 1, 144), (258, 3, 3, 176), (259, 3, 1, 1),
               (262, 3, 1, 2), (273, 4, 1, 784), (274, 3, 1, 1), (277, 3, 1, 3),
               (278, 4, 1, 144), (279, 4, 1, len(pixels)), (284, 3, 1, 1),
               (34675, 7, len(ICC), 184)]
    header = b"II*\0\x08\0\0\0" + struct.pack("<H", len(entries))
    header += b"".join(struct.pack("<HHII", *tag) for tag in entries)
    header = header.ljust(176, b"\0") + struct.pack("<HHHH", 16, 16, 16, 0) + ICC
    return header.ljust(784, b"\0") + pixels


def memory(held=None):
    size = 310000 if held else 0
    rows = [] if held is None else [dict(print_exposure_map_bytes=size,
                                         residency_suspended=False, session_id="s74")]
    return dict(persistent=dict(sessions=rows, print_exposure_map_bytes=size),
                pressure=dict(critical_pending=False, critical_events=0, warn_events=0))


def diagnostics(warm):
    rows = [wire.DISPATCH]
    rows.extend(ck.canonical({key: name, "ms": 0.01}).encode()
                for key, name in wire.expected_stderr(warm))
    return b"\n".join(rows) + b"\n"


def hello(root):
    b = dict(device_name="synthetic", api="vulkan", math_mode="Vulkan probe passed (mock)",
             available=True, render_core="native-vulkan")
    cap = dict(gpu=b["device_name"], math_mode=b["math_mode"], render_core=b["render_core"],
               working_precision="float32", gpu_available=True, vulkan_api_version="1.2",
               spectral="native", host="native")
    return dict(protocol=1, resources_dir=root, backend=b, capabilities=dict(backend=cap),
                host_version="mock", build_info="mock", methods=list(ck.METHOD.values()),
                view_options=["optical_dodge_burn"], process_versions=[1, 2])


class Synthetic:
    """Derive the expected behaviour from geometry and retained state, not the status table."""

    def __init__(self, cmd, folder, deadline):
        self.folder, self.resources = folder, cmd[2]
        self.key = self.picture = self.map = None
        self.count = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *details):
        if exc_type is None:
            raw = diagnostics(self.folder.name == "warm")
            (self.folder / "stderr.txt").write_bytes(raw)
            ck.old.save(self.folder / "exit.json",
                        wire.receipt(SimpleNamespace(pid=12, returncode=0), raw.count(b"\n"), 0, len(raw),
                                     True, False, self.count + 1))

    def call(self, method, args=None, **kw):
        self.count += 1
        if method == "hello":
            return hello(self.resources)
        if method == "open":
            return dict(session="s1", process_version=2, width=320, height=240, kind="png",
                        detected_input=dict(ck.ENCODING, input_color_space_source="caller"),
                        params=ck.EXPECTED, timings_ms=dict(prefetch_hit=False),
                        output_color_space="ProPhoto RGB", full_resolution=True,
                        input_profile=dict(source="assumed-linear-prophoto",
                                           profile_name="Linear ProPhoto RGB"))
        if method == "close":
            self.map = self.picture = None
            return {}
        if method == "memory_report":
            return memory(self.map is not None) if self.picture else memory()
        if method == "get_params":
            return dict(params=ck.EXPECTED)
        if method == "progress":
            return self.progress
        return self.render(method, args)

    def render(self, method, args):
        item = args["adjustments"]["opticalDodgeBurn"]
        effective = bool(item and item[0]["ev"] and item[0]["strokes"])
        new_map = item if effective else None
        new_picture = (new_map, args["geometry"] if effective else None)
        upload = new_map != self.map
        active = new_map is not None
        hit = self.picture == new_picture
        nodes = set() if hit else ck.SCAN | (ck.OPTICAL if active else ck.TABLE)
        if self.picture is None:
            nodes.update({"preprocess.input_cast", "preprocess.crop_rescale",
                          "filming.expose.upsample", "filming.develop.curves",
                          "filming.develop.dir_couplers"})
        number = args["generation"]
        self.progress = dict(progress_id=f"p{number}", pct=100, done=True, cancelled=False,
                             auto_exposure_ev=None, memory_pressure_critical=False,
                             node_times={key: 1 for key in nodes})
        computed = bool(item and item[0]["ev"] and self.key != item)
        self.map, self.picture, self.key = new_map, new_picture, item
        optical = dict(active=active, uploaded=upload, width=320 if active else 0,
                       height=240 if active else 0, bytes=307200 if active else 0,
                       ms=0.1 if computed or upload else 0)
        reply = dict(print_cached=hit, optical_dodge_burn=optical, generation=number)
        preview, export = method == "render_view", method == "export_frame"
        arr = np.full((144, 192, 4), 170, dtype="u1" if method == "render_proof" else "<u2")
        arr[:, :, 3] = np.iinfo(arr.dtype).max
        if active:
            x = 46 if item[0]["strokes"][0]["points"][0][0] < 0.5 else 146
            arr[39:45, x-3:x+3, :3] -= 25
            arr[0, 0, 0] += ck.old.STATES.index(args["geometry"])
        if export:
            data = encode_tiff(arr[:, :, :3].tobytes())
            Path(args["path"]).write_bytes(data)
            return dict(reply, path=args["path"], width=192, height=144, bytes=len(data),
                        color_space="sRGB")
        image = dict(width=192, height=144, color_space="sRGB", format="rgba16" if preview else "rgba8",
                     row_bytes=1536 if preview else 768)
        if preview:
            image.update(geometry=args["geometry"], processed=True, source_width=320, source_height=240)
            reply.update(tier="live", process_version=2)
        else:
            reply.update(file_width=192, file_height=144, bit_depth=16, color_space="sRGB",
                         compression_simulated=False)
        return dict(reply, image=image), arr.tobytes()


def mock_grid(*args, **kwargs):
    arm = "Q" if ck.decode(kwargs["input"]) == ck.grid_request("Q") else "C"
    ev, coverage = ck.reference_grid(arm)
    return SimpleNamespace(stdout=ev.tobytes() + coverage.tobytes(), stderr=b"")


class PrintControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.scratch.cleanup)
        root = Path(cls.scratch.name).resolve()
        grid = root / "grid.mock"
        host = root / "host.mock"
        host.write_bytes(b"synthetic")
        grid.write_bytes(b"synthetic grid")
        resources = root / "resources"
        (resources / "vulkan").mkdir(parents=True)
        for name in pb.SHADERS:
            (resources / "vulkan" / (name + ".spv")).write_bytes(name.encode())
        for name in pb.PINS:
            path = resources / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes((ck.old.ENGINE / "resources" / name).read_bytes())
        cls.roots = [root / "results" / key for key in pb.SURFACES]
        cls.roots[0].parent.mkdir()
        forbidden = AssertionError("stage publication must not rename files")
        with (
            patch.object(wire, "Host", Synthetic),
            patch.object(pb.subprocess, "run", mock_grid),
            patch.object(os, "replace", side_effect=forbidden),
            patch.object(os, "rename", side_effect=forbidden),
            patch.object(Path, "replace", side_effect=forbidden),
            patch.object(Path, "rename", side_effect=forbidden),
        ):
            for surface, out in zip(pb.SURFACES, cls.roots):
                pb.capture(surface, host, resources, grid, out)

    def test_complete(self):
        self.assertEqual(pb.compare(self.roots)["pairs"], 42)
        with self.assertRaises(ValueError):
            pb.compare(self.roots[::-1])

    def test_legacy_replace_fault(self):
        """Simulate a sharing violation when the old writer publishes warm step 05."""
        parent = Path(self.scratch.name)
        out = parent / "retry-disabled"
        def deny_fifth(src, dst):
            data = Path(src).read_bytes()
            if data.startswith(b"running-warm-05"):
                self.assertTrue((out / "warm/04.json").is_file())
                self.assertFalse((out / "warm/05.json").exists())
                raise PermissionError(5, "simulated stage.tmp -> stage")
            Path(dst).write_bytes(data)

        with patch.object(wire, "Host", Synthetic), patch.object(pb.subprocess, "run", mock_grid), \
                patch.object(pb.os, "replace", side_effect=deny_fifth) as replacement:
            pb.capture("preview", parent / "host.mock", parent / "resources", parent / "grid.mock", out)
            replacement.assert_not_called()
            self.assertEqual(len(pb.verify(out)["pairs"]), 14)

    def test_primary_permission_error(self):
        """A forced host exit must not mask the error which triggered it."""
        fault = PermissionError(5, "first stage failure")
        process = SimpleNamespace(pid=9, returncode=1, stdin=io.BytesIO(), stdout=io.BytesIO(),
                                  stderr=io.BytesIO(), wait=lambda timeout: 1,
                                  poll=lambda: None, kill=lambda: None)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with patch.object(wire.subprocess, "Popen", return_value=process):
                with self.assertRaises(PermissionError) as caught:
                    with wire.Host(["mock"], folder, time.monotonic() + 5):
                        raise fault
            self.assertIs(caught.exception, fault)
            self.assertEqual(pb.read(folder / "exit.json")["code"], 1)

    def test_secondary_cleanup_error(self):
        first = PermissionError(5, "warm05 primary")
        process = SimpleNamespace(pid=9, returncode=1, stdin=io.BytesIO(), stdout=io.BytesIO(),
                                  stderr=io.BytesIO(), wait=lambda timeout: 1,
                                  poll=lambda: None, kill=lambda: None)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(wire.subprocess, "Popen", return_value=process),
            patch.object(wire.old, "save", side_effect=PermissionError(5, "exit write blocked")),
            self.assertRaises(PermissionError) as caught,
        ):
            with wire.Host(["mock"], Path(tmp), time.monotonic() + 5):
                raise first
        self.assertIs(caught.exception, first)
        self.assertIn("exit write blocked", str(first.__notes__))

    def test_failed_append_stops_before_request(self):
        root = Path(self.scratch.name)
        original = pb.mark
        for block_final in (False, True):
            out = root / f"stop-{block_final}"
            fault = PermissionError(5, "warm05 append")
            calls = []

            def broken(folder, value):
                label = value.split()[0]
                calls.append(label)
                if label == "running-warm-05":
                    raise fault
                if block_final and label.startswith("failed-"):
                    raise PermissionError(5, "second write")
                original(folder, value)

            with (
                patch.object(wire, "Host", Synthetic),
                patch.object(pb.subprocess, "run", mock_grid),
                patch.object(pb, "mark", side_effect=broken),
                self.assertRaises(PermissionError) as caught,
            ):
                pb.capture("preview", root / "host.mock", root / "resources", root / "grid.mock", out)
            self.assertIs(caught.exception, fault)
            if block_final:
                self.assertIn("second write", str(fault.__notes__))
            self.assertEqual(calls[-3:], ["running-warm-04", "running-warm-05", "failed-running-warm-05"])
            self.assertTrue((out / "warm/04.json").is_file())
            self.assertFalse((out / "warm/05.json").exists() or (out / "cold01").exists())
            with self.assertRaises(ValueError):
                pb.verify(out)

    def test_stage_contract(self):
        preview, proof, _ = self.roots
        path = preview / "stage"
        original = path.read_bytes()
        lines = original.splitlines(keepends=True)
        batch = pb.read(preview / "run.json")["batch"]
        self.assertEqual(len(lines), 63)
        self.assertEqual(lines[-1], b"complete\n")
        self.assertTrue(all(row.endswith(f" preview {batch}\n".encode()) for row in lines[:-1]))
        self.assertEqual(sum(row.startswith(b"running-") for row in lines), 28)
        self.assertFalse((preview / "stage.tmp").exists())
        with self.assertRaises(FileExistsError):
            pb.mark(preview, lines[0].decode().strip())
        other = (proof / "stage").read_bytes()
        try:
            for invalid in (
                original[:-1], original + lines[-1], original + b"extra\n",
                b"complete\n", other, original + original, original.replace(lines[6], b""),
                original.replace(lines[6], lines[7]), original.replace(lines[6], lines[6] * 2),
                original.replace(lines[6]+lines[7], lines[7]+lines[6]),
                original.replace(lines[6], b"failed-running-warm-03\n"),
                original.replace(lines[6], lines[6].replace(batch.encode(), b"f"*32)),
            ):
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    pb.verify(preview)
        finally:
            path.write_bytes(original)
        self.reject(preview, "warm/01.json", lambda r: r.update(batch="different"))
        with self.assertRaises(ValueError):
            pb.capture("preview", Path(self.scratch.name) / "host.mock",
                       Path(self.scratch.name) / "resources", Path(self.scratch.name) / "grid.mock", preview)
        self.assertEqual(path.read_bytes(), original)

    def reject(self, root, name, mutate):
        self.reject_all(root, {name: mutate})

    def reject_all(self, root, changes):
        previous = {name: (root / name).read_bytes() for name in changes}
        receipt = root / "receipt.json"
        original = receipt.read_bytes()
        try:
            # Defeat the inventory check on purpose. The semantic check must still reject.
            reg = pb.read(receipt)
            for name, mutate in changes.items():
                path = root / name
                raw = previous[name]
                buf = ck.decode(raw) if name.endswith(".json") else bytearray(raw)
                mutate(buf)
                path.write_bytes(ck.canonical(buf).encode() if isinstance(buf, dict) else buf)
                reg["files"][name] = pb.digest(path)
            receipt.write_bytes(ck.canonical(reg).encode())
            with self.assertRaises(ValueError, msg=list(changes)):
                pb.verify(root)
        finally:
            for name, raw in previous.items():
                (root / name).write_bytes(raw)
            receipt.write_bytes(original)

    def test_a04_original_nine(self):
        root = self.roots[0]
        for first, second in ((4, 9), (1, 3)):
            with self.subTest(swap=(first, second)):
                self.reject_all(root, {
                    f"warm/{first:02}.json": lambda r: r["progress"].update(progress_id=f"p{second}"),
                    f"warm/{second:02}.json": lambda r: r["progress"].update(progress_id=f"p{first}"),
                })
        for node in ("filming.develop.grain", "filming.expose.halation", "invalid.foo"):
            with self.subTest(extra=node):
                self.reject(root, "cold04/04.json",
                            lambda r: r["progress"]["node_times"].update({node: 0}))
        with self.subTest(width=319):
            self.reject(root, "warm/01.json",
                        lambda r: r["result"]["image"].update(source_width=319, source_height=240))
        for fault in ({"result": "device\tlost"}, {"VkResult": -1}, {"warning": "device-lost"}):
            with self.subTest(stderr=fault):
                raw = diagnostics(True).replace(wire.DISPATCH, ck.canonical(fault).encode())
                self.reject_all(root, {
                    "warm/stderr.txt": lambda b: b.__setitem__(slice(None), raw),
                    "warm/exit.json": lambda r: r.update(stderr_bytes=len(raw), stderr_lines=82),
                })

    def test_bad_paths_and_cache(self):
        root = self.roots[0]
        cases = [
            ("warm/open.json", lambda row: row["args"]["params"].update(print_stock="kodak_2393")),
            ("warm/open.json", lambda row: row["hello"]["backend"].update(math_mode="unprobed")),
            ("warm/03.json", lambda row: row["result"]["optical_dodge_burn"].update(active=True)),
            ("warm/04.json", lambda row: row["args"].update(generation=5)),
            ("warm/04.json", lambda row: row["progress"]["node_times"].update({"printing.minilab": 0})),
            ("warm/04.json", lambda row: row["params"].update(enlarger_lens_blur=1)),
            ("warm/05.json", lambda row: row["progress"].update(progress_id="p4")),
            ("warm/05.json", lambda row: row["progress"]["node_times"].update({"printing.minilab": 0})),
            ("warm/06.json", lambda row: row["args"]["geometry"].update(flipH=False)),
            ("warm/06.json", lambda row: row["result"].update(print_cached=True)),
            ("warm/07.json", lambda row: row["result"]["optical_dodge_burn"].update(uploaded=True)),
            ("warm/08.json", lambda row: row["progress"].update(strip_segments=[])),
            ("warm/10.json", lambda row: row.update(memory=memory(True))),
            ("warm/10.json", lambda row: row["result"]["optical_dodge_burn"].update(uploaded=False)),
            ("warm/11.json", lambda row: row["result"]["optical_dodge_burn"].update(ms=0.1)),
            ("cold14/14.json", lambda row: row["progress"].update(memory_pressure_critical=True)),
            ("warm/exit.json", lambda row: row.update(stdout_drained=False)),
            ("warm/closed.json", lambda row: row.update(memory(True))),
        ]
        for name, change in cases:
            with self.subTest(name=name):
                self.reject(root, name, change)
        self.reject(self.roots[1], "warm/01.json", lambda r: r["result"].update(bit_depth=8))
        self.reject(self.roots[1], "warm/01.json", lambda r: r["result"].update(compression_simulated=True))

    def test_grid_and_pixels(self):
        root = self.roots[0]
        def copy(name):
            return lambda b: b.__setitem__(slice(None), (root / name).read_bytes())
        self.reject(root, "C.bin", copy("Q.bin"))
        self.reject(root, "C.bin", lambda b: b.__setitem__(4*(70*320+77), 1))
        self.reject(root, "warm/06.rgba", copy("warm/05.rgba"))
        self.reject(root, "warm/13.rgba", copy("warm/12.rgba"))
        self.reject(root, "cold04/04.rgba", lambda b: b.__setitem__(0, b[0] ^ 1))
        self.reject(root, "cold04/04.rgba", lambda b: b.__setitem__(6, 0))
        for index in (0, 10 + 5*12 + 8, 154, 184):
            self.reject(self.roots[2], "warm/01.tif",
                        lambda b: b.__setitem__(index, b[index] ^ 1))

    def test_rpc(self):
        for header in ({"event": "progress"}, {"ok": True, "id": True, "result": {}},
                       {"ok": True, "id": 1, "result": {"VkResult": -4}},
                       {"ok": True, "id": 1, "result": "device\tlost"}):
            data = ck.canonical(header).encode()
            with self.assertRaises(ValueError):
                wire.read_frame(io.BytesIO(struct.pack("<II", len(data), 0) + data), 1)
        with self.assertRaises(ValueError):
            ck.decode(b'{"key":1,"key":1}')

    def test_cold_omission_and_diagnostics(self):
        path = self.roots[0] / "cold04/04.json"
        for node in ck.FILM:
            record = pb.read(path)
            del record["progress"]["node_times"][node]
            with self.assertRaises(ValueError):
                ck.check_step(record, "preview", 4, False, "s1", "", ck.EXPECTED)
        for line in (b'{"result":"device\\tlost"}', b'{"VkResult":-1}', b'{"warning":"device-lost"}',
                     b"device_lost", b"VkResult -7", b'info: {"msg":"dev\\u0069ce\\u0020lost"}',
                     b'{"nested":[{"VkResult":"-1000000000"}]}', b"out_of_memory"):
            self.assertTrue(wire.stderr_error(line), line)
        for line in (b"VkResult 0", b'{"VkResult":0}', b'{"ms":0,"negative_stage":"film"}',
                     b'memory_estimate {"stage":"print","cache":"hit"}'):
            self.assertFalse(wire.stderr_error(line, timed=False), line)

    def test_a05b_original_failures(self):
        for fault in ("device is lost", "out of device memory", "out_of_host_memory", "device\tis_lost"):
            for line in (fault.encode(), ck.canonical({"x": [{"nested": fault}]}).encode()):
                with self.subTest(stderr=line):
                    self.assertTrue(wire.stderr_error(line, timed=False))
                    self.assertTrue(wire.stderr_error(line))
            result = {"id": 1, "ok": True, "result": {"x": [{"nested": fault}]}}
            raw = ck.canonical(result).encode()
            with self.subTest(stdout=fault), self.assertRaises(ValueError):
                wire.read_frame(io.BytesIO(struct.pack("<II", len(raw), 0) + raw), 1)
        for line in (b'[ "device\\tlost" ]', b"clearroll-host error: invalid input",
                     b"clearroll-host fatal: unhandled exception", b"\xff"):
            with self.subTest(line=line):
                self.assertTrue(wire.stderr_error(line, timed=False))
                self.assertTrue(wire.stderr_error(line))

    def test_expected_timing_streams(self):
        for warm, count in ((False, 32), (True, 82)):
            raw = diagnostics(warm)
            self.assertEqual(wire.verify_stderr(raw, warm), count)
            self.assertEqual(wire.verify_stderr(raw.replace(b"\n", b"\r\n"), warm), count)
            self.assertEqual(raw.count(b"film_segment_stage"), 14)
            self.assertEqual(raw.count(b"meter_stage"), 4)
            self.assertEqual(raw.count(b"print_run"), 9 if warm else 1)
            for bad in (raw[:-1], raw.replace(b"batched", b"sync"),
                        raw.replace(b"0.01", b"true", 1), raw.replace(b"0.01", b"-1", 1),
                        raw.replace(b"film_blurs", b"film_boost", 1),
                        raw.replace(b"film_stage", b"unknown", 1), raw + b"unknown\n"):
                with self.assertRaises(ValueError):
                    wire.verify_stderr(bad, warm)
        for v in (0, 1, 4, 42, "0", "1", "10000000"):
            wire.check_errors({"misc": [-4, -1.0, {"VkResult": v}]})
        for line in (b"memory_estimate {}", b"ok", b"VkResult 0", b'{"VkResult":0}'):
            self.assertTrue(wire.stderr_error(line))
        self.reject(self.roots[0], "warm/stderr.txt",
                    lambda b: b.__setitem__(slice(None), b.replace(b"film_blurs", b"film_boost", 1)))

    def test_drain(self):
        # Model a clean shutdown plus a control after the last expected header.
        data = b'{"ok":true,"id":1,"result":{}}'
        stream = struct.pack("<II", len(data), 0) + data
        valid = diagnostics(False)
        for tail, lines in ((b"", valid), (b"junk", valid),
                            (b"", valid.replace(wire.DISPATCH, b"VK_ERROR_DEVICE_LOST")),
                            (b"", b'{"result":"device\\tlost"}\n'),
                            (b"", b'{"VkResult":-1}\n'), (b"", b'{"warning":"device-lost"}\n')):
            with self.subTest(tail=tail, lines=len(lines)), tempfile.TemporaryDirectory() as tmp:
                process = SimpleNamespace(pid=1, returncode=0, stdin=io.BytesIO(),
                                          stdout=io.BytesIO(stream + tail), stderr=io.BytesIO(lines),
                                          wait=lambda timeout: 0, poll=lambda: 0, kill=lambda: None)
                client = wire.Host(["mock"], Path(tmp), time.monotonic() + 5)
                with patch.object(wire.subprocess, "Popen", return_value=process):
                    if tail or lines != valid:
                        with self.assertRaises(ValueError), client:
                            pass
                    else:
                        with client:
                            pass
                        wire.check_exit(client.exit_record, 1)

    def test_semantic_guards(self):
        frames = {n: np.fromfile(self.roots[0] / f"warm/{n:02d}.rgba", "<u2").reshape(144,192,4)
                  for n in (4, 9)}
        first, second = frames[4], frames[9]
        with self.assertRaises(ValueError):
            ck.response(second, first)
        first[-1,-1,0] += 1
        with self.assertRaises(ValueError):
            ck.response(first, second)
        warm = self.roots[0] / "warm"
        record = pb.read(warm / "04.json")
        for key in ("printing.negative_hue", "scanning.glare", "printing.expose.enlarger_lens_blur"):
            record["progress"]["node_times"][key] = 0
            with self.assertRaises(ValueError):
                ck.check_step(record, "preview", 4, True, "s1", "", ck.EXPECTED)
            del record["progress"]["node_times"][key]
        for value in (b"device lost", b"VkResult -4", b"out of memory", b"VK_ERROR"):
            self.assertTrue(wire.FAILURE.search(value.decode()))


if __name__ == "__main__":
    unittest.main()
