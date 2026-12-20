"""Device identity matching is entirely offline here."""
import unittest
import identity


class Device(unittest.TestCase):
    def test_unique_dedicated(self):
        valid = (2, 111, True, 13)
        self.assertEqual(identity.adapter({"example": [valid]}, "example"), 13)
        for choices in ([], [valid, valid], [(2, 111, False, 13)],
                        [(4, 111, True, 13)], [(2, 0x1414, True, 13)], [(2, 111, True, 0)]):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                identity.adapter({"example": choices}, "example")

    def test_all_samples_must_match(self):
        valid = {"memOk": True, "luidMatch": True, "memBudget": 4000}
        identity.confirm([{}, valid])
        for samples in ([], [{}], [valid, dict(valid, memOk=False)],
                        [dict(valid, memBudget=0)], [dict(valid, luidMatch=False)]):
            with self.subTest(samples=samples), self.assertRaises(ValueError):
                identity.confirm(samples)


if __name__ == "__main__":
    unittest.main()
