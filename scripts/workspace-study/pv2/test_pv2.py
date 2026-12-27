"""Small protocol and classification controls. No live desktop, device or sample."""

import copy
import hashlib
import unittest

import pv2_matrix as host
import pv2_read as judge
import pv2_read_a as cross


def h(name):
    return hashlib.sha256(name.encode("ascii")).hexdigest()


def generate(problems=True):
    out = []
    for role in judge.ORDER:
        case = role[1:]
        spec = judge.identity(role)
        a, p, b, q, legacy = (h(role[0] + s) for s in "apbql")
        base = [a, p, a, b, q, b]
        shot = {"OK": a, "LD": legacy, "BVD": b, "BPD": q, "BED": b}.get(case)
        symptom = case in ("VD", "PD", "ED", "VH", "PH", "EH", "BVD") and problems
        applied = case in ("LD", "SD", "SH") or symptom
        results = [None, None] if applied else [a, a]
        out.append(
            dict(
                **spec,
                states=["-"] + [spec["flag"] if applied else "-"] * 3 + ["-", "-"],
                images=base + [shot] + results + base[:3],
            )
        )
    return out


class Controls(unittest.TestCase):
    def setUp(self):
        self.rows = generate()
        self.one = {row["role"]: row for row in self.rows}

    def rejected(self):
        for reader in (judge.summary, cross.inspect):
            with self.assertRaises(ValueError):
                reader(copy.deepcopy(self.rows))

    def test_each_reader_distinguishes_outcomes(self):
        for present in (True, False):
            rows = generate(present)
            reported = cross.inspect(copy.deepcopy(rows))
            self.assertEqual(reported, judge.summary(rows))
            self.assertEqual(list(reported["rows"].values()).count("residue"), 14 * present)
            self.assertEqual(list(reported["rows"].values()).count("explicit"), 4)
            self.assertEqual(reported["rows"]["MLD"], "clean")

    def test_individual_residue_not_inferred_from_case_name(self):
        alternate = {v["role"]: v for v in generate(False)}
        for i, x in enumerate(self.rows):
            if x["role"] == "RPH":
                self.rows[i] = alternate["RPH"]
        self.assertEqual(judge.summary(self.rows), cross.inspect(self.rows))
        self.assertEqual(judge.summary(self.rows)["rows"]["RPH"], "clean")

    def test_missing_host(self):
        self.rows.pop()
        self.rejected()

    def test_duplicate(self):
        self.rows[13] = self.rows[12]
        self.rejected()

    def test_substituted_probe_method(self):
        self.one["MPD"]["method"] = "render_view"
        self.rejected()

    def test_wrong_version_type(self):
        self.one["MLD"]["pv"] = True
        self.rejected()

    def test_lost_decision(self):
        self.one["RBVD"]["states"][1] = "-"
        self.rejected()

    def test_early_error_not_an_engine_error(self):
        self.one["RBPH"]["reply"] = "refused"
        self.rejected()

    def test_private_must_not_mutate(self):
        self.one["MXPH"]["states"][1:4] = ["H"] * 3
        self.one["MXPH"]["images"][7:9] = [None, None]
        self.rejected()

    def test_bypass_export_must_not_mutate(self):
        self.one["MBED"]["states"][1:4] = ["D"] * 3
        self.one["MBED"]["images"][7:9] = [None, None]
        self.rejected()

    def test_explicit_is_not_hidden_residue(self):
        self.one["MSD"]["states"][1:4] = ["-"] * 3
        self.one["MSD"]["images"][7:9] = [h("Ma")] * 2
        self.rejected()

    def test_same_generation_wrong_answer(self):
        self.one["MVD"]["images"][7] = h("Ma")
        self.rejected()

    def test_rejected_file(self):
        self.one["RCE"]["images"][6] = h("Ra")
        self.rejected()

    def test_recovered_probe_is_not_bypass(self):
        self.one["RBVD"]["images"][-2] = h("Rq")
        self.rejected()

    def test_cold_drift_is_not_tolerated(self):
        self.one["MBVD"]["images"][1] = h("y")
        self.one["MBVD"]["images"][-2] = h("y")
        self.rejected()

    def test_extra_protocol_parameters(self):
        self.one["MED"]["unused"] = False
        self.rejected()

    def test_readback_flag(self):
        base = {
            k: {"F": 0, "B": False, "I": 0, "S": ""}[kind]
            for kind, keys in host.cases.FIELDS.items()
            for k in keys
        }
        self.assertEqual(host.changed(base, base), "-")
        for letter, key in judge.FLAGS.items():
            self.assertEqual(host.changed({**base, key: True}, base), letter)
        for patch in (
            {"wrong": 1},
            {"digital_intermediate": True, "overscan_pair": True},
            {"overscan_pair": 1},
            {"overscan_pair": True, "exposure_compensation_ev": 1},
        ):
            with self.assertRaises(ValueError):
                host.changed({**base, **patch}, base)

    def test_positive_image_identity(self):
        r = {
            "process_version": 2,
            "generation": 3,
            "tier": "full",
            "image": {
                "format": "rgba16",
                "color_space": "sRGB",
                "width": 128,
                "height": 96,
                "source_width": 128,
                "source_height": 96,
                "row_bytes": 1024,
                "processed": True,
                "geometry": {},
            },
        }
        raw = (bytes(6) + bytes([255, 255])) * (128 * 96)
        self.assertEqual(len(host.image_view(r, raw, 3, 2)), 128 * 96 * 6)
        for data, n, pv in [(raw[:-1], 3, 2), (raw, 4, 2), (raw, 3, 1), (bytes(len(raw)), 3, 2)]:
            with self.assertRaises(ValueError):
                host.image_view(r, data, n, pv)

    def test_refusal_requires_exact_reason(self):
        def attempt(error, data=b""):
            reply = {"ok": False, "id": 1, "error": error}
            dialog = host.Dialog(lambda _: (reply, data), None)
            return dialog.ask("render_view", "refused")

        self.assertEqual(attempt(host.ERRORS["refused"]), (None, b""))
        for error in ({"code": "engine_error", "message": "different"}, host.ERRORS["early"]):
            with self.assertRaises(ValueError):
                attempt(error)
        with self.assertRaises(ValueError):
            attempt(host.ERRORS["refused"], b"x")

    def test_rejected_write_preserves_sentinel(self):
        class Store:
            def prepare(self, n):
                return "synthetic"

            def output(self, n):
                return b"bad"

        reply = {"ok": False, "id": 1, "error": host.ERRORS["refused"]}
        with self.assertRaisesRegex(ValueError, "destination"):
            host.Dialog(lambda _: (reply, b""), Store()).frame("E", expected="refused")
