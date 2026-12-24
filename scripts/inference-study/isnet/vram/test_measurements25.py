"""Regression witnesses for the excluded first IIR tier."""
import unittest

import ladder as L
import measurements25 as m


class Prefix(unittest.TestCase):
    def test_evidence(self):
        data = L.read(L.HERE / "measurements25.json")
        cpu = L.read(L.HERE / "cpu25.json")
        result = m.replay(data, cpu)
        self.assertEqual(result["valid"], 0)
        self.assertEqual(result["performancePairs"], 0)
        self.assertEqual(len(result["qualificationOnly"]), 3)
        launch = data["launches"][-1]
        e = data["prefix"][0]
        for target, key, replacement in (
                (data, "hosts", 3), (data, "valid", 1), (data, "location", "unknown"),
                (data, "clean", False), (data, "postCheck", False), (data, "exit", 0),
                (data, "prefix", data["prefix"][:-1]), (data, "promotion", True),
                (data, "launches", data["launches"][:-1]), (launch, "order", 0),
                (launch, "instant", None), (launch, "complete", False),
                (e, "total", 0), (e, "read", 1), (e, "drain", 0),
                (e["times"], "pure_wait_ms", 30), (e["proof"], "different", 1),
                (data["partial"], "gapMs", 100), (data["partial"], "process_ms", 7953),
                (data["partial"], "proc_wait_return_ms", 7000)):
            old, target[key] = target[key], replacement
            try:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    m.replay(data, cpu)
            finally:
                target[key] = old
