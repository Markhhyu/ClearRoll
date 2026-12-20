"""Replay rejects missing work independently of performance direction."""
from copy import deepcopy
import json
import unittest

from path_study import HERE, replay, stats, summarize


class ResponsePairs(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((HERE / "path_pairs.json").read_text(encoding="utf-8"))

    def test_design(self):
        summary = replay(self.data)
        self.assertEqual(summary["primary"]["ms"]["walk"]["AB"]["n"], 3)
        self.assertEqual(summary["cluster"]["bytes"]["deep"]["BA"]["n"], 1)
        with self.assertRaises(ValueError):
            replay(self.data[:-1])
        with self.assertRaises(ValueError):
            replay(self.data[::-1])

    def test_reject_corruption(self):
        for key, value in [("trace", "0"*64), ("pages", 1), ("count", 5),
                           ("bytes", [2, 2, 3]), ("ms", [1, 2, float("nan")])]:
            data = deepcopy(self.data)
            data[0]["arms"][1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay(data)
        for key, value in [("arm", "A"), ("image", "a"*64), ("seed", 5), ("schema", "b"*64),
                           ("runtime", {"node": "v0", "tsx": "0"}),
                           ("plan", [["entries_flag_path"], ["scan"]])]:
            data = deepcopy(self.data)
            data[0]["arms"][1]["meta"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay(data)
        data = deepcopy(self.data)
        data[0]["arms"][1]["bytes"] = data[0]["arms"][0]["bytes"]
        with self.assertRaisesRegex(ValueError, "size order"):
            replay(data)
        data = deepcopy(self.data)
        for arm in data[0]["arms"]:
            arm["meta"]["image"] = "0"*64
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            replay(data)

    def test_signed_pairs(self):
        self.assertEqual(stats(range(1, 39))["p95"], 37)
        ab, ba = self.data[:2]
        for row, times in [(ab, [100, 110]), (ba, [6, 10])]:
            for arm, elapsed in zip(row["arms"], times):
                arm["ms"] = [1, 1, elapsed]
        result = summarize([ab, ba])["ms"]["walk"]
        self.assertEqual(result["all"]["delta"]["p50"], 3)
        self.assertEqual(result["all"]["percent"]["p50"], -15)
        self.assertEqual(result["AB"]["percent"]["p50"], 10)
        self.assertEqual(result["BA"]["percent"]["p50"], -40)


if __name__ == "__main__":
    unittest.main()
