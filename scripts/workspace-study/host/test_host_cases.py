"""Synthetic rejection tests for M-Q3. No binaries, photos, external services or GPU needed."""

import copy
import io
import math
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import host_cases as cases
import host_replay as wire
import numpy as np
from host_contract import verify_stream

W, H = cases.W, cases.H


def pixels(n):
    x = np.full((H, W, 3), n, dtype="<u2")
    x[:, W // 2 :, 1] += 125
    return x


def tiff(rgb):
    profile = bytearray(132)
    profile[36:40] = b"acsp"
    pos = 8 + 2 + 12 * 11 + 4
    start = pos + 6 + len(profile)
    data = rgb.tobytes()
    fields = [
        (256, 4, 1, W),
        (257, 4, 1, H),
        (258, 3, 3, pos),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 1, start),
        (277, 3, 1, 3),
        (278, 4, 1, H),
        (279, 4, 1, len(data)),
        (284, 3, 1, 1),
        (34675, 7, len(profile), pos + 6),
    ]
    return (
        b"II*\0"
        + struct.pack("<IH", 8, len(fields))
        + b"".join(struct.pack("<HHII", *f) for f in fields)
        + struct.pack("<IHHH", 0, 16, 16, 16)
        + profile
        + data
    )


class Fake:
    def __init__(self, defect=""):
        self.name = defect
        self.current = None
        self.serial = 0
        self.photo = None
        self.tick = 0
        self.pending = None
        self.history = []
        self.cached = False
        self.done = False

    def result(self, method, p):
        if method == "hello":
            return {
                "backend": {
                    "available": True,
                    "device_name": "test",
                    "api": "vulkan",
                    "render_core": "native-vulkan",
                    "math_mode": "Vulkan probe passed",
                },
                "capabilities": {"backend": {"vulkan_api_version": "1.2"}},
                "methods": [
                    "solve",
                    "render_view",
                    "set_params",
                    "get_params",
                    "open",
                    "close",
                    "progress",
                    "export_frame",
                ],
                "process_versions": [1, 2],
                "resources_dir": str(Path.cwd()),
            }
        if method == "open":
            self.serial += 1
            self.current = "s" + str(self.serial)
            self.photo = Path(p["path"]).stem
            self.params = {
                k: {"S": "unit", "B": False, "F": 1.0, "I": 2}[kind]
                for kind, names in cases.FIELDS.items()
                for k in names
            }
            self.params.update(
                {**p["params"], "c_filter_neutral": 1, "m_filter_neutral": 2, "y_filter_neutral": 3}
            )
            if self.name == "truncated":
                self.params.pop("density_curve_gamma")
            if self.name == "wrong-cc":
                self.params["filter_shift_scale"] = 1
            if self.name == "bad-scalar":
                self.params["density_curve_gamma"] = True
            self.cached = False
            return {
                "session": "s1" if self.name == "duplicate-session" else self.current,
                "width": W,
                "height": H,
                "process_version": 2,
                "params": {} if self.name == "open-param" else dict(self.params),
                "kind": "raw" if self.name == "kind" else "png",
                "full_resolution": self.name != "half",
            }
        cases.same(p["session"], self.current, "session")
        if method == "close":
            self.current = None
            return {}
        if method == "get_params":
            return {"params": dict(self.params)}
        if method == "solve":
            self.done = True
            if self.name == "wrong-param":
                self.params["y_filter_shift"] = 0
            if self.name == "hidden-param":
                self.params["c_filter_neutral"] = 4
            v = 0.25 if self.name == "wrong-ev" else 1.0
            if self.name == "chain":
                v = 1.0000015
            return {
                "solved_params": {
                    "c_filter_neutral": 1,
                    "m_filter_neutral": 2,
                    "y_filter_neutral": 3,
                    "exposure_compensation_ev": v,
                },
                "exposure_ev_by_method": {
                    "balanced": 1.00000075 if self.name == "chain" else v,
                    "center": 0.0,
                    "protect_highlights": 0.0,
                    "protect_shadows": 0.0,
                },
            }
        if method == "progress":
            ev = 2 if self.photo == "B" and self.name != "same-ev" else 1
            return {
                "pct": 95 if self.name == "early" else 100,
                "memory_pressure_critical": self.name == "pressure",
                "progress_id": "p" + str(0 if self.name == "old-progress" else self.tick),
                "auto_exposure_ev": ev if self.name != "no-meter" else None,
            }
        if method == "set_params":
            self.cached = False
            self.params.update(p["delta"])
            if self.name == "side-effect":
                self.params["exposure_time_s"] = 7
            value = "shoot" if "film_stock" in p["delta"] else "print"
            return {
                "params": dict(self.params),
                "invalidated": "print" if self.name == "no-rebuild" else value,
            }
        cases.check(method in ("render_view", "export_frame"), "method")
        cases.check(
            not set(p).intersection(
                ("params", "source_geometry", "decode", "source_path", "scene_placement")
            ),
            "restore",
        )
        self.tick += 1
        y = self.params["y_filter_shift"]
        v = {0: 4800, 0.25: 2500, 0.4: 1800, 0.65: 2200}[y]
        if self.name == "insensitive" and y == 0:
            v = 2500
        image = pixels(v)
        if self.name == "one-code" and self.done and self.tick == 1:
            image[0, 1, 2] += 1
        result = {"generation": p["generation"], "timings_ms": {}, "print_cached": self.cached}
        self.cached = True
        if method == "export_frame":
            self.pending = tiff(image)
            if self.name == "icc":
                self.pending = self.pending.replace(b"acsp" + bytes(4), b"acspFake")
            if self.name == "implicit":
                result["timings_ms"]["source"] = {}
            if self.name == "fake-hit":
                result["print_cached"] = True
            result.update(
                path="elsewhere" if self.name == "path" else p["path"],
                width=W,
                height=H,
                bytes=len(self.pending),
                color_space="sRGB",
            )
        else:
            a = np.full((H, W, 4), 65535, dtype="<u2")
            a[..., :3] = image
            if self.name == "alpha":
                a[0, 0, 3] = 0
            self.frame = a.tobytes()
            result.update(
                tier="full",
                process_version=1 if self.name == "wrong-version" else 2,
                image={
                    "format": "rgba16",
                    "source_width": W + int(self.name == "grid"),
                    "source_height": H,
                    "geometry": {"x": 1} if self.name == "geometry" else {},
                    "processed": True,
                    "color_space": "sRGB",
                    "width": W,
                    "height": H,
                    "row_bytes": W * 8,
                },
            )
        return result

    def send(self, q):
        self.history.append(copy.deepcopy(q))
        self.frame = b""
        result = self.result(q["method"], q["params"])
        return {"id": q["id"] + int(self.name == "out-of-order"), "ok": True, "result": result}, self.frame

    def drive(self, tag):
        folder = Path.cwd()
        program = cases.Session(
            tag,
            self.send,
            lambda x: str(folder / (x + ".png")),
            lambda x: (str(folder / (x + ".tif")), lambda: self.pending),
            folder,
            "test",
        )
        result = program.run()
        verify_stream(tag, self.history, program.seen, folder)
        return result, program


class TestHost(unittest.TestCase):
    def setUp(self):
        fake = bytearray(132)
        fake[36:40] = b"acsp"
        context = patch.object(cases, "SRGB", cases.digest(fake))
        context.start()
        self.addCleanup(context.stop)

    def test_protocol(self):
        for group in "MR":
            rows = {}
            for name, n in (("C0", 60), ("P", 62), ("W", 62), ("C1", 60)):
                trial, obj = Fake().drive(group + name)
                self.assertEqual(trial["requests"], n)
                self.assertEqual(len(trial["cache"]), 14)
                self.assertEqual(len(trial["ev"]), 14)
                rows[name] = obj
                if name != "C0":
                    cases.pair(rows["C0"], obj)
            self.assertEqual(cases.cold_warm(rows["P"], rows["W"]), 0)

    def test_faults(self):
        for bug in (
            "out-of-order",
            "duplicate-session",
            "wrong-version",
            "alpha",
            "wrong-param",
            "hidden-param",
            "wrong-ev",
            "early",
            "pressure",
            "no-meter",
            "old-progress",
            "same-ev",
            "no-rebuild",
            "insensitive",
            "one-code",
            "implicit",
            "fake-hit",
            "truncated",
            "open-param",
            "wrong-cc",
            "bad-scalar",
            "kind",
            "half",
            "side-effect",
            "grid",
            "geometry",
            "path",
            "icc",
            "chain",
        ):
            with self.subTest(error=bug), self.assertRaises(ValueError):
                Fake(bug).drive("RP")

    def test_mutations_between_processes(self):
        _, control = Fake().drive("MC0")
        for field in ("cache", "frame", "file", "config", "ev", "icc", "backend"):
            _, test = Fake().drive("MP")
            with self.subTest(field=field), self.assertRaises(ValueError):
                if field == "cache":
                    test.cache["view-initial"] = True
                if field == "frame":
                    test.views["manual"][0, 0, 0] += 1
                if field == "file":
                    test.scans["manual"][0, 0, 0] += 1
                if field == "config":
                    test.params["original"]["c_filter_neutral"] = 3
                if field == "ev":
                    test.ev["view-initial"] += 0.01
                if field == "icc":
                    test.icc = "other"
                if field == "backend":
                    test.gpu["api"] = "null"
                cases.pair(control, test)

    def test_hold_all_meters_to_the_same_range(self):
        _, control = Fake().drive("MC0")
        _, first = Fake().drive("MP")
        _, second = Fake().drive("MW")
        for key in ("view-other", "view-initial"):
            v = first.ev[key]
            first.ev[key] = v - 7e-7
            second.ev[key] = v + 7e-7
            cases.pair(control, first)
            cases.pair(control, second)
            with self.assertRaises(ValueError):
                cases.applied_range([control, first, second])
            first.ev[key] = second.ev[key] = v

    def test_independent_oracle(self):
        engine = Fake()
        _, trial = engine.drive("MP")
        calls = engine.history
        for mutation in ("moved", "extra", "snapshot", "role", "generation", "missing"):
            version = copy.deepcopy(calls)
            role = "MP"
            if mutation == "moved":
                version[3:8] = version[5:8] + version[3:5]
                for i, packet in enumerate(version, 1):
                    packet["id"] = i
            if mutation == "extra":
                version.append(version[-1])
            if mutation == "snapshot":
                version[5]["params"]["source_path"] = "reopen"
            if mutation == "role":
                role = "MW"
            if mutation == "generation":
                version[5]["params"]["generation"] += 1
            if mutation == "missing":
                version.pop(8)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                verify_stream(role, version, trial.seen, Path.cwd())

    def test_serial_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for key in ("A", "B"):
                (root / (key + ".png")).write_bytes(cases.make_png(key))
            (root / "empty").mkdir()
            (root / "stderr").write_bytes(b"")
            engine = Fake()
            requests, responses = [], []

            def exchange(req):
                requests.append(wire.packet(req))
                reply, frame = engine.send(req)
                if req["method"] == "export_frame":
                    path = Path(req["params"]["path"])
                    self.assertEqual(path.parent, root)
                    wire.write(path, engine.pending)
                head = cases.encoded(reply)
                responses.append(struct.pack("<II", len(head), len(frame)) + head + frame)
                return reply, frame

            reference, _ = wire.consume(root, "RP", exchange, Path.cwd(), "test", True)
            for mutation in ("valid", "role", "swap", "short", "extra", "reply", "trailing", "loss"):
                incoming = list(requests)
                outgoing = list(responses)
                if mutation == "swap":
                    incoming[5], incoming[7] = incoming[7], incoming[5]
                if mutation == "short":
                    incoming.pop()
                if mutation == "extra":
                    incoming.append(incoming[-1])
                if mutation == "reply":
                    outgoing[2], outgoing[4] = outgoing[4], outgoing[2]
                if mutation == "trailing":
                    outgoing.append(outgoing[-1])
                if mutation == "loss":
                    outgoing.pop(3)
                role = "RW" if mutation == "role" else "RP"
                (root / "stdin").write_bytes(b"".join(incoming))
                (root / "stdout").write_bytes(b"".join(outgoing))
                (root / "status.json").write_bytes(
                    cases.encoded({"role": role, "exit": 0, "duration": 0.4, "files": wire.inventory(root)})
                )
                if mutation == "valid":
                    self.assertEqual(wire.replay(root, role, Path.cwd(), "test")[0], reference)
                else:
                    with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                        wire.replay(root, role, Path.cwd(), "test")

    def test_wire(self):
        request = {"id": 1, "method": "hello", "params": {}}
        data = wire.packet(request)
        self.assertEqual(wire.unpack(io.BytesIO(data), True), (request, b"", data))
        for bad in (data[:-1], data[:4], struct.pack("<II", 123, 1), struct.pack("<II", 2**21, 0)):
            with self.assertRaises(ValueError):
                wire.unpack(io.BytesIO(bad))
        for bad in (b'{"id":1,"id":1}', b"[]", b'{"v":NaN}', b'{"v":1e999}'):
            with self.assertRaises(ValueError):
                wire.parse(bad)

    def test_input_and_limits(self):
        self.assertNotEqual(cases.make_png("A"), cases.make_png("B"))
        self.assertEqual(cases.make_png("A"), cases.make_png("A"))
        sample = pixels(2)
        count = math.ceil(W * H * 0.01)
        modified = sample.copy()
        modified.reshape(-1, 3)[: count - 1, 0] += 2
        with self.assertRaises(ValueError):
            cases.detect(sample, modified, "below boundary")
        modified.reshape(-1, 3)[count - 1, 0] += 2
        self.assertEqual(cases.detect(sample, modified, "at boundary"), [count, count, 2])


if __name__ == "__main__":
    unittest.main()
