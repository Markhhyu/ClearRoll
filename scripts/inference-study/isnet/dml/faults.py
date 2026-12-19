"""Run the #325 invalid device and mid-Run recovery controls offline, without WinML."""
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

import telemetry
from replay import check, unique
from trial import MODEL, pins

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def build(folder):
    source = (HERE.parents[1] / "native.cpp").read_text(encoding="utf-8")
    for start, end in (("#include <WinMLEpCatalog.h>", "\n"),
                       ("BOOL CALLBACK provider(", "int main("),
                       ('    if (argc == 3 && mode == "catalog")', '    require(argc == 6 &&')):
        check(source.count(start) == 1)
        i = source.index(start)
        source = source[:i] + source[source.index(end, i):]
    check("WinML" not in source and "catalog(" not in source)
    (folder / "control.cpp").write_text(source, encoding="utf-8")
    host = ROOT / "engine/host"
    exe = folder / "control.exe"
    subprocess.run(["g++", "-std=c++20", "-O2", "-static", "-I", host, "-isystem",
                    ROOT / "engine/third_party/onnxruntime/include", "control.cpp",
                    host / "ai/ort_session.cpp", "-o", exe, "-lole32", "-lpsapi"],
                   cwd=folder, check=True, timeout=180)
    return exe


def main(ort, scenes, work):
    telemetry.launch.contain()
    telemetry.exclusive()
    pins(ort)
    check(not work.is_relative_to(ROOT))
    work.mkdir()
    exe = build(work)
    # Already synthetic. This diagnostic only needs a fixed, nonuniform CHW tensor.
    image = np.fromfile(scenes / "0.f32", dtype="<f4").reshape(1024, 1024, 3)
    check(np.isfinite(image).all())
    tensor = work / "tensor.f32"
    image.transpose(2, 0, 1).tofile(tensor)
    monitor = telemetry.Monitor()
    try:
        for mode in ("cpu", "strict", "bad-device", "bad-shape"):
            telemetry.exclusive()
            target = work / (mode + ".bin")
            start = time.perf_counter()
            proc = subprocess.Popen([exe, ort, mode, MODEL, tensor, target], cwd=work,
                                    env=telemetry.env(work), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            try:
                monitor.wait(proc, start, work.parent / "STOP")
                check(proc.returncode == 0)
                result = json.loads(proc.stdout.read(8192), object_pairs_hook=unique)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                proc.stdout.close()
            if mode == "strict":
                check(result == {"rejected": True} and not target.exists())
            else:
                bad = mode == "bad-shape"
                check(result["version"] == "1.24.4" and result["rejectedShape"] is bad
                      and result["initial"] == ("DirectML" if bad else "CPU")
                      and [r["provider"] for r in result["runs"]] == ["CPU", "CPU"])
                a, b = np.fromfile(target, dtype="<f4").reshape(2, 1024, 1024)
                if mode == "cpu":
                    reference = a
                check(np.isfinite(a).all() and a.min() < a.max()
                      and a.tobytes() == b.tobytes() == reference.tobytes())
            print(mode, "ok", flush=True)
    finally:
        monitor.close()


if __name__ == "__main__":
    main(*(Path(x).resolve() for x in sys.argv[1:]))
