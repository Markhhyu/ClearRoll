"""Offline grammar for the **one** LX receipt. Never resumes a stopped run."""

import json
import math
import re

INFO = "clearroll-host info: "
DETAIL = INFO + "detailed engine progress: "
NODES = (
    "filming.develop.curves",
    "filming.expose.upsample",
    "preprocess.crop_rescale",
    "preprocess.input_cast",
    "printing.minilab",
    "scanning.cctf",
    "scanning.gamut_compress",
    "scanning.scan_spectral",
    "scanning.unsharp",
)


def _require(test):
    if not test:
        raise ValueError("unverified LX receipt")


def _document(text):
    def unique(pairs):
        obj = dict(pairs)
        _require(len(obj) == len(pairs))
        return obj

    return json.loads(text, object_pairs_hook=unique)


def _duration(number):
    return type(number) in (int, float) and 0 <= number < 119000 and math.isfinite(number)


def check_log(blob, fixture, device, math_mode):
    """Require every original line, including diagnostics, in the observed order.

    Caller binds the three strings against the actual input and backend. No
    input string, path or diagnostic is copied to the returned counts.
    """
    _require(blob.endswith(b"\n") and b"\x00" not in blob)
    raw = blob.decode("utf-8").replace("\r\n", "\n")
    _require("\r" not in raw and len(raw.split("\n")) == 137)
    for s in (fixture, device, math_mode):
        _require(isinstance(s, str) and s and "\n" not in s and "\r" not in s)
    lines = iter(raw[:-1].split("\n"))

    def take():
        value = next(lines, None)
        _require(value)
        return value

    def stages(tag, labels):
        for label in labels.split():
            event = _document(take())
            _require(
                type(event) is dict
                and set(event) == {tag + "_stage", "ms"}
                and event[tag + "_stage"] == label
                and _duration(event["ms"])
            )

    def film():
        stages("film", "prefix")
        stages(
            "film_segment",
            "film_scale_and_expose film_boost film_overscan film_blurs film_log_and_curves film_couplers film_grain",
        )
        stages("film", "segment")

    _require(take() == "vulkan dispatch: batched")
    _require(
        re.fullmatch(
            re.escape(INFO)
            + r"engine up in [0-9]{1,5} ms on "
            + re.escape(device + " (" + math_mode + ")"),
            take(),
        )
    )
    _require(take() == INFO + "interactive cpu pool enabled (4 workers)")
    for i in range(1, 5):
        film()
        _require(
            re.fullmatch(
                re.escape(INFO + "open s" + str(i) + " " + fixture)
                + r" 128x128 decode [0-9]{1,5} ms, open [0-9]{1,5} ms",
                take(),
            )
        )
        stages("view", "tier_image")
        stages("meter", "frames sample evs_from legacy")
        stages("negative", "meter")
        film()
        stages("negative", "film flush promote_begin")
        stages("view", "negative print_run print_pack print_total")
        line = take()
        _require(line.startswith(DETAIL))
        event = _document(line[len(DETAIL) :])
        _require(
            type(event) is dict
            and set(event)
            == {
                "auto_exposure_ev",
                "cancelled",
                "done",
                "memory_pressure_critical",
                "node_times",
                "pct",
                "progress_id",
                "stage",
            }
        )
        _require(
            event["done"] is True
            and event["auto_exposure_ev"] is None
            and event["memory_pressure_critical"] is False
            and event["cancelled"] is False
            and event["pct"] == 100
            and event["progress_id"] == "p" + str(2 * i)
            and event["stage"] == "scanning.cctf"
        )
        times = event["node_times"]
        _require(
            type(times) is dict and set(times) == set(NODES) and all(_duration(x) for x in times.values())
        )
    _require(take() == INFO + "shutdown requested" and next(lines, None) is None)
    return {"frames": 4, "stage_rows": 124, "progress": 4, "lines": 136}


def legacy(frames):
    """Return the observed historical differences for the four completed LX frames only."""
    import numpy as np

    if __package__:
        from . import scan_report as report
    else:
        import scan_report as report

    _require(
        type(frames) is np.ndarray
        and frames.dtype == np.dtype("<u2")
        and frames.shape == (4, 128, 128, 4)
        and (frames[:, :, :, 3] == 65535).all()
    )
    x = frames[[0, 2, 3, 1]]
    _require(report.same(x[1], x[2]))
    stats = report.original({"X": x}, False)
    return {
        "status": "LX_ONLY_AFTER_STOP",
        "observed_order": "BASD",
        "effects": ["S-B", "A-B", "D-S"],
        "old": stats,
        "low": frames[:, :, :, :3].min(axis=(1, 2)).tolist(),
        "high": frames[:, :, :, :3].max(axis=(1, 2)).tolist(),
    }
