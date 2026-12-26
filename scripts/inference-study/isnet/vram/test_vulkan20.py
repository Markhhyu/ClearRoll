import unittest

from ladder import HERE,read
import vulkan20 as v


class Integration(unittest.TestCase):
    def test_cpu(self):
        original = (HERE/"iir17/tile_cpu17.cpp").read_text(encoding="utf8")
        code = v.cpu105(original)
        self.assertIn("kCpu17TileX = 105u;",code)
        self.assertIn("tile_y!=85",code)
        self.assertLess(code.index("cpu17_validate_meta(meta, tile_y);"),code.index("tile_y = 105u;"))
        self.assertRaises(ValueError,v.cpu105,original+original)

    def test_instrument(self):
        original = (HERE/"iir20/iir20_vulkan.cpp").read_text(encoding="utf8")
        code = v.instrument(original)
        for tag in ("origin20=std::","beginDevice20=now20();","endDevice20=now20();",
                    "allocation20=now20();","ready20=now20();","startup_ms"):
            self.assertEqual(code.count(tag),1)
        self.assertRaises(ValueError,v.instrument,original+original)

    def test_geometry(self):
        for w,h in v.oracle.TIERS:
            g = v.oracle.geometry(w,h)
            plan = v.iir20.tile_plan(w,h,85)
            for field in ("tile_x","tile_y","x_tiles","y_tiles","commands","submissions","barriers"):
                self.assertEqual(plan[field],g[field])
            self.assertLessEqual(g["total_requested"],4<<20)
        self.assertEqual(v.oracle.geometry(512,512)["x_seams"],[105,210,315,420])
        self.assertEqual(v.oracle.geometry(512,512)["tail_y"],92)
