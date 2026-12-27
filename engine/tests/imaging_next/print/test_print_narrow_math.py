"""Purely synthetic frames. Match the historical guard values without using recorded pixels."""

import json
import unittest

import numpy as np

import print_narrow_math as nm


def synthetic(surface, *, mechanism=True):
    proof = surface == "proof"
    native = "u1" if proof else "<u2"
    high = np.iinfo(native).max
    base = np.full((144, 192, 3), high, dtype=np.int32)
    a = base - 5
    y, x = np.indices((144, 192))
    shapes = []
    # A 30x30 square with fractional end cells has an analytic subpixel centre.
    # The red channel sets its weights. The green and blue channels control
    # separate direction and component counts. These are not rendered strokes.
    for cx, quotient, extra in (
        (0.24, 122 if proof else 31174, 0),
        (0.76, 120 if proof else 30921, 18 if proof else 10),
    ):
        dx, dy = np.abs(x + 0.5 - cx * 192), np.abs(y + 0.5 - 0.29 * 144)
        r = np.hypot(dx / 192, dy / 144)
        square = np.clip(15.5 - dx, 0, 1) * np.clip(15.5 - dy, 0, 1)
        weights = np.rint(square * (136 if proof else 35069)).astype(np.int32)
        n = 997 if proof else 1018
        fill = np.argsort(np.where(weights == 0, r, np.inf), axis=None)
        weights.flat[fill[: n - np.count_nonzero(weights)]] = 1
        delta = np.repeat((weights > 0)[..., None], 3, axis=2).astype(np.int32)
        delta[..., 0] = weights
        core = np.flatnonzero(r <= 0.02)
        delta[..., 1].flat[core] = quotient
        delta[..., 1].flat[core[:extra]] += 1
        if cx < 0.5:
            delta[..., 2].flat[np.flatnonzero(weights)[: (73 if proof else 7)]] = 0
        shapes.append(base - delta)

    def pack(rgb):
        if surface != "tiff16":
            rgb = np.concatenate((rgb, np.full((144, 192, 1), high)), axis=2)
        return rgb.astype(native).tobytes()

    c, q = shapes
    anchors = {"A": pack(a), "C": pack(c), "Q": pack(q)}
    samples = {"T" + arm: data for arm, data in anchors.items()}
    samples["UB"] = samples["TB"] = pack(base)
    if mechanism:
        samples["US"] = samples["TS"] = pack(base)
        samples["UF"] = samples["TF"] = pack(base - 6)
    return anchors, samples


def toggle(data, offset):
    altered = bytearray(data)
    altered[offset] ^= 1
    return bytes(altered)


class Visible(unittest.TestCase):
    def test_all_endpoints_and_modes(self):
        for surface in ("preview", "proof", "tiff16"):
            for enabled in (True, False):
                with self.subTest(surface=surface, mechanism=enabled):
                    anchors, samples = synthetic(surface, mechanism=enabled)
                    result = nm.analyze(surface, anchors, samples)
                    json.dumps(result, allow_nan=False)
                    self.assertTrue(result["visible_pass"])
                    self.assertTrue(result["far_pass"])
                    self.assertTrue(result["direction_pass"])
                    self.assertIs(result["mechanism_included"], enabled)
                    self.assertEqual(result["channel_bits"], 8 if surface == "proof" else 16)
                    stats = result["observations"]
                    self.assertEqual(stats["BA"]["F"]["changed"], 20706)
                    self.assertEqual(stats["BA"]["F"]["rgb"]["G"]["signed_mean"], 5)
                    self.assertEqual(stats["BA"]["F"]["max_rgb"]["p95"], 5)
                    self.assertEqual(stats["CQ"]["F"]["first"], None)
                    for arm in "CQ":
                        self.assertEqual(result["local"][arm]["other_mean_green"], 0)
                        self.assertLess(result["local"][arm]["own_mean_green"], 0)
                        cancel = result["cancellation"][arm]["all"]
                        self.assertEqual(cancel["components"], 82944)
                        self.assertGreater(cancel["opposing"]["components"], 0)
                    if enabled:
                        self.assertEqual(stats["BS"]["all"]["changed"], 0)
                        self.assertEqual(stats["SF"]["all"]["rgb"]["R"]["signed_mean"], 6)
                        self.assertEqual(stats["FA"]["all"]["rgb"]["R"]["signed_mean"], -1)
                    else:
                        self.assertTrue({"BS", "SF", "FA"}.isdisjoint(stats))

    def test_schema_and_native_shape(self):
        anchors, samples = synthetic("preview")
        for bad_name in ("display-p3", "proof", "tiff16", "Preview", False, None):
            with self.subTest(name=bad_name), self.assertRaises(ValueError):
                nm.analyze(bad_name, anchors, samples)
        for group in (anchors, samples):
            for key in group:
                for data in (None, bytearray(group[key]), group[key][:-1], group[key] + b"\x00"):
                    with (
                        self.subTest(key=key, kind=type(data)),
                        self.assertRaisesRegex(ValueError, "native"),
                    ):
                        if group is anchors:
                            nm.analyze("preview", {**anchors, key: data}, samples)
                        else:
                            nm.analyze("preview", anchors, {**samples, key: data})
                missing = group.copy()
                del missing[key]
                with self.subTest(missing=key), self.assertRaisesRegex(ValueError, "set"):
                    if group is anchors:
                        nm.analyze("preview", missing, samples)
                    else:
                        nm.analyze("preview", anchors, missing)
        with self.assertRaisesRegex(ValueError, "sample set"):
            nm.analyze("preview", anchors, {**samples, "O": anchors["A"]})
        with self.assertRaisesRegex(ValueError, "anchor set"):
            nm.analyze("preview", {**anchors, "B": samples["TB"]}, samples)
        with self.assertRaisesRegex(ValueError, "sample set"):
            nm.analyze("preview", anchors, {k: v for k, v in samples.items() if k not in ("US", "TS")})

    def test_reject_control_drift_and_alpha(self):
        for surface in ("proof", "preview", "tiff16"):
            anchors, samples = synthetic(surface)
            for key, frame in samples.items():
                with (
                    self.subTest(surface=surface, key=key),
                    self.assertRaisesRegex(ValueError, "visible drift"),
                ):
                    nm.analyze(surface, anchors, {**samples, key: toggle(frame, 0)})
            if surface != "tiff16":
                bad = toggle(anchors["C"], -1)
                with self.assertRaisesRegex(ValueError, "alpha"):
                    nm.analyze(surface, {**anchors, "C": bad}, {**samples, "TC": bad})
                for arm in "BSF":
                    bad = toggle(samples["T" + arm], -1)
                    with self.assertRaisesRegex(ValueError, "alpha"):
                        nm.analyze(surface, anchors, {**samples, "T" + arm: bad, "U" + arm: bad})
            bad = toggle(samples["TS"], 0)
            with self.assertRaisesRegex(ValueError, "B/S visible drift"):
                nm.analyze(surface, anchors, {**samples, "TS": bad, "US": bad})

    def test_simultaneous_wrong_endianness(self):
        for surface in ("preview", "tiff16"):
            anchors, samples = synthetic(surface)

            def swap(frames):
                return {k: np.frombuffer(v, "<u2").byteswap().tobytes() for k, v in frames.items()}

            with self.subTest(surface=surface), self.assertRaises(ValueError):
                nm.analyze(surface, swap(anchors), swap(samples))

    def test_fusion_equality_is_also_allowed(self):
        anchors, samples = synthetic("proof")
        samples["UF"] = samples["TF"] = samples["TS"]
        result = nm.analyze("proof", anchors, samples)
        self.assertTrue(result["visible_pass"])
        self.assertEqual(result["observations"]["SF"]["all"]["changed"], 0)
        self.assertEqual(result["observations"]["FA"], result["observations"]["BA"])

    def test_old_pair_rejected_after_joint_edits(self):
        anchors, samples = synthetic("proof")
        for case in ("mirrored", "far", "peak", "no contrast", "off centre"):
            altered = anchors.copy()
            if case == "mirrored":
                altered["C"], altered["Q"] = anchors["Q"], anchors["C"]
            elif case == "far":
                altered["C"] = toggle(altered["C"], 0)
            elif case == "no contrast":
                altered["A"] = anchors["C"]
            else:
                c = np.frombuffer(anchors["C"], "u1").reshape(144, 192, 4).copy()
                if case == "peak":
                    c[42, 46, 0] -= 1
                else:
                    c[..., 0] = np.roll(c[..., 0], 1, axis=1)
                altered["C"] = c.tobytes()
            paired = {**samples, **{"T" + key: value for key, value in altered.items()}}
            with self.subTest(case=case), self.assertRaises(ValueError):
                nm.analyze("proof", altered, paired)

    def test_one_code_common_far_retains_signed_evidence(self):
        for surface in ("preview", "proof", "tiff16"):
            anchors, samples = synthetic(surface, mechanism=False)
            bad = toggle(samples["TB"], 0)
            result = nm.analyze(surface, anchors, {**samples, "TB": bad, "UB": bad})
            self.assertFalse(result["visible_pass"])
            self.assertFalse(result["far_pass"])
            self.assertTrue(result["direction_pass"])
            for arm in "CQ":
                local = result["local"][arm]
                self.assertEqual(local["far_changed"], 1)
                self.assertEqual(local["far_maximum"], 1)
                self.assertEqual(local["far_worst"]["delta"], 1)
                self.assertEqual(local["far_worst"]["x"], 0)
                self.assertEqual(local["far_worst"]["y"], 0)
                self.assertEqual(local["far_worst"]["channel"], "R")
                self.assertEqual(result["observations"][arm + "B"]["F"]["max_rgb"]["p95"], 0)

    def test_no_response_and_inverted_response_are_diagnostic(self):
        anchors, samples = synthetic("proof", mechanism=False)
        for arm in "CQ":
            for inverted in (False, True):
                b = np.frombuffer(anchors[arm], "u1").reshape(144, 192, 4).copy()
                if inverted:
                    b[..., 1][b[..., 1] < 255] = 0
                with self.subTest(arm=arm, inverted=inverted):
                    raw = b.tobytes()
                    result = nm.analyze("proof", anchors, {**samples, "TB": raw, "UB": raw})
                    self.assertTrue(result["far_pass"])
                    self.assertFalse(result["direction_pass"])
                    self.assertFalse(result["visible_pass"])
                    self.assertFalse(result["local"][arm]["direction_pass"])
                    self.assertGreaterEqual(result["local"][arm]["own_mean_green"], 0)

    def test_exact_cancellation_without_unsigned_wrap(self):
        anchors, samples = synthetic("tiff16")
        # This local point makes C=A=0 and B=65535. The two signed terms exactly cancel.
        for arm in ("C", "A"):
            code = np.frombuffer(anchors[arm], "<u2").reshape(144, 192, 3).copy()
            code[42, 46, 0] = 0
            anchors[arm] = samples["T" + arm] = code.tobytes()
        q = np.frombuffer(anchors["Q"], "<u2").reshape(144, 192, 3).copy()
        q[42, 46, 0] = 35069  # Keep the signed C-Q contrast unchanged at this point.
        anchors["Q"] = samples["TQ"] = q.tobytes()
        result = nm.analyze("tiff16", anchors, samples)
        stats = result["observations"]
        self.assertEqual(stats["CB"]["all"]["worst"]["delta"], -65535)
        self.assertEqual(stats["BA"]["all"]["worst"]["delta"], 65535)
        self.assertEqual(result["cancellation"]["C"]["L_core"]["complete"]["rgb"][0], 1)


if __name__ == "__main__":
    unittest.main()
