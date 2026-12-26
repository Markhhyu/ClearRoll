import unittest
import browser22 as b


class TestSplit(unittest.TestCase):
    def test_split(self):
        categories = [b.classify(k+".exe") for k in b.NAMES]
        self.assertEqual(categories,[1,1,1,2])
        self.assertEqual(b.classify("chrome.exe",True),4)
        self.assertEqual(b.classify("chromedriver.exe"),13)
        self.assertEqual(b.split({0:1,1:None},{0:None,1:2},categories.__getitem__),
                         [[0,0,0]]*4)
        before = b.split({0:4, 1:5, 2:8, 3:7}, {0:0,1:1,3:2}, categories.__getitem__)
        self.assertEqual(before, [[4,0,1],[5,1,1],[0,0,0],[7,2,1]])
        after = [[4+(300<<20),0,1],*before[1:]]
        log = dict(samples=[dict(free=5600,missing=0),dict(free=5300,missing=1)],
                   side=[dict(detail=[None,[9+x,1,2],[7,2,1]]) for x in (0,300<<20)],
                   browser=[before,after])
        changes,missing = b.review(log)
        self.assertEqual((changes[0][0][0],changes[0][1:],missing),([300,0],(-300,True),1))
        after[0][0] += 1
        with self.assertRaises(ValueError):
            b.review(log)
        log["browser"].pop()
        with self.assertRaises(ValueError):
            b.review(log)
