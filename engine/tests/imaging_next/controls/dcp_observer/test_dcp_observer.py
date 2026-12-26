"""Synthetic acceptance tests. No file or GPU input."""

import unittest
from copy import deepcopy

from extras import KERNELS, OBSERVATIONS, check_extra, extend, words


def make_record(gpu, i=0):
    matrix = [1.0, 0.125, 0.25, -0.5, 1.25, 0.5, 0.0, 0.25, 1.5]
    if not gpu:
        matrix = [v for offset in (0, 3, 6) for v in matrix[offset : offset + 3] + [0.0]]
    wb = [1.0] * 4
    params = ([0.0] * 4 + [1.0 / 65535] * 4 + matrix + [1.0] + [65535.0] * 4) if gpu else []
    return {
        "i": i,
        "source_revision": i,
        "bayer": gpu,
        "rcd": int(gpu),
        "malvar": 0,
        "cpu": int(not gpu),
        "algorithm": "" if gpu else "ahd",
        "interpolations": int(not gpu),
        "warnings": 0,
        "cpu_upload": not gpu,
        "ahd_tiles": int(not gpu),
        "kernels": list(KERNELS) if gpu else [],
        "flip": 0 if gpu else -1,
        "cfa_packed": 0x02010100 if gpu else 0,
        "wb": wb,
        "matrix": matrix,
        "wb_u32": words(wb),
        "matrix_u32": words(matrix),
        "bayer_parameters": params,
        "params_u32": words(params),
    }


class ExtraTest(unittest.TestCase):
    def test_all_controls(self):
        refs = {}
        for arm, modes in OBSERVATIONS.items():
            extend(refs, arm, [make_record(mode, i) for i, mode in enumerate(modes)])
        self.assertEqual(set(refs), {"cpu", "gpu"})
        self.assertNotEqual(refs["gpu"], refs["cpu"])

    def test_missing_and_malformed(self):
        for gpu, arm in [(True, "G0"), (False, "C0")]:
            r = make_record(gpu)
            for k in r:
                with self.subTest(gpu=gpu, key=k), self.assertRaises(ValueError):
                    check_extra({key: v for key, v in r.items() if key != k}, arm, 0)
            bad = {
                "i": False,
                "warnings": 32768,
                "malvar": 1,
                "bayer": int(gpu),
                "cpu_upload": gpu,
                "algorithm": "fallback_ahd",
                "ahd_tiles": int(gpu),
                "interpolations": int(gpu),
                "kernel_order": list(reversed(KERNELS)),
                "flip": 5,
                "cfa_packed": 0x02030100,
                "kernels": ["spk_bayer_demosaic"],
                "rcd": True,
            }
            for k, v in bad.items():
                with self.subTest(k=k, gpu=gpu), self.assertRaises(ValueError):
                    check_extra(dict(r, **{"kernels" if k == "kernel_order" else k: v}), arm, 0)

    def test_words(self):
        for gpu, arm in [(True, "G0"), (False, "C0")]:
            for key, field in (
                ("matrix_u32", "matrix"),
                ("params_u32", "bayer_parameters"),
                ("wb_u32", "wb"),
            ):
                if not gpu and key == "params_u32":
                    continue
                r = make_record(gpu)
                for v in (False, 0x100000000, -1, r[key][0] ^ 1):
                    item = deepcopy(r)
                    item[key][0] = v
                    with self.assertRaises(ValueError):
                        check_extra(item, arm, 0)
                for v in (True, 1e200, float("inf"), float("nan"), -0.0):
                    item = deepcopy(r)
                    item[field][0] = v
                    with self.assertRaises(ValueError):
                        check_extra(item, arm, 0)
        with self.assertRaises(ValueError):
            words([1e45])

    def test_valid_but_different(self):
        for i in (0, 4, 8, 17, 18, 21):
            row = make_record(True)
            row["bayer_parameters"][i] += 0.25
            row["params_u32"] = words(row["bayer_parameters"])
            with self.assertRaises(ValueError):
                check_extra(row, "G0", 0)
        r = make_record(True)
        r["params_u32"] = r["params_u32"][:18]
        r["bayer_parameters"] = r["bayer_parameters"][:18]
        with self.assertRaises(ValueError):
            check_extra(r, "G0", 0)
        refs = {}
        extend(refs, "C0", [make_record(False)])
        modified = make_record(False)
        modified["matrix"][3] = -0.0
        modified["matrix_u32"] = words(modified["matrix"])
        with self.assertRaises(ValueError):
            extend(refs, "Cplus", [modified])
        with self.assertRaises(ValueError):
            extend(refs, "R", [make_record(True)])
        with self.assertRaises(ValueError):
            check_extra(r, "G0", -1)


if __name__ == "__main__":
    unittest.main()
