import unittest
from unittest.mock import patch

import hello21


class Hello(unittest.TestCase):
    def test_replies(self):
        class Host:
            start = 1
            def rpc(self,method,**kwargs):
                return method
        saved = Host.rpc
        out = []
        with patch.object(hello21,"perf_counter",side_effect=(2,3,4)), hello21.replies(Host,out):
            h = Host()
            for _ in range(3):
                self.assertEqual(h.rpc("hello"),"hello")
                h.rpc("open")
        self.assertIs(Host.rpc,saved)
        self.assertEqual(out,[[1000,2000,3000]])
        hello21.verify([1000,8000,19000],999,24000)
        for seq in ([1000,1001,1002],[1000,8000,24000],[1000,8000,16000]):
            self.assertRaisesRegex(ValueError,"short interval",hello21.verify,seq,999,24000)
        for seq in ([],[1000,2000],[1000,1000,3000],[999,2000,4100],[998,2000,3000]):
            self.assertRaises(ValueError,hello21.verify,seq,999,4000)
