import unittest

import ladder as L
from replay_host_cont1 import entry, replay


class HostReplay(unittest.TestCase):
    def test_registration_and_protection(self):
        data = L.read(L.HERE/"host_cont1.json")
        result = replay(data)
        self.assertEqual(result["C1-ready4"]["accepted"], 0)
        self.assertEqual(result["C1-ready4b"]["accepted"], 2)
        self.assertGreater(result["C1-ready4"]["loopLowerMs"], result["C1-reg"]["loop"])
        group = data["C1-ready4b"]
        for bad in (None, [], [[270, 319]], [True, False], [[270, 319], [257, 258]],
                    [[270, True], [257, 304]], [[270, 319], [257, 516]], [[1, 3], [257, 304]]):
            with self.assertRaises(ValueError):
                entry(dict(group, coverage=bad), group["batch"], "DD", (2400, 1668), 4096)

    def test_attribution_is_separate_from_complete_capture(self):
        for key in ("C1-dt12b", "C1-dt24"):
            bundle = L.read(L.HERE/"host_cont1.json")
            t = bundle[key]["entries"][1]
            point = next(p for p in t["nodes"]["req"] if p[0] == 2)
            point[4] -= 1
            with self.assertRaisesRegex(ValueError, "attribution"):
                replay(bundle)
