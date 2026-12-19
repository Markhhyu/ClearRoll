"""Fresh out-of-tree builds, native tests and same-device B1 comparisons."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import timings

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "engine/tools/imaging_next"))
import cross_device as evidence

b1, check = evidence.b1, evidence.check
TESTS = {
    "spk_" + name
    for name in (
        "core_schema",
        "core_setup",
        "diffusion_psf",
        "phase2_core",
        "phase3_core",
        "vulkan_smoke",
        "vulkan_fused_parity",
        "vulkan_optical_dodge_burn",
        "vulkan_optical_dodge_burn_1_0",
    )
}
PAIRS = (("gcc20", "gcc23"), ("clang20", "clang23"), ("gcc20", "clang20"), ("gcc23", "clang23"))


def run(command, cwd, timeout=300):
    subprocess.run(command, cwd=cwd, timeout=timeout, check=True)


def check_tests(path):
    cases = ET.parse(path).findall("testcase")
    check(len(cases) == len(TESTS) and {case.get("name") for case in cases} == TESTS, "wrong CTest set")
    check(
        all(
            c.get("status") == "run"
            and not any(c.find(k) is not None for k in ("skipped", "failure", "error"))
            for c in cases
        ),
        "skipped or failed CTest",
    )


def flags(command, standard):
    tokens = command.split()
    for prefix, value in (
        ("-std=", f"-std=gnu++{standard}"),
        ("-O", "-O3"),
        ("-ffp-contract=", "-ffp-contract=off"),
    ):
        check([opt for opt in tokens if opt.startswith(prefix)] == [value], f"expected exactly {value}")
    check(
        "-msse4.2" in tokens
        and "-DNDEBUG" in tokens
        and not any(
            opt.startswith(("-ffast-math", "-mavx", "-march", "-flto", "-funsafe-math")) for opt in tokens
        ),
        "study flags changed",
    )


def configure(build, family, standard, args):
    build.mkdir()
    cc, cxx = ("gcc", "g++") if family == "gcc" else ("clang", "clang++")
    compiler = shutil.which(cxx)
    check(compiler and shutil.which(cc), f"missing {family}")
    options = [
        f"-DCMAKE_C_COMPILER={shutil.which(cc)}",
        f"-DCMAKE_CXX_COMPILER={compiler}",
        f"-DSTUDY_STANDARD={standard}",
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DPython3_EXECUTABLE={sys.executable}",
    ]
    if args.headers:
        options.append(f"-DSPEKTRALAB_VULKAN_HEADERS={args.headers}")
    if args.glslang:
        options.append(f"-DSPEKTRALAB_GLSLANG={args.glslang}")
    run(["cmake", "-S", HERE, "-B", build, "-G", "Ninja", *options], build)
    db = json.loads((build / "compile_commands.json").read_bytes())
    for entry in db:
        if entry["file"].endswith(".cpp"):
            flags(entry["command"], standard)
    begin = time.perf_counter()
    run(["cmake", "--build", build, "--target", "study", "--parallel", str(args.jobs)], build, 1200)
    elapsed = time.perf_counter() - begin
    if os.name == "nt":
        # ctypes loads dependencies from the library directory, not the shell PATH.
        for dll in ("libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll", "libdl.dll"):
            src = Path(compiler).parent / dll
            if src.is_file():
                shutil.copyfile(src, build / "engine" / dll)
    built = {
        Path(row["file"]).name
        for row in db
        if row["file"].endswith(".cpp") and (build / row["output"]).is_file()
    }
    check(
        {"pipeline.cpp", "engine.cpp", "colour.cpp", "vulkan_gpu.cpp", "stages.cpp"} <= built,
        "missing compiled engine objects",
    )
    version = subprocess.check_output([compiler, "--version"], timeout=15, text=True).splitlines()[0]
    return {"compiler": version, "standard": standard, "build_seconds": elapsed, "jobs": args.jobs}


def profile(build, family):
    # The separately compiled object is never linked into the tested engine.
    report = "-ftime-report" if family == "gcc" else "-ftime-trace"
    compiler = "g++" if family == "gcc" else "clang++"
    command = [
        compiler,
        "-std=gnu++20",
        "-O3",
        "-DNDEBUG",
        "-msse4.2",
        "-ffp-contract=off",
        "-DSPK_VULKAN_BACKEND=1",
        "-c",
        ROOT / "engine/src/core/cam16.cpp",
        "-o",
        "cam16.o",
    ]
    raw = subprocess.run(
        [*command, report], check=True, timeout=120, cwd=build, text=True, stderr=subprocess.PIPE
    )
    if family == "gcc":
        check("TOTAL" in raw.stderr and "phase parsing" in raw.stderr, "missing GCC timing report")
        (build / "gcc-time.txt").write_text(raw.stderr, encoding="utf8")
    else:
        trace = json.loads((build / "cam16.json").read_bytes())
        check(
            any(e.get("name") == "ExecuteCompiler" and e.get("dur", 0) > 0 for e in trace["traceEvents"]),
            "empty Clang timing trace",
        )
    return report


def collect(build, seen):
    run(
        [
            "ctest",
            "--no-tests=error",
            "-R",
            "^(" + "|".join(sorted(TESTS)) + ")$",
            "--output-on-failure",
            "--timeout",
            "120",
            "--output-junit",
            "tests.xml",
        ],
        build,
        900,
    )
    check_tests(build / "tests.xml")
    lib = build / "engine" / ("spektrafilm_engine.dll" if os.name == "nt" else "spektrafilm_engine.so")
    probe = build / ("study_stages.exe" if os.name == "nt" else "study_stages")
    resources = build / "engine/resources"
    inputs = {
        "library_sha256": b1.digest(lib),
        "probe_sha256": b1.digest(probe),
        "input_assets_sha256": b1.inputs_digest(resources),
    }
    folders = []
    for api in evidence.APIS:
        command = [
            sys.executable,
            "-B",
            b1.__file__,
            "--api",
            api,
            "--library",
            lib,
            "--probe",
            probe,
            "--resources",
            resources,
        ]
        base, repeat = build / f"base-{api}", build / f"repeat-{api}"
        run([*command, "--out", base], build, 600)
        run([*command, "--out", repeat, "--compare", base], build, 600)
        folders.extend((base, repeat))
    modes, receipts, gpu = evidence.audit_device(folders, inputs, seen, build.name)
    return {"inputs": inputs, "receipts": receipts, "gpu": gpu, "tests": len(TESTS)}, modes


def compare(root, a, b, records, modes):
    left, right = records[a], records[b]
    check(left["gpu"] == right["gpu"], "GPU changed")
    check(left["inputs"]["input_assets_sha256"] == right["inputs"]["input_assets_sha256"], "resource drift")
    changed = {}
    for api in evidence.APIS:
        for mode in b1.MODES:
            first, second = (modes[name][api][mode] for name in (a, b))
            check(first["backend"] == second["backend"], "backend drift")
            delta = evidence.compare_mode(
                root / a / f"base-{api}" / mode, root / b / f"base-{api}" / mode, first, second
            )
            changed[f"{api}/{mode}"] = {k: v for k, v in delta["files"].items() if v["changed_elements"]}
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--gcc-only", action="store_true")
    parser.add_argument("--headers", type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--glslang", type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    out = args.out.resolve()
    check(not out.is_relative_to(ROOT) and args.jobs > 0, "use a fresh external output and positive jobs")
    out.mkdir(parents=True)
    for k in list(os.environ):
        if k.upper().startswith(("SPK_", "SPEKTRAFILM_")):
            del os.environ[k]
    for name in (
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "CLEARROLL_TEST_DATA_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
        "XDG_CACHE_HOME",
    ):
        path = out / name
        path.mkdir()
        os.environ[name] = str(path)

    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=15
    ).strip()
    result = {"checkout": revision, "configurations": {}, "comparisons": {}, "status": "incomplete"}
    records, modes, seen = result["configurations"], {}, set()
    path = out / "study.json"
    b1.write_json(path, result)
    for family in ("gcc",) if args.gcc_only else ("gcc", "clang"):
        for standard in (20, 23):
            name = family + str(standard)
            build = out / name
            item = configure(build, family, standard, args)
            proof, modes[name] = collect(build, seen)
            item.update(proof)
            if standard == 20:
                item["diagnostic"] = profile(build, family)
            records[name] = item
            print(name, json.dumps(item), flush=True)
            b1.write_json(path, result)
    for a, b in PAIRS:
        if a not in records or b not in records:
            continue
        differences = compare(out, a, b, records, modes)
        result["comparisons"][a + " vs " + b] = differences
        print(a, b, {k: list(v) for k, v in differences.items()}, flush=True)
    base = out / "gcc20/engine"
    result["timer"] = timings.measure(
        base / ("spektrafilm_engine.dll" if os.name == "nt" else "spektrafilm_engine.so"),
        base / "resources",
        modes["gcc20"]["1.2"]["default"],
    )
    print("timer", json.dumps(result["timer"]), flush=True)
    equal = not any(files for pair in result["comparisons"].values() for files in pair.values())
    result["status"] = "identical" if equal else "different"
    b1.write_json(path, result)
    print(result["status"], path, flush=True)
    return 0 if equal else 2


if __name__ == "__main__":
    raise SystemExit(main())
