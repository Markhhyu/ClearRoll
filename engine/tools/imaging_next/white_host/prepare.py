"""Build the fixed source twice on the one-shot hosted Linux runner only."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as xml
from pathlib import Path

import host_trial as study
from route import MAIN, digest, local, need, save

sys.path.insert(0, str(study.HERE.parent / "white_key"))
import variant

ENGINE = "2d880497c6a814f705c026cbfced250f43d3a48b"
SETUP = Path("engine/src/core/setup_cache.cpp")
LAB = "white-host-v1"
EXPECTED = {
    "base": "c2fbd0b1af71b0f931fad2222354e5e902202a025bd5b5071564430fc071b5db",
    "effective": "ac3c8f6bf9dd174b5d5f606afb63558e6713febd796798494cffe0b02e9890db",
}


def hosted():
    need(
        sys.platform == "linux"
        and os.getenv("GITHUB_ACTIONS") == "true"
        and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
        and os.getenv("GITHUB_RUN_ATTEMPT") == "1"
        and os.getenv("GITHUB_EVENT_NAME") == "pull_request"
        and os.getenv("GITHUB_BASE_REF") == "research/imaging-next",
        "hosted research PR only",
    )
    root = local(Path(os.environ["RUNNER_TEMP"]) / LAB)
    need(root.is_dir() and root.resolve() == root, "isolated absolute workspace required")
    return root


def execute(where, *args):
    subprocess.run(args, cwd=where, check=True)


def output(where, *args):
    return subprocess.check_output(args, cwd=where, text=True).strip()


def icd(*, capture=True):
    policy = os.environ.get("SPEKTRAFILM_VULKAN_STRICT_LIMITS")
    need(policy == ("1" if capture else None), "unexpected storage range policy")
    files = sorted(Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
    need(
        len(files) == 1
        and os.environ["VK_DRIVER_FILES"] == os.environ["VK_ICD_FILENAMES"] == str(files[0])
        and files[0].is_file(),
        "expected one pinned lavapipe ICD",
    )
    return {"path": str(files[0]), "sha256": digest(files[0])}


def device_info(text):
    kinds = [v.strip() for v in re.findall(r"^\s*deviceType\s*=\s*(.+)$", text, re.MULTILINE)]
    names = [v.strip() for v in re.findall(r"^\s*deviceName\s*=\s*(.+)$", text, re.MULTILINE)]
    need(
        kinds in (["PHYSICAL_DEVICE_TYPE_CPU"], ["VK_PHYSICAL_DEVICE_TYPE_CPU"])
        and len(names) == 1
        and names[0].lower().startswith("llvmpipe"),
        "expected a single software Vulkan device",
    )
    return names[0]


def inventory(folder, pattern="*"):
    files = {}
    for path in sorted(folder.rglob(pattern)):
        need(not path.is_symlink(), "linked build input")
        if path.is_file():
            files[path.relative_to(folder).as_posix()] = digest(path)
    need(bool(files), "empty inventory")
    return files


def validate_build(arms):
    base, effective = [arms[k] for k in study.ARMS]
    for key in ("resources", "commands", "compile_setup", "tests"):
        need(base[key] == effective[key], "build drift " + key)
    need(base["host"] != effective["host"] and base["setup"] != effective["setup"], "inactive variant")
    before, after = base["objects"], effective["objects"]
    need(before.keys() == after.keys(), "build object inventory changed")
    changed = [k for k in before if before[k] != after[k]]
    need(len(changed) == 1 and changed[0].endswith("/setup_cache.cpp.o"), "unexpected changed objects")
    return changed


def passed_tests(report, requested):
    root = xml.parse(report).getroot()
    cases = list(root.iter("testcase"))
    names = sorted(c.get("name") for c in cases)
    required = {
        "spk_core_setup",
        "spk_vulkan_smoke",
        "spk_host_process_version_workflow",
        "spk_host_view_tier_cache_workflow",
    }
    need(
        required <= set(names)
        and names == sorted(requested)
        and len(names) == len(set(names))
        and len(names) == int(root.get("tests"))
        and all(
            c.get("status") == "run"
            and not any(c.find(k) is not None for k in ("skipped", "failure", "error"))
            for c in cases
        ),
        "failed, skipped or missing CTest",
    )
    return names


def ctest_receipt(report, requested):
    result = {"requested": requested, "cases": [], "xml": "absent"}
    if not report.is_file():
        return result
    try:
        cases = xml.parse(report).getroot().iter("testcase")
        result["cases"] = [
            {
                "name": c.get("name"),
                "status": c.get("status"),
                "issues": [k for k in ("skipped", "error", "failure") if c.find(k) is not None],
            }
            for c in cases
        ]
        result["xml"] = digest(report)
    except xml.ParseError:
        result["xml"] = "incomplete"
    return result


def build_arm(root, arm, original):
    source, lab, evidence = root / "source", root / "lab", root / "evidence"
    build = source / "build/linux"
    exe = build / "engine/host/clearroll-host"
    stage = source / "build/host-linux-x64"
    setup = source / SETUP
    change = variant.render(original, arm)
    need(hashlib.sha256(change).hexdigest() == EXPECTED[arm], "unreviewed intervention")
    if arm == "base":
        need(not (source / "build").exists(), "reused build")
        execute(source, "engine/build-linux.sh")
        need(digest(exe) == digest(stage / "clearroll-host"), "base executable drift")
        shutil.copytree(stage / "engine", lab / "host/engine")
    else:
        need(setup.read_bytes() == original, "unexpected source change")
        times = {p: p.stat().st_mtime_ns for p in build.rglob("*.o")}
        setup.write_bytes(change)
        execute(source, "ninja", "-C", str(build), "-j2")
        rebuilt = [p for p, stamp in times.items() if p.stat().st_mtime_ns != stamp]
        need(len(rebuilt) == 1 and rebuilt[0].name == "setup_cache.cpp.o", "unexpected recompilation")
    binary = lab / arm / "clearroll-host"
    binary.parent.mkdir()
    shutil.copy2(exe, binary)
    report = root / f"{arm}.xml"
    manifest = json.loads(output(build, "ctest", "--show-only=json-v1"))
    requested = [t["name"] for t in manifest["tests"]]
    save(evidence / f"ctest-{arm}-plan.json", requested)
    try:
        execute(build, "ctest", "--no-tests=error", "--output-on-failure", "--output-junit", str(report))
    finally:
        save(evidence / f"ctest-{arm}.json", ctest_receipt(report, requested))
    tests = passed_tests(report, requested)
    need(
        output(source, "git", "diff", "HEAD", "--name-only")
        == (SETUP.as_posix() if arm == "effective" else ""),
        "unexpected tracked change",
    )
    need(setup.read_bytes() == change and digest(binary) == digest(exe), "staging drift")
    resources = inventory(build / "engine/resources")
    need(
        resources == inventory(lab / "host/engine") and any(path.endswith(".spv") for path in resources),
        "staged resources or shaders changed",
    )
    commands = output(build, "ninja", "-t", "commands", "clearroll-host")
    compile_setup = [c for c in commands.splitlines() if c.endswith("/setup_cache.cpp") and " -c " in c]
    need(len(compile_setup) == 1, "expected one setup compilation")
    return {
        "setup": digest(setup),
        "host": digest(binary),
        "resources": resources,
        "commands": hashlib.sha256(commands.encode()).hexdigest(),
        "compile_setup": compile_setup[0],
        "objects": inventory(build, "*.o"),
        "tests": tests,
    }


def main():
    root = hosted()
    source, lab, evidence = root / "source", root / "lab", root / "evidence"
    lab.mkdir()
    reference = Path(os.environ["GITHUB_WORKSPACE"]) / "reference"
    head = output(study.HERE, "git", "rev-parse", "HEAD")
    need(
        head == os.environ["RESEARCH_HEAD"]
        and output(reference, "git", "rev-parse", "HEAD") == MAIN
        and output(reference, "git", "rev-parse", "HEAD:engine") == ENGINE,
        "unexpected commits",
    )
    manifest = icd(capture=False)
    probe = output(lab, "vulkaninfo", "--summary")
    (evidence / "device.txt").write_text(probe + "\n", encoding="utf8")
    name = device_info(probe)
    ranges = re.findall(r"^\s*maxStorageBufferRange\s*=\s*(\S+)", output(lab, "vulkaninfo"), re.MULTILINE)
    need(len(ranges) == 1 and int(ranges[0], 0) > 0, "unverified storage range")
    save(
        evidence / "limits.json",
        {"advertised_bytes": int(ranges[0], 0), "ctest": "M-default", "measurement": "strict"},
    )
    execute(reference, "git", "worktree", "add", "--detach", str(source), MAIN)
    original = (source / SETUP).read_bytes()
    need(
        output(source, "git", "status", "--porcelain") == ""
        and hashlib.sha256(original).hexdigest() == variant.BASE_SHA,
        "expected clean fixed M",
    )
    record = {
        "head": head,
        "main": MAIN,
        "engine": ENGINE,
        "run": os.environ["GITHUB_RUN_ID"],
        "driver": manifest,
        "device": name,
        "arms": {},
    }
    for arm in study.ARMS:
        record["arms"][arm] = build_arm(root, arm, original)
        save(evidence / f"build-{arm}.json", record["arms"][arm])
    record["changed_objects"] = validate_build(record["arms"])
    record["fixtures"] = study.write_fixtures(lab, source)
    save(evidence / "build.json", record)
    print("Bound", name, "to", MAIN, record["changed_objects"], flush=True)


if __name__ == "__main__":
    main()
