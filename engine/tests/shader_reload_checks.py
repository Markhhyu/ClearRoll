"""Verify Vulkan shader replacement in one live Debug process."""

import argparse
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from watch_vulkan_shaders import VULKAN, cmake_cache, publish

LAYOUT = Path("engine/generated/vulkan/vulkan_push_layout.inc")
VULKAN_RESOURCES = Path("engine/resources/vulkan")


def validate(build):
    suffix = ".exe" if os.name == "nt" else ""
    smoke = build / "engine" / ("spk_vulkan_smoke" + suffix)
    if not smoke.is_file():
        smoke = smoke.parent / "Debug" / smoke.name
    compiler = cmake_cache(build)["SPEKTRALAB_GLSLANG"]
    with tempfile.TemporaryDirectory(prefix="clearroll-shader-test-") as temp:
        root = Path(temp)
        compiled = root / "compiled"
        published = root / "published"
        published.mkdir()
        layout = compiled / LAYOUT
        layout.parent.mkdir(parents=True)
        shutil.copy2(build / LAYOUT, layout)
        spirv = compiled / VULKAN_RESOURCES / "spk_mul.spv"
        spirv.parent.mkdir(parents=True)
        source = root / "spk_mul.comp"
        original = (VULKAN / source.name).read_text(encoding="utf-8")

        def compile_shader():
            return subprocess.run([compiler, "-V", "--target-env", "vulkan1.0",
                                   "-o", str(spirv), str(source)],
                                  capture_output=True, text=True)

        env = {**os.environ, "CLEARROLL_SHADER_RELOAD_DIR": str(published),
               "SPEKTRAFILM_VULKAN_SYNC_DISPATCH": "0"}
        log = root / "probe.log"
        with log.open("w+", encoding="utf-8") as stderr:
            with subprocess.Popen([smoke, build / "engine/resources", "--shader-reload-probe"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  stderr=stderr, env=env) as proc:
                replies = queue.Queue()
                def read_stdout():
                    for line in proc.stdout:
                        replies.put(line.strip())

                threading.Thread(target=read_stdout, daemon=True).start()

                def expect(command, result):
                    proc.stdin.write(command + "\n")
                    proc.stdin.flush()
                    actual = replies.get(timeout=30)
                    assert actual == result, (command, result, actual, log.read_text(encoding="utf-8"))
                    time.sleep(0.12)  # the Debug backend polls the manifest at 100 ms intervals

                try:
                    expect("read", "6")
                    expect("queue", "queued")
                    source.write_text(original.replace(" * field_data.value[i]", " + field_data.value[i]"),
                                      encoding="utf-8")
                    result = compile_shader()
                    assert result.returncode == 0, result.stdout + result.stderr
                    publish(compiled, build, published)
                    expect("read", "5")

                    source.write_text("invalid GLSL", encoding="utf-8")
                    assert compile_shader().returncode != 0
                    expect("read", "5")

                    spirv.write_bytes(b"\0" * 20)
                    publish(compiled, build, published)
                    expect("read", "5")

                    spirv.unlink()
                    publish(compiled, build, published)
                    expect("read", "6")
                    proc.stdin.close()
                    assert proc.wait(timeout=15) == 0
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=10)
        messages = log.read_text(encoding="utf-8")
        assert messages.count("Vulkan shader reloaded spk_mul\n") == 2, messages
        assert "Vulkan shader reload rejected spk_mul: invalid SPIR-V header" in messages, messages
    print("Vulkan pipeline updated in one process, rejected invalid code, and restored the original.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True)
    args = parser.parse_args()
    validate(args.build_dir.resolve())
