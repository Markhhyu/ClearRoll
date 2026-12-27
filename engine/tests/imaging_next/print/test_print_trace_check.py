"""Synthetic, in-memory P1 binding tests. No host, fixtures, or device traces."""

import json
import struct
import unittest

import numpy as np

from print_trace_check import analyze


def _raw(data):
    return np.asarray(data, dtype="<f4").tobytes()


def _word(raw, index=0, word=0x80000000):
    result = bytearray(raw)
    struct.pack_into("<I", result, index * 4, word)
    return bytes(result)


def _flip(raw, index=0):
    result = bytearray(raw)
    result[index * 4] ^= 1
    return bytes(result)


def _fixture():
    n = 76800
    yy, xx = np.ogrid[:240, :320]
    uv = ((xx + 0.5) / 320, (yy + 0.5) / 240)
    # Simple disks as stand-ins for externally authenticated brush maps.
    maps = {
        name: np.where(np.hypot(uv[0] - x, uv[1] - 0.29) < 0.06, 1.5, 0).astype("<f4")
        for name, x in (("C", 0.24), ("Q", 0.76))
    }
    grids = {name: _raw(plane) for name, plane in maps.items()}
    neg = (np.arange(n * 3, dtype="<f4").reshape(240, 320, 3) % 127) / 256
    exposure = neg - np.float32(0.25)
    unit = _raw([1, 1, 1, 0, 0, 0])
    spectral = "spk_spectral_epilogue"
    scan = [spectral, "spk_matmul3"]
    common = {
        "negative": _raw(neg),
        "scan_chd": _raw(np.arange(243) / 243),
        "scan_base": bytes(81 * 4),
        "scan_ixs": _raw(np.arange(243) / 1000),
        "matrix": _raw([1.2, -0.1, 0.1, 0.2, 1.1, 0.1, -0.2, 0.1, 1.4]),
        "scan_ep": unit,
        "scan_meta": [n, 81, 1],
    }
    paper = np.repeat([-1, 0, 1, 2], 3)
    optical = {
        "k": 4,
        "chd": _raw(np.arange(243) / 257),
        "base": bytes(81 * 4),
        "ixs": _raw(np.arange(243) / 1024),
        "curve_x": _raw(paper),
        "curve_y": _raw(paper + 1.25),
        "curve_inv": _raw([1] * 9),
    }
    ep = _raw([3, 2, 4, 0, 0, 0])
    gain = _raw([1, 1, 1])
    params = struct.pack(
        "<16f4I", 320, 240, 320, 240, 0, 240, 0.4, 0.45, 0.6, 0.6, 1, 0, 0.75, 0, 0, 0, n, 0, 0, 0
    )
    traces = {}
    for arm in ("TA", "TB", "TC", "TQ", "TS", "TF"):
        row = common.copy()
        cmy = exposure + np.float32(1.25)
        if arm == "TA":
            row.update(ops=["spk_minilab_image_linear", *scan], table_meta=[n, 81, 561, 65], table_ep=unit)
            cmy -= np.float32(0.125)
        elif arm == "TF":
            row.update(
                optical, ops=["spk_print_expose_develop", *scan], fused_ep=ep + gain, fused_meta=[n, 81, 4]
            )
            cmy[8, 5, 1] += np.float32(0.0625)
        else:
            ops = [spectral, "spk_print_exposure"]
            out = exposure.copy()
            if arm != "TS":
                ops.append("spk_optical_dodge_burn")
                key = "Q" if arm == "TQ" else "C"
                ev = np.zeros_like(maps[key]) if arm == "TB" else maps[key]
                row.update(
                    params=params, original_map=grids[key], effective_map=_raw(ev), readback_map=_raw(ev)
                )
                # Inverse T0, bilinear in grid cell centres, log10 exposure.
                tx = ((uv[0] - 0.1) / 0.6 * 320 - 0.5).clip(0, 319)
                ty = ((uv[1] - 0.15) / 0.6 * 240 - 0.5).clip(0, 239)
                ix, iy = np.floor(tx).astype(int), np.floor(ty).astype(int)
                dx, dy = tx - ix, ty - iy
                offset = np.zeros((240, 320))
                for i, wx in enumerate((1 - dx, dx)):
                    for j, wy in enumerate((1 - dy, dy)):
                        offset += ev[(iy + j).clip(0, 239), (ix + i).clip(0, 319)] * wx * wy
                out += (offset * np.log10(2)).astype("<f4")[..., None]
                cmy = out + np.float32(1.25)
            row.update(
                optical,
                ops=[*ops, "spk_curves", *scan],
                spectral_meta=[n, 81, 0],
                exposure_count=3 * n,
                curve_meta=[4, n],
                ep=ep,
                gain=gain,
                spectral=_raw(exposure),
                exposure=_raw(exposure),
                curve_input=_raw(out),
            )
        row.update(cmy=_raw(cmy), working=_raw(2 - cmy))
        traces[arm] = row
    return traces, grids


def _feathered_grid(name):
    # Analytic C and Q geometry. Add one isolated trace of EV outside the
    # stroke, near enough to round away in the receiving FP32 exposures.
    y, x = np.ogrid[:240, :320]
    sign = 1 if name == "C" else -1
    px = (x + 0.5) / 320 - (0.22 if sign == 1 else 0.78)
    py = ((y + 0.5) / 240 - 0.28) * 0.75
    dx, dy = sign * 0.04, 0.015
    t = np.clip((px * dx + py * dy) / (dx * dx + dy * dy), 0.0, 1.0)
    d = np.hypot(px - dx * t, py - dy * t)
    f = np.clip((0.08 - d) / (0.08 * 0.35), 0.0, 1.0)
    grid = (1.5 * f * f * (3 - 2 * f)).astype("<f4")
    grid[70, 32 if sign == 1 else 287] = np.float32(1e-12)
    return grid


def _shader_sample(grid, before, fused):
    # FP32 coordinate path independent of the checker's interval arithmetic.
    fp = np.float32
    x = (np.arange(320, dtype="<f4") + 0.5) / 320
    y = (np.arange(240, dtype="<f4") + 0.5) / 240
    x = ((x - fp(0.4)) / fp(0.6) + fp(0.5)) * 320 - fp(0.5)
    y = ((y - fp(0.45)) * fp(0.75) / (fp(0.6) * fp(0.75)) + fp(0.5)) * 240 - fp(0.5)
    x, y = x.clip(0, 319), y.clip(0, 239)
    i, j = x.astype(int), y.astype(int)
    u, v = x - i.astype("<f4"), y - j.astype("<f4")

    def mix(a, b, w):
        if fused:
            return (a.astype(float) + (b - a).astype(float) * w).astype("<f4")
        return a * (fp(1) - w) + b * w

    right, down = np.minimum(i + 1, 319), np.minimum(j + 1, 239)
    top = mix(grid[np.ix_(j, i)], grid[np.ix_(j, right)], u)
    bottom = mix(grid[np.ix_(down, i)], grid[np.ix_(down, right)], u)
    ev = mix(top, bottom, v[:, None])[..., None]
    log2 = fp(0.3010299956639812)
    if fused:
        return (before.astype(float) + ev.astype(float) * log2).astype("<f4")
    return before + ev * log2


class TraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.traces, cls.grids = _fixture()

    def rows(self):
        return {arm: row.copy() for arm, row in self.traces.items()}

    def rejected(self, rows, problem, grids=None):
        with self.assertRaisesRegex(ValueError, problem):
            analyze(rows, self.grids if grids is None else grids)

    def test_three_table_variants_and_signed_pairs(self):
        for kernel in ("spk_minilab", "spk_minilab_image", "spk_minilab_image_linear"):
            rows = self.rows()
            rows["TA"]["ops"] = [kernel, *rows["TA"]["ops"][1:]]
            result = analyze(rows, self.grids)
            json.dumps(result, allow_nan=False)
            self.assertEqual(result["table_kernel"], kernel)
            self.assertEqual(result["components"], 230400)
            self.assertEqual(result["zero_map_words"], 76800)
            for name in ("TC", "TQ"):
                self.assertEqual(result["sampling"][name]["core_pixels"], 35)
                self.assertGreater(result["sampling"][name]["active_pixels"], 35)
                np.testing.assert_allclose(
                    result["sampling"][name]["core_mean_added_log10"], 1.5 * np.log10(2)
                )
            cmy, working = (result["differences"][key] for key in ("cmy", "working"))
            for diff in (cmy, working):
                self.assertEqual(len(diff), 9)
                self.assertEqual(diff["BS"]["changed_words"], 0)
                self.assertIsNone(diff["BS"]["first"])
                self.assertEqual(diff["SF"]["changed_words"], 1)
                self.assertEqual(diff["SF"]["first"], [5, 8, 1])
                self.assertEqual(diff["SF"]["peak_abs"], 0.0625)
                self.assertEqual(diff["SF"]["abs_p95"], [0, 0, 0])
            self.assertEqual(cmy["BA"]["signed_mean"], [0.125] * 3)
            self.assertEqual(working["BA"]["signed_mean"], [-0.125] * 3)
            self.assertLess(cmy["SF"]["signed_mean"][1], 0)
            self.assertGreater(working["SF"]["signed_mean"][1], 0)

    def test_fusion_can_be_identical(self):
        rows = self.rows()
        for key in ("cmy", "working"):
            rows["TF"][key] = rows["TS"][key]
        result = analyze(rows, self.grids)
        self.assertEqual(result["differences"]["working"]["SF"]["changed_words"], 0)

    def test_missing_extra_wrong_arm_fields(self):
        for arm in self.traces:
            rows = self.rows()
            del rows[arm]
            self.rejected(rows, "traces")
        self.rejected(dict(self.traces, UB={}), "traces")
        self.rejected(self.traces, "grids", {"C": self.grids["C"]})
        for arm, key in (("TS", "original_map"), ("TA", "k"), ("TF", "spectral"), ("TB", "table_ep")):
            rows = self.rows()
            rows[arm][key] = self.traces["TB"].get(key, 0)
            self.rejected(rows, "field set")
        for arm, key in (
            ("TB", "readback_map"),
            ("TC", "curve_input"),
            ("TF", "fused_ep"),
            ("TA", "working"),
        ):
            rows = self.rows()
            del rows[arm][key]
            self.rejected(rows, "field set")

    def test_actual_kernel_names_order_and_multiplicity(self):
        for arm, row in self.traces.items():
            ops = row["ops"]
            for i, op in enumerate(ops):
                for insertion in ([], [op, op], ["printing.develop.print_curves"]):
                    rows = self.rows()
                    rows[arm]["ops"] = ops[:i] + insertion + ops[i + 1 :]
                    self.rejected(rows, "ops|table")
        for a, b in (("TS", "TF"), ("TC", "TS"), ("TA", "TF")):
            rows = self.rows()
            rows[a]["ops"] = rows[b]["ops"]
            self.rejected(rows, "ops|table")
        rows = self.rows()
        ops = rows["TQ"]["ops"].copy()
        ops[1], ops[2] = ops[2], ops[1]
        rows["TQ"]["ops"] = ops
        self.rejected(rows, "ops")

    def test_scalar_types_and_metadata(self):
        for arm, key, value in (
            ("TA", "table_meta", [76800, 81, 4, 65]),
            ("TA", "table_meta", [76800, 81, 561, 64]),
            ("TC", "spectral_meta", [76800, 81, False]),
            ("TQ", "scan_meta", [76800, 81, True]),
            ("TS", "curve_meta", [76800, 4]),
            ("TF", "fused_meta", [76800, 81, 5]),
            ("TB", "exposure_count", 76800),
            ("TB", "exposure_count", 230400.0),
            ("TB", "k", 4.0),
            ("TF", "k", True),
            ("TB", "k", 1),
        ):
            rows = self.rows()
            rows[arm][key] = value
            self.rejected(rows, key)

    def test_all_twenty_optical_words(self):
        for i in range(20):
            rows = self.rows()
            rows["TC"]["params"] = _flip(rows["TC"]["params"], i)
            self.rejected(rows, "params")

    def test_full_bindings_lengths_finiteness_and_eq(self):
        for key in (
            "negative",
            "working",
            "cmy",
            "matrix",
            "scan_chd",
            "scan_base",
            "scan_ixs",
            "chd",
            "base",
            "ixs",
            "curve_x",
            "curve_inv",
            "curve_y",
            "gain",
            "spectral",
            "exposure",
            "ep",
            "curve_input",
            "readback_map",
            "original_map",
            "effective_map",
        ):
            for op in (
                lambda v: v[:-4],
                lambda v: v + bytes(4),
                lambda v: _word(v, 1, 0x7FC00000),
                lambda v: _word(v, 0, 0x7F800000),
                bytearray,
            ):
                with self.subTest(key=key):
                    rows = self.rows()
                    rows["TC"][key] = op(rows["TC"][key])
                    self.rejected(rows, "FP32 bytes|nonfinite")
        for key in (
            "negative",
            "matrix",
            "scan_chd",
            "scan_base",
            "scan_ixs",
            "scan_ep",
            "chd",
            "base",
            "ixs",
            "curve_x",
            "curve_inv",
            "curve_y",
            "gain",
            "spectral",
            "exposure",
            "ep",
        ):
            rows = self.rows()
            rows["TQ"][key] = _flip(rows["TQ"][key], len(rows["TQ"][key]) // 4 - 1)
            self.rejected(rows, key)
        rows = self.rows()
        rows["TS"]["negative"] = _word(rows["TS"]["negative"])
        self.rejected(rows, "negative")

    def test_scalar_mismatch_common_corruption_and_fusion_order(self):
        for key in ("table_ep", "scan_ep", "gain", "ep", "fused_ep"):
            rows = self.rows()
            for row in rows.values():
                if key in row:
                    row[key] = _flip(row[key], len(row[key]) // 4 - 1)
            self.rejected(rows, "table_ep|scan_ep|exposure gain|preflash|fused_ep")
        rows = self.rows()
        row = rows["TF"]
        row["fused_ep"] = row["fused_ep"][24:] + row["fused_ep"][:24]
        self.rejected(rows, "TF.fused_ep")
        for key, fail in (
            ("curve_inv", "paper curve"),
            ("curve_x", "paper curve"),
            ("curve_y", "paper curve"),
            ("scan_chd", "dead column"),
            ("ixs", "dead column"),
            ("matrix", "matrix"),
            ("negative", "flat"),
        ):
            rows = self.rows()
            for row in rows.values():
                if key in row:
                    row[key] = bytes(len(row[key]))
            self.rejected(rows, fail)
        rows = self.rows()
        for arm in ("TB", "TC", "TQ", "TS", "TF"):
            rows[arm]["curve_inv"] = _flip(rows[arm]["curve_inv"], 0)
        self.rejected(rows, "RGB axes")

    def test_inverse_steps_generated_before_rounding(self):
        x = np.asarray([-0.51, 0.101, 0.103, 1.251], np.float64)
        inv = 1 / np.diff(x)
        self.assertFalse(np.array_equal(inv.astype("<f4"), 1 / np.diff(x.astype("<f4"))))
        rows = self.rows()
        for row in rows.values():
            if "k" in row:
                row.update(
                    curve_x=_raw(x.repeat(3)),
                    curve_inv=_raw(inv.repeat(3)),
                    curve_y=_raw((x + 1.25).repeat(3)),
                )
        analyze(rows, self.grids)
        for row in rows.values():
            if "k" in row:
                row["curve_inv"] = _raw((2 * inv).repeat(3))
        self.rejected(rows, "inverse step bounds")

    def test_core_cannot_copy_zero_arm_outputs(self):
        for arm in ("TC", "TQ"):
            for key in ("cmy", "working"):
                rows = self.rows()
                rows[arm][key] = rows["TB"][key]
                self.rejected(rows, "no " + key + " core response")

    def test_real_zero_not_stale_or_negative_zero(self):
        for key in ("effective_map", "readback_map"):
            for code in (1, 0x80000000, 0x3FC00000):
                rows = self.rows()
                rows["TB"][key] = _word(rows["TB"][key], 76799, code)
                self.rejected(rows, key)
        for arm in ("TC", "TQ"):
            for key in ("original_map", "effective_map", "readback_map"):
                rows = self.rows()
                rows[arm][key] = self.grids["C" if arm == "TQ" else "Q"]
                self.rejected(rows, key)
        rows = self.rows()
        rows["TB"]["original_map"] = bytes(307200)
        self.rejected(rows, "original_map")
        rows = self.rows()
        swapped = {"C": self.grids["Q"], "Q": self.grids["C"]}
        rows["TB"]["original_map"] = swapped["C"]
        for arm in ("TC", "TQ"):
            for key in ("original_map", "effective_map", "readback_map"):
                rows[arm][key] = swapped[arm[1]]
        self.rejected(rows, "grid geometry", swapped)

    def test_bit_exact_zero_sample_and_unattached_control(self):
        # Word 64 is precisely +0 in the synthetic exposure.
        self.assertEqual(self.traces["TB"]["curve_input"][256:260], bytes(4))
        for arm in ("TB", "TS"):
            for key in ("curve_input", "cmy", "working"):
                rows = self.rows()
                rows[arm][key] = (_word if key == "curve_input" else _flip)(rows[arm][key], 64)
                self.rejected(rows, key)
        rows = self.rows()
        rows["TC"]["curve_input"] = rows["TC"]["exposure"]
        self.rejected(rows, "core")

    def test_sample_direction_channel_offset_and_support(self):
        for index, value, problem in (
            ((77, 78, 0), -0.25, "positive EV sign"),
            ((77, 78, 1), 0.05, "unequal channel offsets"),
            ((0, 0, 1), 0.25, "copied zero region"),
            ((77, 98, 2), 0.25, "copied zero region"),
        ):
            rows = self.rows()
            row = rows["TC"]
            view = np.frombuffer(row["curve_input"], "<f4").reshape(240, 320, 3).copy()
            pre = np.frombuffer(row["exposure"], "<f4").reshape(240, 320, 3)
            view[index] = pre[index] + value
            row["curve_input"] = _raw(view)
            self.rejected(rows, problem)
        rows = self.rows()
        rows["TC"]["curve_input"] = rows["TQ"]["curve_input"]
        self.rejected(rows, "copied zero region")

    @staticmethod
    def _synchronized(row, out):
        cmy = out + np.float32(1.25)
        row.update(curve_input=_raw(out), cmy=_raw(cmy), working=_raw(2 - cmy))

    def test_A01_pointwise_grid_rejects_coordinated_changes(self):
        yy, xx = np.ogrid[:240, :320]
        for arm, cx in (("TC", 0.24), ("TQ", 0.76)):
            radius = np.hypot((xx + 0.5 - 32) / 192 - cx, (yy + 0.5 - 36) / 144 - 0.29)
            center = radius <= 0.02
            for fault in ("0.1", "2.0", "missing_transition", "core_only", "one_missing"):
                with self.subTest(arm=arm, fault=fault):
                    rows = self.rows()
                    row = rows[arm]
                    before = np.frombuffer(row["exposure"], "<f4").reshape(240, 320, 3)
                    out = np.frombuffer(row["curve_input"], "<f4").reshape(240, 320, 3).copy()
                    if fault == "missing_transition":
                        diff = out[..., 0] - before[..., 0]
                        mask = (diff > 0.01) & (diff < 0.44)
                        self.assertTrue(mask.any())
                        out[mask] = before[mask]
                    elif fault == "core_only":
                        out[~center] = before[~center]
                    elif fault == "one_missing":
                        y, x = np.argwhere((out[..., 0] - before[..., 0] > 0.4) & ~center)[0]
                        out[y, x] = before[y, x]
                    else:
                        out[center] = before[center] + np.float32(fault)
                    self._synchronized(row, out)
                    self.rejected(rows, "sample envelope")

    def test_A01_common_split_change_before_curve(self):
        for fault in ("spectral", "exposure"):
            with self.subTest(fault=fault):
                rows = self.rows()
                for arm in ("TB", "TC", "TQ", "TS"):
                    row = rows[arm]
                    row[fault] = _word(row[fault], 0, 0x3E800000)
                    if fault == "exposure":
                        out = np.frombuffer(row["curve_input"], "<f4").reshape(240, 320, 3).copy()
                        out[0, 0, 0] = 0.25
                        self._synchronized(row, out)
                self.rejected(rows, "exposure envelope")

    def test_A02_common_channel_loss(self):
        for channel in range(3):
            with self.subTest(channel=channel):
                rows = self.rows()
                neg = np.frombuffer(rows["TA"]["negative"], "<f4").reshape(-1, 3).copy()
                neg[:, channel] = 0
                for row in rows.values():
                    row["negative"] = _raw(neg)
                self.rejected(rows, "flat negative")

    def test_A01_curve_value_outside_interval(self):
        rows = self.rows()
        index = (77 * 320 + 78) * 3
        rows["TC"]["cmy"] = _word(rows["TC"]["cmy"], index, 0x447A0000)
        self.rejected(rows, "curve envelope")

    def test_feathered_grid_fp32_and_contracting_multiply_add(self):
        outputs = []
        for fused in (False, True):
            rows = self.rows()
            grids = {}
            for arm in ("TC", "TQ"):
                row = rows[arm]
                grid = _feathered_grid(arm[1])
                grids[arm[1]] = _raw(grid)
                row.update(original_map=_raw(grid), effective_map=_raw(grid), readback_map=_raw(grid))
                pre = np.frombuffer(row["exposure"], "<f4").reshape(240, 320, 3)
                out = _shader_sample(grid, pre, fused)
                self._synchronized(row, out)
            rows["TB"]["original_map"] = grids["C"]
            outputs.append(rows["TC"]["curve_input"])
            result = analyze(rows, grids)
            for key in ("TC", "TQ"):
                s = result["sampling"][key]
                self.assertGreater(s["consistent_unchanged_pixels"], 0)
                self.assertEqual(
                    s["active_pixels"] + s["consistent_unchanged_pixels"] + s["zero_copy_pixels"], 76800
                )
        self.assertNotEqual(*outputs)

    def test_split_dark_floor_and_curve_endpoints(self):
        rows = self.rows()
        split = ("TB", "TC", "TQ", "TS")
        low = np.float32(np.log10(2e-10))
        for arm in split:
            row = rows[arm]
            for key, words in (
                ("spectral", [-10, 2.25]),
                ("exposure", [low, 2.25]),
                ("curve_input", [low, 2.25]),
                ("cmy", [0.25, 3.25]),
                ("working", [1.75, -1.25]),
            ):
                row[key] = _raw(words) + row[key][8:]
        checks = analyze(rows, self.grids)["split_checks"]
        self.assertEqual(
            checks["bs_equal_words"],
            dict.fromkeys(("spectral", "exposure", "curve_input", "cmy", "working"), 230400),
        )
        self.assertEqual(checks["exposure_to_curve_equal_words"], {"TB": 230400, "TS": 230400})
        self.assertEqual(checks["exposure"]["words"], 230400)
        for arm in split:
            self.assertEqual(checks["paper"][arm]["endpoint_words"], 2)
        for index in (0, 1):
            broken = {arm: row.copy() for arm, row in rows.items()}
            for arm in split:
                broken[arm]["cmy"] = _flip(rows[arm]["cmy"], index)
            self.rejected(broken, "curve endpoint")

    def test_all_planes_require_range_in_each_channel(self):
        for key in ("negative", "cmy", "working", "spectral", "exposure", "curve_input"):
            for c in range(3):
                rows = self.rows()
                a = np.frombuffer(rows["TB"][key], "<f4").reshape(-1, 3).copy()
                a[:, c] = np.float32(0.75)
                rows["TB"][key] = _raw(a)
                self.rejected(rows, "flat " + key)

    def test_same_component_curves_and_same_cmy_scanner(self):
        for arm, key, problem in (
            ("TC", "cmy", "curve determinism"),
            ("TQ", "working", "scan determinism"),
            ("TF", "working", "scan determinism"),
        ):
            rows = self.rows()
            rows[arm][key] = _flip(rows[arm][key], 230399)
            self.rejected(rows, problem)


if __name__ == "__main__":
    unittest.main()
