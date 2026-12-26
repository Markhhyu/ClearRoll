import io
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import numpy as np
import tifffile

from comparability import Evidence, Reject, assess, read_slot

PROFILE = (Path(__file__).resolve().parents[3] / "resources/io/sRGB.icc").read_bytes()


class Comparability(unittest.TestCase):
    def setUp(self):
        self.rgb = np.random.default_rng(211).integers(0, 65536, (256, 288, 3), dtype=np.uint16)
        self.ready = Evidence(True, True, True, True, True, True, 0.0)

    def tiff(self, thumb=None, orientation=1, profile=PROFILE):
        stream = io.BytesIO()
        with tifffile.TiffWriter(stream) as out:
            tags = [] if not orientation else [(274, 'H', 1, orientation, False)]
            out.write(self.rgb, photometric='rgb', metadata=None, iccprofile=profile, extratags=tags)
            if thumb:
                out.write(self.rgb[:thumb, :thumb].astype('u1'), photometric='rgb', metadata=None)
        return stream.getvalue()

    def row(self, data, vendor="Lightroom", batch="Neutral", ref=None, evidence=None):
        return assess(data, PROFILE, vendor, batch, 'S01', self.rgb if ref is None else ref,
                      self.ready if evidence is None else evidence)[1]

    def test_neutral_evidence(self):
        data = self.tiff()
        ok = self.row(data)
        self.assertTrue(ok['manual_review_ready'])
        self.assertFalse(ok['pixel_comparison'])
        self.assertEqual(ok['strict'], 'DEFERRED_EXTERNAL')
        self.assertFalse(self.row(data, batch='Default')['manual_review_ready'])
        for missing in Evidence.__dataclass_fields__:
            self.assertFalse(self.row(data, evidence=replace(self.ready, **{missing: None}))['manual_review_ready'])
        for ev in (.5, float('nan'), False):
            self.assertFalse(self.row(data, evidence=replace(self.ready, exposure_offset_ev=ev))['manual_review_ready'])

    def test_field(self):
        for image in [np.roll(self.rgb, 3, axis=1), self.rgb[:-1], self.rgb[::-1].copy()]:
            self.assertFalse(self.row(self.tiff(), ref=image)['manual_review_ready'])

    def test_observation_ceiling(self):
        for data in (self.tiff(32), self.tiff(orientation=None)):
            with self.assertRaises(Reject):
                self.row(data)
            row = self.row(data, batch='Default')
            self.assertEqual(row['strict'], 'REJECTED_INTAKE')
            self.assertFalse(row['manual_review_ready'])
        for data in (self.tiff(128), self.tiff(orientation=6), self.tiff(profile=None)):
            with self.assertRaises(Reject):
                self.row(data, batch='Default')

    def test_literal_alias(self):
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t) / 'DxO' / 'Default'
            folder.mkdir(parents=True)
            path = folder/'S01_dxo.tif'
            path.write_bytes(self.tiff())
            with self.assertRaisesRegex(Reject, "noncanonical"):
                read_slot(Path(t), "DxO", "Default", "S01")
            (folder/'S01.tiff').write_bytes(self.tiff())
            with self.assertRaisesRegex(Reject, "duplicate"):
                read_slot(Path(t), "DxO", "Default", "S01")
