"""Regression witnesses for the sealed campaign. No device or rendering."""
from copy import deepcopy
import struct
import unittest

import results13 as report
from spirv13 import spirv


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = report.read(report.HERE/"dir13.json")

    def test_outcomes(self):
        results = report.replay(self.bundle)
        self.assertEqual(results["cold13-1"]["accepted"], 0)
        self.assertEqual(results["aa24-1"], dict(accepted=0, reason="transition"))
        self.assertFalse(results["ab24-1"]["sensorEffect"]["stable"])
        self.assertEqual(results["ab24-1"]["sensorEffect"]["warnings"], [4,4])
        self.assertEqual(len(results["ab24-1"]["slicesMs"]), 4)
        self.assertEqual(len(results["dual24-1"]["exposureDelta"]), 4)
        self.assertFalse(results["dual24-1"]["causal"])
        self.assertEqual(report.compiled(), 10)

    def test_tampering(self):
        for label, path, bad in (
            ("cold13", ("data", "hosts"), 1),
            ("bind13", ("binding", "thermal"), "floor"),
            ("aa24", ("data", "done"), 1),
            ("aa24", ("handoff", "rows", -1, 7), 28),
            ("ab24", ("receipt", 0), 0),
            ("ab24", ("checks", 0, "interim", 39, 3), 4506),
            ("ab24", ("checks", 3, "sensors", 0, 2), -1),
            ("ab24", ("checks", 3, "regular", 1, 1), 4507),
            ("ab24", ("notes", 2, "stamps", 16), 0),
            ("ab24", ("notes", 3, "stamps"), []),
            ("dual24", ("notes", 1, "repeat", "order"), "AB"),
            ("dual24", ("notes", 1, "repeat", "uncached"), False),
            ("dual24", ("notes", 1, "repeat", "distinct"), 1),
            ("dual24", ("notes", 1, "repeat", "rpc"), 1),
        ):
            with self.subTest(label=label, path=path):
                data = deepcopy(self.bundle)
                parent = data[label+"-1"]
                for k in path[:-1]:
                    parent = parent[k]
                parent[path[-1]] = bad
                with self.assertRaises(ValueError):
                    report.replay(data)

    def test_disjoint_clocks(self):
        for off in (-100, 100):
            packet = deepcopy(self.bundle["dual24-1"])
            row = packet["data"]["entries"][0]["entry"]["sample"]["row"]
            packet["notes"][0]["repeat"]["rpc"] = (1000*row["elapsedSec"]
                                                    - sum(row["rpcMs"].values()) + off)
            with self.assertRaises(ValueError):
                report.analyze(packet, "dual24", 2008)
        packet = deepcopy(self.bundle["ab24-1"])
        row = packet["data"]["entries"][0]["entry"]["sample"]["row"]
        row["elapsedSec"] = sum(row["rpcMs"].values())/1000 + .1
        with self.assertRaises(ValueError):
            report.analyze(packet, "ab24", 2008)

    def test_storage_declaration(self):
        # Minimal instruction stream for the declaration reader only.
        def words(*ops):
            data = [0x07230203,0,0,100,0]
            for op, *args in ops:
                data.extend([((1+len(args)) << 16) + op, *args])
            return struct.pack(f"<{len(data)}I", *data)
        ops = [(22,1,32), (43,2,3,64), (28,4,1,3), (32,5,7,4), (59,5,6,7)]
        binary = words(*ops)
        self.assertEqual(spirv(binary, 64, "private"), [7,64,len(binary)])
        for data, size, kind in ((binary, 64, "shared"), (binary, 32, "private"),
                                 (binary[:-4], 64, "private"),
                                 (words(*ops[:-1], (59,5,6,4)), 64, "private")):
            self.assertRaises(ValueError, spirv, data, size, kind)
