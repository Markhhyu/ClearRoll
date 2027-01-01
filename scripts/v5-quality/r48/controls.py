"""B2: reject corrupted metadata and falsify the proposed spatial metric offline."""
import unittest
import numpy as np

from analysis import CELLS, edge, texture
from capture import E, ORDER, chart, settings, verify


def fake():
    rows = []
    for arm in ORDER:
        seed,g,h,v,w = settings(arm)
        neg = (arm[0],seed if g else 0,h)
        nodes = ["spk_print_expose_develop",f"grid{h}{v}"] if w else []
        rows.append(dict(arm=arm,grain=g,back=h,veil=v,film="kodak_vision3_50d",paper=E["paper"],
                         m=E["cc"][1],y=E["cc"][2],clump=[7.8,6.7,5.7],api="a",gpu="g",
                         nodes=nodes,seeds=[seed]*3 if g and w else [],
                         hashes=dict(negative=str(neg),linear=str((neg,v)))))
    return rows


class Controls(unittest.TestCase):
    def test_reject(self):
        verify(fake())
        for i,k,bad in ((1,"seeds",[41,41,42]),(1,"paper","kodak_2383"),(3,"m",0),
                        (4,"gpu","other"),(11,"nodes",[]),(8,"back",0),(9,"veil",0)):
            rows = fake()
            rows[i][k] = bad
            with self.subTest(i=i,k=k),self.assertRaises(ValueError):
                verify(rows)
        for i,k in ((4,"linear"),(5,"negative"),(6,"linear"),(9,"negative"),(12,"linear")):
            rows = fake()
            rows[i]["hashes"][k] = "wrong"
            with self.subTest(i=i,k=k),self.assertRaises(ValueError):
                verify(rows)
        with self.assertRaises(ValueError):
            verify(fake()[:-1])

    def test_no_information(self):
        with self.assertRaises(ValueError):
            texture(np.zeros((192,192,3)), "linear", 9)

    def test_equal_histograms(self):
        rng = np.random.default_rng(30)
        v = np.tile(rng.normal(size=(48,48,3))[:,None,:,None,:],(1,4,1,4,1)).reshape(192,192,3)
        null = rng.permutation(v.reshape(-1,3)).reshape(v.shape)
        self.assertTrue(texture(v,"linear",9)["passed"].all())
        self.assertFalse(texture(null,"linear",9)["passed"].any())
        stripes = np.repeat(rng.normal(size=(48,192,3)),4,axis=0)
        self.assertFalse(texture(stripes,"linear",9)["passed"].any())

    def test_slanted_edge(self):
        a = chart("E").astype(float)
        same = edge({k:a*(1+.01*j)+.001*j for j,k in enumerate(CELLS)})
        self.assertFalse(same["separate"])
        np.testing.assert_allclose(same["levels"]["00"]["mtf"],1,atol=1e-12)
        np.testing.assert_allclose(same["gaps"],0,atol=1e-12)
        d = -(np.arange(2600)-1300)[None,:]+(np.arange(256)-128)[:,None]/8
        h = .003*((d>0)&(d<4))[:,:,None]
        v = .002*((d>64)&(d<128))[:,:,None]
        cells = dict(zip(CELLS,(a,a+h,a+v,a+h+v)))
        self.assertTrue(edge(cells)["separate"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
