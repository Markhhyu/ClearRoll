"""Independent of any local host or GPU, suitable for the CPU-only CI job."""
from copy import deepcopy
import unittest

import quality10 as q
import replay10 as r


class Campaign(unittest.TestCase):
    def test_modes_and_thresholds(self):
        self.assertEqual(r.baseline(), 2008)
        self.assertEqual(r.settings("default12", 2008)[1:], (4608, 4096))
        self.assertEqual(r.settings("sync24", 2008)[1:], (4507, 4507))
        self.assertEqual(r.settings("default24", 2800.1)[1:], (4593, 4593))
        self.assertEqual(r.MODES["slowBudget"], "budget")

    def test_unrounded_tails_and_signs(self):
        rows = [dict(peak=2000-int(tag=="C"), heapPeak=1900-int(tag=="C"),
                     shared=0, free=2400+int(tag=="C"), released=50, closed=20,
                     elapsedSec=22, rpcMs={"export_frame": 105 if tag=="C" else 100})
                for tag in r.PLAIN]
        result = r.benefit(rows)
        self.assertTrue(result["benefit"])
        self.assertEqual([p["order"] for p in result["pairs"]], ["DC","CD"]*2)
        for i, tag in enumerate(r.PLAIN):
            if tag == "C":
                changed = deepcopy(rows)
                changed[i]["rpcMs"]["export_frame"] += .0000001
                self.assertFalse(r.benefit(changed)["benefit"])
                for key in ("heapPeak","peak","free"):
                    changed = deepcopy(rows)
                    changed[i][key] = rows[0][key]
                    self.assertFalse(r.benefit(changed)["benefit"])

    def test_quadrants(self):
        record = dict(count=36000000, maximum=3e-5, outliers=360,
                      finite=True, linear=True, uncached=True, sameRecipe=True,
                      isolated=True, orientation=True, icc=True)
        sections = {name:[9000000, 3e-5, 90] for name in q.REGIONS}
        q.precision(record, sections)
        sections["edge"][2] += 1
        sections["texture"][2] -= 1
        with self.assertRaises(ValueError):
            q.precision(record, sections)
        for name in q.FILMS:
            a,b,c = [q.recipe(name, stage) for stage in ("preview","tiff16","exr")]
            self.assertEqual(len({r.pop("exposure_compensation_ev") for r in (a,b,c)}), 3)
            self.assertEqual(a, b)
            self.assertEqual(b, c)
            self.assertEqual(a["grain_seed"], 120167)

    def test_recipe_readback(self):
        for key, wrong in (("grain_active", 0), ("glare_amount", True), ("grain_seed", 120167.0)):
            a = q.recipe("edge12", "preview")
            a[key] = wrong
            for exact in (True, False):
                with self.assertRaises(ValueError):
                    q.verify_recipe(a, "edge12", "preview", exact=exact)

    def test_print_estimate_and_recipe_binding(self):
        groups = r.L.read(r.L.HERE / "dir09.json")
        control = groups["probe12"]["entries"][0]
        q.arm(control, "T", "edge12")
        with self.assertRaises(ValueError):
            q.arm(control, "T", "effects12")
        effects = deepcopy(control)
        effects["entry"]["sample"]["trace"][1]["estimate"] = 4*12*4000*3000
        q.arm(effects, "T", "effects12")
        with self.assertRaises(ValueError):
            q.arm(effects, "T", "edge12")
        with self.assertRaises(ValueError):
            r.source.arm(effects, "T", q.DIMS, "probe", 4096)

    def test_no_survivors_or_retry(self):
        import results10
        bundle = r.L.read(r.L.HERE/"dir10.json")
        packet = bundle["sync24-1"]
        self.assertEqual(results10.replay({"sync24-1": packet})["sync24-1"],
                         {"accepted": 0, "reason": "interim-free", "hosts": 2})
        for k, v in (("done", 1), ("hosts", 8), ("clean", False), ("entries", []),
                     ("low", 4507), ("pre", 4540)):
            changed = deepcopy(packet)
            changed["data"][k] = v
            with self.assertRaises(ValueError):
                results10.replay({"sync24-1": changed})
        retry = deepcopy(packet)
        retry["data"]["batch"] = "sync24-2"
        retry["receipt"][:3] = [x + 500*10**9 for x in retry["receipt"][:3]]
        with self.assertRaises(ValueError):
            results10.replay({"sync24-1": packet, "sync24-2": retry})
