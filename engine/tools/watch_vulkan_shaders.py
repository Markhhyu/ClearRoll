"""Rebuild changed Vulkan shaders and publish overrides to a running Debug host."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import time

from bake_layer2 import ENGINE, SHADERS, SOURCE, bake

ROOT = ENGINE.parent
VULKAN = SHADERS / "vulkan"


def cmake_cache(build):
    entries = {}
    for line in (build / "CMakeCache.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith(("#", "//")) or ":" not in line or "=" not in line:
            continue
        key, rest = line.split(":", 1)
        _, value = rest.split("=", 1)
        entries[key] = value
    return entries


def stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def configure(build, source, cache):
    args = [cache["CMAKE_COMMAND"], "-S", str(ROOT), "-B", str(build),
            "-G", cache["CMAKE_GENERATOR"], "-DCMAKE_BUILD_TYPE=Debug",
            "-DBUILD_TESTING=OFF", "-DSPEKTRALAB_REQUIRE_VULKAN=ON",
            f"-DSPEKTRALAB_VULKAN_SOURCE_DIR={source}"]
    for option, key in [("-A", "CMAKE_GENERATOR_PLATFORM"), ("-T", "CMAKE_GENERATOR_TOOLSET")]:
        if cache.get(key):
            args += [option, cache[key]]
    for key in ("CMAKE_C_COMPILER", "CMAKE_CXX_COMPILER", "CMAKE_GENERATOR_INSTANCE",
                "SPEKTRALAB_VULKAN_HEADERS", "SPEKTRALAB_GLSLANG"):
        if cache.get(key):
            args.append(f"-D{key}={cache[key]}")
    subprocess.run(args, check=True)


def publish(compiled, baseline, output):
    layout = Path("engine/generated/vulkan/vulkan_push_layout.inc")
    if (compiled / layout).read_bytes() != (baseline / layout).read_bytes():
        raise ValueError("Push-constant layouts changed. Rebuild and restart the Debug host.")
    shaders = Path("engine/resources/vulkan")
    entries = []
    for shader in sorted((compiled / shaders).glob("*.spv")):
        contents = shader.read_bytes()
        original = baseline / shaders / shader.name
        if not original.is_file():
            raise ValueError(f"{shader.name} is missing from the Debug build. Rebuild the host.")
        if contents == original.read_bytes():
            continue
        digest = hashlib.sha256(contents).hexdigest()
        version = output / (digest + ".spv")
        if not version.exists():
            pending = version.with_suffix('.pending')
            pending.write_bytes(contents)
            pending.replace(version)
        entries.append(f"{shader.stem} {digest}\n")
    manifest = output / "manifest.txt"
    content = "".join(entries)
    if manifest.exists() and content == manifest.read_text(encoding="utf-8"):
        return
    temporary = manifest.with_suffix(".pending")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    for attempt in range(5):
        try:
            temporary.replace(manifest)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.02)
    print(f"Published {len(entries)} Vulkan shader override(s)", flush=True)


def watch(baseline, slangc, once):
    cache = cmake_cache(baseline)
    if cache.get("CMAKE_BUILD_TYPE") not in ("Debug", ""):
        raise ValueError("Shader reload needs a CMake Debug build of the host.")
    if not (baseline / "engine/resources/vulkan").is_dir():
        raise ValueError("Build the Debug host and its Vulkan resources first.")
    work = baseline / "shader-reload"
    source = work / "source"
    compiled = work / "build"
    output = work / "published"
    for directory in (source, output):
        directory.mkdir(parents=True, exist_ok=True)

    copied = {}
    observed = None
    last_slang = None
    configured = False
    print(f"CLEARROLL_SHADER_RELOAD_DIR={output}", flush=True)
    while True:
        sources = sorted([*VULKAN.glob("*.comp"), *VULKAN.glob("*.glsl")])
        slang = stamp(SOURCE)
        current = {path.name: stamp(path) for path in sources}
        if observed != (current, slang):
            observed = (current, slang)
            try:
                for name in copied.keys() - current.keys():
                    (source / name).unlink(missing_ok=True)
                for path in sources:
                    if copied.get(path.name) != current[path.name]:
                        shutil.copy2(path, source / path.name)
                copied = current
                if slang != last_slang:
                    source_digest = hashlib.sha256(SOURCE.read_text(encoding="utf-8").encode()).hexdigest()
                    generated = (VULKAN / "spk_view_grade_linear.comp").read_text(encoding="utf-8")
                    if slangc:
                        bake(slangc, False, vulkan_dir=source)
                    elif last_slang is not None or f"// Source SHA256: {source_digest}" not in generated:
                        raise ValueError("Pass --slangc to rebuild edited Slang sources.")
                    last_slang = slang
                if not configured:
                    configure(compiled, source, cache)
                    configured = True
                subprocess.run([cache["CMAKE_COMMAND"], "--build", str(compiled), "--config", "Debug",
                                "--target", "spektralab_vulkan_shaders"], check=True)
                publish(compiled, baseline, output)
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                print(f"Shader rebuild failed; keeping the last published shaders. {exc}",
                      file=sys.stderr, flush=True)
                if once:
                    return 1
        if once:
            return 0
        time.sleep(0.35)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True, help="Existing CMake Debug build directory")
    parser.add_argument("--slangc", default=shutil.which("slangc"), help="Pinned Slang compiler for editing .slang")
    parser.add_argument("--once", action="store_true", help="Build and publish once")
    args = parser.parse_args()
    try:
        return watch(args.build_dir.resolve(), args.slangc, args.once)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
