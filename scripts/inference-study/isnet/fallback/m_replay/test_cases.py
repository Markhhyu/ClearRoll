"""Synthetic negative controls. No host, runtime, native filesystem, or network."""

import struct
import unittest

import cases as c


def make_mask():
    return bytes(
        255 if (x - 92) ** 2 + (y - 128) ** 2 < 4096 else 0 for y in range(256) for x in range(256)
    )


MASK = make_mask()
RADIAL = bytes([0]) * 32768 + bytes([255]) * 32768
MODELS = {"model_missing": "absent", "model_load_failed": "broken", "none": "model"}


class Fixture:
    """Minimal fake wire replies to exercise only the offline adjudicator."""

    def __init__(self, role):
        self.role = role
        self.fixed = role[1] == "R"
        self.ep = "auto"
        self.index = 0
        self.reason = "none"
        self.count = 0

    def status(self):
        return {
            "ep_preference": self.ep,
            "device_id": 0,
            "ort_loaded": True,
            "ort_version": "fixture",
            "available_providers": ["DmlExecutionProvider"],
            "tasks": {
                "subject-segmentation": {
                    "configured": True,
                    "loaded": False,
                    "provider": "none",
                    "available": False,
                    "backend": "onnx",
                    "model_path": MODELS[self.reason],
                }
            },
        }

    def reply(self, q):
        self.count += 1
        r = {"id": self.count, "ok": True, "result": {}}
        result = r["result"]
        command = q["method"]
        p = q["params"]
        raw = b""
        if command == "hello":
            result["process_versions"] = [1, 2]
            result["view_options"] = ["no_film", "export_intent", "optical_dodge_burn", "viewport_roi"]
            result["methods"] = [
                "open",
                "close",
                "params_schema",
                "configure_ai_runtime",
                "ai_runtime_status",
                "set_segmentation_model",
                "mask_preview",
                "shutdown",
            ]
            result["backend"] = {
                "api": "vulkan",
                "available": True,
                "math_mode": "Vulkan probe passed",
                "device_name": "device",
                "render_core": "native-vulkan",
            }
            caps = {
                "backend": {
                    "math_mode": "Vulkan probe passed",
                    "gpu": "device",
                    "vulkan_api_version": "1.2",
                    "render_core": "native-vulkan",
                    "working_precision": "float32",
                },
                "raw_navigation_v2": True,
            }
            if self.fixed:
                caps["subject_ai"] = dict(c.CONTRACT)
            result["capabilities"] = caps
        elif command == "params_schema":
            result["navigation_options"] = dict(c.NAV)
            if self.fixed:
                result["subject_ai"] = dict(c.CONTRACT)
        elif command == "ai_runtime_status":
            result.update(self.status())
        elif command == "configure_ai_runtime":
            if self.fixed and self.role == "AR":
                key = next((k for k in p if k != "idle_timeout_secs"), "idle_timeout_secs")
                r = {
                    "id": self.count,
                    "ok": False,
                    "error": {"message": "invalid " + key, "code": "bad_request"},
                }
            else:
                if p.get("ep_preference") == "dml":
                    self.ep = "dml"
                result["ai"] = self.status()
        elif command == "open":
            result.update(session="s", width=256, height=256, process_version=2)
        elif command == "set_segmentation_model":
            self.reason = {v: k for k, v in MODELS.items()}[p["path"]]
            self.index = 0
        elif command == "mask_preview":
            radial = p["adjustments"]["localAdjustments"][0]["kind"] == "radial"
            pv = p["process_version"]
            if pv == 1:
                result = {"message": "subject mask is unavailable", "code": "engine_error"}
                r = {"id": self.count, "ok": False, "error": result}
            else:
                result.update(width=256, height=256)
                raw = RADIAL if radial else MASK
            if self.fixed and not radial:
                predicted = self.role.startswith("B")
                cache = "none"
                if predicted:
                    cache = "mask" if self.index else "prediction" if self.role.endswith("2") else "none"
                result["subject_ai"] = {
                    "source": "failed" if pv == 1 else "ai" if predicted else "colour",
                    "inferred": predicted and cache == "none",
                    "cache": cache,
                    "model": "isnet" if predicted else "custom",
                    "provider": "DirectML" if predicted else None,
                    "requested_ep": self.ep,
                    "requested_device": 0,
                    "device": 0 if predicted else None,
                    "cpu_fallback": False,
                    "reason": self.reason,
                }
            self.index += 1
        elif command not in ("close", "shutdown"):
            raise AssertionError
        return r, raw


def exercise(role, change=lambda q, r, b: (r, b)):
    f = Fixture(role)

    def invoke(q):
        return change(q, *f.reply(q))

    return c.run(role, invoke, "device", "photo", MODELS)[0]


def diagnostic(result):
    lines = ["clearroll-host info: engine up in 9 ms on device (Vulkan probe passed)"]
    for k, code, msg in result["errors"]:
        lines.append(f"clearroll-host error: request #{k} failed: {code}: {msg}")
    if result["role"][0] == "A":
        for msg in (
            "ONNX model not found: missing.onnx",
            "Load model from malformed.onnx failed:Protobuf parsing failed.",
        ):
            lines.append(
                f"clearroll-host warn: subject model unavailable: {msg} (falling back to colour matte)"
            )
    elif result["role"].endswith("1"):
        lines += [
            "clearroll-host info: subject segmenter: isnet-general-use.onnx ready (DirectML, 4 intra-op threads)",
            "clearroll-host info: subject provider=DirectML prepare_ms=1.7 inference_ms=2.8 release_ms=1.0",
            "clearroll-host info: subject prediction cache stored",
        ]
    else:
        lines.append("clearroll-host info: subject prediction cache hit")
    return ("\r\n".join([*lines, "clearroll-host info: shutdown requested"]) + "\r\n").encode()


class Tests(unittest.TestCase):
    def test_offcentre_tiff(self):
        d = c.tiff()
        c.verify_tiff(d)
        self.assertEqual((158,), (struct.unpack_from("<I", d, 10 + 5 * 12 + 8)))
        self.assertEqual(d[158:], b"".join(b"\xdc\xb4\x96" if x else b"\x1e-<" for x in MASK))
        for data in (
            d[:-1],
            d + b"!",
            d[:78] + b"\x98" + d[79:],
            d[:158] + b"\xff" + d[159:],
            d[:-1] + b"\0",
        ):
            self.assertRaises(ValueError, c.verify_tiff, data)

    def test_masks(self):
        self.assertEqual(c.coverage(MASK)["foreground"], sum(x == 255 for x in MASK))
        ellipse = bytearray(
            255 if ((x + 0.5 - 128) / 76.8) ** 2 + ((y + 0.5 - 128) / 97.28) ** 2 < 1 else 0
            for y in range(256)
            for x in range(256)
        )
        ellipse[0] = 255
        for m in (b"", bytes(65536), b"\xff" * 65536, bytes(ellipse), RADIAL):
            self.assertRaises(ValueError, c.coverage, m)

    def test_all_phases(self):
        for name in ("AM", "AR", "BM1", "BM2", "BR1", "BR2"):
            result = exercise(name)
            self.assertEqual(result["role"], name)
            self.assertEqual(result["requests"], {"AM": 22, "AR": 40}.get(name, 13))
            self.assertEqual(
                c.execution(result, diagnostic(result), "missing.onnx", "malformed.onnx")["runs"],
                int(name.endswith("1")),
            )

    def test_metadata(self):
        for name in ("AR", "BR1", "BR2"):
            for key, value in (
                ("inferred", 0),
                ("reason", "unknown"),
                ("provider", "CPU"),
                ("requested_device", False),
                ("cache", "bogus"),
                ("source", "ellipse"),
                ("device", False),
            ):

                def change(q, r, b, k=key, v=value):
                    obj = r.get("result", r.get("error"))
                    if q["method"] == "mask_preview" and "subject_ai" in obj:
                        obj["subject_ai"][k] = v
                    return r, b

                self.assertRaises(ValueError, exercise, name, change)

    def test_navigation_and_runtime(self):
        for key, value in (
            ("working_precision", "float16"),
            ("render_core", "software"),
            ("math_mode", "unprobed"),
        ):

            def changed(q, r, b, k=key, v=value):
                if q["method"] == "hello":
                    caps = r["result"]["capabilities"]
                    caps["backend"][k] = v
                    r["result"]["backend"][k] = v
                return r, b

            self.assertRaises(ValueError, exercise, "BR1", changed)

        def both(q, r, b):
            if q["method"] == "hello":
                r["result"]["capabilities"]["raw_navigation_v2"] = False
            if q["method"] == "params_schema":
                del r["result"]["navigation_options"]
            return r, b

        self.assertRaises(ValueError, exercise, "AR", both)

        def mistaken(q, r, b):
            if q["params"].get("idle_timeout_secs") == 21:
                r["error"]["message"] = "invalid idle_timeout_secs"
            return r, b

        self.assertRaises(ValueError, exercise, "AR", mistaken)

    def test_atomicity(self):
        def change(q, r, b):
            if q["method"] == "ai_runtime_status" and q["id"] > 3:
                r["result"]["device_id"] = 1
            return r, b

        for role in c.A:
            self.assertRaises(ValueError, exercise, role, change)

    def test_hidden_result(self):
        def change(q, r, b):
            if (
                q["method"] == "mask_preview"
                and q["params"]["adjustments"]["localAdjustments"][0]["kind"] == "radial"
            ):
                r["result"]["subject_ai"] = None
            return r, b

        for role in c.A + c.B:
            self.assertRaises(ValueError, exercise, role, change)

    def test_control_frames(self):
        for role in c.A + c.B:
            for index in (1, 2, 6):

                def change(q, r, b, i=index):
                    if q["id"] == i:
                        r["id"] = True if i == 1 else i - 1
                    return r, b

                self.assertRaises(ValueError, exercise, role, change)

    def test_failures(self):
        result = exercise("AR")
        log = diagnostic(result)
        for mutation in (
            log.replace(b"missing.onnx", b"VK_ERROR_DEVICE_LOSTmissing.onnx"),
            log.replace(b"invalid device_id", b"invalid ep_preference", 1),
            log.replace(b"missing.onnx", b"other.onnx"),
            log + b"VUID-test\n",
            log + b"device lost\n",
            log + b"clearroll-host warn: x",
            log + b"clearroll-host info: subject prediction cache hit",
        ):
            self.assertRaises(ValueError, c.execution, result, mutation, "missing.onnx", "malformed.onnx")

    def test_real_path(self):
        result = exercise("BR1")
        log = diagnostic(result)
        for mutation in (
            log.replace(b"release_ms=1.", b"release_ms=0."),
            log.replace(b"stored", b"hit"),
            log.replace(b"provider=DirectML", b"provider=CPU"),
            log.replace(b"ready (DirectML", b"ready (CPU"),
            log + log,
        ):
            self.assertRaises(ValueError, c.execution, result, mutation, "missing.onnx", "malformed.onnx")

    def test_location(self):
        for role in c.B:
            result = exercise(role)
            data = diagnostic(result)
            offsets = [(0, 0)] * 7 + [(0, len(data))] + [(len(data), len(data))] * 5
            c.associate(role, data, offsets, 13)
            bad = offsets[:7] + [(0, 0)] + offsets[7:-1]
            self.assertRaises(ValueError, c.associate, role, data, bad, 13)

    def test_header(self):
        self.assertEqual(c.fnv(b"hello"), 0xA430D84680AABD0B)
        k = "a" * 32
        payload = struct.pack("<f", 0.25) * 1048576
        checksum = c.fnv(b"\x20\0\0\0" + k.encode() + payload)
        old = struct.pack("<Q", checksum) + payload
        self.assertEqual(c.grid("M", k, old)[-1], 0.25)
        header = bytearray(
            struct.pack(
                "<8s6I3Q4x16s16s16s24s24s36s",
                b"CRSPV2",
                2,
                192,
                1048576,
                1,
                0,
                0,
                checksum,
                0,
                c.fnv(k.encode()),
                b"ai",
                b"none",
                b"isnet",
                b"DirectML",
                b"dml",
                b"none",
            )
        )
        struct.pack_into("<Q", header, 40, c.fnv(header))
        new = bytes(header) + payload
        self.assertEqual(c.grid("R", k, new)[1], 0.25)
        header[108] = 0
        struct.pack_into("<Q", header, 40, 0)
        struct.pack_into("<Q", header, 40, c.fnv(header))
        for a, s, data in (
            ("R", k, new[:-1]),
            ("M", k, new),
            ("R", k, old),
            ("M", "0" * 32, old),
            ("R", k, bytes(header) + payload),
            ("R", k, new[:-1] + b"\0"),
        ):
            self.assertRaises(ValueError, c.grid, a, s, data)

    def test_probability(self):
        x = [0.1] * 1048576
        self.assertEqual(c.paired(x, x), {"maximum": 0, "mean": 0})
        for y in ([0.10002] * 1048576, [0.11] + x[1:], [float("nan")] + x[1:]):
            self.assertRaises(ValueError, c.paired, x, y)


if __name__ == "__main__":
    unittest.main()
