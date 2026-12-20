"""Capture and compare deterministic B1 Vulkan stages. See README.md for scope."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

MODES = ("default", "optical")
# 'scan' uses the explicit scan_film flag. spk_open still needs a valid paper ID.
CASES = {
    "50d_2383": ("kodak_vision3_50d", "kodak_2383", "minilab"),
    "50d_2393": ("kodak_vision3_50d", "kodak_2393", "paper"),
    "portra": ("kodak_portra_400", "kodak_portra_endura", "minilab"),
    "c200": ("fujifilm_c200", "fujifilm_crystal_archive_typeii", "minilab"),
    "500t": ("kodak_vision3_500t", "kodak_2383", "minilab"),
    "hp5": ("ilford_hp5_plus_400", "ilford_multigrade_iv_rc", "paper"),
    "e100": ("kodak_ektachrome_100", "kodak_portra_endura", "scan"),
}
STAGES = (
    "film_scale_and_expose", "film_boost", "film_overscan", "film_blurs",
    "film_log_and_curves", "film_couplers", "film_grain", "print_spectral",
    "print_glare", "print_linear", "print_scan_finish", "print_output",
)
FILES = (["scene.f32", "grey_exposure.f64", "grey_print_gain.f64"]
         + [name + ".f32" for name in STAGES] + [key + ".u16" for key in CASES])
LAYOUT = {".f32": ("<f4", (48, 64, 3)), ".f64": ("<f8", (3,)), ".u16": ("<u2", (48, 64, 4))}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inputs_digest(root):
    names = {"spektrafilm_constants.bin", "neutral_print_filters.json", "minilab/index.json"}
    names.update("profiles/" + stock + ".json" for film, paper, _ in CASES.values()
                 for stock in (film, paper))
    for group, ext in (("vulkan", "*.spv"), ("minilab", "*.lut3d")):
        files = list((root / group).glob(ext))
        check(files, f"missing {group} resources")
        names.update(group + "/" + p.name for p in files)
    hashes = {name: digest(root / name) for name in sorted(names)}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8")


def scene():
    # Fixed input in scene-linear ProPhoto RGB. Preserve negative and >1 values.
    y, x = np.indices((48, 64))
    image = np.stack([x / 63, y / 47, (x * 37 + y * 23) % 79 / 78], axis=2)
    image[:8] = (0.184 * 2.0 ** np.linspace(-10, 5, 64))[None, :, None]
    image[8:16] = np.repeat([
        [0, 0, 0], [0.184] * 3, [1] * 3, [4, 3, 2], [0.55, 0.29, 0.17],
        [0.01860249, -0.01507514, 0.11889578], [0.01859671, -0.01508078, 0.11889023],
        [0.002, 0.003, 0.001],
    ], 8, axis=0)
    return image.astype("<f4")


def recipe(key):
    film, paper, route = CASES[key]
    return dict(film_stock=film, print_stock=paper, scan_film=route == "scan",
                input_color_space="ProPhoto RGB", input_cctf_decoding=False,
                output_color_space="ProPhoto RGB", output_cctf_encoding=True,
                auto_exposure=False, exposure_baseline_ev=0, camera_ssf_profile="off",
                grain_active=False, grain_seed=12403, glare_active=False,
                print_grain_amount=0, halation_active=False, enlarger_lens_blur=0,
                contrast_mask_active=False, scanner_unsharp_amount=0, scanner_lens_blur=0)


def verify_nodes(mode, key, nodes):
    required = {"filming.expose.upsample", "filming.develop.curves", "scanning.scan_spectral"}
    check(required <= set(nodes), f"{key}: missing nodes {required - set(nodes)}")
    route = CASES[key][2]
    if mode == "optical" and route == "minilab":
        route = "paper"
    check(("printing.minilab" in nodes) == (route == "minilab")
          and ("printing.develop.print_curves" in nodes) == (route == "paper"),
          f"{mode}/{key}: wrong print path, expected {route}, observed {nodes}")


def capture_dll(args):
    # Keep the native library out of the parent process. Each mode starts with
    # its own empty cache and loads the explicit test library exactly once.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from spk_ctypes import Engine

    inputs = scene()
    inputs.tofile("scene.f32")
    write_json(Path("params.json"), recipe("50d_2383"))
    cases = {}
    with Engine(library=args.library, resources=args.resources) as engine:
        backend = engine.capabilities()["backend"]
        check(backend["render_core"] == "native-vulkan" and backend["gpu_available"]
              and backend["working_precision"] == "float32", backend)
        api = backend["vulkan_api_version"]
        check(api in {"1.0", "1.2"} and (not args.api or args.api == api), backend)
        for key in CASES:
            params = recipe(key)
            with engine.open(inputs, params) as session:
                actual = session.get_params()
                wrong = {k: (v, actual.get(k)) for k, v in params.items() if actual.get(k) != v}
                check(not wrong, f"{key}: ignored parameters {wrong}")
                pixels, _ = session.render("full")
                progress = session.progress()
                check(progress["pct"] == 100, f"{key}: incomplete render")
                nodes = sorted(progress["node_times"])
                verify_nodes(args.worker, key, nodes)
                check(pixels.shape == (48, 64, 4) and pixels.dtype == np.uint16
                      and np.all(pixels[..., 3] == 65535) and np.ptp(pixels[..., :3]) > 0,
                      f"{key}: empty or malformed frame")
                pixels.tofile(key + ".u16")
                cases[key] = {"params": actual, "nodes": nodes}
                if key == "50d_2383":
                    # A real path perturbation followed by a same-session restore.
                    session.set_params({"exposure_compensation_ev": 1.0})
                    changed, _ = session.render("full")
                    check(not np.array_equal(changed, pixels), "exposure control did not run")
                    session.set_params({"exposure_compensation_ev": 0.0})
                    restored, _ = session.render("full")
                    check(np.array_equal(restored, pixels), "exposure restore mismatch")
        identity = {k: backend[k] for k in ("gpu", "vulkan_api_version", "working_precision", "render_core")}
        write_json(Path("dll.json"), {"backend": identity, "cases": cases, "ev_restore": True})


def environment(folder, mode, api=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SPK_", "SPEKTRAFILM_"))}
    for k in ("TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR",
              "WEBVIEW2_USER_DATA_FOLDER", "XDG_CACHE_HOME"):
        env[k] = str(folder)
    env.update(SPEKTRAFILM_NODE_TIMINGS="1", SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
    if mode == "optical":
        env["SPK_V2_REFERENCE_OPTICAL"] = "1"
    if api:
        env["SPEKTRAFILM_VULKAN_API"] = api
    return env


def read_array(path):
    dtype, shape = LAYOUT[path.suffix]
    check(path.stat().st_size == np.prod(shape) * np.dtype(dtype).itemsize, f"bad size: {path.name}")
    arr = np.fromfile(path, dtype=dtype).reshape(shape)
    check(np.isfinite(arr).all(), f"non-finite data: {path.name}")
    return arr


def summarize(folder):
    out = {}
    for filename in FILES:
        arr = read_array(folder / filename)
        out[filename] = {"sha256": digest(folder / filename),
                         "min": arr.min().item(), "max": arr.max().item(),
                         "sample": (arr if arr.ndim == 1 else arr[12, 12]).tolist()}
    return out


def run_mode(args, mode):
    folder = args.out / mode
    folder.mkdir()
    env = environment(folder, mode, args.api)
    command = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", mode,
               "--library", args.library, "--resources", args.resources, "--out", folder,
               "--probe", args.probe]
    if args.api:
        command.extend(["--api", args.api])
    subprocess.run(command, cwd=folder, env=env, check=True, timeout=180)
    dll = json.loads((folder / "dll.json").read_text(encoding="utf8"))
    stage_run = subprocess.run([args.probe, args.resources], cwd=folder, env=env,
                               check=True, timeout=90, stdout=subprocess.PIPE)
    probe = json.loads(stage_run.stdout)
    check(probe["gpu"] == dll["backend"]["gpu"] and probe["api"] == dll["backend"]["vulkan_api_version"]
          and probe["minilab"] == (mode == "default") and probe["model"] == "hanatos2025",
          f"{mode}: mismatched probe backend or model")
    check(probe["params"] == dll["cases"]["50d_2383"]["params"], "probe parameter mismatch")
    check(digest(folder / "packed.u16") == digest(folder / "50d_2383.u16"),
          f"{mode}: probe differs from DLL")
    return {**dll, "model": probe["model"], "probe_matched": True, "files": summarize(folder)}


def verify_coverage(report):
    check(report["version"] == 1 and set(report["modes"]) == set(MODES), "wrong version or mode count")
    for mode in MODES:
        result = report["modes"][mode]
        check(result["ev_restore"] and result["probe_matched"] and result["model"] == "hanatos2025",
              "missing controls")
        check(set(result["files"]) == set(FILES) and set(result["cases"]) == set(CASES),
              f"{mode}: incomplete coverage")
        for key, case in result["cases"].items():
            verify_nodes(mode, key, case["nodes"])
    a, b = (report["modes"][mode] for mode in MODES)
    check(a["backend"] == b["backend"], "backend changed between modes")
    # In this 50D fixture only the paper path should change. A second identical
    # optical frame mislabeled as a LUT run must never become a golden result.
    first = next((k for k in FILES if a["files"][k] != b["files"][k]), None)
    check(first == "print_spectral.f32", f"unexpected first inter-mode difference: {first}")
    check(a["files"]["50d_2383.u16"] != b["files"]["50d_2383.u16"], "identical print paths")


def compare(old_dir, new_dir, report):
    old = json.loads((old_dir / "report.json").read_text(encoding="utf8"))
    verify_coverage(old)
    check(old["status"] == "captured", "baseline must be a standalone capture")
    for key in ("library_sha256", "probe_sha256"):
        check(old[key] == report[key], f"wrong binary for repeat: {key}")
    check(old["input_assets_sha256"] == report["input_assets_sha256"], "changed assets or shaders")
    differences = {}
    for mode in MODES:
        left, right = old["modes"][mode], report["modes"][mode]
        check(left["backend"] == right["backend"], "different GPU/API. Use a separate baseline")
        check(left["cases"] == right["cases"], f"{mode}: parameter or node coverage drift")
        check(left["files"] == summarize(old_dir / mode), f"{mode}: corrupt baseline evidence")
        check(digest(old_dir / mode / "packed.u16") == left["files"]["50d_2383.u16"]["sha256"],
              f"{mode}: corrupt saved probe output")
        for name in FILES:
            if left["files"][name] == right["files"][name]:
                continue
            a, b = (read_array(folder / mode / name) for folder in (old_dir, new_dir))
            delta = np.abs(a.astype(np.float64) - b.astype(np.float64))
            index = np.unravel_index(delta.argmax(), a.shape)
            differences[mode] = {"first_changed": name, "max_abs": float(delta[index]),
                                 "index": list(map(int, index)), "before": a[index].item(),
                                 "after": b[index].item(),
                                 "changed_elements": int(np.count_nonzero(a.view("u" + str(a.itemsize))
                                                                         != b.view("u" + str(b.itemsize))))}
            break
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("library", "resources", "probe", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--api", choices=("1.0", "1.2"))
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--worker", choices=MODES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        check(args.out.resolve() == Path.cwd() and args.out.name == args.worker
              and not Path("params.json").exists(), "expected a fresh mode directory")
        capture_dll(args)
        return 0
    for field in ("library", "resources", "probe"):
        setattr(args, field, getattr(args, field).resolve(strict=True))
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    report = {"version": 1, "status": "incomplete", "library_sha256": digest(args.library),
              "probe_sha256": digest(args.probe), "input_assets_sha256": inputs_digest(args.resources),
              "modes": {}}
    path = args.out / "report.json"
    write_json(path, report)
    for mode in MODES:
        report["modes"][mode] = run_mode(args, mode)
        write_json(path, report)
    verify_coverage(report)
    check(report["library_sha256"] == digest(args.library) and report["probe_sha256"] == digest(args.probe)
          and report["input_assets_sha256"] == inputs_digest(args.resources), "inputs changed during capture")
    if args.compare:
        report["differences"] = compare(args.compare, args.out, report)
        report["status"] = "changed" if report["differences"] else "matched"
    else:
        report["status"] = "captured"
    write_json(path, report)
    print(report["status"], path, report.get("differences", {}))
    return int(report["status"] == "changed")


if __name__ == "__main__":
    raise SystemExit(main())
