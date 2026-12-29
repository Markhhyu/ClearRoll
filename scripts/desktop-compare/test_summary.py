import unittest
from summarize import planned, reduce_report


def batch():
    rows = []
    for mode, block, arm in planned():
        x = [7.] * 45 + [16., 20., 60.]
        rows.append(dict(mode=mode, block=block, arm=arm, hz=120, endpoint="fence", warm=[0]*4,
                         timing=x, p50=7., p95=16., peak=60., stalls=1, first=520., total=1500.,
                         checks=[dict(step=n, maximum=1, above_one=0) for n in (0, 1, 4, 52)],
                         usage=dict(processes=1, private_mib=100, rss_mib=200)))
    return dict(pilot=None, rows=rows, loads=[None]*18)


class Checks(unittest.TestCase):
    def test_positive(self):
        result = reduce_report(batch())
        self.assertEqual((result["steps"], result["checked"]), (2016, 168))
        self.assertEqual(result["pairs"]["resident-Q"]["delta"], 0)

    def test_negative(self):
        for error in ("pilot", "short", "bad_rank", "swapped", "odd", "wrong", "nonfinite"):
            with self.subTest(error=error), self.assertRaises(ValueError):
                report = batch()
                rows = report["rows"]
                if error == "pilot":
                    report["pilot"] = "all"
                elif error == "short":
                    rows.pop()
                elif error == "bad_rank":
                    rows[0]["p95"] = 20.
                elif error == "swapped":
                    rows[:2] = rows[1::-1]
                elif error == "odd":
                    rows[1]["checks"].pop(1)
                elif error == "wrong":
                    rows[3]["checks"][1]["maximum"] = 2
                else:
                    rows[-1]["timing"][12] = float("nan")
                reduce_report(report)


if __name__ == "__main__":
    unittest.main()
