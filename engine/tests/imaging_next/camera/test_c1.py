"""In-memory controls. These do not invoke an engine, matcher, camera or device."""

import copy
import struct
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import c1_cases as c
import verify_c1 as v


def docs(case):
    params = v.request(case)
    call = dict(params, camera_model_hint=case.hint)
    params.update(
        striped=False,
        strip_rows=0,
        strip_budget_bytes=0,
        dir_couplers_active=True,
        enlarger_illuminant="TH-KG3",
        c_filter_neutral=0,
        m_filter_neutral=50.56998940268494 if case.colour else 65,
        y_filter_neutral=57.61856208793342 if case.colour else 55,
    )
    backend = {
        "render_core": "native-vulkan",
        "gpu_available": True,
        "working_precision": "float32",
        "vulkan_api_version": "1.2",
        "host": "native",
        "spectral": "native",
        "gpu": "simulated",
        "math_mode": "Vulkan probe passed (synthetic)",
    }
    meta = {"width": 128, "height": 96, "source": "<in-process>"}
    detected = {
        "input_color_space": "ProPhoto RGB",
        "input_cctf_decoding": False,
        "input_color_space_source": "caller",
    }
    nodes = {k: 0.1 for k in (v.COLOUR_NODES if case.colour else v.MONO_NODES)}
    return {
        "request": call,
        "open": {
            "params": params.copy(),
            "meta": meta,
            "detected_input": detected,
            "coupler_monotone_scale": 1,
        },
        "before": params.copy(),
        "after": params.copy(),
        "capabilities": {"engine": "spektrafilm.native", "version": "synthetic", "backend": backend},
        "result": {
            "case": case.code,
            "tier": "full",
            "width": 128,
            "height": 96,
            "row_stride_px": 128,
            "reprint": 0,
            "negative_was_cached": 0,
            "progress_id": "p2",
            "device_lost": 0,
        },
        "progress": {
            "progress_id": "p2",
            "pct": 100,
            "auto_exposure_ev": None,
            "cancelled": False,
            "done": True,
            "memory_pressure_critical": False,
            "stage": "scanning.cctf",
            "node_times": nodes,
        },
        "memory": {
            "pool": {"pending_bytes": 0},
            "persistent": {
                "sessions": [],
                "buffers": 0,
                "bytes": 0,
                "cached_negative_bytes": 0,
                "cached_view_bytes": 0,
                "file_backed_buffers": 0,
                "file_backed_bytes": 0,
                "negatives": 0,
                "print_exposure_map_bytes": 0,
                "source_bytes": 0,
            },
            "pressure": {"warn_events": 0, "critical_events": 0, "critical_pending": False},
        },
    }


def frame(case):
    rgba = np.full((128 * 96, 4), 65535, dtype="<u2")
    rgba[:, :3] = np.arange(len(rgba), dtype="<u2")[:, None]
    if case.colour:
        rgba[:, 0] += 1
    if case.effective:
        rgba[:, 1] += 3 if case.chosen == c.M4 else 5
    return rgba.tobytes()


def tap(case):
    if case.stage.startswith("X"):
        return None
    flag = int(case.applied)
    hint = case.hint.encode()
    head = (
        struct.pack(
            "<4s8I",
            b"CB1" + case.stage[0].encode(),
            128,
            96,
            3,
            2,
            flag,
            int(case.colour),
            int(case.recipe == "off"),
            len(hint),
        )
        + hint
    )
    base = np.eye(3, dtype="<f8")
    base[0, 1] = 0.125
    response = np.eye(3, dtype="<f8")
    if case.effective:
        response[1] = [0.0, 0.875, 0.125] if case.chosen == c.M4 else [0.25, 0.75, 0.0]
    product = base @ response
    prefix = head + base.tobytes() + product.tobytes() + product.astype("<f4").tobytes() + v.SOURCE * 2
    if case.stage == "Noff":
        return prefix
    choice = case.chosen.encode()
    mode = case.recipe.encode()
    return (
        prefix
        + struct.pack(
            "<4s6I", b"CR01", flag, flag, 243, 242 if case.short else flag * 243, len(mode), len(choice)
        )
        + mode
        + choice
        + (response.tobytes() if flag else bytes(72))
    )


def points(case):
    return [docs(case), frame(case), tap(case)]


def flip(data, offset):
    changed = bytearray(data)
    changed[offset] ^= 1
    return bytes(changed)


class Study(unittest.TestCase):
    def test_registration(self):
        sys.path.insert(0, str(v.SRC / "controls/camera"))
        import response_controls as b2

        table = list(b2.cases())[:21]
        self.assertEqual(
            tuple((make + " " + model) if make or model else "" for _, make, model, _ in table), c.HINTS
        )
        self.assertEqual(tuple(row[-1] for row in table), c.WANTED)
        self.assertEqual(c.HINTS[6], "Sony Sony Alpha 7 IV")
        self.assertEqual(c.HINTS[11], "Sony ")
        self.assertEqual(len(set(c.ORDER)), 110)
        with self.assertRaises(ValueError):
            c.Case("Xoff", True)
        with self.assertRaises(ValueError):
            c.Case("Tshort", 1)

    def test_reproduction_blocks_promotion(self):
        run = v.Replay()
        for case in c.ORDER:
            run.consume(case, *points(case))
        result = run.report()
        self.assertFalse(result["c1_passed"])
        self.assertFalse(result["allow_c2"])
        self.assertEqual(result["unexpected_hits"], [8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 19, 20])
        self.assertEqual((result["auto_selected"], result["auto_effective"]), (20, 19))
        self.assertEqual(result["profiles"][c.M4]["changed"]["max_code"], 3)
        self.assertEqual(result["profiles"][c.R2]["changed"]["max_code"], 5)

    def test_replay_rejects_incomplete_and_duplicate(self):
        run = v.Replay()
        a = c.ORDER[0]
        b = c.ORDER[1]
        with self.assertRaises(ValueError):
            run.consume(b, *points(b))
        with self.assertRaisesRegex(ValueError, "stopped replay"):
            run.consume(a, *points(a))
        run = v.Replay()
        run.consume(a, *points(a))
        with self.assertRaises(ValueError):
            run.consume(a, *points(a))
        with self.assertRaises(ValueError):
            run.report()

    def test_side_count_degradation_and_raw(self):
        for case in (
            c.Case("Tauto", 2),
            c.Case("Tauto", 21),
            c.Case("Tauto", 18),
            c.Case("Tshort", 2),
            c.Case("Noff", 2),
            c.Case("Texplicit", 4),
            c.Case("Toff", 12),
        ):
            raw = tap(case)
            start = 36 + len(case.hint)
            end = start + 180 + 2 * len(v.SOURCE)
            offsets = [0, 3, 4, 12, 16, 20, 24, 28, 32, start + 6, start + 144, end - 1]
            if case.stage[0] == "T":
                offsets.extend(
                    [end, end + 4, end + 8, end + 12, end + 16, end + 20, end + 24, end + 28, len(raw) - 1]
                )
            for at in offsets:
                with self.subTest(case=case, at=at), self.assertRaises(ValueError):
                    v.trace(flip(raw, at), case)
            with self.assertRaises(ValueError):
                v.trace(raw[:-1], case)
            with self.assertRaises(ValueError):
                v.trace(raw + b"\0", case)
        with self.assertRaises(ValueError):
            v.trace(tap(c.Case("Tauto", 2)), c.Case("Tshort", 2))

    def test_shortcuts(self):
        case = c.Case("Tauto", 2)
        for pid in ("p02", "p0", "p4294967296", "P2", "p", "p+3", "p٣"):
            d, p, t = points(case)
            d["progress"]["progress_id"] = d["result"]["progress_id"] = pid
            with self.assertRaises(ValueError):
                v.validate(case, d, p, t)
        d, p, t = points(case)
        d["progress"]["strip_segments"] = [{}]
        with self.assertRaises(ValueError):
            v.validate(case, d, p, t)
        for case in (c.Case("Tauto", 2), c.Case("Tauto", 21)):
            for field, value in (
                ("striped", True),
                ("strip_rows", 1),
                ("strip_budget_bytes", 256),
                ("m_filter_neutral", 0),
                ("y_filter_neutral", 68),
                ("dir_couplers_active", False),
            ):
                d, p, t = points(case)
                for obj in (d["open"]["params"], d["before"], d["after"]):
                    obj[field] = value
                with self.assertRaises(ValueError):
                    v.validate(case, d, p, t)

    def test_noncommuting_matrix(self):
        a = c.Case("Texplicit", 2)
        raw = tap(a)
        m = v.trace(raw, a)
        base = v.matrix(m.base, "<f8")
        r = v.matrix(m.response, "<f8")
        for x, y in [
            (r, r @ base),
            (r, base @ r @ r),
            (v.IDENTITY, base),
            (r, base),
            (r * 1.01, base @ r * 1.01),
        ]:
            with self.assertRaises(ValueError):
                v.check_matrix(base, x, y, y.astype("<f4"), a)
        with self.assertRaises(ValueError):
            v.check_matrix(base, r, base @ r, np.eye(3, dtype="<f4"), a)

    def test_every_context_record(self):
        case = c.Case("Tauto", 2)
        data, p, r = points(case)
        for key, field, value in [
            ("request", "camera_model_hint", "SONY ILCE-7M4"),
            ("request", "camera_ssf_profile", "off"),
            ("before", "camera_ssf_profile", "off"),
            ("after", "grain_active", 0),
            ("result", "row_stride_px", 129),
            ("result", "reprint", True),
            ("result", "negative_was_cached", 1),
            ("result", "device_lost", 1),
            ("progress", "cancelled", True),
            ("progress", "progress_id", "p7"),
            ("progress", "pct", 99),
            ("progress", "auto_exposure_ev", 0),
            ("progress", "memory_pressure_critical", True),
            ("progress", "stage", "pending"),
        ]:
            changed = copy.deepcopy(data)
            changed[key][field] = value
            with self.assertRaises(ValueError):
                v.validate(case, changed, p, r)
        for key, field, value in [
            ("capabilities", "working_precision", "float16"),
            ("capabilities", "math_mode", "failed"),
        ]:
            changed = copy.deepcopy(data)
            changed[key]["backend"][field] = value
            with self.assertRaises(ValueError):
                v.validate(case, changed, p, r)
        for key in ("fake", "filming.develop.dir_couplers", "printing.minilab"):
            changed = copy.deepcopy(data)
            changed["progress"]["node_times"][key] = float("inf") if key != "fake" else 0
            with self.assertRaises(ValueError):
                v.validate(case, changed, p, r)
        for group, field, value in [
            ("pool", "pending_bytes", 1),
            ("pressure", "warn_events", 1),
            ("persistent", "sessions", ["s"]),
            ("persistent", "cached_view_bytes", 24),
        ]:
            changed = copy.deepcopy(data)
            changed["memory"][group][field] = value
            with self.assertRaises(ValueError):
                v.validate(case, changed, p, r)
        for pixels in (p[:-2], flip(p, -1), bytes(len(p))):
            with self.assertRaises(ValueError):
                v.validate(case, data, pixels, r)

    def test_fault_in_original_trips_on_the_paired_witness(self):
        for target in (2, 4):
            run = v.Replay()
            for case in c.ORDER:
                records = points(case)
                if case.stage == "Xexplicit" and case.number == target:
                    # No external truth for the absolute frame. The comparison
                    # first becomes available at the paired T process.
                    records[1] = flip(records[1], -8)
                if case.stage == "Texplicit" and case.number == target:
                    with self.assertRaises(ValueError):
                        run.consume(case, *records)
                    break
                run.consume(case, *records)
            else:
                self.fail("missing paired witness")

    def test_cross_frame(self):
        run = v.Replay()
        for case in c.ORDER:
            a, p, r = points(case)
            if case.stage in ("Texplicit", "Tauto", "Tshort", "Toff") and case.number in (
                2,
                4,
                21,
            ):
                with self.assertRaises(ValueError):
                    copy.deepcopy(run).consume(case, a, flip(p, -8), r)
            if case.stage == "Xexplicit" and case.number == 2:
                with self.assertRaises(ValueError):
                    copy.deepcopy(run).consume(case, a, frame(c.Case("Xoff", 2)), r)
            if case.stage == "Texplicit" and case.number == 2:
                with self.assertRaises(ValueError):
                    copy.deepcopy(run).consume(case, a, frame(c.Case("Texplicit", 4)), r)
            run.consume(case, a, p, r)


if __name__ == "__main__":
    unittest.main()
