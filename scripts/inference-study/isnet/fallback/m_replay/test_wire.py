"""Framing regressions. All input bytes below are artificial."""

import io
import json
import struct
import unittest

import cases
import test_cases as fake
import wire


def pack(value, tail=b""):
    data = json.dumps(value).encode("ascii")
    return struct.pack("<II", len(data), len(tail)) + data + tail


class Wire(unittest.TestCase):
    def test_corruption(self):
        same = b'{"id":1,"id":1}'
        good = pack({"ok": True})
        for buf in (
            b"",
            good[:-1],
            struct.pack("<II", len(same), 0) + same,
            pack({"a": float("inf")}),
            pack([1]),
            pack({}, b"hi"),
            struct.pack("<II", 8388608, 0),
            good[:6],
        ):
            self.assertRaises(ValueError, wire.frame, io.BytesIO(buf))
        self.assertRaises(ValueError, wire.frame, io.BytesIO(pack({}, fake.MASK)), True)
        self.assertRaises(ValueError, wire.frame, io.BytesIO(pack({}, fake.MASK)[:-1]))

    def test_replay(self):
        for role in ("AM", "AR", "BM1", "BM2", "BR1", "BR2"):
            requests = bytearray()
            responses = bytearray()
            machine = fake.Fixture(role)

            def call(q, requests=requests, machine=machine, responses=responses):
                requests.extend(pack(q))
                reply, raw = machine.reply(q)
                responses.extend(pack(reply, raw))
                return reply, raw

            expected, m, r = cases.run(role, call, "device", "photo", fake.MODELS)
            err = fake.diagnostic(expected)
            flags = {
                "device": "device",
                "photo": "photo",
                "models": fake.MODELS,
                "offsets": [(0, 0)] * 7 + [(0, len(err))] + [(len(err), len(err))] * 5,
            }
            err = err.replace(b"missing.onnx", b"absent").replace(b"malformed.onnx", b"broken")
            info, masks, radial = wire.transcript(role, requests, responses, err, **flags)
            self.assertEqual(masks, m)
            self.assertEqual(radial, r)
            self.assertEqual(info["requests"], machine.count)
            self.assertRaises(ValueError, wire.transcript, role, requests, responses + b"!", err, **flags)
            self.assertRaises(ValueError, wire.transcript, role, requests + b"!", responses, err, **flags)
            self.assertRaises(
                ValueError,
                wire.transcript,
                role,
                bytes(requests).replace(b'"photo"', b'"other"'),
                responses,
                err,
                **flags,
            )


if __name__ == "__main__":
    unittest.main()
