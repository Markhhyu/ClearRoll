from pathlib import Path
import tempfile
import unittest

import numpy as np

from wings import chart_data
from failed_capture import read_failure
import chart
from joint_scene import groups, generate
from joint_study import detail
from replay import old
from discriminator import AXES


class EvidenceTests(unittest.TestCase):
    def test_only_change_purple_at_the_blue_crossing(self):
        image, entries = generate("rv6x")
        source = groups("rv6x")
        for i in range(0, 72, 9):
            g = source[i//9]
            dx, dy = AXES[g[0]]
            outside = abs((dx*chart.Y-dy*chart.X)[chart.ROI]-g[7]) > g[8]
            for j in range(i, i+3):
                a, b = [chart.tile(image, t)[chart.ROI].astype(float) for t in (j, j+6)]
                truth = entries[j+6][2]-entries[j][2]
                np.testing.assert_allclose(b-a, truth, atol=1e-7)
                np.testing.assert_allclose(truth[..., 0], truth[..., 2], atol=1e-12)
                np.testing.assert_array_equal(truth[outside], 0.)
                self.assertGreater(abs(truth[entries[j][3]["D"]]).max(), .01)
        clean = image.copy()
        for i, row in enumerate(entries):
            chart.tile(clean, i)[chart.ROI] = row[2]
        raw = old.sample_image("RGGB", image)[0]

        def response(a):
            return detail(a, entries, source, old.LAYOUTS["RGGB"], raw)[6]["extra"]
        first = response(clean)
        self.assertLess(first["pair_cross_peak"], 1e-6)
        chart.tile(clean, 6)[..., 2] += .02
        injected = response(clean)
        self.assertAlmostEqual(injected["pair_cross_peak"], .02, places=6)
        self.assertLess(injected["pair_purple_peak"], 1e-6)

    def test_wings_share_the_same_center_and_noise(self):
        image, entries = chart_data(groups("rv6x"))
        for i in range(0, 72, 9):
            for j in range(i, i+3):
                parts = [chart.tile(image, t)[chart.ROI].astype(float) for t in (j, j+3, j+6)]
                mask = entries[j][3]["W"]
                np.testing.assert_array_equal(parts[0][mask], parts[2][mask])
                self.assertGreater(abs((parts[1]-parts[0])[mask]).max(), .005)
                noise = [a-entries[t][2] for a, t in zip(parts, (j, j+3, j+6), strict=True)]
                for n in noise[1:]:
                    np.testing.assert_allclose(n, noise[0], atol=1e-7)

    def test_diagnostics_cannot_stand_in_for_a_completed_capture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/"complete.json").touch()
            with self.assertRaisesRegex(ValueError, "unexpected receipt"):
                read_failure(root, None, None)
