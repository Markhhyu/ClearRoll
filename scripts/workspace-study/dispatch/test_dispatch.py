"""Synthetic controls for the M-Q6b state and freeze checks."""

import copy
import json
import unittest

import dispatch_read as owner
import dispatch_read_a as peer


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.rows = [owner.profile(v, k) for v in "MR" for k in owner.ORDER]

    def reject(self, rows):
        for f in (owner.classify, peer.inspect):
            with self.subTest(reader=f.__module__), self.assertRaises(ValueError):
                f(rows)

    def test_positive(self):
        a = owner.classify(self.rows)
        self.assertEqual(a, peer.inspect(self.rows))
        self.assertEqual(list(a.values()).count("D"), 8)
        self.assertEqual(list(a.values()).count("H"), 6)

    def test_sequence(self):
        self.reject(self.rows[:-1])
        self.reject(self.rows[::-1])
        self.reject(self.rows + self.rows[:1])
        self.reject(self.rows[:4] + self.rows[3:4] + self.rows[5:])

    def test_each_field(self):
        for i, r in enumerate(self.rows):
            for k in r:
                with self.subTest(ordinal=i, field=k):
                    c = copy.deepcopy(r)
                    c[k] = None
                    self.reject(self.rows[:i] + [c] + self.rows[i + 1 :])

    def test_bool_and_number(self):
        for field, bad in [
            ("chose", 1),
            ("rejected", 0),
            ("unchanged", 1),
            ("before", [2, "-", 0]),
            ("final", [2.0, "-", False]),
        ]:
            c = copy.deepcopy(self.rows)
            c[4][field] = bad
            self.reject(c)

    def test_early_vs_frozen(self):
        for i in (2, 3, 8, 10, 11):
            c = copy.deepcopy(self.rows)
            c[i]["frozen"] = c[i]["late"]
            self.reject(c)

    def test_false_recovery(self):
        for i in (1, 4, 6, 8, 10, 11):
            c = copy.deepcopy(self.rows)
            c[i]["final"] = c[i]["saved"]
            self.reject(c)

    def test_bad_evidence(self):
        with self.assertRaises(ValueError):
            owner.validate({"row": self.rows[0]}, "M", "plain")

    @staticmethod
    def live():
        key = "live"
        row = owner.profile("M", key)
        neg = {
            "filmStock": "kodak_vision3_50d",
            "printStock": "kodak_2383",
            "scanFilm": False,
            "digitalIntermediate": False,
            "autoExposure": False,
            "filmEdge": {"pair": False, "active": False, "format": "135", "edgeText": "EASTMAN 5203"},
        }
        base = {
            "adjustments": {"exposure": 0.125},
            "state": {"processed": {}},
            "params": neg,
            "additional": {"sentinel": [1]},
        }
        src = dict(base, params=dict(neg, digitalIntermediate=True), adjustments={"exposure": 0.75})
        chosen = dict(base, processVersion=2)
        final = dict(chosen, state={"stale": {}})
        applied = dict(final, params=src["params"])
        writes = [
            {"phase": s, "doc": d}
            for s, d in zip(("choose", "apply", "recover"), (chosen, applied, final), strict=True)
        ]
        ops = ["save", "disk"] * 2 + [
            "reopen",
            "load",
            "disk",
            "load",
            "disk",
            "save",
            "disk",
            "disk",
            "save",
            "disk",
            "disk",
            "disk",
            "load",
            "disk",
            "reopen",
            "load",
            "disk",
            "disk",
            "save",
            "disk",
            "reopen",
            "load",
            "disk",
            "load",
            "disk",
            "load",
            "disk",
            "disk",
            "disk",
        ]
        packet = {
            "film_stock": "kodak_vision3_50d",
            "print_stock": "kodak_2383",
            "digital_intermediate": False,
            "overscan_pair": False,
            "overscan_active": False,
            "scan_film": False,
            "auto_exposure": False,
        }

        def event(op, phase, state, sid="s1", gen=1):
            d = {"op": op, "phase": phase, "sid": sid, "state": state}
            if op == "view":
                d.update(blocked=state[1] == "D", generation=gen)
            elif op == "set":
                d.update(di=state[1] == "D", h=False, delta={"digital_intermediate": state[1] == "D"})
            else:
                d.update(params=dict(packet, digital_intermediate=state[1] == "D"))
                if op == "open":
                    d.update(pv=state[0])
                else:
                    d.update(output=["jpeg", "display-p3", "jpeg", "display-p3", "srgb"])
            return d

        before = row["before"]
        during = row["saved"]
        events = [
            event("open", "initial", [1, "-", False]),
            event("view", "initial", [1, "-", False]),
            event("view", "choose", before, gen=2),
            event("set", "apply", during),
            event("view", "apply", during, gen=3),
            event("dispatch", "early", during),
            event("open", "reopen", during, "s2"),
            event("view", "reopen", during, "s2"),
            event("set", "recover", before, "s2"),
            event("view", "recover", before, "s2", 2),
            event("dispatch", "frozen", during),
            event("dispatch", "late", before),
        ]
        # Round-trip through a value representation so no two fields can share a mutable object.
        return json.loads(
            json.dumps(
                {
                    "row": row,
                    "source": src,
                    "origin": src,
                    "target": base,
                    "initial": chosen,
                    "applied": applied,
                    "result": final,
                    "events": events,
                    "saves": writes,
                    "calls": ops,
                    "rpc": len(ops) + 1,
                }
            )
        )

    def test_non_summary_paths(self):
        x = self.live()
        self.assertEqual(owner.validate(x, "M", "live"), x["row"])
        for i in range(11):
            y = self.live()
            ev = y["events"]
            if i == 0:
                ev[0]["pv"] = 2
            if i == 1:
                ev.pop(3)
            if i == 2:
                ev[8], ev[9] = ev[9], ev[8]
            if i == 3:
                ev[9]["generation"] = 1
            if i == 4:
                ev[6]["params"]["digital_intermediate"] = False
            if i == 5:
                ev[5], ev[10] = ev[10], ev[5]
            if i == 6:
                ev[5]["params"]["cross_talk"] = True
            if i == 7:
                ev[2]["state"][0] = 1
            if i == 8:
                ev[6]["sid"] = "s1"
            if i == 9:
                ev[11]["output"][3] = "sRGB"
            if i == 10:
                ev[0]["params"]["print_stock"] = "other"
            with self.subTest(i=i), self.assertRaises(ValueError):
                owner.validate(y, "M", "live")

    def test_coordinated_tampering(self):
        for k in ("exposure", "additional", "source", "choose"):
            x = self.live()
            if k == "source":
                for name in ("source", "origin"):
                    x[name]["adjustments"]["exposure"] = 1
            elif k == "choose":
                x["saves"][0]["doc"]["state"] = {"stale": {}}
            else:
                for d in (x["applied"], x["result"], *(z["doc"] for z in x["saves"][1:])):
                    if k == "exposure":
                        d["adjustments"]["exposure"] = 0.75
                    else:
                        d["additional"]["sentinel"][0] = True
            with self.subTest(k=k), self.assertRaises(ValueError):
                owner.validate(x, "M", "live")
