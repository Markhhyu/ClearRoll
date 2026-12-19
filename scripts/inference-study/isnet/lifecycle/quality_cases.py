"""Local numerical tests with generated arrays. No host, weights or real photos."""
import unittest
import numpy as np
import parity


def synthetic(x):
    p=np.zeros((1024,1024),dtype=np.float32)
    p[140:740,x:x+200]=.97
    mask=np.zeros((96,96),dtype=np.uint8)
    mask[15:74,x//10:x//10+20]=1
    sdf=np.where(mask,1,-1).astype(np.float32)/96
    return p,mask,sdf


class Quality(unittest.TestCase):
    def setUp(self):
        self.images=[np.zeros((96,96,3),dtype=np.float32)]*2
        self.base=[synthetic(100),synthetic(500)]

    def check(self,rows):
        return parity.compare(self.images,self.base,self.base,rows,True)["comparisons"]["ab"]

    def test_duplicate_and_order(self):
        result=self.check(self.base)
        self.assertEqual(result["failures"],{})
        self.assertEqual(result["bleedRegions"],1)
        with self.assertRaises(ValueError):
            self.check([self.base[0]]*2)
        self.assertIn("drift",self.check(self.base[::-1])["failures"])

    def test_previous_foreground(self):
        row=synthetic(500)
        row[0][155,155]=.0015
        r=self.check([self.base[0],row])
        self.assertIn("bleed",r["failures"])
        self.assertIn("drift",r["failures"])


if __name__=="__main__":
    unittest.main()
