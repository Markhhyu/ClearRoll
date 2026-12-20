"""Pin an isolated Windows host build, its test DLL, resources and full CTest inventory."""

import argparse
from collections import Counter
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ("CMakeLists.txt", "engine", ":(exclude)engine/tests/imaging_next",
          ":(exclude)engine/tools/imaging_next")
# Windows Ninja full host + tests at 58669c9. Review test changes before updating this pin.
CASE_DIGEST = "712e06fa6962f0a4c1781f150f2ecb52faad26be418a7eaf0093d004b67e976d"
ARTIFACTS = ("engine/host/clearroll-host.exe", "engine/spektrafilm_engine.dll")
ASSETS = ("minilab/index.json", "spektrafilm_constants.bin", "profiles/kodak_vision3_50d.json",
          "profiles/kodak_2383.json", "vulkan/spk_tc_b.spv")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, timeout=60, text=True, encoding="utf8")


def validate_cases(names, digest=CASE_DIGEST):
    ordered = sorted(names)
    if (not ordered or len(set(ordered)) != len(ordered)
            or hashlib.sha256("\n".join(ordered).encode()).hexdigest() != digest):
        raise ValueError(f"unapproved CTest inventory ({len(ordered)} names)")
    return ordered


def invocation(test, build, python, codecs):
    name = test["name"]
    command_line = test.get("command")
    if not command_line:
        raise ValueError(f"unbuilt test: {name}")
    props = {p["name"]: p["value"] for p in test["properties"]}
    environment = props.get("ENVIRONMENT", [])
    if props.get("DISABLED") or (name.endswith("_1_0") and
                                 "SPEKTRAFILM_VULKAN_API=1.0" not in environment):
        raise ValueError(f"disabled or wrong API: {name}")
    def normalize(item):
        if not Path(item).is_absolute():
            return item
        path = Path(item).resolve()
        if path == python:
            return "$PYTHON"
        for prefix, root in (("$BUILD", build), ("$SOURCE", ROOT), ("$CODECS", codecs)):
            if path.is_relative_to(root):
                return prefix + "/" + path.relative_to(root).as_posix()
        raise ValueError(f"foreign path in {name}: {path.name}")
    args = [normalize(arg) for arg in command_line]
    for flag, want in (("--host", "$BUILD/" + ARTIFACTS[0]), ("--resources", "$BUILD/engine/resources")):
        for index, item in enumerate(args):
            if item == flag and args[index + 1:index + 2] != [want]:
                raise ValueError(f"wrong {flag} in {name}")
    if any(arg.endswith(".py") and not arg.startswith("$SOURCE/engine/tests/") for arg in args):
        raise ValueError(f"foreign test script in {name}")
    props["WORKING_DIRECTORY"] = normalize(props["WORKING_DIRECTORY"])
    return {"argv": args, "properties": props}


def build_manifest(build):
    build = build.resolve(strict=True)
    cache = {}
    for line in (build / "CMakeCache.txt").read_text(encoding="utf8").splitlines():
        if line and not line.startswith(("#", "//")) and "=" in line:
            key, value = line.split("=", 1)
            cache[key.split(":")[0]] = value
    for key, path in (("CMAKE_HOME_DIRECTORY", ROOT), ("CMAKE_CACHEFILE_DIR", build)):
        if Path(cache[key]).resolve() != path:
            raise ValueError(f"wrong checkout or build: {key}")
    for key in ("BUILD_TESTING", "SPEKTRALAB_BUILD_HOST", "SPEKTRALAB_BUILD_TEST_DLL"):
        if cache[key] != "ON":
            raise ValueError(f"required target disabled: {key}")
    dirty = command("git", "--no-optional-locks", "status", "--porcelain=v1", "-uall", "--", *SOURCE)
    if dirty:
        raise ValueError("production or test sources differ from HEAD: " + dirty[:300])
    source = command("git", "ls-tree", "-r", "HEAD", "--", "CMakeLists.txt", "engine")
    tracked = [s for s in source.splitlines() if not s.split("\t", 1)[1].startswith(
        ("engine/tests/imaging_next/", "engine/tools/imaging_next/"))]
    if not tracked:
        raise ValueError("no tracked engine inputs")
    resources = build / "engine/resources"
    assets = {p.relative_to(resources).as_posix(): sha(p) for p in sorted(resources.rglob("*"))
              if p.is_file()}
    missing = set(ASSETS) - assets.keys()
    if missing:
        raise ValueError(f"incomplete resources: {sorted(missing)}")
    # Check the actual executables referenced by CTest, including helpers not in ARTIFACTS.
    tests = json.loads(command(cache["CMAKE_CTEST_COMMAND"], "--test-dir", build,
                               "--show-only=json-v1"))["tests"]
    names = validate_cases([t["name"] for t in tests])
    python = Path(cache["Python3_EXECUTABLE"]).resolve(strict=True)
    codecs = Path(cache["SPEKTRALAB_INPUT_CODEC_PREFIX"]).resolve(strict=True)
    specs = {test["name"]: invocation(test, build, python, codecs) for test in tests}
    binaries = set(ARTIFACTS)
    binaries.update(p.relative_to(build).as_posix() for p in (build / "engine").glob("*.dll"))
    for spec in specs.values():
        for item in spec["argv"]:
            if item.startswith("$BUILD/") and item.lower().endswith((".exe", ".dll")):
                binaries.add(item.removeprefix("$BUILD/"))
    toolchain = {k: cache[k] for k in ("CMAKE_GENERATOR", "CMAKE_BUILD_TYPE",
                                     "SPEKTRALAB_ENABLE_LTO", "SPEKTRALAB_ENABLE_AVX2")}
    for key in ("CMAKE_CXX_COMPILER", "SPEKTRALAB_GLSLANG", "CMAKE_CTEST_COMMAND", "Python3_EXECUTABLE"):
        toolchain[key] = sha(Path(cache[key]))
    return {"format": 2, "production_tree_sha256": hashlib.sha256(
        "\n".join(tracked).encode()).hexdigest(), "toolchain": toolchain, "cases": names, "invocations": specs,
        "binaries": {name: sha(build / name) for name in sorted(binaries)}, "resources": assets}


def check_lock(expected, actual):
    if expected == actual:
        return
    changes = []
    for key in sorted(actual.keys() | expected.keys()):
        a, b = expected.get(key), actual.get(key)
        if a != b:
            if isinstance(a, dict) and isinstance(b, dict):
                changes.extend(f"{key}/{k}" for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k))
            else:
                changes.append(key)
    raise ValueError("identity mismatch: " + ", ".join(changes[:12]))


def audit_junit(xml, names):
    suite = ET.parse(xml).getroot()
    rows = list(suite.iter("testcase"))
    counts = Counter(row.get("name") for row in rows)
    if counts != Counter(names) or not rows:
        raise ValueError(f"CTest inventory mismatch: expected {len(names)}, received {len(rows)}")
    bad = [row.get("name") for row in rows if row.get("status") != "run"
           or any(row.find(t) is not None for t in ("failure", "skipped", "error"))]
    if suite.tag != "testsuite" or int(suite.get("tests", "-1")) != len(rows):
        raise ValueError("invalid CTest suite total")
    if bad or any(int(suite.get(k, "0")) for k in ("skipped", "disabled", "failures", "errors")):
        raise ValueError(f"CTest has failures or unexecuted cases: {bad}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--freeze", type=Path, help="create a new immutable-by-convention local manifest")
    action.add_argument("--check", type=Path, help="require a match to the approved manifest")
    evidence = parser.add_mutually_exclusive_group()
    evidence.add_argument("--junit", type=Path, help="audit coverage only; an external file is not proof of execution")
    evidence.add_argument("--run-ctest", type=Path, help="create a fresh run directory and execute locked suite")
    args = parser.parse_args()
    if args.run_ctest and not args.check:
        parser.error("--run-ctest requires --check")
    try:
        current = build_manifest(args.build)
        if args.check:
            saved = json.loads(args.check.read_text(encoding="utf8"))
            check_lock(saved["identity"], current)
        if args.junit:
            audit_junit(args.junit, current["cases"])
        if args.run_ctest:
            run = args.run_ctest.resolve()
            run.mkdir(exist_ok=False)
            ctest = Path(shutil.which("ctest") or "ctest").resolve(strict=True)
            if sha(ctest) != current["toolchain"]["CMAKE_CTEST_COMMAND"]:
                raise ValueError("ctest is not the configured executable")
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("SPK_", "SPEKTRAFILM_", "CTEST_", "CLEARROLL_HOST_"))}
            for var in ("APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR", "TEMP", "TMP",
                        "WEBVIEW2_USER_DATA_FOLDER"):
                (run / var).mkdir()
                env[var] = str(run / var)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            xml = run / "ctest.xml"
            with (run / "ctest.log").open("xb") as log:
                subprocess.run([ctest, "--test-dir", args.build.resolve(), "-j", "1", "--no-tests=error",
                                "--output-on-failure", "--timeout", "240", "--output-junit", xml],
                               check=True, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=3600)
            audit_junit(xml, current["cases"])
            check_lock(current, build_manifest(args.build))
            receipt = {"manifest_sha256": sha(args.check), "junit_sha256": sha(xml),
                       "log_sha256": sha(run / "ctest.log"), "passed": len(current["cases"])}
            (run / "verified.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
        if args.freeze:
            payload = {"commit": command("git", "rev-parse", "HEAD").strip(), "identity": current}
            with args.freeze.open("x", encoding="utf8") as out:
                json.dump(payload, out, indent=2, sort_keys=True)
                out.write("\n")
        print(json.dumps({"action": "checked" if args.check else "frozen",
                          "manifest_sha256": sha(args.check or args.freeze),
                          "resources": len(current["resources"]), "binaries": len(current["binaries"]),
                          "ctest_inventory": len(current["cases"]),
                          "external_coverage_matched": bool(args.junit), "ctest_verified": bool(args.run_ctest)}))
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"baseline rejected: {exc}\n")


if __name__ == "__main__":
    main()
