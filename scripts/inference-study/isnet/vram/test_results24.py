from copy import deepcopy
import unittest

import ladder
import results24


class TestExclusion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ladder.read(ladder.HERE / "budget24.json")

    def test_stopped(self):
        record = results24.replay(self.data)
        self.assertEqual(record["excessBytes"], dict(drop=58 << 20, exportDrop=58 << 20))
        self.assertEqual(record["screen"]["required"], 5709)
        self.assertIs(record["promoted"], False)

    def test_no_promotion(self):
        for path, value in [
            (("transition", "hosts"), 1), (("idle", 1, "owned"), False),
            (("idle", 0, "checks", "interim"), []),
            (("calibration", "passed"), True), (("calibration", "match"), False),
            (("calibration", "delta", "exportDrop"), 0),
            (("calibration", "samples", 1, "row", "exitCode"), 1),
            (("calibration", "samples", 1, "trace", 1, "peaks", 3), 0),
            (("screen", "required"), 5630), (("screen", "hosts"), 1),
            (("screen", "points"), self.data["screen"]["points"][:-1]),
        ]:
            with self.subTest(path=path):
                packet = deepcopy(self.data)
                dst = packet
                for key in path[:-1]:
                    dst = dst[key]
                dst[path[-1]] = value
                with self.assertRaises(ValueError):
                    results24.replay(packet)
