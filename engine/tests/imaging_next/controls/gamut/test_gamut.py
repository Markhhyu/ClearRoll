"""CPU-only counterexamples. The invented CAM16 plane is not a colour reference."""

from fractions import Fraction
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gamut as gb


def doc(value):
    return json.dumps(value, allow_nan=False).encode()


def changed(blob, offset):
    a = bytearray(blob)
    a[offset] ^= 1
    return bytes(a)


def rewrite(blob, path, value):
    top = node = json.loads(blob)
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return doc(top)


def mock_frame():
    n = 40970
    data = {"input.f32": gb.samples(), "complete": b"XMC"}
    src = np.frombuffer(data["input.f32"], "<f4").reshape(n, 3)
    m = np.array([[2.034, -.727, -.307], [-.229, 1.232, -.003], [-.009, -.153, 1.162]])
    m2x = np.array([[.4124, .3576, .1805], [.2126, .7152, .0722], [.0193, .1192, .9505]])
    m2r = np.linalg.inv(m2x)
    k = [.68, 1, 1, .2, 1.93, 37, .69, 1, 1, 110, -np.pi, np.pi/360, 0, 1, 6,
         .7, 1, 2.2, 100, 1.02, .99, .93]
    tab = (np.arange(46080) % 20000) * (150/2**18)
    data["anchor.f32"] = np.r_[m.ravel(), m2x.ravel(), m2r.ravel(), k, tab].astype("<f4").tobytes()
    mat = (src.astype("f8") @ m.astype("<f4").T).astype("<f4")
    cam = np.abs(mat * np.float32(.75))
    backend = dict(gpu="mock", math_mode="mock", gpu_available=True, vulkan_api_version="1.2",
                   working_precision="float32", render_core="native-vulkan")
    request = dict(pv=2, no_film=True, tier="full", long_edge=0, target="sRGB", channels=4,
                   rgba16=True, linear_output=False, export_intent=False, proof_long_edge=0,
                   geometry={}, adjustments={"enabled": False}, local_layers=0, look=False,
                   pair=False, cineon=False, width=4097, height=10, stride=4097, print_cached=False)
    for arm in "XMC":
        transform = dict(source_color_space="ProPhoto RGB", target_color_space="sRGB",
                         source_cctf_mode=1, target_cctf_mode=0, matrix=m.ravel().tolist(),
                         gamut_compress=dict(algorithm="off" if arm == "M" else "cam16ucs",
                            lightness_compression_active=True, cmax_rows=64, cmax_cols=720,
                            m_to_xyz=m2x.ravel().tolist(), m_to_rgb=m2r.ravel().tolist(), k=k))
        prepack = mat if arm == "M" else cam
        rgba = np.full((n, 4), 65535, dtype="<u2")
        rgb = np.clip(prepack.astype("f8"), 0, 1)
        encoded = np.where(rgb <= .0031308, rgb*12.92, 1.055*rgb**(1/2.4)-.055)
        rgba[:, :3] = np.floor(encoded*65535+.5)
        files = {"transform.json": doc(transform), "table.f32": tab.astype("<f4").tobytes(),
                 "caps.json": doc(dict(engine="spektrafilm.native", version="fixture", backend=backend)),
                 "request.json": doc(request), "pixels.u16": rgba.tobytes(), "engine_lost": b"0"}
        files["memory.json"] = doc(dict(pool=dict(pending_bytes=0, pending_buffers=0),
            persistent=dict(sessions=[]),
            pressure=dict(critical_pending=False, critical_events=0, warn_events=0)))
        if arm == "X":
            files["open.json"] = doc(dict(meta=dict(source="<in-process>", width=4097, height=10),
                capabilities=json.loads(files["caps.json"]),
                params=dict(input_color_space="ProPhoto RGB", input_cctf_decoding=False,
                            output_color_space="ProPhoto RGB", output_cctf_encoding=True,
                            camera_ssf_profile="off", auto_exposure=False, exposure_baseline_ev=0),
                detected_input=dict(input_color_space="ProPhoto RGB", input_cctf_decoding=False,
                                    input_color_space_source="caller")))
        else:
            calls = [["spk_view_grade_linear", n, [n, 4097, 10]], ["spk_matmul3", n, [n]]]
            files.update({"grade_input.f32": src.tobytes(), "grade.f32": src.tobytes(),
                          "settings.f32": bytes(256), "matrix_input.f32": src.tobytes(),
                          "transpose.f32": m.T.astype("<f4").tobytes(), "matrix.f32": mat.tobytes()})
            if arm == "C":
                calls.append(["spk_cam16ucs_compress", n, [n, 64, 720, 1]])
                files.update({"cam16_input.f32": mat.tobytes(), "cam16.f32": cam.tobytes(),
                              "m2x.f32": m2x.astype("<f4").tobytes(),
                              "m2r.f32": m2r.astype("<f4").tobytes(),
                              "k.f32": np.asarray(k, dtype="<f4").tobytes(),
                              "bound.f32": files["table.f32"]})
            calls.append(["spk_view_pack", n, [n, 0, 16, 4, 0]])
            files["trace.json"] = doc(dict(gpu="mock", api="1.2", math_mode="mock",
                    device_lost=False, pending_bytes=0, pending_buffers=0, calls=calls,
                    warn_events=0, critical_events=0, critical_pending=False))
            files.update({"pack_input.f32": prepack.tobytes(), "pack.u16": rgba.tobytes()})
        data.update({arm+"/"+key: value for key, value in files.items()})
    return data


class GamutControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = mock_frame()

    def test_frozen_neighbourhood_against_rational_positions(self):
        buf = np.frombuffer(self.case["input.f32"], "<f4").reshape(10, 4097, 3)
        for row, values in enumerate(buf):
            self.assertTrue(np.any(values[:-1] != values[1:], axis=1).all())
            center = ((1860249, -1507514, 11889578), (1859671, -1508078, 11889023))[row//5]
            step = [(1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                    (1, Fraction(282, 289), Fraction(555, 578))][row % 5]
            for col in (0, 1, 2047, 2048, 2049, 4095, 4096):
                expected = [float(Fraction(x, 10**8) + Fraction(col-2048, 2048000)*d)
                            for x, d in zip(center, step, strict=True)]
                self.assertEqual(values[col].tobytes(), struct.pack("<3f", *expected))

    def test_pack_boundaries(self):
        # Two sides of the sRGB knee, neutral grey, and hard domain endpoints.
        rgb = np.array([[-.25, 0, 1.01], [.003, .0032, 1], [.18]*3], dtype="<f4")
        np.testing.assert_array_equal(gb.codes(rgb), [[0, 0, 65535], [2540, 2708, 65535],
                                                      [30235, 30235, 30235]])
        cut = np.float32(.0031308)
        below = np.nextafter(cut, np.float32(0))
        above = np.nextafter(cut, np.float32(1))
        values = gb.srgb([below, cut, above])
        self.assertEqual(values[0], 12.92*float(below))
        self.assertEqual(values[1], 12.92*float(cut))
        self.assertAlmostEqual(values[2], 1.055*math.pow(float(above), 1/2.4)-.055, places=14)
        np.testing.assert_array_equal(gb.codes([below, cut, above]), [2651]*3)

    def test_positive_and_cold_replay(self):
        self.assertEqual(gb.check(self.case)["positions"], 40970)
        opened = rewrite(self.case["X/open.json"], ["capabilities", "backend", "session_cache"],
                         {"hits": 5, "setup_cam16": 1})
        self.assertEqual(gb.check({**self.case, "X/open.json": opened})["positions"], 40970)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            gb.fixture(base / "fixtures")
            for cold in ("a", "b"):
                for key, value in self.case.items():
                    p = base / cold / key
                    p.parent.mkdir(exist_ok=True, parents=True)
                    p.write_bytes(value)
            self.assertEqual(gb.verify(base/"fixtures", base/"a", base/"b")["cold_runs"], 2)
            with self.assertRaises(ValueError):
                gb.verify(base/"fixtures", base/"a", base/"a")
            for arm in "XMC":
                key = arm+"/caps.json"
                (base/"b"/key).write_bytes(rewrite(self.case[key], ["version"], "changed"))
            (base/"b"/"X"/"open.json").write_bytes(
                rewrite(self.case["X/open.json"], ["capabilities", "version"], "changed"))
            with self.assertRaisesRegex(ValueError, "cold replay drift"):
                gb.verify(base/"fixtures", base/"a", base/"b")

    def test_wrong_path_and_request(self):
        for name, path, value in (
            ("X/request", ["pv"], 1), ("M/request", ["stride"], 4100),
            ("C/request", ["geometry"], {"crop": {"width": .99}}),
            ("X/open", ["params", "input_cctf_decoding"], True),
            ("X/open", ["capabilities"], {}), ("X/open", ["capabilities", "version"], "wrong"),
            ("X/open", ["capabilities", "backend", "gpu"], "wrong"),
            ("M/transform", ["gamut_compress", "algorithm"], "cam16ucs"),
            ("M/trace", ["calls", 1, 0], "spk_cctf_decode_matmul3"),
            ("C/trace", ["calls", 2, 2, 3], 0), ("C/trace", ["calls", 1, 1], 40969),
            ("C/trace", ["calls", 2, 0], "spk_matmul3"),
            ("C/trace", ["calls", 3, 2, 1], 1), ("C/trace", ["device_lost"], True),
            ("M/trace", ["pending_bytes"], 4), ("X/memory", ["pool", "pending_bytes"], 1),
            ("M/memory", ["pool", "pending_buffers"], 1), ("C/trace", ["warn_events"], 1),
            ("C/transform", ["matrix"], np.eye(3).ravel().tolist()),
            ("C/transform", ["gamut_compress", "k", 15], 0),
        ):
            key = name+".json"
            with self.subTest(key=key, path=path), self.assertRaises(ValueError):
                gb.check({**self.case, key: rewrite(self.case[key], path, value)})

    def test_actual_bindings_single_codes_and_lost_neighbours(self):
        for key in ("C/bound.f32", "C/table.f32", "C/k.f32", "C/m2x.f32", "C/m2r.f32",
                    "M/transpose.f32", "C/grade.f32", "C/matrix_input.f32", "M/pack_input.f32",
                    "C/cam16_input.f32", "C/pack.u16", "X/pixels.u16", "anchor.f32"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                gb.check({**self.case, key: changed(self.case[key], 2048*8 if key.endswith("u16") else -1)})
        src = self.case["input.f32"]
        for blob in (src[12:], src[:12]+src[:-12], src[4097*12:]+src[:4097*12],
                     np.maximum(np.frombuffer(src, "<f4"), 0).tobytes()):
            with self.assertRaises(ValueError):
                gb.check({**self.case, "input.f32": blob})
        for key in ("complete", "C/trace.json", "C/cam16.f32", "M/matrix.f32", "M/memory.json"):
            with self.assertRaises(ValueError):
                gb.check({k: b for k, b in self.case.items() if k != key})
        for arm in "XMC":
            with self.assertRaises(ValueError):
                gb.check({**self.case, arm+"/engine_lost": b"1"})

    def test_one_code_cannot_fake_activation(self):
        for scope in (slice(None), slice(2048, 2049), (2048, 0)):
            bad = self.case.copy()
            pre = np.frombuffer(bad["C/cam16.f32"], "<f4").reshape(-1, 3).copy()
            rgba = np.frombuffer(bad["C/pack.u16"], "<u2").reshape(-1, 4).copy()
            pre[scope] = np.frombuffer(bad["M/matrix.f32"], "<f4").reshape(-1, 3)[scope]
            rgba[scope] = np.frombuffer(bad["M/pack.u16"], "<u2").reshape(-1, 4)[scope]
            rgba[2048, 0] += 1
            bad["C/cam16.f32"] = bad["C/pack_input.f32"] = pre.tobytes()
            bad["X/pixels.u16"] = bad["C/pixels.u16"] = bad["C/pack.u16"] = rgba.tobytes()
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, "invalid CAM16 activation"):
                gb.check(bad)
        bad = self.case.copy()
        wrong = changed(bad["C/pixels.u16"], 2048*8)
        bad["X/pixels.u16"] = bad["C/pixels.u16"] = bad["C/pack.u16"] = wrong
        with self.assertRaisesRegex(ValueError, "inconsistent repeated centers"):
            gb.check(bad)

    def test_common_wrong_table_matrix_and_pack(self):
        bad = {k: bytes(len(v)) if k.endswith(("/bound.f32", "/table.f32")) else v
               for k, v in self.case.items()}
        bad["anchor.f32"] = bad["anchor.f32"][:49*4] + bytes(46080*4)
        with self.assertRaises(ValueError):
            gb.check(bad)
        bad = self.case.copy()
        identity = np.eye(3)
        for arm in "XMC":
            key = arm+"/transform.json"
            bad[key] = rewrite(bad[key], ["matrix"], identity.ravel().tolist())
        bad["anchor.f32"] = identity.astype("<f4").tobytes() + bad["anchor.f32"][36:]
        bad["M/transpose.f32"] = bad["C/transpose.f32"] = bad["anchor.f32"][:36]
        with self.assertRaises(ValueError):
            gb.check(bad)
        for arm in "MC":
            source = np.frombuffer(self.case[arm+"/pack_input.f32"], "<f4").reshape(-1, 3)
            for values in (np.clip(source, 0, 1)*65535, gb.codes(gb.codes(source)/65535),
                           gb.codes(source)[:, ::-1]):
                bad = self.case.copy()
                packed = np.full((40970, 4), 65535, dtype="<u2")
                packed[:, :3] = values
                bad[arm+"/pixels.u16"] = bad[arm+"/pack.u16"] = packed.tobytes()
                if arm == "C":
                    bad["X/pixels.u16"] = packed.tobytes()
                with self.assertRaises(ValueError):
                    gb.check(bad)

    def test_shadow_fails_closed(self):
        source = gb.VIEW.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"probe"
            gb.shadow(folder)
            text = (folder/"gamut_view.inc").read_text(encoding="utf8")
            self.assertIn("bool gamut_process(", text)
            self.assertEqual(text.count("::gb::observe("), 12)
            self.assertNotIn("gpu->dispatch(", text)
            with self.assertRaises(FileExistsError):
                gb.shadow(folder)
        for altered in (source + b"\n", source.replace(b"spk_matmul3", b"spk_bad", 1)):
            with self.assertRaises(ValueError):
                gb.instrument(altered)
