"""Exercise the launch boundary without a process, DLL, counter or device."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
from types import SimpleNamespace as Bag
import unittest
from unittest.mock import patch

import graph14
import probe13


@contextmanager
def fake_host(model="isnet-general-use.onnx"):
    host = Bag(subprocess=Bag(Popen=lambda cmd, env: env), Host=Bag(segment_times=None))
    owner = Bag(tm=Bag(env=lambda path: {}), m=Bag(host=host, trial=Bag(MODEL=Path(model))))
    with patch.dict(sys.modules, dir_capture=Bag(pc=owner, SYNC="sync")):
        yield host


class Graph(unittest.TestCase):
    def exercise(self, role, model="isnet-general-use.onnx", *, launch=True, **extra):
        result = {}
        with fake_host(model) as host, graph14.requested(role, result):
            env = {"CLEARROLL_SEGMENTATION_MODEL": model, probe13.FLAG: "1", "sync": "1"}
            if launch:
                host.subprocess.Popen(["clearroll-host.exe"], env=dict(env, **extra))
        return result["level"]

    def test_requests(self):
        levels = [self.exercise(role) for role in "ABBABAAB"]
        graph14.verify_order(levels)
        self.assertRaises(ValueError, graph14.verify_order, [None]*8)
        self.assertRaises(ValueError, graph14.verify_order, levels[::-1])
        self.assertRaises(KeyError, self.exercise, "B", launch=False)
        for name in ("CLEARROLL_RETOUCH_CACHE_DIR", graph14.LEVEL):
            self.assertRaises(ValueError, self.exercise, "A", **{name: "other"})
        self.assertRaises(ValueError, self.exercise, "B", sync="0")
        self.assertRaises(ValueError, self.exercise, "A", "birefnet-lite-fp16.onnx")
        self.assertRaises(ValueError, self.exercise, "A", CLEARROLL_SEGMENTATION_MODEL="other")
        self.assertRaises(ValueError, self.exercise, "X")
        with patch.dict(os.environ, {graph14.LEVEL: "basic"}):
            self.assertRaises(ValueError, self.exercise, "B")
