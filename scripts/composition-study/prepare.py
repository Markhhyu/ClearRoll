"""R2-391-v1. Build four hosts in an ephemeral GitHub Linux job, never in M."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "print-study"))
from snapshot import (MASK, PATCHES, TARGETS, apply, digest, files, git,
                      put, replacements, require)

M = "c03f20d31079bd78f83a27a2c83254439b3860a7"
R = "f5794a09dd7d4dd31acd4df8963369ccbf7f163c"
ARMS = "MCGU"


def save(path, obj):
    put(path, (json.dumps(obj, sort_keys=True, allow_nan=False) + "\n").encode())


def root():
    env = os.environ
    require(sys.platform == "linux" and env["RUNNER_ENVIRONMENT"] == "github-hosted"
            and env["GITHUB_EVENT_NAME"] == "pull_request" and env["GITHUB_RUN_ATTEMPT"] == "1"
            and env["GITHUB_BASE_REF"] == "research/imaging-next" and env["BASE"] == R
            and env["GITHUB_REPOSITORY"] == "Markhhyu/ClearRoll"
            and git("rev-parse", "HEAD").decode().strip() == env["HEAD_SHA"], "wrong job")
    folder = Path(env["RUNNER_TEMP"]) / "r2"
    require(folder.is_dir() and folder.resolve() == folder
            and not folder.is_relative_to(HERE.parents[1]), "unsafe root")
    return folder


def deltas():
    changes = {}
    for arm, (a, b, paths) in PATCHES.items():
        require(git("rev-parse", b + "^").decode().strip() == a, "parent")
        changes[arm] = {}
        for name in paths:
            patch = git("diff", "--no-ext-diff", "--no-textconv", "--diff-algorithm=myers",
                        "--no-indent-heuristic", "--unified=3", a, b, "--", name)
            changes[arm][name] = replacements(
                git("cat-file", "blob", a + ":" + name), git("cat-file", "blob", b + ":" + name),
                patch, 6 if arm == "C" else (2 if name == MASK else 1))
    return changes


def variants(src, changes):
    pristine = files(src)
    yield "M", pristine
    for arm in "CG":
        selected = dict(pristine)
        for name, chunks in changes[arm].items():
            p = src / name
            changed = apply(p.read_bytes(), chunks)
            p.write_bytes(changed)
            selected[name] = digest(changed)
            require(selected[name] != pristine[name], "inactive patch")
        require(files(src) == selected, "overlay drift")
        yield arm, selected
        for name, chunks in changes[arm].items():
            p = src / name
            p.write_bytes(apply(p.read_bytes(), chunks, reverse=True))
        require(files(src) == pristine, "reverse drift")
        print(arm, "reversed byte for byte")
    yield "U", files(src)


def build(folder, arm, sources):
    out, b = folder / "evidence", folder / "build"
    exe = b / "engine/host/clearroll-host"
    before = {p: p.stat().st_mtime_ns for p in b.rglob("*.o")}
    run = ["ninja", "-C", str(b), "-j4"]
    subprocess.run([*run, "clearroll-host", "spk_host_cancel_queue", "spk_host_optical_dodge_burn"],
                   check=True, timeout=1800)
    rebuilt = sorted(str(p.relative_to(b)) for p in before if p.stat().st_mtime_ns != before[p])
    if arm != "M":
        require(any(x.endswith("/engine.cpp.o") for x in rebuilt), "stale engine")
    report = out / (arm + ".xml")
    subprocess.run(["ctest", "--test-dir", str(b), "--output-on-failure", "--no-tests=error",
                    "-R", "^spk_host_(cancel_queue|optical_dodge_burn)$", "--timeout", "30",
                    "--output-junit", str(report)], check=True, timeout=75)
    cases = list(ET.parse(report).iter("testcase"))
    require(sorted(t.get("name") for t in cases) == ["spk_host_cancel_queue", "spk_host_optical_dodge_burn"]
            and all(t.get("status") == "run" and t.find("skipped") is None for t in cases), "CTest drift")
    dest = folder / arm
    dest.mkdir()
    shutil.copy2(exe, dest / exe.name)
    commands = subprocess.check_output([*run, "-t", "commands", "clearroll-host"], timeout=30)
    put(out / (arm + ".commands"), commands)
    require(files(folder / "src") == sources, "source drift")
    return dict(sources=sources, host=digest(exe.read_bytes()), commands=digest(commands),
                resources=files(b / "engine/resources"), rebuilt=rebuilt,
                objects={p.relative_to(b).as_posix(): digest(p.read_bytes()) for p in b.rglob("*.o")})


def main():
    folder = root()
    out, src = folder / "evidence", folder / "src"
    ref = Path(os.environ["GITHUB_WORKSPACE"]) / "reference"
    current = git("-C", str(ref), "rev-parse", "HEAD").decode().strip()
    require(current == os.environ["CURRENT"], "product drift")
    require(git("-C", str(ref), "ls-tree", current, "CMakeLists.txt", "engine", "assets")
            == git("-C", str(ref), "ls-tree", M, "CMakeLists.txt", "engine", "assets"), "changed inputs")
    for name, oid in TARGETS.items():
        require(git("-C", str(ref), "cat-file", "blob", oid) == (src / name).read_bytes(), name)
    require(git("rev-parse", "HEAD:scripts/print-study").decode().strip()
            == "67ea8676bfd2ddd19a20d1ec7414dd7898ddf232", "changed hunk reader")
    builds = {}
    for arm, manifest in variants(src, deltas()):
        item = build(folder, arm, manifest)
        builds[arm] = item
        save(out / (arm + ".build.json"), item)
        print(arm, item["host"], len(manifest), len(item["resources"]), item["rebuilt"])
        base = builds["M"]
        require(item["resources"] == base["resources"] and item["commands"] == base["commands"]
                and any(k.endswith(".spv") for k in item["resources"]), "build drift")
        require(item["objects"].keys() == base["objects"].keys(), "object inventory")
        if arm == "U":
            for k in ("objects", "host", "sources"):
                require(item[k] == base[k], "rollback drift " + k)
        elif arm != "M":
            require(item["host"] != base["host"], "unchanged binary")
    require(len({v["host"] for v in builds.values()}) == 3, "collapsed interventions")
    save(out / "build.json", builds)


if __name__ == "__main__":
    main()
