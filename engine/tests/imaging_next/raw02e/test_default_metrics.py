import csv
import io
from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import default_metrics as dm
import trace_default as probe


class Metrics(unittest.TestCase):
    def test_headroom_is_per_triplet(self):
        rgb = np.array([[0, 0, 0], [.6, 1, .5], [1, 1, .25]], dtype='f4')
        out = rgb.copy()
        out[1] *= 16
        self.assertEqual(dm.check_film_input(rgb, out, ev=4)['gain16'], 1)
        with self.assertRaises(ValueError):
            dm.check_film_input(rgb, out, ev=3)
        out[1, 0] = rgb[1, 0]
        with self.assertRaises(ValueError):
            dm.check_film_input(rgb, out, ev=4)

    def table(self, fault=None):
        s = io.StringIO()
        writer = csv.writer(s)
        writer.writerow(dm.HEADER)
        for frame in dm.GROUPS:
            for i, mode in enumerate(dm.MODES):
                p = 7008*4672 if i >= 5 else 7028*4688
                mid = .5 if i < 2 else .4
                r = [frame, mode, p, 0, 0, .1, mid, .9, .25, 0, 0]
                if fault and frame == "S01" and mode == "B0":
                    r[fault[0]] = fault[1]
                writer.writerow(r)
        return s.getvalue()

    def test_bypass_and_contrasts(self):
        r = dm.read_table(io.StringIO(self.table()))
        d = {(k, hi, lo): v for k, hi, lo, v, count in dm.effects(r)}
        self.assertAlmostEqual(d["p50", "D0", "N0"], .1)
        self.assertEqual(d["p50", "N0", "B0"], 0)
        self.assertEqual(dm.grouped({k: int(g == 1) for k, g in dm.GROUPS.items()}), .125)

    def test_reject(self):
        for f in ((1, 'D0'), (1, 'path'), (2, 0), (4, -1), (6, float('nan')), (6, .41)):
            with self.assertRaises(ValueError):
                dm.read_table(io.StringIO(self.table(f)))
        with self.assertRaises(ValueError):
            dm.read_table(io.StringIO(self.table().rsplit('\n', 2)[0]))

    def test_output(self):
        t = np.array([[-.01, .18, 1.1]])
        self.assertEqual(dm.pack_check(t, np.array([[0, 30235, 65535]], dtype=np.uint16)), 0)
        for bad in ('CMY', 'XYZ', 'density'):
            with self.assertRaises(ValueError):
                dm.linear_summary(t, bad)
        with self.assertRaises(ValueError):
            dm.encoded_metrics(t.reshape(1, 1, 3))

    def test_endpoints(self):
        v = np.array([[[0, 0, 0], [0, 1, 0], [0, 65535, 0]]], dtype=np.uint16)
        row = dm.encoded_metrics(v)
        self.assertEqual((row['black'], row['clip']), (1, 1))

    def test_probe_boundaries(self):
        with self.assertRaises(ValueError):
            probe.apply(Path(__file__).resolve().parents[4])
        import raw03c_instrument as base
        view = probe.HERE.parents[3] / probe.BASE / "view_process.cpp"
        original = view.read_text(encoding='utf8')
        modified = probe.modify(view.name, base.instrument_view(original))
        for key in ("grade_in", "grade", "matrix", "target"):
            self.assertEqual(modified.count('"' + key + '",error)'), 1)
        with self.assertRaises(ValueError):
            probe.modify(view.name, original)
        for anchor in ('', 'xx'):
            with self.assertRaises(ValueError):
                probe.once(anchor, 'x', 'read')
        for name in ('pipeline.cpp', 'engine.cpp'):
            source = (probe.HERE.parents[3] / probe.BASE / name).read_text(encoding='utf8')
            instrumented = probe.modify(name, source)
            self.assertIn('raw02e::', instrumented)
            self.assertIn('raw02e::full', instrumented)
            with self.assertRaises(ValueError):
                probe.modify(name, instrumented)
