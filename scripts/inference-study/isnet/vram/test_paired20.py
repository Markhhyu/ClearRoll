import unittest

import paired20 as p
from ladder import HERE, read


class Comparisons(unittest.TestCase):
    def test_oriented(self):
        s = p.distribution([100,101,105,103,102,106,101,98],p.ORDER)
        self.assertEqual(s["deltaMs"],[1,2,-4,-3])
        self.assertEqual(s["byOrder"],{"AB":[1,-3],"BA":[2,-4]})
        self.assertEqual(s["sampleRange"],[-4,2])
        self.assertEqual(s["minimumTwoSidedP"],.125)
        self.assertEqual(s["medianRangeCoverage"],.875)
        t = p.distribution([110,95,95,110],"ARRA")
        self.assertEqual(t["deltaMs"],[-15,-15])
        self.assertEqual(t["minimumTwoSidedP"],.5)
        self.assertEqual(p.distribution([3]*4,"ARRA")["minimumTwoSidedP"],1)
        for v in (0,True,float("nan")):
            self.assertRaises(ValueError,p.distribution,[v]*4,"ARRA")
        self.assertRaises(ValueError,p.distribution,[1]*16,p.ORDER*2)

    def test_history(self):
        r = p.history(read(HERE/"dir19.json"),read(HERE/"refs18.json"))
        self.assertEqual(list(r),["aa24-1","aa24-3"])
        self.assertEqual(r["aa24-1"]["total"]["sampleRange"][0]<=0,True)
        self.assertEqual(len(r["aa24-3"]["total"]["deltaMs"]),4)
