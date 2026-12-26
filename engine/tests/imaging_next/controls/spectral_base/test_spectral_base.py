"""No GPU or measured material. Reject false positives before collecting anything."""

import copy
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spectral_base as sb
import spectral_inputs as si
import spectral_record as sr
import spectral_source as ss

DEVICE = "simulation"
REG = "4" * 64


def independent_scene():
    patches = [
        (0, 0, 0),
        (0.184,) * 3,
        (1, 1, 1),
        (4, 3, 2),
        (0.55, 0.29, 0.17),
        (0.01860249, -0.01507514, 0.11889578),
        (0.01859671, -0.01508078, 0.11889023),
        (0.002, 0.003, 0.001),
    ]
    output = bytearray()
    for y in range(48):
        for x in range(64):
            pixel = (x / 63, y / 47, ((37 * x + 23 * y) % 79) / 78)
            if y < 8:
                pixel = (0.184 * 2 ** (-10 + 15 * x / 63),) * 3
            elif y < 16:
                pixel = patches[x // 8]
            output.extend(struct.pack("<3f", *pixel))
    return bytes(output)


SCENE = independent_scene()
SPECTRUM = np.linspace(0.5, 1.5, 81)
# Synthetic linear ramps in both coordinates. Deliberately not a real 50D table.
U, V = np.indices((192, 192)) / 191
TABLE = np.stack((1 + U, 2 + V, 3 + U + 2 * V), axis=-1).astype("<f8")
INPUTS = {
    "wavelengths": si.BANDS,
    "light": SPECTRUM,
    "matrix": np.diag([0.95, 1, 0.8]),
    "print_matrix": np.diag([1.05, 1, 1.1]),
    "sensitivity": np.arange(1, 244).reshape(81, 3),
    "weights": np.arange(1, 244).reshape(81, 3) * SPECTRUM[:, None],
}


def memory(i):
    record = {
        "negatives": int(i == 1),
        "cached_view_bytes": 0,
        "source_bytes": 36864 * int(i < 2),
        "cached_negative_bytes": 36864 * int(i == 1),
        "print_exposure_map_bytes": 0,
    }
    item = dict(**record, session_id="s1", residency_suspended=False, suspended_bytes=0)
    return {
        "suspended_bytes": 0,
        "persistent": dict(**record, sessions=[item] if i != 2 else []),
        "pool": {
            "pending_bytes": 0,
            "pending_buffers": 0,
            "audit": {"reclaim_while_encoding": 0, "over_releases": 0, "live_underflows": 0},
        },
        "pressure": {"warn_events": 0, "critical_events": 0, "critical_pending": False},
    }


def mock_run(role):
    packed = np.arange(48 * 64 * 4, dtype="<u2").reshape(48, 64, 4)
    packed[:, :, 3] = 65535
    stderr = b"vulkan dispatch: batched\n"
    data = {
        "packed.u16": packed.tobytes(),
        "params.json": sb.canonical(sb.FIXED),
        "scene.f32": SCENE,
        "stderr.txt": stderr,
    }
    if role == "X":
        caps = {
            "engine": "spektrafilm.native",
            "version": "spektrafilm-native 0.1.0 (fixed, math=probed)",
            "schema_version": 1,
            "transport_version": 1,
            "backend": {
                "host": "native",
                "math_mode": "Vulkan probe passed (precise product + fused fma; full shader parity pending)",
                "session_cache": {"enabled": False, "entries": 0, "max_entries": 0},
                "gpu": DEVICE,
                "gpu_available": True,
                "working_precision": "float32",
                "render_core": "native-vulkan",
                "spectral": "native",
                "vulkan_api_version": "1.2",
            },
        }
        opened = {
            "params": sb.ACTIVE,
            "capabilities": caps,
            "coupler_monotone_scale": 1,
            "session_id": "s1",
            "meta": {"source": "<in-process>", "width": 64, "height": 48},
            "detected_input": {
                "input_color_space": si.PROPHOTO,
                "input_cctf_decoding": False,
                "input_color_space_source": "caller",
            },
        }
        progress = {
            "done": True,
            "cancelled": False,
            "pct": 100,
            "progress_id": "p2",
            "stage": "scanning.cctf",
            "auto_exposure_ev": None,
            "node_times": dict.fromkeys(sb.NODES, 0.125),
            "memory_pressure_critical": False,
        }
        data["stdout.txt"] = sb.canonical({"api": "spk_render", "tier": "full", "code": 0})
        data["stderr.txt"] += b"".join(sb.canonical({k: v, "ms": 0}) + b"\n" for k, v in sb.TRACES)
        data["progress_id"] = b"p2"
        for k, v in {
            "fresh": memory(0),
            "held": memory(1),
            "closed": memory(2),
            "open": opened,
            "progress": progress,
            "before": sb.ACTIVE,
            "after": sb.ACTIVE,
            "capabilities": caps,
        }.items():
            data[k + ".json"] = sb.canonical(v)
    else:
        data["stdout.txt"] = sb.canonical(
            {"params": sb.ACTIVE, "model": "hanatos2025", "gpu": DEVICE, "api": "1.2", "minilab": True}
        )
        for name, i in zip(sb.STAGES, (1, 1, 1, 1, 2, 3, 3, 4, 4, 5, 5, 6), strict=True):
            data[name + ".f32"] = (np.arange(9216, dtype="<f4") + i).tobytes()
        data["print_output.f32"] = (packed[:, :, :3].astype("<f4") / np.float32(65535)).tobytes()
        data["grey_exposure.f64"] = si.grey(INPUTS["matrix"], TABLE).astype("<f8").tobytes()
        data["grey_print_gain.f64"] = np.full(3, 1.75, dtype="<f8").tobytes()
        if role == "W":
            for name, v in dict(
                **INPUTS, lut=TABLE, diffusion=[16, 30, 200, 0.06, 1], pitch=[35000 / 64]
            ).items():
                data[name + ".f64"] = np.asarray(v, "<f8").tobytes()
            data["log_e.f32"] = np.log10(np.arange(1, 9217, dtype="<f4")).astype("<f4").tobytes()
    return data


def observed(role, values=None):
    return sb.verify(mock_run(role) if values is None else values, role, DEVICE, SCENE, INPUTS)


def edit(data, filename, path, value):
    record = sb.decode(data[filename])
    part = record
    for step in path[:-1]:
        part = part[step]
    part[path[-1]] = value
    return {**data, filename: sb.canonical(record)}


class Records(unittest.TestCase):
    def test_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records = []
            for i, role in enumerate(sb.ORDER, 1):
                data = mock_run(role)
                folder = root / f"{i:02}-{role}"
                folder.mkdir()
                for k, buf in data.items():
                    (folder / k).write_bytes(buf)
                records.append(sr.arm(i, role, REG, records, data, DEVICE, SCENE, INPUTS))
            signed = sr.seal(records, REG)
            (root / "receipt.json").write_bytes(signed)
            args = (root, root, REG, sb.digest(signed), sb.digest(SCENE), DEVICE)
            with patch.object(sr, "material", return_value=INPUTS):
                self.assertEqual(sr.replay(*args)["arms"], 6)
                for idx in (2, 3, 4, 5):
                    bad = list(args)
                    bad[idx] = "f" * 64
                    with self.subTest(idx=idx), self.assertRaises(ValueError):
                        sr.replay(*bad)
                (folder / "extra").write_bytes(b"x")
                with self.assertRaises(ValueError):
                    sr.replay(*args)
            for bad in (records[:-1], records[::-1], records[:4] + records[:2]):
                with self.assertRaises(ValueError):
                    sr.seal(bad, REG)

    def test_reject_order_and_state(self):
        x, r, w = map(observed, "XRW")
        for prior, row in (([], r), ([x], w), ([x, r, w], r), ([x, r, w, w, r, x], x)):
            with self.assertRaises(ValueError):
                sb.same(prior, row)
        wrong = copy.deepcopy(w)
        wrong["values"]["film_couplers.f32"] = "0" * 64
        with self.assertRaises(ValueError):
            sb.same([x, r], wrong)
        with self.assertRaises(ValueError):
            sb.same([x], {**r, "params": "1" * 64})
        with self.assertRaises(ValueError):
            sb.same([x, r, w], {**w, "grey_error": 2})
        with self.assertRaises(ValueError):
            sb.same([x], {**r, "values": {**r["values"], "packed.u16": "9" * 64}})

    def test_intake(self):
        for role in "XRW":
            data = mock_run(role)
            for k in data:
                with self.subTest(role=role, k=k), self.assertRaises(ValueError):
                    observed(role, {other: v for other, v in data.items() if k != other})
            for k, buf in (
                ("scene.f32", np.frombuffer(SCENE, "<f4").clip(0, 1).tobytes()),
                ("packed.u16", data["packed.u16"][:-1] + b"\0"),
                ("parameters", b""),
                ("params.json", sb.canonical(dict(sb.FIXED, auto_exposure=True))),
                ("stderr.txt", data["stderr.txt"] + b"error\n"),
            ):
                with self.subTest(role=role, k=k), self.assertRaises(ValueError):
                    observed(role, {**data, k: buf})
        for bad in (b'{"a":0,"a":1}', b'{"n":NaN}', b'{"a":[{"r":1,"r":1}]}', b"[]", b'{"a":1e999}'):
            with self.assertRaises(ValueError):
                sb.decode(bad)

    def test_public(self):
        data = mock_run("X")
        for k, field, bad in (
            ("open", ["detected_input", "input_cctf_decoding"], True),
            ("open", ["meta", "height"], 64),
            ("open", ["params", "print_stock"], "other"),
            ("before", ["grain_seed"], None),
            ("after", ["film_stock"], "other"),
            ("open", ["capabilities", "backend", "working_precision"], "float16"),
            ("capabilities", ["backend", "gpu"], "other"),
            ("capabilities", ["backend", "gpu_available"], 1),
            ("progress", ["done"], 1),
            ("progress", ["node_times", "printing.minilab"], -1),
            ("progress", ["node_times", "extra"], 0),
            ("progress", ["node_times"], {}),
            ("progress", ["auto_exposure_ev"], 0),
            ("progress", ["memory_pressure_critical"], True),
            ("fresh", ["persistent", "negatives"], 1),
            ("fresh", ["persistent", "source_bytes"], 0),
            ("held", ["persistent", "cached_negative_bytes"], 0),
            ("held", ["persistent", "negatives"], True),
            ("held", ["pool", "audit", "reclaim_while_encoding"], 1),
            ("held", ["persistent", "sessions", 0, "session_id"], "s9"),
            ("closed", ["pressure", "critical_events"], 1),
            ("closed", ["pool", "pending_bytes"], 1),
            ("closed", ["persistent", "sessions"], [{}]),
            ("closed", ["suspended_bytes"], 12),
        ):
            with self.subTest(k=k, field=field), self.assertRaises(ValueError):
                observed("X", edit(data, k + ".json", field, bad))
        with self.assertRaises(ValueError):
            observed("X", {**data, "stderr.txt": data["stderr.txt"].replace(b"promote_begin", b"film")})

    def test_realization(self):
        data = mock_run("W")
        for k, v in (("minilab", False), ("model", "other"), ("gpu", "other"), ("api", 1.2)):
            with self.assertRaises(ValueError):
                observed("W", edit(data, "stdout.txt", [k], v))
        for k in sb.ACTIVE:
            with self.subTest(k=k), self.assertRaises(ValueError):
                observed("W", edit(data, "stdout.txt", ["params", k], None))
        for key, buf in (
            ("film_couplers.f32", data["film_log_and_curves.f32"]),
            ("film_blurs.f32", data["print_glare.f32"]),
            ("log_e.f32", data["film_scale_and_expose.f32"]),
            ("grey_exposure.f64", data["grey_print_gain.f64"]),
            ("grey_print_gain.f64", data["grey_exposure.f64"]),
            ("matrix.f64", data["print_matrix.f64"]),
            ("print_matrix.f64", data["matrix.f64"]),
            ("weights.f64", data["sensitivity.f64"]),
            ("lut.f64", TABLE.transpose(1, 0, 2).tobytes()),
            ("wavelengths.f64", si.BANDS[::-1].tobytes()),
            ("light.f64", (SPECTRUM * 5).tobytes()),
            ("weights.f64", (INPUTS["weights"] * SPECTRUM[:, None]).tobytes()),
            ("sensitivity.f64", (INPUTS["sensitivity"] / 5).tobytes()),
            ("pitch.f64", np.array([500.0]).tobytes()),
            ("diffusion.f64", bytes(40)),
        ):
            with self.subTest(k=key), self.assertRaises(ValueError):
                observed("W", {**data, key: buf})
        for k in (*sb.RAW, *sb.WIT):
            dtype = "<f4" if k.endswith(".f32") else "<f8"
            buf = np.frombuffer(data[k], dtype).copy()
            buf[-1] = np.nan
            with self.subTest(k=k), self.assertRaises(ValueError):
                observed("W", {**data, k: buf.tobytes()})

    def test_log_and_pack(self):
        data = mock_run("W")
        for wrong in (
            SCENE,
            (-np.frombuffer(data["log_e.f32"], "<f4")).tobytes(),
            np.frombuffer(data["log_e.f32"], "<f4").reshape(-1, 3)[:, ::-1].tobytes(),
        ):
            with self.assertRaises(ValueError):
                observed("W", {**data, "log_e.f32": wrong})
        for role in ("W", "R"):
            d = mock_run(role)
            altered = bytearray(d["packed.u16"])
            altered[212] ^= 1
            with self.assertRaises(ValueError):
                observed(role, {**d, "packed.u16": bytes(altered)})
        clipped = np.array([[[-1.0, 0.5, 2.0]]], dtype="<f4")
        sb.check_pack(clipped, np.array([[[0, 32768, 65535, 65535]]]))
        with self.assertRaises(ValueError):
            sb.check_pack(clipped, np.array([[[0, 32767, 65535, 65535]]]))
        sb.check_log(clipped, np.log10([[[1e-10, 0.5, 2.0]]]))

    def test_hidden_fault(self):
        x = mock_run("X")
        with self.assertRaises(ValueError):
            observed("X", edit(x, "held.json", ["pool", "audit", "VkResult"], -4))
        for role in "XRW":
            data = mock_run(role)
            for buf in (data["stderr.txt"].rstrip(), data["stderr.txt"].replace(b"\n", b"\r\r\n")):
                with self.assertRaises(ValueError):
                    observed(role, {**data, "stderr.txt": buf})
            observed(role, {**data, "stderr.txt": data["stderr.txt"].replace(b"\n", b"\r\n")})
        w = mock_run("W")
        after = bytearray(w["film_log_and_curves.f32"])
        after[:4] = struct.pack("<f", 0.0)
        w["film_log_and_curves.f32"] = bytes(after)
        after[:4] = struct.pack("<f", -0.0)
        w["film_couplers.f32"] = w["film_grain.f32"] = bytes(after)
        with self.assertRaisesRegex(ValueError, "contrast"):
            observed("W", w)

    def test_caps(self):
        x = mock_run("X")
        for key, datum in [
            (["backend", "math_mode"], "Vulkan probe failed"),
            (["backend", "session_cache", "entries"], 1),
            (["engine"], "other"),
            (["backend", "host"], "third"),
            (["version"], "other"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                observed("X", edit(x, "capabilities.json", key, datum))
        alt = "Vulkan probe passed (exact Dekker split product; fma residual differs at index 2; full shader parity pending)"
        d = edit(x, "capabilities.json", ["backend", "math_mode"], alt)
        with self.assertRaises(ValueError):
            observed("X", d)
        observed("X", edit(d, "open.json", ["capabilities", "backend", "math_mode"], alt))
        with self.assertRaises(ValueError):
            observed("X", edit(x, "progress.json", ["strip_segments"], [1]))
        with self.assertRaises(ValueError):
            sb.same(
                [observed(r) for r in "XRWWR"],
                observed("X", edit(x, "open.json", ["coupler_monotone_scale"], 0.91)),
            )

    def test_swapped_patches(self):
        for role in "XRW":
            d = mock_run(role)
            scene = np.frombuffer(d["scene.f32"], "<f4").copy().reshape(48, 64, 3)
            scene[8:16, 40:56] = np.roll(scene[8:16, 40:56], 8, axis=1)
            d["scene.f32"] = scene.tobytes()
            with self.assertRaises(ValueError):
                sb.verify(d, role, DEVICE, d["scene.f32"], INPUTS)


class Independent(unittest.TestCase):
    def test_mitchell_linear(self):
        for matrix in (INPUTS["matrix"], INPUTS["print_matrix"]):
            tri = matrix @ np.full(3, 0.184)
            x, y, _ = tri / sum(tri)
            expected = np.array(
                [1 + (1 - x) ** 2, 2 + y / (1 - x), 3 + (1 - x) ** 2 + 2 * y / (1 - x)]
            ) * sum(tri)
            self.assertTrue(np.allclose(si.grey(matrix, TABLE), expected, rtol=0, atol=2e-14))

    def test_cat(self):
        m = np.array([[2.0, 0.3, 0.4], [-0.1, 1, 0.02], [0.5, 0.4, 1.4]])
        t = si.adapt([0.3, 0.3], [0.2, 0.4], m)
        self.assertTrue(np.allclose(t @ [1, 1, 4 / 3], [0.5, 1, 1], rtol=0, atol=1e-14))
        with self.assertRaises(ValueError):
            si.close(t, t.T, "orientation")
        for v in (1, 1e-10, 0):
            si.close(np.array(v + 1e-12), np.array(float(v)), "near")
            with self.assertRaises(ValueError):
                si.close(np.array(v + 1e-10), np.array(float(v)), "outside")

    def test_illuminant(self):
        x = np.arange(81)
        c = {
            "colour/cmfs_1931_2deg": np.stack((0.7 + x / 81, np.ones(81), 0.7 + x[::-1] / 81), axis=1),
            "colour/sd_illuminant/D55": SPECTRUM,
            "colour/cat/CAT16": np.eye(3),
            "spectral/wavelengths": si.BANDS,
        }
        for space in ("ProPhoto RGB", "sRGB"):
            name = "colour/cs/" + space
            c[name + "/whitepoint"] = [0.3, 0.3]
            c[name + "/matrix_RGB_to_XYZ"] = np.eye(3)
        p = {
            "info": {"stock": "kodak_vision3_50d", "reference_illuminant": "D55"},
            "data": {
                "hanatos2025_adaptation_window_params": [415, 5, 680, 3],
                "log_sensitivity": np.log10(INPUTS["sensitivity"]),
                "wavelengths": si.BANDS.copy(),
            },
        }
        actual = si.reconstruct(c, p)
        si.close(actual["sensitivity"], INPUTS["sensitivity"], "log")
        self.assertAlmostEqual(actual["light"].mean(), 1)
        self.assertAlmostEqual(si.optical_window([415, 5, 680, 3])[7], 0.5)
        self.assertAlmostEqual(si.optical_window([415, 5, 680, 3])[60], 0.5)
        si.close(SPECTRUM @ actual["weights"], SPECTRUM @ actual["sensitivity"], "white")
        with self.assertRaises(ValueError):
            si.close(SPECTRUM @ actual["weights"], (SPECTRUM * SPECTRUM) @ actual["weights"], "double")
        with self.assertRaises(ValueError):
            si.optical_window([415, 0, 655, 3])
        p["data"]["wavelengths"][0] = 381
        with self.assertRaises(ValueError):
            si.reconstruct(c, p)

    def test_packed_precision(self):
        x = np.array([0.2456, 0.3323], dtype="<f4")
        y = np.array([0.2431, 0.3101], dtype="<f4")
        m = np.diag([0.97, 1, 1.06]).astype("<f2")
        si.close(
            si.adapt(x, y, m),
            si.adapt(x.astype(float), y.astype(float), m.astype(float)),
            "before conversion",
        )

    def test_blob(self):
        def blob(n=b"a", off=232, dt=0):
            hdr = struct.pack("<4s3I", b"SPKR", 1, 2, 0)

            def item(name, start, dtype=0):
                return struct.pack("<64s6I2Q", name, dtype, 1, 1, 0, 0, 0, start, 8)

            return hdr + item(b"b", 224) + item(n, off, dt) + struct.pack("<2d", 1, 2)

        self.assertEqual(si.unpack(blob())["a"].item(), 2)
        for bad in (
            blob(b"b"),
            blob(off=224),
            blob(off=223),
            blob(off=10),
            blob(dt=4),
            blob(dt=8),
            blob()[:-1],
        ):
            with self.assertRaises(ValueError):
                si.unpack(bad)

    def test_source(self):
        with self.assertRaises(ValueError):
            ss.after("aaaa", "aa", "x")
        with self.assertRaises(ValueError):
            ss.after("zzz", "aa", "x")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stage.cpp"
            path.write_bytes(b"unregistered")
            with self.assertRaises(ValueError):
                ss.witness(path)


if __name__ == "__main__":
    unittest.main()
