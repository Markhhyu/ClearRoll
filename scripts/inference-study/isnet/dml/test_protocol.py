"""Reject mismatched frames before waiting for an unrelated body."""
import io
import json
import struct
from types import SimpleNamespace
import unittest

from host import Host


def frame(obj, size=0):
    raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    return struct.pack("<II", len(raw), size) + raw


def fixture(data):
    h = Host.__new__(Host)
    h.seq = 0
    h.proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(data))
    return h


class Protocol(unittest.TestCase):
    def test_response(self):
        reply = dict(id=1, ok=True, result={})
        h = fixture(frame(dict(event="progress")) + frame(reply, 2) + b"ok")
        self.assertEqual(h.rpc("render_view")[1], b"ok")
        for key, value in (("id", True), ("id", 2), ("error", {}), ("ok", 1),
                           ("event", "progress"), ("result", [])):
            h = fixture(frame(dict(reply, **{key: value}), 2) + b"ok")
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                h.rpc("render_view")
            self.assertEqual(h.proc.stdout.read(), b"ok")
        with self.assertRaises(ValueError):
            fixture(frame(b'{"id":1,"id":1,"ok":true,"result":{}}')).rpc("hello")
        with self.assertRaises(RuntimeError):
            fixture(frame(reply, 3)).rpc("mask_preview")
        with self.assertRaises(RuntimeError):
            fixture(frame(reply, 1)).rpc("open")
