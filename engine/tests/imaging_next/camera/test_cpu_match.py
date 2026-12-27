"""Transcript tests only. Native selection is checked separately."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpu_match as m


def transcript():
    for i, text in enumerate(m.HINTS, 1):
        result = "sony_a7r2" if i in (3, 4) else "" if i == 18 else "sony_a7m4"
        yield f"{i}\t{len(text)}\t{text}\t{len(result)}\t{result}\n".encode("ascii")


class MatcherEvidence(unittest.TestCase):
    def test_inventory(self):
        lines = list(transcript())
        self.assertEqual(m.INPUT.count(b"\n"), 21)
        self.assertEqual(m.INPUT.split(b"\n")[11], b"Sony ")
        self.assertIn(b"Sony Sony Alpha 7 IV\n", m.INPUT)
        self.assertEqual(m.INPUT.split(b"\n")[17], b"")
        for end in (b"\n", b"\r\n"):
            d = m.interpret(b"".join(lines).replace(b"\n", end))
            self.assertFalse(d["c1_passed"] or d["allow_c2"])
            self.assertEqual(d["scope"], "cpu_matcher_only")
            self.assertEqual(d["colour_rows"], 20)
            self.assertEqual(d["rejection_rows"], 13)
            self.assertEqual(d["wrong_colour_rows"], [*range(8, 18), 19, 20])
            self.assertEqual(len(d["rows"]), 21)
            self.assertEqual(d["rows"][20]["hint"], d["rows"][1]["hint"])

    def test_identity_and_framing(self):
        a = list(transcript())
        raw = b"".join(a)
        mutations = [
            a[1] + a[0] + b"".join(a[2:]),
            b"".join(a[:-1]),
            raw + a[-1],
            a[0] + a[0] + b"".join(a[2:]),
            raw[:-1],
            raw.replace(b"\n", b"\r\n", 1),
            raw.replace(b"Sony \t", b"Sony\t"),
            raw.replace(b"Other", b"Sony "),
            raw.replace(b"r2", b"m4", 1),
            raw.replace(b"m4", b"r2", 1),
            raw.replace(b"\t9\t", b"\t8\t", 1),
            raw.replace(b"18\t0\t", b"18\t1\t"),
            raw.replace(b"\n", b"\xff\n", 1),
        ]
        for idx, bad in enumerate(mutations):
            with self.subTest(index=idx), self.assertRaises(ValueError):
                m.interpret(bad)
