"""One guarded, offline half-size RAW session. Never use this as a full-frame signoff."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import numpy as np
import tifffile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/raw01d_probe"))
from recipe import film_delta

SIZE = (3514, 2344)
DECODE = dict(raw_mode="compatible16", half_size=True, white_balance={"mode": "as_shot"},
              lens_correction=False)


class Stop(Exception):
    """Only fixed labels may leave the private worker."""


def check(ok, label):
    if not ok:
        raise Stop(label)


def stage(name):
    marker = os.getenv("RAW01_STAGE")
    if marker:
        path = Path(marker)
        tmp = path.with_suffix(".next")
        with tmp.open("x", encoding="ascii") as f:
            f.write(name)
        tmp.replace(path)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compare(rgb, file):
    """Ordinary preview is uint16. Proof is uint8 after file quantization."""
    check(rgb.shape == file.shape and rgb.ndim == 3 and rgb.shape[2] == 3 and rgb.size
          and rgb.dtype in (np.uint8, np.uint16) and file.dtype == np.uint16, "layout")
    proof = rgb.dtype == np.uint8
    changed = over = peak = l1 = 0
    for row in range(0, len(rgb), 64):
        a = rgb[row:row + 64].astype(np.int32)
        b = file[row:row + 64].astype(np.int32)
        if proof:
            b = (b + 128) // 257
        d = np.abs(a - b)
        l1 += int(d.sum(dtype=np.int64))
        m = d.max(axis=2)
        changed += int(np.count_nonzero(m))
        over += int(np.count_nonzero(m >= (2 if proof else 514)))
        peak = max(peak, int(m.max()))
    return dict(pixels=rgb.size // 3, changed=changed, over=over, peak=peak, l1=l1,
                mae8=l1 / rgb.size / (1 if proof else 257))


def pixels(reply, data, proof):
    image = reply["image"]
    w, h = SIZE
    check((image["width"], image["height"]) == SIZE and image["color_space"] == "sRGB"
          and image["format"] == ("rgba8" if proof else "rgba16")
          and image["row_bytes"] == w * (4 if proof else 8)
          and len(data) == h * image["row_bytes"], "frame_layout")
    if proof:
        check((reply["file_width"], reply["file_height"]) == SIZE
              and reply["stats"]["pixels"] == w * h and reply["bit_depth"] == 16
              and reply["color_space"] == "sRGB" and reply["compression_simulated"] is False,
              "proof_target")
    else:
        check(reply["tier"] == "full" and image["geometry"] == {}
              and (image["source_width"], image["source_height"]) == SIZE, "view_target")
    rgba = np.frombuffer(data, "u1" if proof else "<u2").reshape(h, w, 4)
    check(np.all(rgba[:, :, 3] == np.iinfo(rgba.dtype).max)
          and np.ptp(rgba[:, :, :3]) > 0, "frame_pixels")
    return rgba[:, :, :3]


def tiff(reply, path, icc):
    check((reply["width"], reply["height"]) == SIZE and reply["color_space"] == "sRGB"
          and Path(reply["path"]).resolve() == path and reply["bytes"] == path.stat().st_size
          and reply["content_sha256"] == digest(path), "file_receipt")
    with tifffile.TiffFile(path) as t:
        p = t.pages[0]
        orientation = p.tags.get(274)
        check(len(t.pages) == 1 and p.compression == 1 and p.photometric == 2
              and (orientation is None or orientation.value == 1)
              and p.tags[34675].value == icc, "file_format")
        rgb = p.asarray()
    check(rgb.shape == (SIZE[1], SIZE[0], 3) and rgb.dtype == np.uint16
          and np.ptp(rgb) > 0, "file_pixels")
    path.unlink()
    return rgb


def recipe(style):
    return dict(film_delta(*SIZE), print_stock="kodak_2393" if style == "2393" else "kodak_2383",
                exposure_baseline_ev=0, camera_ssf_profile="off", overscan_active=False,
                date_imprint_active=False)


def open_cell(call, cfg):
    wanted = recipe(cfg.style)
    stage("open")
    opened, _ = call("open", path=str(cfg.source), decode=DECODE,
                     process_version=cfg.pv, params=wanted)
    meta, params = opened["metadata"], opened["params"]
    check(opened["kind"] == "raw" and opened["full_resolution"] is False
          and (opened["width"], opened["height"]) == SIZE
          and opened["timings_ms"]["prefetch_hit"] is False
          and opened["process_version"] == cfg.pv, "open_mode")
    check(meta["model"].strip().upper() == "ILCE-7M4" and meta["orientation"] == 1, "camera")
    for k, v in wanted.items():
        actual = params.get(k)
        if type(v) in (float, int):
            check(type(actual) in (float, int) and math.isclose(actual, v, rel_tol=0, abs_tol=1e-5),
                  "recipe_" + k)
        else:
            check(type(actual) is type(v) and actual == v, "recipe_" + k)
    return opened["session"], params


def capture(call, cfg, folder, sid, params, generation, icc):
    bypass = cfg.style == "none"
    base = dict(session=sid, process_version=cfg.pv, no_film=bypass, adjustments={},
                geometry={}, display="srgb", generation=generation, long_edge=0)
    output = dict(base, format="tiff16", color_space="sRGB", tiff_compression="none",
                  decode=DECODE, source_path=str(cfg.source))
    def request(method, **args):
        reply, payload = call(method, **args)
        check(reply["generation"] == generation and type(reply["print_cached"]) is bool
              and (not bypass or not reply["print_cached"])
              and "source" not in reply["timings_ms"], "frame_identity")
        check(call("get_params", session=sid)[0]["params"] == params, "recipe_changed")
        return reply, payload

    stage("preview")
    view, data = request("render_view", **base, tier="full", format="rgba16", export_intent=False)
    check(view["process_version"] == cfg.pv, "view_pv")
    rgb = pixels(view, data, False)
    proof, preview = request("render_proof", **output, proof_long_edge=max(SIZE))
    shown = pixels(proof, preview, True)
    stage("export")
    path = folder / "image.tif"
    check(not path.exists(), "unexpected_file")
    export, _ = request("export_frame", **output, path=str(path), overwrite=False)
    file = tiff(export, path, icc)
    stats = dict(view16_vs_file=compare(rgb, file), proof8_vs_file=compare(shown, file),
                 print_cached=[r["print_cached"] for r in (view, proof, export)])
    # Session-local equivalence checks only. Never serialize these digests.
    return stats, [hashlib.sha256(b).digest() for b in (data, preview, file)]


def isolated(folder):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("CLEARROLL_", "SPK_", "SPEKTRA", "VK_", "OMP_"))}
    for key in ("APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR", "WEBVIEW2_USER_DATA_FOLDER",
                "TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME"):
        (folder / key).mkdir()
        env[key] = str(folder / key)
    env["SPEKTRAFILM_VULKAN_PIPELINE_CACHE"] = "off"
    return env


def run(cfg, folder):
    sys.path.insert(0, str(cfg.product / "engine/tests"))
    from host_smoke import Host

    icc = (cfg.resources / "io/sRGB.icc").read_bytes()
    check(icc[36:40] == b"acsp", "reference_icc")
    original = digest(cfg.source)
    host = Host([str(cfg.host), "--resources", str(cfg.resources)], env=isolated(folder))
    timer = threading.Timer(cfg.deadline, host.p.kill)
    timer.start()
    def call(method, **args):
        header, data = host.call(method, args)
        check(header["ok"] is True and bool(data) == (method in ("render_view", "render_proof")),
              "rpc_" + method)
        return header["result"], data

    try:
        hello, _ = call("hello")
        gpu = hello["backend"]
        check(gpu["available"] is True and gpu["api"] == "vulkan"
              and gpu["render_core"] == "native-vulkan"
              and Path(hello["resources_dir"]).resolve() == cfg.resources
              and "no_film" in hello["view_options"] and cfg.pv in hello["process_versions"]
              and {"render_view", "render_proof", "export_frame", "get_params"} <= set(hello["methods"]),
              "host_contract")
        sid, params = open_cell(call, cfg)
        check(call("get_params", session=sid)[0]["params"] == params, "readback")
        first, reference = capture(call, cfg, folder, sid, params, 1, icc)
        second, replay = capture(call, cfg, folder, sid, params, 2, icc)
        stage("close")
        call("close", session=sid)
        call("shutdown")
        check(host.p.wait(timeout=8) == 0 and not host.early and not host.p.stdout.read(1), "shutdown")
        stage("drain")
        check(any("open " + sid + " " in line and "3514x2344 gpu-bayer unpack " in line
                  for line in host.stderr), "bayer_path")
        check(digest(cfg.source) == original, "source_changed")
        same = [a == b for a, b in zip(reference, replay, strict=True)]
        return dict(complete=True, pv=cfg.pv, style=cfg.style, size=SIZE, half=True, gpu_bayer=True,
                    icc_match=True, repeat_equal=dict(zip(("view", "proof", "file"), same, strict=True)),
                    first=first, second=second)
    finally:
        timer.cancel()
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=8)
        timer.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("product", "host", "resources", "source", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--pv", type=int, choices=(1, 2), required=True)
    parser.add_argument("--style", choices=("none", "2383", "2393"), required=True)
    parser.add_argument("--deadline", type=int, choices=range(1, 91), default=88)
    cfg = parser.parse_args()
    for key in ("product", "host", "resources", "source", "out"):
        path = getattr(cfg, key)
        check(path.is_absolute(), "absolute_paths")
        setattr(cfg, key, path.resolve(strict=key != "out"))
    check(cfg.source.suffix.lower() == ".arw" and cfg.source.is_file(), "source_type")
    check(not any(cfg.out.is_relative_to(p) for p in (
        ROOT, cfg.product, cfg.host.parent, cfg.resources, cfg.source.parent)), "output_location")
    cfg.out.mkdir()
    with tempfile.TemporaryDirectory(dir=cfg.out) as directory:
        result = run(cfg, Path(directory))
    with (cfg.out / "result.json").open("x", encoding="ascii") as out:
        json.dump(result, out, allow_nan=False, indent=2)
    check(all(result["repeat_equal"].values()), "repeat_changed")
    check(result["first"]["proof8_vs_file"]["changed"] == 0, "proof_changed")
    check(cfg.pv == 1 or result["first"]["view16_vs_file"]["changed"] == 0, "pv2_changed")
    print("complete")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, Stop) else type(exc).__name__, exc.__traceback__.tb_lineno)
        sys.exit(2)
