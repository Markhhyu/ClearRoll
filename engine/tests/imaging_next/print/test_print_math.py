"""Constructed counterexamples only. No original outputs, session or GPU required."""

import copy
import tempfile
import unittest
from pathlib import Path

import numpy as np

import print_math as pm
import print_measures as mm

ck = pm.ck
LAYERS = "AZECCCCCQEECAA"
WARM = ["000", "001", "001", "110", "101", "100", "100", "100", "110", "010", "001", "110", "010", "001"]


def simulated(i, warm, surface="proof"):
    arm = LAYERS[i - 1]
    state = WARM[i - 1] if warm else ("110" if arm in "CQ" else "000")
    active, uploaded, cached = [c == "1" for c in state]
    nodes = set()
    if not warm or i == 1:
        nodes.update(ck.FILM)
    if not cached:
        nodes.update(ck.SCAN)
        nodes.update(ck.OPTICAL if active else ck.TABLE)
    return {
        "i": i,
        "warm": warm,
        "file": f"{surface}_{'warm' if warm else 'cold'}{i:02d}.bin",
        "digest": "a" * 64,
        "active": active,
        "uploaded": uploaded,
        "cached": cached,
        "width": 320 if active else 0,
        "height": 240 if active else 0,
        "bytes": 307200 if active else 0,
        "nodes": sorted(nodes),
    }


def stage_frames():
    """A simple warm series for checking the old replay before historical magnitudes."""
    masks = mm.regions()
    blank = np.full((144, 192, 3), 128, dtype="u1")
    left, right = blank.copy(), blank.copy()
    left[masks["L_core"]] = 30
    right[masks["R_core"]] = 60
    frames = {i: {"C": left, "Q": right}.get(arm, blank).copy() for i, arm in enumerate(LAYERS, 1)}
    frames[6].fill(20)
    frames[7].fill(40)
    return frames


class FileChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_flat_listing_and_resealed_manifest(self):
        for file in pm.SEAL:
            (self.root / file).touch()
        for s in ("preview", "proof", "tiff16"):
            for i in range(1, 15):
                for warm in (True, False):
                    (self.root / simulated(i, warm, s)["file"]).touch()
        pm.listing(self.root)
        path = self.root / "proof_cold01.bin"
        path.unlink()
        with self.assertRaisesRegex(ValueError, "listing"):
            pm.listing(self.root)
        path.touch()
        (self.root / "records.json").write_bytes(b" " * 48660)
        with self.assertRaisesRegex(ValueError, "records.json digest"):
            pm.analyze(self.root)
        (self.root / "proof_extra.bin").touch()
        with self.assertRaisesRegex(ValueError, "listing"):
            pm.listing(self.root)

    def test_alpha_size_hash_and_endianness(self):
        for surface in ("preview", "proof", "tiff16"):
            dtype = "u1" if surface == "proof" else "<u2"
            rgba = np.full((144, 192, 3 if surface == "tiff16" else 4), np.iinfo(dtype).max, dtype=dtype)
            rgba[0, 0, :3] = [1, 50, 102]
            path = self.root / simulated(1, True, surface)["file"]
            raw = rgba.tobytes()
            path.write_bytes(raw)

            def read(data, surface=surface):
                return pm.frame(self.root, surface, 1, True, ck.old.digest(data))

            with self.subTest(surface=surface):
                np.testing.assert_array_equal(read(raw), rgba[:, :, :3])
                if surface != "proof":
                    path.write_bytes(rgba.byteswap().tobytes())
                    with self.assertRaisesRegex(ValueError, "digest"):
                        read(raw)
                if surface != "tiff16":
                    rgba[-1, -1, 3] -= 1
                    path.write_bytes(rgba.tobytes())
                    with self.assertRaisesRegex(ValueError, "alpha"):
                        read(rgba.tobytes())
                path.write_bytes(raw[:-1])
                with self.assertRaisesRegex(ValueError, "length"):
                    read(raw)

    def test_cold_last_code_after_resigning(self):
        rows = []
        rgb = np.full((144, 192, 4), 255, dtype="u1")
        for i in range(1, 15):
            for warm in (True, False):
                row = simulated(i, warm)
                rgb[..., 1] = i
                data = rgb.tobytes()
                row["digest"] = ck.old.digest(data)
                (self.root / row["file"]).write_bytes(data)
                rows.append(row)
        _, counts = pm.surface_frames(self.root, "proof", rows)
        self.assertEqual(counts["warm"], {"optical": 6, "cached": 5, "table": 3})
        for indexes in ((1, 0), (1, 3), (0, 4)):
            swapped = rows.copy()
            a, b = indexes
            swapped[a], swapped[b] = rows[b], rows[a]
            with self.subTest(indexes=indexes), self.assertRaisesRegex(ValueError, "trajectory"):
                pm.surface_frames(self.root, "proof", swapped)
        with self.assertRaisesRegex(ValueError, "28 records"):
            pm.surface_frames(self.root, "proof", rows[:-1])
        rgb[-1, -1, 2] -= 1
        data = rgb.tobytes()
        rows[-1]["digest"] = ck.old.digest(data)
        (self.root / rows[-1]["file"]).write_bytes(data)
        with self.assertRaisesRegex(ValueError, "cold mismatch"):
            pm.surface_frames(self.root, "proof", rows)


class BaselineChecks(unittest.TestCase):
    def test_grid_support_and_one_bit(self):
        grids = []
        for arm in "CQ":
            ev, mask = ck.reference_grid(arm)
            grids.append(ev.tobytes() + mask.tobytes())
        c, q = grids
        self.assertGreater(pm.grids(c, q)["C"]["margin"], 0.01)
        floating = bytearray(c)
        floating[0] ^= 1
        coverage = bytearray(q)
        coverage[-1] ^= 1
        for pair in ((q, c), (c, c), (floating, q), (c, coverage)):
            with self.assertRaisesRegex(ValueError, "CPU brush"):
                pm.grids(*pair)

    def test_cached_path_trajectory(self):
        for i in range(1, 15):
            for warm in (True, False):
                row = simulated(i, warm)
                pm.check_row(row, "proof", i, warm)
                mutations = {
                    "i": True,
                    "warm": int(warm),
                    "file": row["file"].replace("proof", "preview"),
                    "nodes": sorted(row["nodes"] + ["printing.minilab"]),
                    "active": not row["active"],
                    "uploaded": not row["uploaded"],
                    "cached": not row["cached"],
                    "width": 192,
                    "height": 144,
                    "bytes": True,
                }
                for k, v in mutations.items():
                    with self.subTest(i=i, warm=warm, key=k), self.assertRaises(ValueError):
                        pm.check_row(dict(row, **{k: v}), "proof", i, warm)
        for nodes in (sorted(ck.SCAN | ck.TABLE), sorted(ck.SCAN), []):
            with self.assertRaisesRegex(ValueError, "trajectory"):
                pm.check_row(dict(simulated(4, True), nodes=nodes), "proof", 4, True)

    def test_restore_direction_and_prior_magnitudes(self):
        frames = stage_frames()
        ck.warm_controls(frames)
        with self.assertRaisesRegex(ValueError, "old C/Q contrast"):
            pm.target_controls(frames, "proof")
        for i in (2, 3, 5, 8, 10, 11, 12, 13, 14):
            altered = copy.deepcopy(frames)
            altered[i][-1, -1, 2] ^= 1
            with self.subTest(step=i), self.assertRaises(ValueError):
                pm.target_controls(altered, "proof")
        for i, j in ((4, 6), (6, 7), (4, 7)):
            with self.assertRaisesRegex(ValueError, "geometry"):
                ck.warm_controls({**frames, j: frames[i]})
        with self.assertRaisesRegex(ValueError, "burn direction"):
            ck.response(frames[9], frames[4])
        off = frames[4].copy()
        off[42:50, 65:72] = 0
        with self.assertRaisesRegex(ValueError, "brush centre"):
            ck.response(off, frames[9])


class MathChecks(unittest.TestCase):
    def test_nearest_rank_uses_zeros(self):
        for n, p95 in ((0, 0), (1, 0), (2, 33)):
            self.assertEqual(mm.absolute(np.array([-33] * n + [0] * (20 - n)))["p95"], p95)

    def test_extrema_ties_and_signs(self):
        a = np.zeros((3, 4, 3), dtype="<u2")
        b = a.copy()
        mask = np.ones((3, 4), dtype=bool)
        mask[0, 0] = False
        a[0, 0] = 65535
        a[1, 1, 0] = 1
        b[1, 1, 1:] = 65535
        a[2, 0, 2] = 65535
        result = mm.summarize(a, b, mask)
        self.assertEqual(
            result["first"], {"x": 1, "y": 1, "channel": "R", "delta": 1, "left": 1, "right": 0}
        )
        self.assertEqual(
            result["worst"], {"x": 1, "y": 1, "channel": "G", "delta": -65535, "left": 0, "right": 65535}
        )
        self.assertEqual((result["ties"], result["changed"], result["changed_components"]), (3, 2, 4))
        blue = result["rgb"]["B"]
        self.assertEqual(blue["counts"], [1, 9, 1])
        self.assertEqual(blue["signed_mean"], 0)
        self.assertEqual(blue["mae"], 131070 / 11)
        self.assertEqual(result["rgb"]["G"]["p95"], 65535)
        self.assertEqual(mm.summarize(b, a, mask)["worst"]["delta"], 65535)
        unchanged = mm.summarize(b, b, mask)
        self.assertEqual((unchanged["first"], unchanged["worst"], unchanged["ties"]), (None, None, 0))

    def test_partition(self):
        masks = mm.regions()
        for side in "LR":
            core, ring = masks[side + "_core"], masks[side + "_ring"]
            self.assertFalse(np.any(core & ring))
            np.testing.assert_array_equal(core | ring, masks[side])
            self.assertEqual(core.sum(), 35)
        self.assertEqual(masks["F"].sum(), 20706)
        self.assertTrue((masks["L"].astype(int) + masks["R"] + masks["F"] == 1).all())

    def test_common_drift_and_opposition(self):
        a = np.zeros((144, 192, 3), dtype="<u2")
        masks = mm.regions()
        a[42, 46, 1] = 65535
        self.assertTrue(masks["L_core"][42, 46])
        c, q = a.copy(), a.copy()
        q[42, 46, 1] = 0  # A=C=65535, O=0. A signed int32 product would overflow.
        result = mm.observe(a, c, q)
        local = result["cancellation"]["C"]["L"]
        self.assertEqual((local["complete"]["rgb"], local["opposing"]["components"]), ([0, 1, 0], 1))
        self.assertEqual(result["cancellation"]["Q"]["all"]["opposing"]["components"], 0)
        self.assertEqual(result["common_far"]["status"], "none")
        c[42, 46, 1] -= 1
        c[0, 0, 0] = 1
        with self.assertRaisesRegex(ValueError, "far field"):
            mm.observe(a, c, q)
        q[0, 0, 0] = 1
        partial = mm.observe(a, c, q)
        self.assertEqual(partial["common_far"], {"changed": 1, "pixels": 20706, "status": "partial"})
        self.assertEqual(partial["cancellation"]["C"]["L_core"]["complete"]["components"], 0)
        self.assertEqual(partial["cancellation"]["C"]["L_core"]["opposing"]["components"], 1)
        c[masks["F"]] = q[masks["F"]] = [0, 0, 4]
        entire = mm.observe(a, c, q)
        self.assertEqual(entire["common_far"]["status"], "all")
        self.assertEqual(entire["observations"]["OA"]["F"]["rgb"]["B"]["signed_mean"], 4)
        self.assertEqual(entire["observations"]["CQ"]["F"]["changed"], 0)


if __name__ == "__main__":
    unittest.main()
