"""Synthetic main-branch counterexample on Linux lavapipe. No production code is patched in-place."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from build_pair import MAIN, artifacts, build_pair, digest, git, require, save, stamp
from diagnostics import ORDER, check_arm, classify


def one(items):
    rows = list(items)
    require(len(rows) == 1, "expected exactly one library or manifest")
    return rows[0]


def runtime():
    icd = one(Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
    manifest = Path("/usr/share/vulkan/explicit_layer.d/VkLayer_khronos_validation.json")
    layer = json.loads(manifest.read_text())["layer"]
    require(layer["name"] == "VK_LAYER_KHRONOS_validation", "wrong validation layer")
    driver = json.loads(icd.read_text())["ICD"]["library_path"]
    require(Path(driver).name == "libvulkan_lvp.so", "wrong ICD")
    lib = Path("/usr/lib/x86_64-linux-gnu")
    files = [icd, manifest, lib / "libvulkan.so.1", lib / driver, lib / layer["library_path"]]
    pkgs = (
        subprocess.check_output(
            ["dpkg-query", "-W", "libvulkan1", "mesa-vulkan-drivers", "vulkan-validationlayers"], timeout=10
        )
        .decode()
        .splitlines()
    )
    return {"icd": str(icd), "signatures": {str(f): stamp(f) for f in files}, "versions": pkgs}


def settings(path):
    return (
        "khronos_validation.debug_action = VK_DBG_LAYER_ACTION_LOG_MSG\n"
        "khronos_validation.report_flags = error,warn,info\n"
        f"khronos_validation.log_filename = {path}\n"
    ).encode()


def environment(folder, icd, mode):
    # No inherited layers, message filters, compiler or application overrides.
    env = {k: str(folder) for k in ("HOME", "TMPDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME")}
    env.update(
        PATH="/usr/bin:/bin",
        LC_ALL="C",
        VK_DRIVER_FILES=icd,
        VK_INSTANCE_LAYERS="VK_LAYER_KHRONOS_validation",
        VK_LAYER_ENABLES="VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT",
        SPEKTRAFILM_VULKAN_STRICT_LIMITS="1",
        SPEKTRAFILM_VULKAN_API="1.2",
        SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off",
    )
    if mode == "sync":
        env["SPEKTRAFILM_VULKAN_SYNC_DISPATCH"] = "1"
    return env


def measure(out, name, mode, driver, identity):
    base = out / name
    folder = out / (name + "-" + mode)
    folder.mkdir()
    log = folder / "validation.log"
    config = folder / "vk_layer_settings.txt"
    with config.open("xb") as f:
        f.write(settings(log))
    build = base / "build"
    require(runtime() == driver and artifacts(base) == identity, "unregistered binary or loader")
    cmd = [build / "m_fill", build / "engine/resources/vulkan"]
    result = subprocess.run(
        cmd,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        env=environment(folder, driver["icd"], mode),
        timeout=60,
    )
    for stream, content in (("stdout", result.stdout), ("stderr", result.stderr)):
        (folder / stream).write_bytes(content)
    require(
        config.read_bytes() == settings(log)
        and log.is_file()
        and log.stat().st_nlink == 1
        and not log.is_symlink(),
        "layer did not create isolated log",
    )
    require(runtime() == driver and artifacts(base) == identity, "runtime drift")
    data = log.read_bytes()
    record = {
        "program": name,
        "mode": mode,
        "exit": result.returncode,
        "folder": str(folder),
        "identity": identity,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "layer": data,
    }
    proof = {k: v for k, v in record.items() if not isinstance(v, bytes)}
    proof["streams"] = {
        k: {"size": len(v), "sha256": digest(v)} for k, v in record.items() if isinstance(v, bytes)
    }
    # Keep bounded synthetic diagnostics and build manifests for rechecking the exact evidence.
    save(folder / "process.json", proof)
    try:
        errors = check_arm(folder, mode, result.returncode, result.stdout, result.stderr, data)
        require(not errors or (name, mode) == ORDER[0], "unexpected hazard")
    except ValueError:
        for key in ("stdout", "stderr", "layer"):
            print(key, repr(record[key][:4096]), flush=True)
        raise
    print(name, mode, "snapshots=4", "hazards", len(errors), proof["streams"], flush=True)
    return record


def run(main, out, headers, glslang):
    require(sys.platform == "linux", "requires Linux lavapipe validation layers")
    require(git(main, "rev-parse", "HEAD").decode().strip() == MAIN, "pinned M checkout required")
    driver = runtime()
    print("runtime", driver, flush=True)
    pair = build_pair(main, out, headers, glslang)
    save(out / "driver.json", driver)
    records = [measure(out, name, mode, driver, pair[name]) for name, mode in ORDER]
    result = classify(records, pair)
    save(out / "result.json", result)
    print("main fill verdict", json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, required=True)
    parser.add_argument("--headers", type=Path, required=True)
    parser.add_argument("--glslang", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(
        args.main.resolve(strict=True),
        args.out.resolve(),
        args.headers.resolve(strict=True),
        args.glslang.resolve(strict=True),
    )
