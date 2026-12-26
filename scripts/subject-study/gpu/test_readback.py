"""Synthetic parser and locality controls. Does not require a build or device."""

import json
import tempfile
import unittest
from pathlib import Path

import diagnostics as d
import numpy as np
import subject_frames as fs
from make_observer import instrument


def fake_out(arm):
    seq = ["Vulkan 1.2 synthetic"]
    for w, h in d.SIZES[arm]:
        seq.append(f"{w}x{h}")
        for name in d.NAMES[arm]:
            near = "0" if name == "empty record" else format(float(np.float32(0.09)), ".9g")
            leak = arm == "M" and name in ("refined", "empty record", "inverse erase")
            far = format(float(np.float32(3.4e-05)), ".9g") if leak else "0"
            seq.append(f"{name} near={near} far={far} far_pixels={int(leak)}")
    if arm == "R":
        seq.append("PV2 subject locality: 4 sizes passed")
    return ("\r\n".join(seq) + "\r\n").encode()


def fake_err(arm, reverse=False):
    def transfer(label, n):
        return json.dumps(
            {
                "vulkan_transfer": label,
                "bytes": n,
                "elapsed_ms": 0.1,
                "upload_staging_bytes": 0,
                "read_staging_bytes": 0,
            }
        )

    submit = json.dumps({"vulkan_batch": "submit", "dispatches": 1, "elapsed_ms": 0.1})
    seq = [d.BATCHED, d.FALLBACK]
    for w, h in d.SIZES[arm]:
        grid = 1572864 if w == 768 else 2797568
        if arm == "M":
            masks = [98304, 98304 + grid, 98304, grid, grid, 98304, grid]
        else:
            masks = [
                98304,
                98304 + grid,
                98304,
                98348,
                98304,
                98304,
                98348,
                98392,
                98392,
                grid + 98348,
                grid + 98304,
                98304,
                98348,
            ]
        if reverse:
            masks[-2:] = masks[-2:][::-1]
        for i, mask in enumerate(masks):
            seq.extend(transfer("upload", n) for n in (w * h * 12, 1024 if i == 1 else 512, mask, 4))
            if (w, h) == d.SIZES[arm][0] and i == 0:
                seq.extend(
                    [
                        transfer("upload", 2048),
                        json.dumps({"vulkan_pipeline": "spk_math_probe", "bindings": 2, "create_ms": 0.1}),
                        submit,
                        transfer("read", 1024),
                        json.dumps({"vulkan_pipeline": d.PIPELINE, "bindings": 5, "create_ms": 0.1}),
                    ]
                )
            seq.extend([submit, transfer("read", w * h * 12)])
    return ("\r\n".join(seq) + "\r\n").encode()


def fixtures(arm):
    frames = {k: np.full((1, 5, 3), 0.18, dtype="<f4") for k in fs.KEYS}
    for k in ("painted", "paired"):
        frames[k][0, 0] -= 0.08
    frames["erased"][0, 1] += 0.08
    if arm == "M":
        for k in ("painted", "empty", "erased"):
            frames[k][0, -1, 0] += 0.00001
    return frames


class Checks(unittest.TestCase):
    near = np.array([[True, True, False, False, False]])
    far = np.array([[False, False, False, True, True]])

    def test_controls(self):
        for arm, code, dispatch, total in (("M", 2, 14, 197438976), ("R", 0, 52, 537225780)):
            self.assertEqual(len(d.outcome(arm, code, fake_out(arm), "synthetic")), len(d.SIZES[arm]))
            counters = d.trace(arm, fake_err(arm))
            self.assertEqual(d.trace(arm, fake_err(arm, True)), counters)
            self.assertEqual((counters["math_dispatches"], counters["math_bytes"]), (1, 1024))
            self.assertEqual((counters["dispatches"], counters["bytes"]), (dispatch, total))
            self.assertEqual(
                fs.size_result(arm, fixtures(arm), self.near, self.far)["refined"]["far_pixels"],
                int(arm == "M"),
            )
        with self.assertRaises(ValueError):
            instrument(b"namespace {\n", "M")

    def test_float32_threshold(self):
        for name in (b"refined", b"inverse erase"):
            for exact in (0.011, 0.05):
                old = name + b" near=0.0900000036"
                new = name + b" near=" + format(float(np.float32(exact)), ".9g").encode()
                with self.assertRaises(ValueError):
                    d.outcome("R", 0, fake_out("R").replace(old, new, 1), "synthetic")
        fake = fake_out("R").replace(
            b"refined vs empty record near=0.0900000036", b"refined vs empty record near=0.125", 1
        )
        with self.assertRaises(ValueError):
            d.outcome("R", 0, fake, "synthetic")
        for key in ("painted", "erased"):
            frames = fixtures("R")
            x = 0 if key == "painted" else 1
            for a in frames.values():
                a[:] -= np.float32(0.18)
            frames[key][0, x] = (-1 if x == 0 else 1) * np.float32(0.05)
            with self.assertRaises(ValueError):
                fs.size_result("R", frames, self.near, self.far)

    def test_process(self):
        import replay

        with tempfile.TemporaryDirectory() as name:
            case = Path(name)
            (case / "rgb").mkdir()
            out, err = fake_out("M"), fake_err("M")
            (case / "stdout").write_bytes(out)
            (case / "stderr").write_bytes(err)
            record = {"role": "UM", "exit": 2, "seconds": 1, "stdout": len(out), "stderr": len(err)}
            rec = case / "run.json"
            rec.write_text(json.dumps(record), encoding="ascii")
            self.assertEqual(replay.load(case, "UM", "synthetic")[0], out)
            for patch in (
                {"exit": 0},
                {"role": "OM"},
                {"seconds": True},
                {"seconds": -1},
                {"seconds": 60},
                {"stderr": len(err) - 1},
                {"stdout": len(out) + 1},
                {"ok": True},
            ):
                rec.write_text(json.dumps({**record, **patch}), encoding="ascii")
                with self.assertRaises(ValueError):
                    replay.load(case, "UM", "synthetic")

    def test_stdout(self):
        m = fake_out("M")
        for changed in (
            m[:-2],
            m + m,
            m.replace(b"720", b"721", 1),
            m.replace(b"paired", b"refined", 1),
            m.replace(b"=1\r", b"=0\r", 1),
            m.replace(b"near=0.09", b"near=nan", 1),
            m.replace(b".09", b".0001", 1),
            m.replace(b"=1\r", b"=2\r", 1),
            m.replace(b"synthetic", b"other"),
            m.replace(b"\r\n", b"\n"),
        ):
            with self.assertRaises(ValueError):
                d.outcome("M", 2, changed, "synthetic")
        for arm, code in (("M", 0), ("M", 1), ("R", 2), ("R", False)):
            with self.assertRaises(ValueError):
                d.outcome(arm, code, fake_out(arm), "synthetic")
        with self.assertRaises(ValueError):
            d.outcome("R", 0, fake_out("R").replace(b"passed", b"pass"), "synthetic")

    def test_trace(self):
        m = fake_err("M")
        fallback = d.FALLBACK.encode() + b"\r\n"
        for changed in (
            m[:-1],
            m + fallback,
            m.replace(fallback, b""),
            m.replace(fallback, b"cache hit\r\n"),
            m.replace(b"compute", b"other") + b"device lost\r\n",
            m.replace(b"spk_view", b"spk_old"),
            m.replace(b"spk_math_probe", b"spk_other_probe"),
            m.replace(b"2048", b"2049", 1),
            m.replace(b"98304", b"98308", 1),
            m.replace(b"2895872", b"98304", 1),
            m.replace(b"512", b"1024", 1),
            m.replace(b"1024", b"512", 2),
            m.replace(b'"bytes": 4,', b'"bytes": 40,', 1),
            m + b'{"vulkan_batch":"budget","pixels":1,"submit_ms":1,"dispatches":1}\r\n',
            m + m.splitlines(keepends=True)[6],
            b"".join(
                line for line in m.splitlines(keepends=True) if b'"upload"' not in line or b"2048" in line
            ),
            m.replace(b"1024", b"1000", 1),
            m.replace(b'"bindings": 2', b'"bindings": 5', 1),
            m.replace(b'"dispatches": 1', b'"dispatches": 0', 1),
            m.replace(b'"dispatches": 1', b'"dispatches": 2', 1),
            m.replace(b"9331200", b"9331204", 1),
            m.replace(b'"bindings": 5', b'"bindings": 4'),
            m.replace(b'"dispatches": 1', b'"dispatches": true', 1),
            m.replace(b'"dispatches": 1', b'"dispatches": 1,"result":-3', 1),
            m.replace(b'"bytes":', b'"bytes":0,"bytes":', 1),
            m.replace(b'"bytes":', b'"bytes":1', 1),
            m.replace(b"0.1", b"NaN", 1),
            m.replace(b"0.1", b'"\\twarning"', 1),
            m.replace(b"batched", b"sync"),
        ):
            with self.assertRaises(ValueError):
                d.trace("M", changed)

    def test_far_and_sign(self):
        for key, index, value in (
            ("empty", 2, 0.2),
            ("painted", 2, 0.2),
            ("erased", 4, 0.2),
            ("base", 0, np.nan),
            ("painted", 0, 0.32),
            ("erased", 1, 0.08),
            ("paired", 0, 0.18),
        ):
            v = fixtures("R")
            v[key][0, index] = value
            with self.assertRaises(ValueError):
                fs.size_result("R", v, self.near, self.far)
        with self.assertRaises(ValueError):
            fs.size_result("M", fixtures("R"), self.near, self.far)
        with self.assertRaises(ValueError):
            fs.size_result("R", fixtures("M"), self.near, self.far)

    def test_file(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "sample.f32"
            with self.assertRaises(ValueError):
                fs.folder(Path(folder))
            for data in (b"", b"abcd", b"a" * 16, np.array([1, 2, np.inf], dtype="<f4").tobytes()):
                p.write_bytes(data)
                with self.assertRaises(ValueError):
                    fs.frame(p, 1, 1)
            p.write_bytes(bytes(12))
            self.assertEqual(fs.frame(p, 1, 1).shape, (1, 1, 3))
            with self.assertRaises(ValueError):
                fs.frame(p, 1, 2)

    def test_geometry(self):
        for size, areas in fs.AREAS.items():
            near, far = fs.geometry(*size)
            self.assertEqual((near.sum(), far.sum()), (areas[0], areas[2]))


if __name__ == "__main__":
    unittest.main()
