import struct
import unittest
from copy import deepcopy

import component11 as vk
import ladder as L
import results11


class ReplayTest(unittest.TestCase):
    def test_wire(self):
        for mode in ("full", "stream"):
            head = vk.old.layout(mode, 167)[0]
            out = bytes(vk.P)
            self.assertIsNone(vk.compare(head+out, out, mode, 167))
            signed = struct.pack("<f", -0.) + out[4:]
            self.assertEqual(vk.compare(head+out, signed, mode, 167)["mismatchedWords"], 1)
            for invalid in (out[4:], out+b"0", struct.pack("<f", float("inf"))+out[4:]):
                with self.assertRaises(ValueError):
                    vk.compare(head+out, invalid, mode, 167)

    def test_stage_separation(self):
        data = L.read(L.HERE/"dir11.json")
        reports = results11.campaign(data)
        # Seal the two counts cited in this report only. Registration can
        # still contain further invalid polls after the first good point.
        startup = data["sync24-1"]["registered"]
        self.assertEqual([sum(row["before"][key] for row in startup)
                          for key in ("no-instance", "no-positive-local")], [6, 4])
        for key, packet in data.items():
            g = packet["data"]
            if g["state"] == "passed":
                self.assertEqual(reports[key]["accepted"], len(g["entries"]))
            else:
                self.assertEqual(reports[key]["accepted"], 0)
                self.assertNotIn("pairs", reports[key])

    def test_seal(self):
        data = L.read(L.HERE/"dir11.json")
        with self.assertRaises(ValueError):
            results11.campaign(dict(list(data.items())[:-1]))
        for key, changes in (
            ("sync24-1", {"matched": False}),
            ("sync24-1", {"firstMs": 1001}),
            ("budget24-1", {"quarantine": True}),
            ("budget24-1", {"secondary": ["OSError"]}),
        ):
            one = deepcopy(data[key])
            record = one["registered"][0] if "registered" in one else one["fault"]
            record.update(changes)
            with self.assertRaises(ValueError):
                results11.evidence(one, key.split("-")[0])
        for key, value in (("pre", 4643), ("reason", "load"), ("done", 1)):
            one = deepcopy(data["vkSym-1"]["data"])
            one[key] = value
            with self.assertRaises(ValueError):
                results11.rejected(one, "vkSym", 2008, 4)

    def test_failed_screen_is_not_a_reusable_window(self):
        data = L.read(L.HERE/"dir11.json")
        for mutate in ("dense", "site", "clock", "startup"):
            bad = deepcopy(data)
            last = bad["budget12-2"]
            if mutate == "dense":
                last["data"]["dense"] = data["budget12-1"]["data"]["dense"]
            elif mutate == "site":
                last["failureSite"][-3][1] += 1
            elif mutate == "clock":
                last["receipt"][0] = data["budget12-1"]["receipt"][2]
            else:
                last["data"]["hosts"] = 1
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                results11.campaign(bad)

    def test_counterexamples(self):
        data = L.read(L.HERE/"dir11.json")
        key = "default12-1"
        for fault in ("exit", "hidden", "load", "first", "relabel", "early"):
            one = deepcopy(data[key])
            g = one["data"]
            if fault == "exit":
                one["receipt"][3] = 0
            elif fault == "hidden":
                g["entries"] = []
            elif fault == "load":
                g["checks"][-1][-1] = 39.9999
            elif fault == "first":
                g["checks"][0][-1] = 40
            elif fault == "relabel":
                g["batch"] = "sync12-1"
            else:
                one["receipt"][2] = one["receipt"][1] + 1
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                results11.replay({key: one})
