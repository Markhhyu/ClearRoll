"""Frozen protocol and comparisons for the #416 public pair on a software Vulkan host."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "white_open"))
import capture as rpc
from frame_wire import make_png
from route import MAIN, PACK, PAYLOADS, RUNS, STOCKS, VERSIONS, digest, load, need

ARMS = ("base", "effective")
HISTORIES = (*RUNS, "WAOA", "WBOB", "WAOB", "WBOA")
PNG = "2bd9a5ec3af5a580bf75a06b128e5672d00de24c3a1ce1d231aed99d450ab95c"
ICC = "f869f25625302eef46cd74fe56ec11adbfa7cf20db6f70b8efdddcbeec4323a0"
PROFILE = "profiles/kodak_vision3_50d.json"


def decode_history(history):
    need(history in HISTORIES, "unplanned history")
    return (history[1], history[3]) if history.startswith("W") else (None, history)


def route(lab, letter):
    return lab / "packs" / PACK / VERSIONS[letter][0] / "files"


def write_fixtures(lab, source):
    raw = (source / "engine/resources" / PROFILE).read_bytes()
    marker = b'"stock": "kodak_vision3_50d"'
    light = b'"reference_illuminant": "D55"'
    need(raw.count(marker) == raw.count(light) == 1, "profile drift")
    a = raw.replace(marker, b'"stock": "custom"')
    b = a.replace(light, b'"reference_illuminant": "D65"')
    png = make_png()
    for key, data in (("A", a), ("B", b)):
        root = route(lab, key)
        root.mkdir(parents=True)
        with (root / "custom.json").open("xb") as out:
            out.write(data)
        with (lab / f"{key}.png").open("xb") as out:
            out.write(png)
    check_fixtures(lab)
    return {
        "baseline": hashlib.sha256(raw).hexdigest(),
        "png": PNG,
        "icc": ICC,
        "profiles": PAYLOADS,
        "versions": VERSIONS,
        "stocks": STOCKS,
        "main": MAIN,
    }


def check_fixtures(lab):
    for letter in "AB":
        root = route(lab, letter)
        need(
            sorted(p.name for p in root.iterdir()) == ["custom.json"]
            and digest(root / "custom.json") == PAYLOADS[letter],
            "public material changed",
        )
        need(digest(lab / f"{letter}.png") == PNG, "synthetic input changed")
    need(digest(lab / "host/engine/io/sRGB.icc") == ICC, "ICC changed")


def sw_device(device):
    backend = device["backend"]
    need(
        backend["device_name"].lower().startswith("llvmpipe")
        and backend["render_core"] == "native-vulkan"
        and backend["api"] == "vulkan"
        and backend["available"] is True
        and isinstance(backend["math_mode"], str)
        and "storage buffers past the advertised" not in backend["math_mode"],
        "software backend with strict limits required",
    )


def warm_ok(reply):
    for field, stock in STOCKS.items():
        rpc.same(reply[field], stock, "preheat stocks")
    steps = reply["steps"]
    need(
        reply["already_warm"] is False
        and reply["render_core"] == "native-vulkan"
        and [s["name"] for s in steps] == ["profiles", "pipeline", "kernels"]
        and all(s["ok"] is True and "error" not in s for s in steps),
        "preheat steps",
    )


def validate_open(opened, seen):
    sid = opened["session"]
    need(type(sid) is str and sid and sid not in seen, "new session required")
    seen.add(sid)
    need(
        opened["full_resolution"] is True
        and opened["kind"] == "png"
        and (opened["width"], opened["height"], opened["process_version"]) == (rpc.W, rpc.H, 1)
        and opened["output_color_space"] == "ProPhoto RGB"
        and opened["input_profile"] == {"source": "user-override", "profile_name": "Linear ProPhoto RGB"}
        and opened["detected_input"]["input_color_space"] == "ProPhoto RGB"
        and opened["detected_input"]["input_cctf_decoding"] is False
        and opened["timings_ms"]["prefetch_hit"] is False,
        "PV1 open",
    )
    rpc.require_params(opened["params"], STOCKS["film_stock"])
    return sid, opened["params"]


def assess(arm, history, index, data, target, previous):
    """All arms use the unmodified host's cold files, including candidate cold frames."""
    warm, opens = decode_history(history)
    need(arm in ARMS and 0 <= index < len(opens), "unplanned position")
    before = opens[index - 1] if index else warm
    need((previous is None) == (before is None), "missing or unexpected predecessor")
    issue = arm == "base" and ((len(opens) == 3 and index == 1) or (warm and warm != opens[0]))
    frame = rpc.pixels(data, "view")
    goal = rpc.pixels(target, "view")
    if not rpc.identity(frame, goal):
        need(issue, "control or candidate drift")
        need(data != previous, "possible stale frame or root")
    result = {"to_target": rpc.differences(frame, goal)}
    # Previous always means the previous letter's cold control, even after a wrong frame.
    if before:
        result["to_previous"] = rpc.differences(frame, rpc.pixels(previous, "view"))
    return result


def compare(evidence, arm, history, index, outlet, data):
    warm, opens = decode_history(history)
    current = opens[index]
    before = opens[index - 1] if index else warm

    def cold(letter):
        return (evidence / "base" / letter / f"0.{outlet}").read_bytes()

    first = arm == "base" and len(history) == 1
    target = data if first else cold(current)
    result = assess(arm, history, index, data, target, cold(before) if before else None)
    if index:
        preceding = (evidence / arm / history / f"{index - 1}.{outlet}").read_bytes()
        result["to_previous_frame"] = rpc.differences(
            rpc.pixels(data, "view"), rpc.pixels(preceding, "view")
        )
    if first and current == "B":
        need(data != cold("A"), "cold A and B indistinguishable")
        result["cold_AB"] = rpc.differences(rpc.pixels(data, "view"), rpc.pixels(cold("A"), "view"))
    return result


def check_stats(stats, previous):
    need(
        stats["hits"] >= previous["hits"]
        and stats["misses"] >= previous["misses"]
        and 0 < stats["setup_tc_luts"] <= 4,
        "setup stats",
    )


def exercise(wire, lab, scratch, evidence, arm, history, receipt):
    warm, opens = decode_history(history)
    device, initial = rpc.hello(wire, lab, 0)
    sw_device(device)
    need(initial["setup_tc_luts"] == 0, "nonempty setup cache at launch")
    receipt.update(device=device, initial=initial, frames=[])
    first = arm == "base" and history == "A"
    baseline = None if first else load(evidence / "base/A/receipt.json")
    if baseline:
        rpc.same(device, baseline["device"], "host or backend drift")
        rpc.same(initial, baseline["initial"], "initial cache drift")
    previous = initial
    if warm:
        wire.roots = [str(route(lab, warm))]
        answer = wire.result("warm_up", **STOCKS)
        warm_ok(answer)
        idle, previous = rpc.hello(wire, lab, 0)
        rpc.same(idle, device, "backend changed")
        check_stats(previous, initial)
        receipt["warm"] = {"letter": warm, "stats": previous, "result": answer}
    seen = set()
    for i, letter in enumerate(opens):
        wire.roots = [str(route(lab, letter))]
        opened = wire.result(
            "open",
            path=str(lab / (letter + ".png")),
            process_version=1,
            params={**rpc.PARAMS, **STOCKS},
            decode={"input_color_space_override": "linear-prophoto"},
        )
        sid, params = validate_open(opened, seen)
        if baseline:
            rpc.same(params, baseline["params"], "parameter drift")
        receipt["params"] = params
        rpc.same(wire.result("get_params", session=sid)["params"], params, "open readback")
        active, stats = rpc.hello(wire, lab, 1)
        rpc.same(active, device, "backend changed")
        check_stats(stats, previous)
        frame = {"letter": letter, "session": sid, "opened": stats, "comparisons": {}}
        receipt["frames"].append(frame)
        images = {}
        for outlet in rpc.OUTLETS:
            data = rpc.render(wire, scratch, i, sid, 1, params, outlet)
            (scratch / f"{i}.{outlet}").rename(wire.src.parent / f"{i}.{outlet}")
            if outlet == "tiff":
                (scratch / f"{i}.tif").rename(wire.src.parent / f"{i}.tif")
            frame["comparisons"][outlet] = compare(evidence, arm, history, i, outlet, data)
            images[outlet] = data
        rpc.same(wire.result("get_params", session=sid)["params"], params, "final readback")
        rpc.same(wire.result("close", session=sid), {}, "close")
        closed, previous = rpc.hello(wire, lab, 0)
        rpc.same(closed, device, "backend changed")
        check_stats(previous, stats)
        rpc.healthy(wire)
        frame.update(closed=previous, full_equals_tiff=images["view"] == images["tiff"])
    rpc.same(wire.result("shutdown"), {}, "shutdown")
    need(wire.seq == 2 + 2 * int(bool(warm)) + 13 * len(opens), "RPC count")
