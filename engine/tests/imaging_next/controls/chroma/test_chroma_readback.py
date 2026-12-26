"""CPU-only contract and fault witnesses. No firmware, GPU or photos needed."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

if __package__:
    from . import chroma_readback as study
    from . import chroma_witness as witness
else:
    import chroma_readback as study
    import chroma_witness as witness

TOKEN = "73f8" * 8
DEVICE = "synthetic"
MATH = "Vulkan probe passed (simulated; full shader parity pending)"


def pack(obj):
    return json.dumps(obj, allow_nan=False).encode("ascii")


def stage(role, name, a):
    return f"{TOKEN}/{role}/{name}\n".encode("ascii") + a.astype("<f4", copy=False).tobytes()


def sample_packet(role):
    observed = {"gpu": DEVICE, "vulkan_api_version": "1.2", "math_mode": MATH}
    chart = witness.image()
    packet = {"input.f32": chart.astype("<f4", copy=False).tobytes()}
    if role == "RGB":
        observed["dispatch"] = list(study.DISPATCH)
        frames = [witness.reference(chart, m) for m in witness.MODES]
    else:
        # Only for validating the envelope, never use as RCD evidence.
        observed.update(
            gpu_available=True,
            working_precision="float32",
            render_core="native-vulkan",
            host="native",
            spectral="native",
            bayer_calls=study.call_order(role),
        )
        u16, idx = study.sampling(role)
        packet["mosaic.u16"] = u16.tobytes()
        chart[idx] = u16.astype(np.float32) * np.float32(1 / 65535)
        frames = [chart] * 3
    for name, frame in zip(study.LABELS, [*frames, chart], strict=True):
        packet[name + ".bin"] = stage(role, name, frame)
    packet["manifest.json"] = pack({"route": role, "nonce": TOKEN, "observed": observed})
    return packet


class TestChromaReader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.direct = sample_packet("RGB")
        cls.cf = {r: sample_packet(r) for r in study.LAYOUTS}
        cls.example = study.evaluate(cls.direct, "RGB", TOKEN, DEVICE)

    def test_direct_measurements(self):
        self.assertEqual(self.example["route"], "RGB")
        a, d, b = self.example["rows"]
        self.assertEqual(a["at_low"] + a["at_high"], 0)
        self.assertLess(a["rois"]["true3"]["mean"], 1e-7)
        self.assertGreater(a["rois"]["fringe1"]["peak"], 0.04)
        self.assertLess(b["rois"]["fringe1"]["peak"], 1e-6)
        self.assertGreater(b["rois"]["true3"]["peak"], 0.04)
        self.assertAlmostEqual(a["inner"], 0.004, places=7)
        self.assertAlmostEqual(b["amplitude"], 0.003, places=7)
        self.assertLess(d["max_y"], 2e-6)
        self.assertGreater(b["changed_pixels"], 0)
        self.assertTrue(study.verdict([a, d, b]) == (True, True))

    def test_wrong_denoised_flanks(self):
        a = witness.image()
        a[:, 5] = (0.167119, 0.157119, 0.167119)
        d = witness.reference(a, "Denoise")
        f = witness.reference(a, "DenoiseAndDefringe")
        bad = witness.reference(d.astype(np.float32), "DenoiseAndDefringe")
        # The center triplet is unchanged by the first pass, only the flank changed.
        np.testing.assert_allclose(a[:, 7:10], d[:, 7:10], atol=1e-8, rtol=0)
        self.assertGreater(d[8, 6, 0] - d[8, 6, 1], study.EPS)
        self.assertLess(abs(f[8, 8, 0] - f[8, 8, 1]), study.EPS)
        self.assertGreater(bad[8, 8, 0] - bad[8, 8, 1], study.EPS)

    def test_cfa_phases_all_pixels(self):
        quant = np.rint(witness.image().astype(float) * 65535).astype("<u2")
        for name, packet in self.cf.items():
            phase = ["RGB".index(c) for c in name]
            self.assertEqual(tuple(phase), study.LAYOUTS[name])
            expected = [quant[y, x, phase[(y % 2) * 2 + x % 2]] for y in range(32) for x in range(96)]
            self.assertEqual(packet["mosaic.u16"], np.asarray(expected, dtype="<u2").tobytes())
            self.assertEqual(study.unpack(packet, name, TOKEN, DEVICE)[2], 0)
            for other, prior in self.cf.items():
                if other != name:
                    wrong = {**packet, "mosaic.u16": prior["mosaic.u16"]}
                    with self.assertRaisesRegex(ValueError, "mosaic"):
                        study.unpack(wrong, name, TOKEN, DEVICE)
                    with self.assertRaisesRegex(ValueError, "identity"):
                        study.unpack(prior, name, TOKEN, DEVICE)

    def test_phase_sample_not_just_file(self):
        for name, packet in self.cf.items():
            wrong = {
                **packet,
                **{k + ".bin": stage(name, k, witness.image()) for k in ("initial", "reset")},
            }
            with self.assertRaisesRegex(ValueError, "photosite"):
                study.unpack(wrong, name, TOKEN, DEVICE)

    def test_stale_or_missing(self):
        for name, blob in self.direct.items():
            with self.subTest(name=name):
                for new in (
                    {k: v for k, v in self.direct.items() if k != name},
                    {**self.direct, name: blob[:-1]},
                ):
                    with self.assertRaises(ValueError):
                        study.unpack(new, "RGB", TOKEN, DEVICE)
        for alt in (
            self.direct["initial.bin"],
            self.direct["reset.bin"].replace(TOKEN.encode(), b"9" * 32),
            self.direct["reset.bin"] + b"x",
            self.direct["reset.bin"].replace(b"/RGB/", b"/RGGB/"),
        ):
            with self.assertRaisesRegex(ValueError, "stage"):
                study.unpack({**self.direct, "reset.bin": alt}, "RGB", TOKEN, DEVICE)

    def test_wrong_api_and_modes(self):
        for role, p in [("RGB", self.direct), *self.cf.items()]:
            for field, v in (("vulkan_api_version", "1.0"), ("gpu", "other"), ("math_mode", "skipped")):
                m = json.loads(p["manifest.json"])
                m["observed"][field] = v
                with self.assertRaises(ValueError):
                    study.manifest(pack(m), role, TOKEN, DEVICE)
            o = json.loads(p["manifest.json"])
            if role == "RGB":
                o["observed"]["dispatch"].reverse()
            else:
                o["observed"]["bayer_calls"][2][-2] = 1
            with self.assertRaises(ValueError):
                study.manifest(pack(o), role, TOKEN, DEVICE)
        for k, v in (
            ("gpu_available", 1),
            ("working_precision", "float16"),
            ("render_core", "offline"),
            ("host", "simulated"),
            ("bayer_calls", [[0]]),
        ):
            m = json.loads(self.cf["RGGB"]["manifest.json"])
            m["observed"][k] = v
            with self.assertRaises(ValueError):
                study.manifest(pack(m), "RGGB", TOKEN, DEVICE)

    def test_input_drift_invalid_and_hard_reset(self):
        for key, v in (
            ("input", 0.4),
            ("initial", 0.2),
            ("reset", float(np.nextafter(np.float32(0.16), np.float32(1)))),
            ("both", float("nan")),
            ("denoise", -5e-6),
            ("denoise", 1.002),
        ):
            a = witness.image()
            a[0, 0, 0] = v
            field = key + ".bin" if key != "input" else "input.f32"
            blob = stage("RGB", key, a) if key != "input" else a.astype("<f4", copy=False).tobytes()
            with self.assertRaises(ValueError):
                study.unpack({**self.direct, field: blob}, "RGB", TOKEN, DEVICE)

    def test_skipped_filter_and_y_drift(self):
        for name in ("denoise", "both"):
            packet = dict(self.direct)
            packet[name + ".bin"] = stage("RGB", name, witness.image())
            with self.assertRaisesRegex(ValueError, "scalar check"):
                study.evaluate(packet, "RGB", TOKEN, DEVICE)
        a = study.unpack(self.direct, "RGB", TOKEN, DEVICE)[3][1].copy()
        a[0, 0] += np.float32(2.5e-6)
        with self.assertRaisesRegex(ValueError, "luma"):
            study.evaluate({**self.direct, "denoise.bin": stage("RGB", "denoise", a)}, "RGB", TOKEN, DEVICE)

    def test_unique_and_fresh_directory(self):
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path).resolve()
            for name, blob in self.direct.items():
                (folder / name).write_bytes(blob)
            self.assertEqual(study.read_batch(folder, "RGB"), self.direct)
            (folder / "extra").write_bytes(b"extra")
            with self.assertRaisesRegex(ValueError, "coverage"):
                study.read_batch(folder, "RGB")
        bad = self.direct["manifest.json"][:-1] + b',"route":"RGB"}'
        with self.assertRaisesRegex(ValueError, "duplicated"):
            study.manifest(bad, "RGB", TOKEN, DEVICE)

    def test_matched_three_not_marginal_counts(self):
        rows = [dict(copy.deepcopy(self.example), route=name) for name in study.ORDER]
        self.assertEqual(study.summarize(rows)["counts"], [4, 4])
        rows[1]["rows"][2]["purple"]["wide5"][0] -= 0.01
        rows[2]["rows"][2]["purple"]["equal3"][0] -= 0.01
        rows[2]["rows"][0]["amplitude"] = 0.0008
        report = study.summarize(rows)
        self.assertEqual(report["counts"], [2, 3])
        self.assertEqual(report["repeated"], [False, True])
        for wrong in (rows[::-1], rows[1:], rows + [rows[-1]]):
            with self.assertRaisesRegex(ValueError, "order"):
                study.summarize(wrong)
