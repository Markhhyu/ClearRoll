"""M-Q6 host protocol. Replay only. No launch or access to the live desktop.

Run from the repository root, with this directory on the module path.
The caller supplies the exchange, inputs and outputs for one isolated process.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pv2_read as judge

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
import host_cases as cases
from host_cases import H, W, check, digest, encoded, same

OPEN = {
    **cases.PARAMS,
    "auto_exposure": False,
    "auto_exposure_method": "balanced",
    "exposure_compensation_ev": 0,
    "camera_filter": "",
    "camera_ssf_profile": "off",
    "overscan_pair": False,
    "digital_intermediate": False,
}
DECODE = {"input_color_space_override": "linear-prophoto"}
ERRORS = {
    "refused": {
        "code": "engine_error",
        "message": "view: this recipe uses encoded Digital Intermediate or half-frame compositing",
    },
    "early": {"code": "bad_request", "message": "no_film is unavailable for a half-frame pair"},
}
SENTINEL = b"M-Q6 synthetic destination\n"


def valid_open(reply):
    same(
        [
            reply[k]
            for k in ("width", "height", "kind", "full_resolution", "process_version", "output_color_space")
        ],
        [W, H, "png", True, 2, "ProPhoto RGB"],
        "open",
    )
    same(
        reply["input_profile"],
        {"source": "user-override", "profile_name": "Linear ProPhoto RGB"},
        "assigned profile",
    )
    indata = reply["detected_input"]
    same([indata["input_color_space"], indata["input_cctf_decoding"]], ["ProPhoto RGB", False], "decode")
    check(reply["timings_ms"]["prefetch_hit"] is False, "prefetch")
    check(type(reply["session"]) is str and reply["session"], "session")
    values = reply["params"]
    cases.check_schema(values)
    for k, v in {
        **OPEN,
        "input_color_space": "ProPhoto RGB",
        "input_cctf_decoding": False,
        "output_color_space": "ProPhoto RGB",
        "output_cctf_encoding": True,
        "exposure_baseline_ev": 0,
    }.items():
        if type(v) in (int, float):
            check(cases.number(values[k]) and abs(values[k] - v) <= 1e-6, "setting " + k)
        else:
            same(values[k], v, "setting " + k)
    return values


def changed(values, start):
    cases.check_schema(values)
    different = {k for k, v in values.items() if encoded(v) != encoded(start[k])}
    if not different:
        return "-"
    for tag, name in judge.FLAGS.items():
        if different == {name} and values[name] is True and start[name] is False:
            return tag
    raise ValueError("extra parameter change")


def image_view(reply, raw, generation, pv):
    # The receipt must report the requested version. Use the same image checks for both versions.
    same(reply["process_version"], pv, "view PV")
    image = reply["image"]
    same([reply["generation"], reply["tier"]], [generation, "full"], "view")
    same(
        [
            image[k]
            for k in (
                "format",
                "color_space",
                "width",
                "height",
                "source_width",
                "source_height",
                "row_bytes",
                "processed",
                "geometry",
            )
        ],
        ["rgba16", "sRGB", W, H, W, H, W * 8, True, {}],
        "metadata",
    )
    check(len(raw) == W * H * 8, "view length")
    data = np.frombuffer(raw, dtype="<u2").reshape(-1, 4)
    check(np.all(data[:, 3] == 65535), "view alpha")
    return data[:, :3].tobytes()


def image_proof(reply, raw, generation):
    same(
        [
            reply[k]
            for k in (
                "generation",
                "color_space",
                "bit_depth",
                "file_width",
                "file_height",
                "compression_simulated",
            )
        ],
        [generation, "sRGB", 16, W, H, False],
        "proof",
    )
    same(
        [reply["image"][k] for k in ("width", "height", "row_bytes", "format", "color_space")],
        [W, H, W * 4, "rgba8", "sRGB"],
        "proof metadata",
    )
    check(len(raw) == W * H * 4 and reply["stats"]["pixels"] == W * H, "proof size")
    check(raw[3::4] == b"\xff" * (W * H), "proof alpha")
    return raw


class Dialog:
    def __init__(self, exchange, storage):
        self.exchange = exchange
        self.storage = storage
        self.session = None
        self.count = self.generation = 0
        self.answers = []

    def ask(self, method, expected="ok", private=False, **inputs):
        self.count += 1
        if self.session is not None:
            if private:
                inputs.update(source_path=self.storage.source, decode=DECODE)
            else:
                inputs["session"] = self.session
        reply, raw = self.exchange({"id": self.count, "method": method, "params": inputs})
        check(type(reply) is dict and type(raw) is bytes, "transport")
        same([reply["id"], reply["ok"]], [self.count, expected == "ok"], "reply " + method)
        if expected != "ok":
            check(not raw and set(reply) == {"id", "ok", "error"}, "unexpected reply data")
            same(reply["error"], ERRORS[expected], "rejection " + method)
            return None, raw
        check(set(reply) == {"id", "ok", "result"} and type(reply["result"]) is dict, "missing result")
        check(not raw or method in ("render_view", "render_proof"), "unexpected payload")
        return reply["result"], raw

    def read(self, method, **params):
        return self.ask(method, **params)[0]

    def frame(self, kind, *, pv=2, expected="ok", private=False, bypass=False, snapshot=None):
        self.generation += 1
        n = self.generation
        req = {
            "generation": n,
            "process_version": pv,
            "geometry": {},
            "adjustments": {},
            "tier": "full",
            "long_edge": 0,
            "no_film": bypass,
        }
        if snapshot is not None:
            req["params"] = snapshot
        if kind == "V":
            req.update(display="srgb", format="rgba16", export_intent=False)
        else:
            req.update(color_space="sRGB", format="tiff16", tiff_compression="none")
            if kind == "P":
                req.update(proof_long_edge=W, display="srgb")
            else:
                req.update(path=self.storage.prepare(n), overwrite=True)
        reply, raw = self.ask(judge.METHOD[kind], expected, private, **req)
        self.answers.append(expected)
        if expected != "ok":
            if kind in ("C", "E"):
                check(self.storage.output(n) == SENTINEL, "destination modified on failure")
            return None
        check(
            not private and "source" not in reply["timings_ms"] and type(reply["print_cached"]) is bool,
            "render path",
        )
        if bypass:
            check(reply["print_cached"] is False, "bypass cache")
        if kind == "V":
            data = image_view(reply, raw, n, pv)
        elif kind == "P":
            data = image_proof(reply, raw, n)
        else:
            check(kind == "E", "unexpected Cineon")
            values, _ = cases.scan(reply, self.storage.output(n), n, req["path"])
            data = values.astype("<u2", copy=False).tobytes()
        size = 4 if kind == "P" else 6
        check(len(data) == size * W * H and data != data[:size] * (W * H), "empty or constant")
        return data


def consume(role, exchange, storage, resources, device):
    """Verify all packets and outputs of an isolated host, then reduce to one public row."""
    probe = judge.identity(role)
    check(storage.input() == cases.make_png("A"), "source")
    dialog = Dialog(exchange, storage)
    hello = dialog.read("hello")
    cases.backend(hello, device, resources)
    check(
        hello["export_pipeline"] is False and set(judge.METHOD.values()) <= set(hello["methods"]),
        "pipeline",
    )
    opened = dialog.read("open", path=storage.source, process_version=2, decode=DECODE, params=OPEN)
    frozen = valid_open(opened)
    dialog.session = opened["session"]

    def state():
        return changed(dialog.read("get_params")["params"], frozen)

    check(state() == "-", "opening state")
    frame = dialog.frame
    view = frame("V")
    check(view == frame("V"), "warm view")
    images = [view, frame("P"), frame("E")]
    check(view == images[2], "first view and export")
    images.extend(frame(k, bypass=True) for k in "VPE")
    check(images[0] == images[2] and images[3] == images[5] and len(set(images)) == 4, "initial outputs")
    states = [state()]
    check(states[0] == "-", "control drift")
    flag = probe["flag"]
    snapshot = None
    if flag != "-":
        key = judge.FLAGS[flag]
        if probe["method"].startswith("set_params+"):
            ack = dialog.read("set_params", delta={key: True})
            same(ack["invalidated"], "print" if flag == "D" else "shoot", "set invalidation")
            check(changed(ack["params"], frozen) == state() == flag, "explicit setting")
        else:
            snapshot = {**frozen, key: True}
    (kind,) = [k for k, m in judge.METHOD.items() if m == probe["method"].split("+")[-1]]
    images.append(
        frame(
            kind,
            pv=probe["pv"],
            expected=probe["reply"],
            private=probe["target"] == "file",
            bypass=probe["bypass"],
            snapshot=snapshot,
        )
    )
    case = role[1:]
    if case == "LD":
        check(images[6] is not None and images[6] not in images[:6], "legacy output")
    elif probe["reply"] == "ok":
        index = {"OK": 0, "BVD": 3, "BPD": 4, "BED": 5}[case]
        check(images[6] == images[index], "probe mismatch")
    states.append(state())
    if case in ("LD", "SD", "SH"):
        check(states[1] == flag, "control missing")
    elif case in ("VD", "PD", "ED", "VH", "PH", "EH", "BVD"):
        check(states[1] in ("-", flag), "unrelated residue")
    else:
        check(states[1] == "-", "control residue")
    retry = "refused" if states[1] != "-" else "ok"
    for k in "VE":
        value = frame(k, expected=retry)
        images.append(value)
        states.append(state())
        check(states[-1] == states[1] and value == (view if retry == "ok" else None), "retry drift")
    restored = frame("V", snapshot=frozen)
    check(restored == view, "restored view")
    states.append(state())
    check(states[-1] == "-", "restored state")
    check(frame("V") == view, "repeat after restore")
    images.append(restored)
    for i, k in enumerate("PE", 1):
        images.append(frame(k))
        check(images[-1] == images[i], "recovered image")
    states.append(state())
    check(images[-3:] == images[:3] and states[-2:] == ["-", "-"], "restored baseline")
    final = dialog.read("progress")
    check(
        final["memory_pressure_critical"] is False and final["pct"] == 100 and final["progress_id"],
        "progress",
    )
    same(dialog.read("close"), {}, "close")
    check(storage.input() == cases.make_png("A"), "input changed")
    check(dialog.count == (27 if role[1:] in ("SD", "SH") else 25) and dialog.generation == 14, "sequence")
    row = dict(**probe, states=states, images=[None if raw is None else digest(raw) for raw in images])
    outcome = judge.classify(row, role)
    return {
        "row": row,
        "outcome": outcome,
        "requests": dialog.count,
        "answers": dialog.answers,
        "fixed": digest(encoded(frozen)),
    }
