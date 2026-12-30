"""One R-05 PV1 cold session. All receipts and pixel files stay in the private batch."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import numpy as np

from cell import (DECODE, SIZE, Stop, check, digest, isolated, open_cell, pixels,
                  stage, tiff)
from replay import number, unique

PRODUCT = "1340567bb2bf1bd35ad4178f71be42344105ffc3"
TRACKED = "quality_only_process_vram_v2"
QUIET = "quality_only_startup_span_v3"
# One process per column, two consecutive generations within the column.
ROWS = (("plain", None, None), ("observe", None, None), ("display", "off", "off"),
        ("delivery", "on", "on"), ("reverse", "on", "off"), ("restore", None, None))
PLAN = [(step, side, arm) for step, view, file in ROWS
        for side, arm in (("view", view), ("file", file))]
# FNV-1a on the 65^3 x 3 FP32 values, not the serialized FP16 asset.
TABLE = "18961f7e6acb3522"


def decode(text):
    return json.loads(text, object_pairs_hook=unique,
                      parse_float=lambda x: number(float(x)), parse_constant=lambda x: number(float(x)))


def load(path):
    return decode(path.read_text(encoding="ascii"))


def readings(path):
    text = path.read_text(encoding="ascii")
    check(text.endswith("\n"), "truncated")
    return [decode(line) for line in text.splitlines()]


def save(path, data):
    with path.open("x", encoding="ascii") as stream:
        json.dump(data, stream, allow_nan=False, sort_keys=True)


def signature(data):
    return hashlib.sha256(json.dumps(data, allow_nan=False, sort_keys=True).encode()).hexdigest()


def describe(manifest, i):
    step, side, arm = PLAN[i]
    return dict(tag=f"{manifest['batch']}_{i:02}", index=i, step=step, side=side, arm=arm,
                identity=signature(manifest), product=PRODUCT)


def environment(folder, out, desc):
    env = {k: v for k, v in isolated(folder).items()
           if not k.upper().startswith(("R05_", "RAW01", "RAW02"))}
    if desc["index"] >= 2:
        env.update(R05_TAG=desc["tag"], R05_REFERENCE=str(out / "linear.bin"),
                   R05_RECEIPT=str(out / desc["tag"] / "probe.jsonl"))
        if desc["arm"]:
            env["R05_ARM"] = desc["arm"]
        if desc["index"] == 2:
            env["R05_SEED"] = "1"
    return env


def floats(bits, count):
    check(type(bits) is list and len(bits) == count
          and all(type(n) is int and 0 <= n <= 0xffffffff for n in bits), "constants")
    x = np.array(bits, dtype="<u4").view("<f4")
    check(np.isfinite(x).all() and np.any(x), "nonfinite_or_empty")


def verify_probe(p, desc, seq, cached, frozen):
    i = desc["index"]
    if i < 2:
        check(p is None, "plain_probe")
        return
    export = desc["side"] == "file"
    arm = desc["arm"] or "native"
    cam = export if arm == "native" else arm == "on"
    expected = dict(tag=desc["tag"], seq=seq, arm=arm, export=int(export),
                    w=SIZE[0], h=SIZE[1], channels=3 if export else 4, bits=16,
                    cached=int(cached), origin=1 if cached else seq, table=TABLE,
                    side=65, src=1, dst=0, cam=int(cam), shoulder=0,
                    linear="seed" if (i, seq) == (2, 1) else "equal")
    check(all(type(p[k]) is type(v) and p[k] == v for k, v in expected.items()), "probe_fields")
    check(p["kernel"] in ("spk_minilab", "spk_minilab_image"), "kernel")
    floats(p["matrix"], 9)
    suffix = r"(?:_push)?"
    check(re.fullmatch(p["kernel"] + (r"(?:_linear)?" if p["kernel"].endswith("_image") else "")
                       + suffix, p["variant"]), "print_shader")
    if p["decode_variant"]:
        check(re.fullmatch("spk_cctf_decode" + suffix, p["decode_variant"])
              and re.fullmatch(r"spk_matmul3(?:_push|_compact)?", p["matrix_variant"]), "matrix_shader")
    else:
        check(re.fullmatch("spk_cctf_decode_matmul3" + suffix, p["matrix_variant"]), "fused_matrix")
    check(re.fullmatch("spk_view_pack" + suffix, p["pack_variant"]), "pack_shader")
    for key in ("kernel", "variant", "matrix", "matrix_variant", "decode_variant", "pack_variant"):
        check(frozen.setdefault(key, p[key]) == p[key], "print_or_matrix")
    if cam:
        floats(p["k"], 22)
        # PV1 output_default knee (0, 1, 6), disabled lightness coefficients (0, 1, 1).
        check(p["k"][12:18] == [0, 1065353216, 1086324736, 0, 1065353216, 1065353216],
              "knee_or_lightness")
        check(re.fullmatch("[0-9a-f]{16}", p["cam_table"]), "cam_table")
        check(re.fullmatch(r"spk_cam16ucs_compress(?:_push|_compact|_minimal)?",
                           p["cam_variant"]), "cam_shader")
        for key in ("cam_table", "k", "cam_variant"):
            check(frozen.setdefault(key, p[key]) == p[key], "compression_constants")
    else:
        check(p["k"] == [] and p["cam_table"] == p["cam_variant"] == "", "unexpected_cam")


def probe_rows(folder, i, seq):
    path = folder / "probe.jsonl"
    if i < 2:
        check(not path.exists(), "plain_probe")
        return [None] * seq
    rows = readings(path)
    check(len(rows) == seq, "probe_count")
    return rows


def request(call, cfg, folder, desc, sid, params, gen, icc):
    base = dict(session=sid, process_version=1, no_film=False, adjustments={},
                geometry={}, display="srgb", generation=gen, long_edge=0)
    if desc["side"] == "view":
        stage("preview")
        reply, data = call("render_view", **base, tier="full", format="rgba16", export_intent=False)
        check(reply["process_version"] == 1, "view_pv")
        rgb = pixels(reply, data, False)
    else:
        stage("export")
        path = folder / f"{gen}.tif"
        check(not path.exists(), "unexpected_file")
        reply, _ = call("export_frame", **base, format="tiff16", color_space="sRGB",
                        tiff_compression="none", decode=DECODE, source_path=str(cfg.source),
                        path=str(path), overwrite=False)
        rgb = tiff(reply, path, icc)
    check(type(reply["generation"]) is int and reply["generation"] == gen
          and type(reply["print_cached"]) is bool
          and "source" not in reply["timings_ms"], "generation_or_redecode")
    check(call("get_params", session=sid)[0]["params"] == params, "recipe_changed")
    return np.ascontiguousarray(rgb), reply["print_cached"]


def frame_path(out, manifest, i, seq):
    return out / describe(manifest, i)["tag"] / f"{seq}.rgb"


def check_reference(out, manifest, i, seq, rgb, frozen):
    """Key by direction, not absolute difference. Keep the first two native anchors."""
    if i < 2 and seq == 1:
        frozen[f"anchor{i}"] = digest(frame_path(out, manifest, i, seq))
        return
    _, side, arm = PLAN[i]
    ref = int(side == "file" if arm is None else arm == "on")
    path = frame_path(out, manifest, ref, 1)
    check(digest(path) == frozen[f"anchor{ref}"], "anchor_changed")
    check(np.array_equal(rgb, np.fromfile(path, dtype="<u2").reshape(rgb.shape)), "endpoint_changed")


def run(cfg, manifest, desc, frozen, folder, host_type):
    i = desc["index"]
    here = cfg.out / desc["tag"]
    icc = (cfg.resources / "io/sRGB.icc").read_bytes()
    check(icc[36:40] == b"acsp", "reference_icc")
    env = environment(folder, cfg.out, desc)
    started = time.monotonic()
    host = host_type([str(cfg.host), "--resources", str(cfg.resources)], env=env)
    timer = threading.Timer(max(0, 88 - (time.monotonic() - started)), host.p.kill)
    timer.start()

    def call(method, **kwargs):
        header, payload = host.call(method, kwargs)
        check(header["ok"] is True and bool(payload) == (method == "render_view"), "rpc_" + method)
        return header["result"], payload

    try:
        hello, _ = call("hello")
        gpu = hello["backend"]
        check(gpu["available"] is True and gpu["api"] == "vulkan"
              and gpu["render_core"] == "native-vulkan"
              and Path(hello["resources_dir"]).resolve() == cfg.resources
              and 1 in hello["process_versions"]
              and {"render_view", "export_frame", "get_params"} <= set(hello["methods"]), "host")
        mode = gpu["math_mode"]
        check(gpu["device_name"] == manifest["device"].split(",")[0] and mode
              and frozen.setdefault("math", mode) == mode, "gpu_identity")
        sid, params = open_cell(call, SimpleNamespace(source=cfg.source, style="2383", pv=1))
        check(call("get_params", session=sid)[0]["params"] == params, "readback")
        recipe = signature(params)
        check(frozen.setdefault("recipe", recipe) == recipe, "cold_recipe")
        frames = []
        for seq in (1, 2):
            gen = 2 * i + seq
            rgb, cached = request(call, cfg, folder, desc, sid, params, gen, icc)
            file = frame_path(cfg.out, manifest, i, seq)
            with file.open("xb") as stream:
                stream.write(memoryview(rgb).cast("B"))
            p = probe_rows(here, i, seq)[-1]
            frame = dict(**desc, seq=seq, generation=gen, cached=cached, probe=p,
                         pixels=digest(file), recipe=recipe, pid=host.p.pid)
            save(here / f"{seq}.json", frame)
            check(not cached or seq == 2, "cold_cache")
            verify_probe(p, desc, seq, cached, frozen)
            check_reference(cfg.out, manifest, i, seq, rgb, frozen)
            frames.append(frame)
        stage("close")
        call("close", session=sid)
        call("shutdown")
        check(host.p.wait(timeout=8) == 0 and not host.early and not host.p.stdout.read(1), "shutdown")
        elapsed = time.monotonic() - started
        check(elapsed < 88, "host_deadline")
        stage("drain")
        check(sum("open " + sid + " " in line and "3514x2344 gpu-bayer unpack " in line
                  for line in host.stderr) == 1, "bayer")
        check(probe_rows(here, i, 2) == [r["probe"] for r in frames], "probe_changed")
        return dict(**desc, pid=host.p.pid, started=started, frames=frames, seconds=elapsed,
                    device=gpu["device_name"], math=mode, closed=True)
    finally:
        timer.cancel()
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=8)
        timer.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("out", "host", "product", "resources", "source"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--index", required=True, type=int, choices=range(12))
    args = parser.parse_args()
    manifest = load(args.out / "manifest.json")
    desc = describe(manifest, args.index)
    here = args.out / desc["tag"]
    check(os.getenv("ORCA_EXPERIMENT_ACTIVE") == manifest["run"]
          and os.getenv("RAW01_STAGE") == str(here / "stage"), "worker_identity")
    sys.path.insert(0, str(args.product / "engine/tests"))
    from host_smoke import Host
    from vram_meter import identify

    check(manifest["admission"] == QUIET, "worker_protocol")

    class Traced(Host):
        def __init__(self, *argv, **kwargs):
            super().__init__(*argv, **kwargs)
            identify(here, self.p)

    with tempfile.TemporaryDirectory(dir=here) as directory:
        result = run(args, manifest, desc, load(here / "expected.json"), Path(directory), Traced)
    save(here / "result.json", result)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
