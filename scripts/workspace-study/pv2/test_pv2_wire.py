"""End-to-end fake transport for the public packet verifier. No executable."""

import copy
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pv2_matrix as study
import pv2_read as judge
import pv2_read_a
import test_host_cases as images

W, H = study.W, study.H


class Memory:
    source = "synthetic"

    def __init__(self):
        self.dest = {}
        self.written = []
        self.client = images.Fake()

    def prepare(self, n):
        self.dest[n] = study.SENTINEL
        return str(n)

    def input(self):
        return study.cases.make_png("A")

    def output(self, n):
        return self.dest[n]

    def exchange(self, q):
        method = q["method"]
        p = q["params"]
        self.written.append(copy.deepcopy(q))
        head, body = self.reply(method, p)
        key = "error" if "code" in head else "result"
        return {"ok": key == "result", "id": q["id"], key: head}, body

    def reply(self, method, p):
        if method == "hello":
            out = self.client.result("hello", p)
            out["methods"] += ["render_proof", "export_cineon"]
            return dict(**out, export_pipeline=False), b""
        if method == "open":
            out = self.client.result("open", p)
            self.recipe = {
                **out["params"],
                "input_color_space": "ProPhoto RGB",
                "input_cctf_decoding": False,
                "output_color_space": "ProPhoto RGB",
                "output_cctf_encoding": True,
                "exposure_baseline_ev": 0,
            }
            out["params"] = self.recipe.copy()
            out.update(
                output_color_space="ProPhoto RGB",
                input_profile={"source": "user-override", "profile_name": "Linear ProPhoto RGB"},
                timings_ms={"prefetch_hit": False},
                detected_input={"input_color_space": "ProPhoto RGB", "input_cctf_decoding": False},
            )
            return out, b""
        private = "source_path" in p
        if private:
            study.check(
                "session" not in p and p["source_path"] == self.source and p["decode"] == study.DECODE,
                "private",
            )
        else:
            study.check(p["session"] == "s1", "session")
        if method == "close":
            return {}, b""
        if method == "get_params":
            return {"params": self.recipe.copy()}, b""
        if method == "progress":
            return {"memory_pressure_critical": False, "pct": 100, "progress_id": "1"}, b""
        if method == "set_params":
            self.recipe.update(p["delta"])
            return {
                "params": self.recipe.copy(),
                "invalidated": "shoot" if self.recipe["overscan_pair"] else "print",
            }, b""
        use = self.recipe.copy() if private else self.recipe
        change = p.get("params", {})
        if change:
            study.check(len(change) == 150 and set(change) == set(use), "fields")
        bypass = p["no_film"]
        if bypass and change.get("overscan_pair"):
            return study.ERRORS["early"], b""
        if not bypass or method == "render_view":
            use.update(change)
        pv = p["process_version"]
        if pv == 2 and (
            method == "export_cineon"
            or use["overscan_pair"]
            or (not bypass and use["digital_intermediate"])
        ):
            return study.ERRORS["refused"], b""
        n = p["generation"]
        out = {"generation": n, "print_cached": False, "timings_ms": {}}
        rgb = images.pixels(501 if bypass else 4000 * pv)
        if method == "render_view":
            out.update(
                process_version=pv,
                tier="full",
                image={
                    "width": W,
                    "height": H,
                    "format": "rgba16",
                    "color_space": "sRGB",
                    "source_width": W,
                    "source_height": H,
                    "row_bytes": 8 * W,
                    "geometry": {},
                    "processed": True,
                },
            )
            rgba = np.full((H, W, 4), 65535, dtype="<u2")
            rgba[:, :, :3] = rgb
            return out, rgba.tobytes()
        if method == "export_frame":
            self.dest[n] = images.tiff(rgb)
            out.update(path=str(n), bytes=len(self.dest[n]), width=W, height=H, color_space="sRGB")
            return out, b""
        study.check(method == "render_proof", "method")
        img = {"width": W, "height": H, "row_bytes": W * 4, "color_space": "sRGB", "format": "rgba8"}
        out.update(
            image=img,
            stats={"pixels": W * H},
            bit_depth=16,
            file_width=W,
            file_height=H,
            color_space="sRGB",
            compression_simulated=False,
        )
        rgba = np.full((H, W, 4), 255, dtype="u1")
        rgba[:, :, :3] = rgb // 100
        return out, rgba.tobytes()


class Transport(unittest.TestCase):
    def test_immediate_stop(self):
        fake = bytearray(132)
        fake[36:40] = b"acsp"

        def run(role, kind, last, pattern):
            mem = Memory()

            def exchange(q):
                reply, raw = mem.exchange(q)
                generation = q["params"].get("generation")
                if generation == 5 and kind == "cache":
                    reply["result"]["print_cached"] = True
                elif generation == 8 and kind == "retained":
                    mem.recipe["digital_intermediate"] = True
                elif generation == 8 and kind == "omitted":
                    mem.recipe["digital_intermediate"] = False
                elif generation == 8 and kind == "wrong":
                    raw = bytes([raw[0] ^ 1]) + raw[1:]
                elif generation == 11 and kind == "repair":
                    mem.recipe["overscan_pair"] = True
                elif generation == 13 and kind == "proof":
                    raw = bytes([raw[0] ^ 1]) + raw[1:]
                return reply, raw

            with (
                patch.object(study.cases, "SRGB", study.digest(fake)),
                self.assertRaisesRegex(ValueError, pattern),
            ):
                study.consume(role, exchange, mem, Path.cwd(), "test")
            self.assertEqual(
                [r["params"]["generation"] for r in mem.written if "generation" in r["params"]],
                list(range(1, last + 1)),
            )

        run("MBPD", "retained", 8, "control residue")
        run("MXPD", "retained", 8, "control residue")
        run("MLD", "omitted", 8, "control missing")
        run("RSD", "omitted", 8, "control missing")
        run("RBVD", "wrong", 8, "probe mismatch")
        run("ROK", "cache", 5, "bypass cache")
        run("RVH", "repair", 11, "restored state")
        run("MBPD", "proof", 13, "recovered image")

    def test_dialog(self):
        fake = bytearray(132)
        fake[36:40] = b"acsp"
        rows = []
        with patch.object(study.cases, "SRGB", study.digest(fake)):
            for role in judge.ORDER:
                mem = Memory()
                result = study.consume(role, mem.exchange, mem, Path.cwd(), "test")
                self.assertEqual(
                    list(mem.dest),
                    [4, 7, 8, 10, 14]
                    if role[1:] in {"ED", "EH", "XED", "XEH", "BED", "BEH", "CE"}
                    else [4, 7, 10, 14],
                )
                self.assertEqual([x["id"] for x in mem.written], list(range(1, result["requests"] + 1)))
                self.assertEqual(
                    [x["params"]["generation"] for x in mem.written if "generation" in x["params"]],
                    list(range(1, 15)),
                )
                rows.append(result["row"])
        self.assertEqual(judge.summary(rows), pv2_read_a.inspect(rows))
