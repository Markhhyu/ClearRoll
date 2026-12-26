"""No process or fixture access required for receipt checks."""

import json
import unittest

from replay import expected, verify


def stream(records):
    return ("\n".join(json.dumps(record) for record in records) + "\n").encode()


class Protocol(unittest.TestCase):
    def test_roster(self):
        for arm, count in zip("MDR", (22, 23, 23), strict=True):
            for phase, n in (("first", count), ("second", 3)):
                good = expected(arm, phase)
                end = {"complete": arm, "phase": phase, "pid": 801}
                lines = [*good, end]
                self.assertEqual(len(good), n)
                self.assertEqual(len({r["case"] for r in good}), n)
                self.assertEqual(verify(stream(lines), arm, phase), (end, good))
                for index, record in enumerate(lines):
                    for bad in (
                        lines[:index] + lines[index + 1 :],
                        lines[:index] + [record] + lines[index:],
                    ):
                        with self.subTest(arm=arm, phase=phase, k=index), self.assertRaises(ValueError):
                            verify(stream(bad), arm, phase)
                for bad in (
                    [lines[1], lines[0], *lines[2:]],
                    [*good, dict(end, pid=True)],
                    [*good, dict(end, complete="X")],
                ):
                    with self.assertRaises(ValueError):
                        verify(stream(bad), arm, phase)
                for field, value in (
                    ("end", float(good[0]["end"])),
                    ("saves", "bad"),
                    ("case", "new"),
                    ("lease_released", 1),
                    ("extra", 0),
                ):
                    with self.assertRaises(ValueError):
                        verify(stream([dict(good[0], **{field: value}), *lines[1:]]), arm, phase)
                with self.assertRaises(ValueError):
                    verify(stream(lines).replace(b'"case":', b'"case":"shadow","case":', 1), arm, phase)

    def test_cross_arm(self):
        for a in "MDR":
            for other in "MDR":
                if a == other:
                    continue
                with self.assertRaises(ValueError):
                    verify(
                        stream([*expected(a, "first"), {"complete": other, "phase": "first", "pid": 45}]),
                        other,
                        "first",
                    )


if __name__ == "__main__":
    unittest.main()
