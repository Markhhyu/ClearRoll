import unittest
from unittest.mock import patch

import adapter13 as mod


class Binding(unittest.TestCase):
    def test_round_up(self):
        for temp, value in (("0", 0), ("55.50", 56), ("84.00", 84), ("84.01", 85),
                            ("85", 85), ("85.9", 86)):
            self.assertEqual(mod.normalize(" 4507, 29, "+temp+"\r\n"), f"4507,29,{value}")
        for data in ("1, 1, 84\n1, 1, 84", "1, 1, NaN", "1, 0, -1", "1, 1, 8e1",
                     "1, 101, 40", "8193, 1, 43", "1, 1, 0.01xx", "1,1,84,2"):
            self.assertRaises(ValueError, mod.normalize, data)

    def test_no_cache(self):
        with patch.object(mod.subprocess, "check_output",
                          side_effect=["4507, 4, 60.01", "4506, 4, 85.01", "abc"]) as run:
            with mod.temperature():
                self.assertEqual(mod.subprocess.check_output(mod.QUERY), "4507,4,61")
                self.assertEqual(mod.subprocess.check_output(mod.QUERY), "4506,4,86")
                self.assertEqual(mod.subprocess.check_output(["other"]), "abc")
            self.assertIs(mod.subprocess.check_output, run)
            self.assertEqual(run.call_count, 3)

    def test_join(self):
        d = [(7, True, True), (9, True, True)]
        vk = [(7, True, True, True, True, True)]
        self.assertEqual(mod.identify(d, vk, [7], 1), 7)
        for args in ((d, vk, [7.0], 1), ([(7,1,True)], vk, [7], 1),
                     (d, vk, [9], 1), (d, vk, [7,9], 1), (d, vk*2, [7], 1),
                     (d, vk, [7], 7), (d[::-1], vk, [7], 1), (d+d, vk, [7], 1),
                     ([(7, False, True)], vk, [7], 1), ([(7, True, False)], vk, [7], 1)):
            self.assertRaises(ValueError, mod.identify, *args)
        for i in range(1, 6):
            bad = list(vk[0])
            bad[i] = False
            self.assertRaises(ValueError, mod.identify, d, [bad], [7], 1)
