import unittest

import tiers24 as t
from ladder import HERE


class TiersTest(unittest.TestCase):
    def test_resident_request(self):
        self.assertEqual(t.full_request(1021, 1031), 75865332)
        self.assertEqual(t.full_request(2048, 2048), 302137536)
        self.assertGreater(t.full_request(2048, 2048), 256 << 20)
        with self.assertRaises(ValueError):
            t.full_request(2048, 2047)

    def test_sizes(self):
        self.assertEqual([t.reset_spacing(*size) for size in t.TIERS],
                         [(12, 85), (105, 105), (52, 52), (25, 25), (51, 51)])
        for v in (18, 20):
            src = (HERE / f"iir{v}/iir{v}_vulkan.cpp").read_text(encoding="utf8")
            extended = t.extend(src, v)
            self.assertIn("width == 1021", extended)
            self.assertEqual("width == 2048" in extended, v == 20)
            with self.assertRaises(ValueError):
                t.extend(extended, v)
