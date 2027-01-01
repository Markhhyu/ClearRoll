"""Positive and adversarial controls before acquiring any GPU frames."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

import numpy as np
from analysis import decision, describe, diagnostics, endpoints
from capture import BAYER, PRINT, VIEW, RAW, FILM, OUT, ORDER, identity, verify
from pattern import BLACK, WHITE, H, W, chart, phase, region


def frames():
    result = []
    for i,arm in enumerate(ORDER):
        film = arm.startswith("P")
        h = {k:k for k in RAW}
        if film:
            h.update({k:k for k in FILM})
        h.update(base="film" if film else "scene")
        h.update({k:k+arm for k in OUT[1:]})
        result.append(dict(film="50D",paper="2393",device="test",api="test",m=60,y=70,
                           hashes=h if i < 10 else {"rgba":h["rgba"]},
                           nodes=BAYER+(PRINT if film else [])+VIEW if i < 10 else [],
                           shadow=float(np.float32(.2)) if arm.endswith("20") else 0,other="fixed"))
    return result


class Checks(unittest.TestCase):
    def rejected(self,change):
        rows = deepcopy(frames())
        verify(rows)
        change(rows)
        with self.assertRaises(ValueError):
            verify(rows)

    def test_identity(self):
        self.rejected(lambda r: r.pop())
        self.rejected(lambda r: r.__setitem__(0,r[1]))
        self.rejected(lambda r: r[1].update(shadow=0))
        self.rejected(lambda r: r[2].update(other="changed"))
        self.rejected(lambda r: r[2]["nodes"].remove("spk_negative_hue"))
        self.rejected(lambda r: r[2]["nodes"].insert(5,"spk_minilab_image"))
        self.rejected(lambda r: r[0]["nodes"].__setitem__(4,"spk_bayer_demosaic"))

    def test_drift(self):
        for i,k in ((1,"scene"),(3,"negative"),(3,"base"),(5,"grade"),(9,"target"),(12,"rgba")):
            self.rejected(lambda r: r[i]["hashes"].update({k:"drift"}))

    def test_chart(self):
        ideal,codes = chart()
        self.assertEqual(ideal.shape,(240,400,3))
        self.assertEqual(codes.min(),BLACK)
        self.assertEqual(codes.max(),WHITE)
        for i in range(15):
            mask = phase(i)[16:64,16:64]
            self.assertTrue(np.array_equal(mask,np.repeat(np.repeat(mask[::2,::2],2,0),2,1)))
            self.assertEqual(describe(codes,i,WHITE)["flat"],i in (0,1,14))
            self.assertEqual(describe(ideal,i)["flat"],i == 0)
        self.assertTrue((codes[region(13)][::2,::2] == WHITE).all())
        self.assertTrue((codes[region(13)][1::2,1::2] < WHITE).all())

    def test_phase(self):
        a = np.full((H,W,3),3000.)
        for i in (5,6,7,8):
            a[region(i,0)] = 3000 + 500*phase(i)[...,None]
            f = describe(a,i,65535)
            self.assertEqual(f["c"],[1000]*3)
            self.assertEqual(f["cross"],[0]*3)
            a[region(i,0)] = 3000 + 500*phase(i,True)[...,None]
            b = describe(a,i,65535)
            self.assertIn("cross",decision(f,b,i)[3])
            self.assertIn("reverse",decision(f,dict(f,c=[-1000]*3),i)[3])

    def test_dimmed_or_erased(self):
        # A darkened signal retains its phase. A flat clipped signal loses it.
        ideal, _ = chart()
        before = describe(ideal,7)
        dim = describe(ideal/16,7)
        self.assertFalse(dim["flat"])
        self.assertTrue(np.allclose(np.array(before["c"])/16,dim["c"]))
        self.assertTrue(describe(np.minimum(ideal,.001),7)["flat"])
        # An invented thin stripe in a clipped control is never recovery.
        flat = np.full_like(ideal,65535)
        a = describe(flat,14,65535)
        flat[region(14,0)] -= (phase(5)<0)[...,None]*500
        b = describe(flat,14,65535)
        self.assertIn("false-detail",decision(a,b,14)[3])

    def test_protection(self):
        a = describe(np.full((H,W,3),3000.),0,65535)
        for k in (0,1,14):
            self.assertIn("false-detail",decision(a,dict(a,flat=False),k)[3])
        self.assertIn("new-endpoint",decision(a,dict(a,low=[0,1,0]),4)[3])
        self.assertIn("hue-order",decision(dict(a,mean=[3,2,1]),dict(a,mean=[1,2,3]),7)[3])
        self.assertIn("hue-order",decision(dict(a,mean=[4,2,3]),dict(a,mean=[3,2,4]),8)[3])
        before = np.array([[[0,500,65535],[2,500,65534]]])
        same_counts = endpoints(before, before[:,::-1])
        self.assertEqual(same_counts, dict(new_low=[1,0,0],new_high=[0,0,1]))
        self.assertIn("new-endpoint",decision(a,dict(a,**same_counts),4)[3])
        for d in (-258,-257,0,257,258):
            pair = decision(dict(a,c=[500]*3),dict(a,c=[500+d]*3),4)
            self.assertEqual(pair[2],d)
            self.assertEqual("loss" in pair[3], d < -257)

    def test_channel_diagnostic(self):
        a = {k:[dict(c=[10,5,1],flat=False)] for k in OUT}
        b = deepcopy(a)
        b["grade"][0]["c"][2] = -1
        b["matrix"][0]["c"][1:] = [-2,-1]
        b["rgba"][0] = dict(c=[0,0,0],flat=True)
        self.assertEqual(diagnostics(a,b,0), dict(
            first_channel_reversal={"G":"matrix","B":"grade"},first_flat_from_base="rgba"))

    def test_nonfinite(self):
        for v in (np.nan,np.inf):
            with self.assertRaises(ValueError):
                describe(np.full((H,W,3),v),0)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        print(identity(Path(sys.argv.pop(1))))
    unittest.main(verbosity=2)
