"""One supervised host process per cross-photo history. See monitor.py."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading

from route import LIMIT, RUNS, digest, load, need, parse, regular, save, verify_copy

TESTS = Path(__file__).resolve().parents[3] / "tests/imaging_next"
sys.path[:0] = [str(TESTS / "controls/material_cache"), str(TESTS / "baseline")]
import composition
from frame_check import H, W, differences, identity, pixels
from frame_wire import PARAMS, check_idle_exposure, display_rgb, params_for, require_params, same

OUTLETS = ("live", "view", "tiff")
FAULT = re.compile(rb"VK_ERROR|device[\s_-]+(?:is[\s_-]+)?lost|VkResult[\s:=()]*-4\b|"
                   rb"out[\s_-]+of[\s_-]+(?:(?:device|host)[\s_-]+)?memory", re.I)


class Wire:
    """Synchronous direct RPC only. Preserve the exact byte streams, including failed replies."""

    def __init__(self, proc, folder):
        self.proc = proc
        self.src = folder / "stdin.bin"
        self.dst = folder / "stdout.bin"
        self.stderr = folder / "stderr.log"
        self.seq = 0
        self.roots = []

    def call(self, method, **params):
        self.seq += 1
        req = {"id": self.seq, "method": method, "params": {**params, "profile_roots": self.roots}}
        header = json.dumps(req, allow_nan=False).encode()
        request = struct.pack("<II", len(header), 0) + header
        with self.src.open("ab") as stream:
            need(stream.tell() + len(request) <= LIMIT, "input limit")
            stream.write(request)
        self.proc.stdin.write(request)
        self.proc.stdin.flush()
        with self.dst.open("ab") as stream:
            prefix = self.proc.stdout.read(8)
            stream.write(prefix)
            h, n = struct.unpack("<II", prefix)
            need(0 < h and stream.tell() + h + n <= LIMIT, "frame limit")
            body = self.proc.stdout.read(h + n)
            stream.write(body)
        need(len(body) == h + n and not FAULT.search(body[:h]), "frame diagnostics")
        need(self.stderr.stat().st_size <= LIMIT and not FAULT.search(self.stderr.read_bytes()),
             "stderr diagnostics")
        reply = parse(body[:h])
        need(set(reply) == {"ok", "result", "id"} and reply["ok"] is True and
             type(reply["id"]) is int and reply["id"] == self.seq and type(reply["result"]) is dict,
             "RPC " + method)
        need(n == (W*H*8 if method == "render_view" else 0), "payload size")
        return reply["result"], body[h:]

    def result(self, method, **params):
        return self.call(method, **params)[0]


def hello(wire, folder, sessions):
    h = wire.result("hello")
    b = h["backend"]
    need(h["protocol"] == 1 and 1 in h["process_versions"] and
         {"open", "render_view", "export_frame", "memory_report", "close"} <= set(h["methods"])
         and "rgba16" in h["view_formats"] and b["available"] is True
         and b["api"] == "vulkan" and b["render_core"] == "native-vulkan" and b["device_name"]
         and Path(h["resources_dir"]).resolve() == (folder / "host/engine").resolve(), "host")
    stats = h["capabilities"]["backend"]["session_cache"]
    need(stats["entries"] == sessions and stats["enabled"] is False, "session count")
    for k in ("hits", "misses", "setup_tc_luts", "setup_cam16"):
        need(type(stats[k]) is int and stats[k] >= 0, "statistics")
    return {k: h[k] for k in ("protocol", "backend", "build_info", "host_version")}, stats


def healthy(wire):
    report = wire.result("memory_report")
    p = report["pressure"]
    need(p["warn_events"] == p["critical_events"] == 0 and p["critical_pending"] is False,
         "pressure")
    need(not report["persistent"]["sessions"] and report["pool"]["pending_bytes"] == 0,
         "retained session")


def render(wire, folder, i, sid, version, params, outlet):
    generation = i*len(OUTLETS) + OUTLETS.index(outlet) + 1
    path = folder / f"{i}.tif"
    method, args = params_for("tiff" if outlet == "tiff" else "view", generation,
                              str(path) if outlet == "tiff" else None)
    args["process_version"] = version
    if outlet == "live":
        args["tier"] = "live"
    result, payload = wire.call(method, session=sid, **args)
    same(result["generation"], generation, "generation")
    same(result["print_cached"], outlet == "tiff", "print cache")
    need("source" not in result["timings_ms"], "external decode")
    if outlet == "tiff":
        need(result["bytes"] == regular(path).stat().st_size and result["color_space"] == "sRGB"
             and (result["width"], result["height"]) == (W, H), "TIFF dimensions")
        rgb, profile = composition.tiff16(path.read_bytes())
        need(rgb.shape == (H, W, 3) and profile == digest(folder.parent / "host/engine/io/sRGB.icc"),
             "ICC or dimensions")
        data = rgb.tobytes()
    else:
        image = result["image"]
        need(result["process_version"] == version and result["tier"] == args["tier"]
             and image["processed"] is True and image["geometry"] == {}
             and (image["width"], image["height"], image["source_width"], image["source_height"],
                  image["row_bytes"], image["format"], image["color_space"]) ==
                 (W, H, W, H, W*8, "rgba16", "sRGB"), "view metadata")
        data = display_rgb(payload)
    progress = wire.result("progress", session=sid)
    need(progress["pct"] == 100 and progress["memory_pressure_critical"] is False and
         isinstance(progress["progress_id"], str) and progress["progress_id"], "completion")
    check_idle_exposure(params, progress)
    (folder / f"{i}.{outlet}").write_bytes(data)
    return data


def judge(history, index, target, previous, frame):
    """Permit only the middle frame of a switch to depend on earlier material."""
    hot = len(history) == 3 and index == 1
    if hot and not identity(frame, target):
        need(not identity(frame, previous), "possible stale root or frame")
    else:
        need(identity(frame, target), "control drift")
    result = {"to_target": differences(frame, target)}
    if hot:
        result["to_previous"] = differences(frame, previous)
    return result


def compare(folder, history, i, outputs):
    report = {}
    for k, data in outputs.items():
        frame = pixels(data, "view")
        if len(history) == 1:
            if history == "B":
                cold = pixels((folder / "A" / f"0.{k}").read_bytes(), "view")
                need(not identity(cold, frame), "cold images indistinguishable")
                report[k] = {"cold_AB": differences(frame, cold)}
            continue
        target = pixels((folder / history[i] / f"0.{k}").read_bytes(), "view")
        previous = pixels((folder / history[0] / f"0.{k}").read_bytes(), "view")
        report[k] = judge(history, i, target, previous, frame)
    return report


def exercise(wire, folder, plan, history, receipt):
    device, cold = hello(wire, folder, 0)
    receipt.update(device=device, initial=cold, frames=[])
    baseline = load(folder / "A/receipt.json") if history != "A" else None
    if baseline:
        same(device, baseline["device"], "host or GPU changed")
        same(cold, baseline["initial"], "initial cache drift")
    seen = set()
    previous = cold
    for i, letter in enumerate(history):
        route = plan["routes"][letter]
        version = route["processVersion"]
        wire.roots = [route["root_copy"]]
        opened = wire.result("open", path=str(folder / (letter + ".png")), process_version=version,
                             params={**PARAMS, **route["params"]},
                             decode={"input_color_space_override": "linear-prophoto"})
        sid = opened["session"]
        need(type(sid) is str and sid and sid not in seen, "new session required")
        seen.add(sid)
        need(opened["full_resolution"] is True and opened["kind"] == "png" and
             (opened["width"], opened["height"], opened["process_version"]) == (W, H, 1) and
             opened["output_color_space"] == "ProPhoto RGB" and
             opened["input_profile"] == {"source": "user-override", "profile_name": "Linear ProPhoto RGB"}
             and opened["detected_input"]["input_color_space"] == "ProPhoto RGB" and
             opened["detected_input"]["input_cctf_decoding"] is False and
             opened["timings_ms"]["prefetch_hit"] is False, "PV1 open")
        params = opened["params"]
        require_params(params, route["params"]["film_stock"])
        if baseline:
            same(params, baseline["params"], "cross-version parameter drift")
        receipt["params"] = params
        same(wire.result("get_params", session=sid)["params"], params, "open readback")
        active, stats = hello(wire, folder, 1)
        same(active, device, "backend changed")
        need(stats["hits"] >= previous["hits"] and stats["misses"] >= previous["misses"] and
             0 < stats["setup_tc_luts"] <= 4, "setup stats")
        images, comparisons = {}, {}
        for k in OUTLETS:
            data = render(wire, folder / history, i, sid, version, params, k)
            comparisons.update(compare(folder, history, i, {k: data}))
            images[k] = data
        same(wire.result("get_params", session=sid)["params"], params, "final readback")
        same(wire.result("close", session=sid), {}, "close")
        closed, previous = hello(wire, folder, 0)
        same(closed, device, "backend changed")
        healthy(wire)
        receipt["frames"].append({"letter": letter, "session": sid, "opened": stats,
                                  "closed": previous, "comparisons": comparisons,
                                  "full_equals_tiff": images["view"] == images["tiff"]})
    same(wire.result("shutdown"), {}, "shutdown")


def run(folder, history):
    need(int(os.environ["WHITE_OPEN_PARENT"]) == os.getppid() and history in RUNS, "supervised worker")
    plan = load(folder / "plan.json")
    verify_copy(folder, plan)
    case = folder / history
    exe = folder / "host/clearroll-host.exe"
    receipt = {"history": history, "identity": plan["identity"], "complete": False}
    with (case / "stderr.log").open("xb") as err:
        proc = subprocess.Popen([str(exe), "--resources", str(exe.parent / "engine")], cwd=case,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        timer = threading.Timer(105, proc.kill)
        timer.start()
        try:
            wire = Wire(proc, case)
            receipt["pid"] = proc.pid
            exercise(wire, folder, plan, history, receipt)
            proc.stdin.close()
            need(proc.wait(timeout=5) == 0 and proc.stdout.read(1) == b"", "host exit or trailing data")
            need(not FAULT.search(regular(wire.stderr).read_bytes()), "diagnostics")
            verify_copy(folder, plan)
            receipt.update(complete=True, requests=wire.seq)
        finally:
            timer.cancel()
            timer.join()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
            receipt["exit"] = proc.returncode
            save(case / "receipt.json", receipt)
