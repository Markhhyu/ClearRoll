"""The planned missing-profile failure must not mask a real error."""

import struct
import unittest
from copy import deepcopy
from pathlib import Path

from observer_audit import BINDINGS, KERNELS, canonical, parse, pipeline, profile_matches


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.inputs = Path("fixture")
        path = str(self.inputs / "missing.dcp")
        msg = "camera profile not found: " + path
        self.row = {
            "request": {
                "id": 12,
                "method": "redecode",
                "params": {"decode": {"camera_profile": {"path": path}}},
            },
            "reply": {"id": 12, "ok": False, "error": {"code": "not_found", "message": msg}},
        }
        self.err = ("clearroll-host error: request #12 failed: not_found: " + msg).encode() + b"\r\n"
        self.init = b"vulkan dispatch: batched\r\n"
        self.head = self.init + b'{"vulkan_pipeline":"camera","bindings":2,"create_ms":0}\r\n'
        self.commands = [
            b'{"vulkan_pipeline":"%s","bindings":%d,"create_ms":0}\r\n' % (name.encode(), n)
            for name, n in zip(KERNELS, BINDINGS, strict=True)
        ]
        self.gpu = self.head + b"".join(self.commands)
        self.rec = {"rpc": [{}] * 11 + [self.row]}

    def test_model_control(self):
        # Even an applied file is ineligible when its 50708 does not match.
        import dcp_fixture as fx

        files = fx.material()
        src = files["source.dng"]
        yes, no = files["active.dcp"], files["wrong.dcp"]
        self.assertTrue(profile_matches(src, yes, fx.MODEL))
        self.assertFalse(profile_matches(src, no, fx.WRONG))
        with self.assertRaises(ValueError):
            profile_matches(src, no, fx.MODEL)
        for damaged in (no.replace(fx.WRONG.encode(), bytes(len(fx.WRONG))), no[:8]):
            with self.assertRaises((ValueError, struct.error)):
                profile_matches(src, damaged, fx.WRONG)

    def test_normal(self):
        self.assertEqual(pipeline("R", self.rec, self.gpu + self.err, self.inputs), ["camera", *KERNELS])
        self.assertEqual(pipeline("Cplus", {"rpc": []}, self.head, self.inputs), ["camera"])
        self.assertEqual(pipeline("Gz", {"rpc": []}, self.gpu, self.inputs), ["camera", *KERNELS])

    def test_stream(self):
        good = self.gpu + self.err
        for arm, blob in [
            ("R", self.gpu),
            ("R", good + self.err),
            ("R", good[:-1]),
            ("G0", good),
            ("R", good.replace(b"12 failed", b"13 failed")),
            ("R", good.replace(b"missing.dcp", b"missing.dcP")),
            ("R", good.replace(b"\r\n", b"\n")),
            ("R", good.replace(b"\r\n", b"\r", 1)),
            ("R", good + b"\r\n"),
            ("R", good + b"unhandled exception\r\n"),
            ("R", good + b"2 warnings\r\n"),
            ("R", good + b"device_lost\r\n"),
            ("R", good + b'{"vulkan_batch":"submit","result":-3}\r\n'),
            ("R", good + b'{"vulkan_transfer":"VUID-000"}\r\n'),
            ("Gz", self.head),
            ("Cplus", self.gpu),
            ("Gz", self.head + b"".join(self.commands[::-1])),
            ("G0", self.gpu + self.init),
            ("G0", self.gpu + self.commands[0]),
            ("G0", self.gpu.replace(b'"bindings":4', b'"bindings":3')),
            ("G0", self.gpu.replace(b"spk_bayer_highlights", b"spk_bayer_highlights_guided")),
            ("G0", self.gpu.replace(b'"create_ms":0', b'"create_ms":false')),
            ("G0", self.gpu + b"unknown\r\n"),
            ("G0", self.gpu + b'{"hello":1}\r\n'),
            ("G0", self.gpu.replace(b'{"vulkan_pipeline"', b'{"vulkan_batch":0,"vulkan_pipeline"')),
            ("G0", self.gpu.replace(b'"bindings":4', b'"bindings":4,"extra":0')),
            ("G0", self.gpu.replace(b'"camera"', b'"war\\u006eing"')),
            ("G0", self.gpu.replace(b'"camera"', b'"\\twarning"')),
            ("G0", self.gpu.replace(b'"camera"', b'"\\nexception"')),
            ("G0", self.gpu.replace(b'"camera"', b'"\\rerror"')),
            ("G0", self.gpu + b'{"vulkan_batch":"submit","dispatches":1,"elapsed_ms":[{"\\rfatal":false}]}\r\n'),
            ("G0", self.gpu + b'{"vulkan_batch":"submit","dispatches":1,"elapsed_ms":"err\\u006fr"}\r\n'),
        ]:
            with self.subTest(arm=arm, length=len(blob)), self.assertRaises(ValueError):
                pipeline(arm, self.rec, blob, self.inputs)

    def test_bad_request_or_reply(self):
        for side, patch in [
            ("request", {"method": "open"}),
            ("request", {"id": 12.0}),
            ("reply", {"ok": 0}),
            ("reply", {"id": 0}),
            ("reply", {"extra": True}),
        ]:
            row = deepcopy(self.rec)
            row["rpc"][11][side].update(patch)
            with self.assertRaises(ValueError):
                pipeline("R", row, self.gpu + self.err, self.inputs)

    def test_ordered_inventory(self):
        # parse only accepts an object, both writer and reader need the same schema.
        names = ["camera", *KERNELS]
        good = {"pipelines": names}
        self.assertEqual(parse(canonical(good)), good)
        for item in (names, dict(good, comment=1), {"pipelines": names[1:]}, {"pipelines": names[::-1]}):
            if type(item) is list:
                with self.assertRaises(ValueError):
                    parse(canonical(item))
            else:
                self.assertNotEqual(parse(canonical(item)), good)


if __name__ == "__main__":
    unittest.main()
