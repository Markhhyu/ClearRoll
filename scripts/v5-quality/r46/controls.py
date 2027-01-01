"""Preflight uses the four CPU controls and invented pixel values. No GPU."""
import copy
import json
from pathlib import Path
import sys
import unittest

import study as s


def fixture(ctl):
    rows = []
    for i, key in enumerate(s.BATCH):
        row = ctl["refs"][key]
        record = dict(paper=row["paper"], cc=row["cc"], gpu="fixture", api="fixture",
                      nodes=list(s.NODES) if i < 10 else [])
        if i < 10:
            record.update(bind=dict(row["bind"]))
        for stage in s.STAGES if i < 10 else ("encoded", "rgba"):
            v = 0 if stage == "negative" else s.ARMS.index(key) + 1
            record[stage] = [[v]*3 for _ in s.PADS]
        rows.append(record)
    return dict(ctl, frames=rows)


class Admission(unittest.TestCase):
    def rejected(self, mutate):
        data = copy.deepcopy(self.good)
        s.verify(data)
        mutate(data["frames"])
        with self.assertRaises(ValueError):
            s.verify(data)

    def test_bad_identity(self):
        for key in ("paper", "cc"):
            with self.subTest(key=key):
                self.rejected(lambda r: r[0].update({key: r[2][key]}))
        for name, source in (("ixs", 3), ("ep", 3), ("y", 1), ("scan_chd", 1)):
            with self.subTest(name=name):
                self.rejected(lambda r: r[0]["bind"].update({name: r[source]["bind"][name]}))

    def test_relabel_all(self):
        def swap(rows):
            for i in range(10):
                # Change *both* occurrences and returns, keep the claimed paper and CC.
                opposite = s.ARMS[3-s.ARMS.index(s.BATCH[i])]
                rows[i]["bind"] = dict(self.good["refs"][opposite]["bind"])
        self.rejected(swap)

    def test_path(self):
        self.rejected(lambda r: r[0]["nodes"].__setitem__(0, "spk_minilab_image"))
        self.rejected(lambda r: r[0]["nodes"].insert(2, "spk_negative_hue"))

    def test_drift(self):
        for index, stage, v in [(1, "negative", -0.0), (3, "negative", 1),
                                (4, "cmy", 88), (7, "xyz", -1), (6, "linear", 42),
                                (9, "encoded", 2), (10, "rgba", 9), (11, "encoded", 7),
                                (3, "cmy", float("nan")), (2, "linear", float("inf"))]:
            with self.subTest(stage=stage, index=index):
                self.rejected(lambda r: r[index][stage][0].__setitem__(0, v))

    def test_slots(self):
        self.rejected(lambda r: r.pop())
        self.rejected(lambda r: r.append(r[0]))
        self.rejected(lambda r: r.__setitem__(1, r[2]))

    def test_cpu(self):
        from cpu_sensor import percent
        self.assertEqual(percent((100, 200), (115, 220)), 25)
        for end in ((99, 210), (110, 200), (110, 190), (121, 220)):
            with self.assertRaises(OSError):
                percent((100, 200), end)

    def test_cutoff(self):
        for a, b, expected in [(258, 259, "filter"), (-300, -258, "paper"),
                               (258, -258, "reverse"), (-258, 258, "reverse"),
                               (-257, 260, "weak"), (257, 258, "weak"), (0, 1, "weak")]:
            self.assertEqual(s.verdict(a, b), expected)
        self.assertEqual(s.differences([[x]*3 for x in (5, 4, 7, 10)]),
                         [[x]*3 for x in (-1, 6, 2, 3, 5, 4)])


if __name__ == "__main__":
    control = json.loads(Path(sys.argv.pop(1)).read_bytes())
    Admission.good = fixture(control)
    unittest.main()
