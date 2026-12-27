"""Synthetic parser tests. Successful diagnosis never upgrades the batch."""

import json
import unittest

import numpy as np

if __package__:
    from . import lx_evidence as lx
else:
    import lx_evidence as lx


def transcript():
    lines = [
        "vulkan dispatch: batched",
        lx.INFO + "engine up in 1 ms on device (mock)",
        lx.INFO + "interactive cpu pool enabled (4 workers)",
    ]

    def push(k, seq):
        for part in seq:
            lines.append(json.dumps({k + "_stage": part, "ms": 0.1}))

    def film():
        push("film", ["prefix"])
        push(
            "film_segment",
            [
                "film_" + x
                for x in (
                    "scale_and_expose",
                    "boost",
                    "overscan",
                    "blurs",
                    "log_and_curves",
                    "couplers",
                    "grain",
                )
            ],
        )
        push("film", ["segment"])

    for frame in range(1, 5):
        film()
        lines.append(lx.INFO + f"open s{frame} fixture 128x128 decode 0 ms, open 5 ms")
        push("view", ["tier_image"])
        push("meter", ["frames", "sample", "evs_from", "legacy"])
        push("negative", ["meter"])
        film()
        push("negative", ["film", "flush", "promote_begin"])
        push("view", ["negative", "print_run", "print_pack", "print_total"])
        lines.append(
            lx.DETAIL
            + json.dumps(
                {
                    "done": True,
                    "cancelled": False,
                    "pct": 100,
                    "auto_exposure_ev": None,
                    "memory_pressure_critical": False,
                    "progress_id": "p" + str(2 * frame),
                    "stage": "scanning.cctf",
                    "node_times": dict.fromkeys(lx.NODES, 2),
                }
            )
        )
    return ("\n".join(lines + [lx.INFO + "shutdown requested"]) + "\n").encode()


def check(blob):
    return lx.check_log(blob, "fixture", "device", "mock")


class TranscriptTest(unittest.TestCase):
    def test_full_stream_with_known_info(self):
        data = transcript()
        for raw in (data, data.replace(b"\n", b"\r\n")):
            self.assertEqual(check(raw), {"frames": 4, "stage_rows": 124, "progress": 4, "lines": 136})

    def test_truncation_unknown_info_and_stage_binding(self):
        blob = transcript()
        lines = blob.splitlines(keepends=True)
        for data in (
            blob[:-1],
            blob + b"\n",
            blob + b"\0",
            blob.replace(lines[4], b"", 1),
            blob.replace(lines[4], lines[4] * 2, 1),
            blob.replace(lines[4], lines[3], 1),
            blob.replace(lines[3], (lx.INFO + "nominal\n").encode(), 1),
            blob.replace(lines[3] + lines[4], lines[4] + lines[3], 1),
            blob.replace(b"device", b"other"),
            blob.replace(b"open s2", b"open s3"),
            blob.replace(b"fixture", b"wrong"),
            blob.replace(b"p2", b"p4", 1),
            blob.replace(b"printing.minilab", b"printing.optical"),
        ):
            with self.assertRaises(ValueError):
                check(data)

    def test_malformed_duplicate_missing_or_nonfinite(self):
        blob = transcript()
        for old, new in (
            (b'"ms": 0.1', b'"ms": 0.1, "ms": 0.1'),
            (b"0.1", b"true"),
            (b"0.1", b"-1"),
            (b"0.1", b"1e309"),
            (b"0.1", b"NaN"),
            (b"0.1", b"Infinity"),
            (b'"done": true', b'"done": false'),
            (b'"memory_pressure_critical": false', b'"memory_pressure_critical": true'),
            (b'"printing.minilab": 2', b'"printing.minilab": 2, "printing.minilab": 2'),
            (b'"printing.minilab": 2', b'"printing.minilab": null'),
        ):
            altered = blob.replace(old, new, 1)
            self.assertNotEqual(altered, blob)
            with self.assertRaises(ValueError):
                check(altered)

    def test_gray_only_reports_signed_effects_in_historic_order(self):
        frame = np.full((4, 128, 128, 4), 20000, np.uint16)
        frame[:, :, :, 3] = 65535
        frame[1, :, :, 0] += 800
        frame[2:, :, :, 2] -= 110
        result = lx.legacy(frame)
        self.assertEqual(result["status"], "LX_ONLY_AFTER_STOP")
        self.assertEqual(result["old"]["passed"], [False, True, True])
        self.assertEqual(result["old"]["signed"][0], [0, 0, -110 * 16384])
        for invalid in (frame[:3], frame.astype(np.float32), frame[..., ::-1]):
            with self.assertRaises(ValueError):
                lx.legacy(invalid)
        frame[3, 0, 0, 2] += 1
        with self.assertRaises(ValueError):
            lx.legacy(frame)
