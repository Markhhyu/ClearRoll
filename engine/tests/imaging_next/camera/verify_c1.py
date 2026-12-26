"""Replay the registered C1 corpus. A reproduced legacy error fails the research contract."""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SRC = (
    HERE.parent
    if (HERE.parent / "controls/camera_linear").is_dir()
    else Path.cwd() / "engine/tests/imaging_next"
)
sys.path[:0] = [str(HERE), str(SRC / "controls/camera_linear")]
import verify_linear as v
from b1_evidence import H, W, canonical, fields, require
from c1_cases import M4, ORDER, R2, STAGES, Case

COLOUR_NODES = frozenset(
    (
        "preprocess.input_cast",
        "preprocess.crop_rescale",
        "filming.expose.upsample",
        "filming.develop.curves",
        "filming.develop.dir_couplers",
        "printing.minilab",
        "scanning.scan_spectral",
        "scanning.gamut_compress",
        "scanning.cctf",
    )
)
MONO_NODES = COLOUR_NODES.difference({"printing.minilab"}) | {"printing.develop.print_curves"}
F64 = 2e-14
IDENTITY = np.eye(3, dtype="<f8")
SOURCE = v.ramp()


def request(case):
    params = dict(v.PARAMS, camera_ssf_profile=case.recipe)
    if not case.colour:
        params.update(film_stock="ilford_hp5_plus_400", print_stock="ilford_multigrade_iv_rc")
    return params


def matrix(raw, kind):
    data = np.frombuffer(raw, dtype=kind).reshape(3, 3)
    require(np.isfinite(data).all(), "non-finite matrix")
    return data


def gap(a, b):
    return float(np.max(np.abs(a - b)))


def check_matrix(base, response, effective, uploaded, case):
    require(
        abs(float(np.linalg.det(base))) > 1e-6 and not np.array_equal(base, IDENTITY), "degenerate base"
    )
    require(
        np.isfinite(uploaded).all()
        and not np.array_equal(uploaded, IDENTITY)
        and abs(float(np.linalg.det(uploaded.astype("<f8")))) > 1e-6,
        "invalid binding",
    )
    with np.errstate(over="raise"):
        require(uploaded.tobytes() == effective.astype("<f4").tobytes(), "unexpected FP32 binding")
    if not case.applied:
        require(response.tobytes() == bytes(72) and base.tobytes() == effective.tobytes(), "false skip")
        return
    if case.short:
        require(
            response.tobytes() == IDENTITY.tobytes() and effective.tobytes() == base.tobytes(), "degraded"
        )
        return
    require(
        gap(response, IDENTITY) > F64
        and abs(float(np.linalg.det(response))) > 1e-6
        and float(np.max(np.abs(response.sum(axis=1) - 1))) <= 1e-12,
        "invalid response",
    )
    product = np.array(
        [
            [math.fsum(float(base[i, k]) * float(response[k, j]) for k in range(3)) for j in range(3)]
            for i in range(3)
        ]
    )
    require(gap(effective, product) <= F64, "right multiplication")
    require(
        min(gap(effective, x) for x in [base, response @ base, product @ response]) > F64,
        "indistinguishable multiplication",
    )


@dataclass(frozen=True)
class Witness:
    base: bytes
    effective: bytes
    upload: bytes
    response: bytes


def trace(raw, case):
    off = case.recipe == "off"
    expected = b"CB1" + case.stage[0].encode("ascii")
    hint = case.hint.encode("ascii")
    prefix = (
        expected
        + struct.pack("<8I", W, H, 3, 2, int(case.applied), int(case.colour), int(off), len(hint))
        + hint
    )
    require(raw.startswith(prefix), "selection count, node, colour, mode or exact hint")
    start = len(prefix)
    data = raw[start : start + 180]
    require(len(data) == 180 and raw[start + 180 : start + 180 + 2 * len(SOURCE)] == SOURCE * 2, "upstream")
    trailer = raw[start + 180 + 2 * len(SOURCE) :]
    if case.stage == "Noff":
        require(not trailer, "unexpected N payload")
        response = bytes(72)
    else:
        mode = case.recipe.encode("ascii")
        profile = case.chosen.encode("ascii")
        count = int(case.applied)
        length = 242 if case.short else 243 if count else 0
        record = (
            b"CR01"
            + struct.pack("<6I", count, count, 243, length, len(mode), len(profile))
            + mode
            + profile
        )
        require(
            len(trailer) == len(record) + 72 and trailer.startswith(record),
            "unexpected legacy selection, call, return or sensitivity size",
        )
        response = trailer[-72:]
    out = Witness(data[:72], data[72:144], data[144:], response)
    check_matrix(
        matrix(out.base, "<f8"),
        matrix(out.response, "<f8"),
        matrix(out.effective, "<f8"),
        matrix(out.upload, "<f4"),
        case,
    )
    return out


def validate(case, docs, pixels, raw):
    expected = request(case)
    require(canonical(docs["request"]) == canonical(dict(expected, camera_model_hint=case.hint)), "request")
    opened = docs["open"]
    fields(opened.get("meta"), {"width": W, "height": H, "source": "<in-process>"}, "geometry")
    fields(
        opened.get("detected_input"),
        {
            "input_color_space": "ProPhoto RGB",
            "input_cctf_decoding": False,
            "input_color_space_source": "caller",
        },
        "input",
    )
    params = opened.get("params")
    fields(params, expected, "session settings")
    # The in-process C API loads neutral_print_filters.json only. No host overlays.
    fields(
        params,
        {
            "striped": False,
            "strip_rows": 0,
            "strip_budget_bytes": 0,
            "dir_couplers_active": True,
            "enlarger_illuminant": "TH-KG3",
            "c_filter_neutral": 0,
            "m_filter_neutral": 50.56998940268494 if case.colour else 65,
            "y_filter_neutral": 57.61856208793342 if case.colour else 55,
        },
        "render path or filter pack",
    )
    require(canonical(params) == canonical(docs["before"]) == canonical(docs["after"]), "session drift")
    scale = opened.get("coupler_monotone_scale")
    require(type(scale) in (float, int) and 0 <= scale <= 1, "coupler scale")
    normalized = dict(params)
    del normalized["camera_ssf_profile"]
    device, version = v._backend(docs["capabilities"])
    backend = docs["capabilities"]["backend"]
    fields(
        backend,
        {
            "working_precision": "float32",
            "vulkan_api_version": "1.2",
            "host": "native",
            "spectral": "native",
        },
        "backend",
    )
    require(backend["math_mode"].startswith("Vulkan probe passed"), "GPU probe")
    result = docs["result"]
    fields(
        result,
        {
            "case": case.code,
            "tier": "full",
            "width": W,
            "height": H,
            "row_stride_px": W,
            "reprint": 0,
            "negative_was_cached": 0,
            "device_lost": 0,
        },
        "full frame",
    )
    pid = result.get("progress_id")
    require(
        type(pid) is str
        and pid.startswith("p")
        and pid[1:].isascii()
        and pid[1:].isdigit()
        and 1 <= len(pid[1:]) <= 10
        and pid[1] != "0"
        and 1 <= int(pid[1:]) <= 4294967295,
        "progress id",
    )
    progress = docs["progress"]
    require("strip_segments" not in progress, "unexpected strip path")
    fields(
        progress,
        {
            "progress_id": pid,
            "pct": 100,
            "auto_exposure_ev": None,
            "cancelled": False,
            "done": True,
            "memory_pressure_critical": False,
            "stage": "scanning.cctf",
        },
        "completion",
    )
    nodes = progress.get("node_times")
    require(
        type(nodes) is dict
        and set(nodes) == (COLOUR_NODES if case.colour else MONO_NODES)
        and all(type(x) in (float, int) and math.isfinite(x) and x >= 0 for x in nodes.values()),
        "path",
    )
    memory = docs["memory"]
    fields(memory.get("pool"), {"pending_bytes": 0}, "pending")
    fields(
        memory.get("persistent"),
        {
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
        "residency",
    )
    fields(
        memory.get("pressure"),
        {"warn_events": 0, "critical_events": 0, "critical_pending": False},
        "pressure",
    )
    require(len(pixels) == W * H * 8, "print size")
    rgba = np.frombuffer(pixels, "<u2").reshape(-1, 4)
    require(
        np.all(rgba[:, 3] == 65535)
        and np.any(rgba[:, :3] != rgba[0, :3])
        and (not case.colour or np.any(rgba[:, 0] != rgba[:, 1])),
        "flat frame or alpha",
    )
    require((raw is None) == case.stage.startswith("X"), "trace inventory")
    info = trace(raw, case) if raw is not None else None
    return canonical((normalized, scale)), device, version, info


def extract(directory, case):
    require(not directory.is_symlink() and directory.resolve() == directory, "case alias")
    names = v.FILES | (set() if case.stage.startswith("X") else {"trace.bin"})
    items = list(directory.iterdir())
    require(
        {x.name for x in items} == names
        and all(x.is_file() and x.resolve() == x and x.stat().st_nlink == 1 for x in items),
        "case inventory",
    )
    require(
        (directory / "complete").read_bytes() == case.code.encode("ascii")
        and (directory / "input.f32").read_bytes() == SOURCE,
        "source or incomplete",
    )
    docs = {k: v._load(directory / (k + ".json")) for k in v.DOCUMENTS}
    raw = (directory / "trace.bin").read_bytes() if "trace.bin" in names else None
    return docs, (directory / "print.u16").read_bytes(), raw


def changes(left, right):
    x, y = [np.frombuffer(z, dtype="<u2").reshape(-1, 4)[:, :3].astype("i4") for z in (left, right)]
    delta = np.abs(x - y)
    return {
        "pixels": int((delta.max(axis=1) > 0).sum()),
        "components": int((delta != 0).sum()),
        "max_code": int(delta.max()),
        "mae_code": float(delta.mean()),
    }


class Replay:
    def __init__(self):
        self.outputs = {}
        self.witnesses = {}
        self.shared = {}
        self.stopped = False

    def stable(self, key, value):
        require(self.shared.setdefault(key, value) == value, f"changed {key}")

    def consume(self, case, docs, pixels, raw):
        require(not self.stopped, "stopped replay")
        # Clear the latch only after the entire observation passed.
        self.stopped = True
        result = self._check(case, docs, pixels, raw)
        self.stopped = False
        return result

    def _check(self, case, docs, pixels, raw):
        position = len(self.outputs)
        require(position < len(ORDER) and ORDER[position] == case, "sequence")
        config, device, version, obs = validate(case, docs, pixels, raw)
        i = case.number
        self.stable("config" + str(case.colour), config)
        self.stable("device", device)
        self.stable("version" + case.stage[0], version)
        if obs:
            self.stable("base" + str(case.colour), obs.base)
        if case.stage.endswith("off"):
            self.stable("bypass" + str(case.colour), pixels)
            if obs:
                self.stable("skipped" + str(case.colour), obs)
        elif case.stage.endswith("explicit"):
            require(pixels != self.outputs["Xoff", i], "all selections ineffective")
            self.stable("forced" + case.chosen, pixels)
            if i == 4:
                require(self.outputs["Xexplicit", 2] != pixels, "response profiles coincide")
            if obs:
                bypass = self.witnesses["Toff", i]
                require(obs.upload != bypass.upload, "rounded response lost")
                if i == 4:
                    ref = self.witnesses["Texplicit", 2]
                    require(
                        all(
                            getattr(ref, k) != getattr(obs, k) for k in ("response", "effective", "upload")
                        ),
                        "profiles indistinguishable",
                    )
        else:
            if case.effective:
                control = 2 if case.chosen == M4 else 4
                expected = self.outputs["Xexplicit", control]
                if obs:
                    require(obs == self.witnesses["Texplicit", control], "different auto response")
            else:
                expected = self.outputs["Xoff", i]
                if obs:
                    skip = self.witnesses["Toff", i]
                    require(
                        (obs.effective, obs.upload) == (skip.effective, skip.upload), "skip not neutral"
                    )
            require(expected == pixels, "unexpected selection effect")
        if obs:
            self.witnesses[case.stage, i] = obs
        self.outputs[case.stage, i] = pixels
        return {"accepted": len(self.outputs), "number": i, "stage": case.stage, "observed": bool(obs)}

    def report(self):
        require(not self.stopped, "previous failure")
        require(len(self.outputs) == len(ORDER) == 110 and len(self.witnesses) == 66, "incomplete")
        auto = [q for q in ORDER if q.stage == "Tauto"]
        wrong = [q.number for q in auto if q.chosen != q.expected]
        require(wrong == [*range(8, 18), 19, 20], "known error accounting")
        profiles = {}
        for i, label in ((2, M4), (4, R2)):
            w = self.witnesses["Texplicit", i]
            profiles[label] = {
                "changed": changes(self.outputs["Xexplicit", i], self.outputs["Xoff", i]),
                "response": matrix(w.response, "<f8").tolist(),
                "effective": matrix(w.effective, "<f8").tolist(),
            }
        return {
            "source": "synthetic",
            "complete": True,
            "c1_passed": not wrong,
            "allow_c2": False,
            "processes": len(self.outputs),
            "traces": len(self.witnesses),
            "approved_colour": 7,
            "reject_population": 13,
            "colour_population": 20,
            "unexpected_hits": wrong,
            "auto_selected": sum(bool(q.chosen) for q in auto),
            "auto_effective": sum(q.effective for q in auto),
            "profiles": profiles,
            "black_and_white_skipped": True,
            "short_table_identity": True,
            "requires_external_provenance": True,
        }


def replay(batch):
    root = batch.resolve(strict=True)
    replay = Replay()
    for name, subset in STAGES.items():
        path = root / name / "cases"
        require(
            path.resolve() == path and {p.name for p in path.iterdir()} == {f"{i:02}" for i in subset},
            "stage inventory",
        )
        for number in subset:
            case = Case(name, number)
            replay.consume(case, *extract(path / case.code, case))
    return replay.report()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("batch", type=Path)
    print(json.dumps(replay(ap.parse_args().batch), allow_nan=False, sort_keys=True))
