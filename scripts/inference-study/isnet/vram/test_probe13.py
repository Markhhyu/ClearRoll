from pathlib import Path
import unittest
from unittest.mock import Mock

import capture13 as capture
import probe13 as probe
import test_oracle13 as oracle


class ProbeTests(unittest.TestCase):
    def test_overlay(self):
        host = Path(__file__).resolve().parents[4]/"engine/host"
        source = [(host/x).read_text(encoding="utf8") for x in probe.SOURCES]
        payload = probe.overlay(*source)
        self.assertEqual(set(payload), set(probe.SOURCES))
        full = "".join(payload.values())
        for i in set(range(1,22))-{16,19}:
            self.assertEqual(full.count(f"d13::mark({i});"), 1)
        for bad in [list(payload.values()), [source[0]*2,*source[1:]],
                    [*source[:2],source[2].replace("api_->Run(", "drift(")]]:
            with self.assertRaises(ValueError):
                probe.overlay(*bad)

    def test_timeline(self):
        t = [i*1000000 for i in range(23)]
        line = b"dir13 "+b" ".join(str(n).encode() for n in t)
        self.assertEqual(probe.parse(line, True), t)
        self.assertEqual(probe.split(t,[16,3,3])["createSession"], 1)
        for log, enabled in ((line, False),(line+b"\n"+line, True),(b"", True),
                             (line+b" 0",True),(b"dir13 invalid",True)):
            with self.assertRaises(ValueError):
                probe.parse(log, enabled)
        for i in (14,18,21):
            bad = t.copy()
            bad[i] = t[i-1]
            with self.assertRaises(ValueError):
                probe.split(bad,[16,3,3])
        t[-1] += 50000
        probe.split(t,[16,3,3])
        t[-1] += 1
        with self.assertRaises(ValueError):
            probe.split(t,[16,3,3])

    def test_failed_interim(self):
        log = []
        def run(seq, read, clk):
            capture.poll(log, 1, seq, 0, 4507, lambda:None, lambda:False, read, clk)
        run(1, lambda:4507, lambda:10)
        with self.assertRaisesRegex(RuntimeError, "interim-free"):
            run(2, lambda:4506, lambda:20)
        self.assertEqual(log[-1], [1,2,20,4506,"interim-free"])
        self.assertEqual(oracle.interim(log,4507,stop="interim-free",launches=0,done=0,
                                      retry=False,complete=True,drained=True), "stopped")
        first, second = OSError(), ValueError()
        with self.assertRaises(OSError) as ctx:
            run(3, Mock(side_effect=first), Mock(side_effect=second))
        self.assertIs(ctx.exception, first)
        self.assertEqual(first.secondary, (second,))
        self.assertEqual(log[-1], [1,3,None,None,"query"])


if __name__ == "__main__":
    unittest.main()
