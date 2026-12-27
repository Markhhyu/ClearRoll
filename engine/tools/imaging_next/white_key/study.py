"""Build a pinned, single-file intervention, then collect in a separately approved CPU slot."""
from __future__ import annotations

import argparse
from collections import Counter
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

from histories import HERE, MAIN, prepare, resources
from key_check import check
from variant import ARMS, render
from monitor import attach_private_job, exclusive
from route import MIB, digest, load, local, need, regular, save

CORE = "32930d89cdb24d1065e3508583f981fdcd44c2b1"
LIMIT = 191 * MIB
CHILD = 12 * MIB
TOOLS = ("variant.py", "trial.cpp", "histories.py", "key_check.py", "study.py", "PLAN.md")
BUILD_LOGS = {f"{name}.{stream}" for stream in ("stdout", "stderr")
              for name in ["common", *(f"{arm}-{op}" for arm in ARMS for op in ("compile", "link"))]}


def identities():
    return {name: digest(HERE / name) for name in TOOLS}


def size(folder):
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def environment(folder):
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           ("CPATH", "CPLUS_INCLUDE_PATH", "LIBRARY_PATH", "GCC_EXEC_PREFIX", "COMPILER_PATH")
           and not k.upper().startswith(("VK_", "SPK_", "SPEKTRAFILM_", "CLEARROLL_"))}
    for name in ("TMP", "TEMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR",
                 "WEBVIEW2_USER_DATA_FOLDER", "XDG_CACHE_HOME"):
        path = folder / "private" / name
        path.mkdir(exist_ok=True, parents=True)
        env[name] = str(path)
    env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    return env


def execute(cmd, cwd, env, timeout, label, *, trial=False):
    log = cwd / ("stdout.jsonl" if trial else label + ".stdout")
    err = cwd / ("stderr.log" if trial else label + ".stderr")
    receipt = cwd / ("receipt.json" if trial else label + ".json")
    start = time.monotonic()
    need(timeout > 0, "deadline")
    with log.open("xb") as out, err.open("xb") as stderr:
        with subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW) as p:
            try:
                while p.poll() is None:
                    need(time.monotonic()-start < timeout, "timeout")
                    need(max(log.stat().st_size, err.stat().st_size) <= CHILD, "stream")
                    if trial:
                        need(size(cwd) <= 15*MIB, "per-case limit")
                    time.sleep(.025 if trial else .1)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=2)
                seconds = time.monotonic() - start
                save(receipt, {"cmd": cmd, "pid": p.pid, "exit": p.returncode, "elapsed_s": seconds,
                               "stdout_sha": digest(log), "stderr_sha": digest(err)})
    need(p.returncode == 0 and seconds < timeout and err.stat().st_size == 0 and
         log.stat().st_size <= CHILD and (trial or log.stat().st_size == 0), "process failed")


def build(folder, plan, env, start):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=HERE.parents[3], env=env, timeout=20)

    need(git("rev-parse", MAIN + ":engine/src/core").decode().strip() == CORE, "source")
    src = folder / "source"
    src.mkdir()
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", CORE))) as archive:
        for name in archive.namelist():
            need(Path(name).name == name and Path(name).suffix in (".cpp", ".hpp"), "member")
            with (src / name).open("xb") as target:
                target.write(archive.read(name))
    cpp = sorted(p for p in src.glob("*.cpp") if p.name != "setup_cache.cpp")
    need(len(cpp) == 21 and len(list(src.iterdir())) == 50, "core shape")
    compiler = shutil.which("g++")
    need(compiler, "g++ required")
    opts = [compiler, "-std=c++20", "-O2", "-DNDEBUG", "-msse4.2", "-static", "-I", str(src)]
    work = folder / "build"
    work.mkdir()
    original = regular(src / "setup_cache.cpp").read_bytes()
    for arm in ARMS:
        location = folder / arm
        location.mkdir()
        (location / "setup_cache.cpp").write_bytes(render(original, arm))
    need(size(folder) < 100*MIB, "build headroom")
    fingerprint = identities()
    before = time.monotonic()

    def compile_one(cmd, name):
        execute(opts + cmd, work, env, before + 240 - time.monotonic(), name)
        need(size(folder) < LIMIT - 24*MIB, "collection headroom")

    compile_one(["-c", *map(str, cpp), str(HERE / "trial.cpp")], "common")
    objects = sorted(work.glob("*.o"))
    need(len(objects) == 22 and not (work / "setup_cache.o").exists(), "shared objects")
    for arm in ARMS:
        compile_one(["-c", str(folder / arm / "setup_cache.cpp"), "-o", arm + ".o"], arm + "-compile")
        compile_one([*map(str, objects), arm + ".o", "-Wl,-Map," + arm + ".map",
                     "-o", str(folder / arm / "trial.exe")], arm + "-link")
    manifest = {}
    for path in folder.rglob("*"):
        if path.is_file() and path.relative_to(folder).parts[0] not in ("private", "engine"):
            manifest[path.relative_to(folder).as_posix()] = digest(path)
    need(fingerprint == identities() and plan == load(folder / "plan.json"), "source drift")
    save(folder / "build.json", {"tools": fingerprint, "tree": CORE, "artifacts": manifest,
                                 "compiler": compiler, "compiler_sha": digest(Path(compiler)),
                                 "compile_s": time.monotonic()-before, "prepare_s": time.monotonic()-start,
                                 "bytes": size(folder)})
    print("Checked and built, no trial run.", digest(folder / "build.json"), flush=True)


def verify_file(path, sha):
    if path.parent.name == "build" and path.name in BUILD_LOGS:
        need(local(path).is_file() and path.stat().st_size == 0, "unexpected compiler output")
    else:
        regular(path)
    need(digest(path) == sha, "artifact drift")


def verify(folder, expected):
    source = regular(folder / "build.json")
    need(digest(source) == expected, "build identity")
    manifest = load(source)
    need(manifest["tree"] == CORE and manifest["tools"] == identities() and
         manifest["compile_s"] < 240, "build")
    need(all("build/" + name in manifest["artifacts"] for name in BUILD_LOGS), "missing build log")
    for name, sha in manifest["artifacts"].items():
        path = folder / name
        need(not Path(name).is_absolute() and ".." not in Path(name).parts, "artifact path")
        verify_file(path, sha)
    original = (folder / "source/setup_cache.cpp").read_bytes()
    for arm in ARMS:
        need((folder / arm / "setup_cache.cpp").read_bytes() == render(original, arm), "arm")
    resources(folder / "engine")
    return manifest


def collect(folder, expected, env, start):
    manifest = verify(folder, expected)
    plan = load(folder / "plan.json")
    store = folder / "store"
    store.mkdir()
    stable, summary = {}, {}
    deadline = start + 600 - manifest["prepare_s"]
    # Fixed arrays are capped at 8 steps. Reserve the maximum new case
    # and check actual space after content-addressed retention.
    used = size(folder)
    for arm in ARMS:
        exe = folder / arm / "trial.exe"
        results = {}
        main = Counter()
        for case in plan["cases"]:
            need(used + 16*MIB < LIMIT and shutil.disk_usage(folder).free >= 2*1024*MIB, "disk")
            name = case["id"]
            root = folder / arm / name
            root.mkdir()
            save(root / "case.json", case)
            inputs = {s["root"] + "/" + s["stock"] + ".json" for s in case["steps"]}
            inputs.update(("delta.json", arm + "/trial.exe", "plan.json"))
            for key in inputs:
                need(digest(regular(folder / key)) == manifest["artifacts"][key], "input drift")
            execute([str(exe)], root, env, min(30, deadline-time.monotonic()), name, trial=True)
            need(size(root) <= 15*MIB, "case size")
            outcomes = check(folder, plan, arm, case, stable)
            results[name] = outcomes
            if case["group"] == "main":
                main.update(outcomes)
            used = size(folder)
            need(used < LIMIT and time.monotonic() < deadline, "batch limit")
        need(main == (Counter(build=8, reuse=6, wrong_table=6) if arm == "base" else
                      Counter(build=12, reuse=8)), "main controls")
        total = Counter(v for values in results.values() for v in values)
        need(len(results) == 30 and total.total() == 112, "complete arm")
        summary[arm] = {"cases": results, "main": dict(main), "total": dict(total)}
        save(folder / arm / "summary.json", summary[arm])
        print(arm, "main", dict(main), "all", dict(total), flush=True)
    verify(folder, expected)
    for path in store.iterdir():
        need(digest(regular(path)) == path.name, "archive drift")
    used = size(folder)
    need(used < LIMIT - MIB and time.monotonic() < deadline, "final budget")
    save(folder / "summary.json", {"build": expected, "arms": summary, "before_summary_bytes": used,
                                   "collect_s": time.monotonic()-start, "host": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    first = sub.add_parser("build")
    first.add_argument("--prior", type=Path, required=True)
    first.add_argument("--plan-sha", required=True)
    second = sub.add_parser("collect")
    second.add_argument("--build-sha", required=True)
    for cmd in (first, second):
        cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    need(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64")
    start = time.monotonic()
    out = local(args.out)
    need(out.parent.is_dir() and not any((p / ".git").exists() for p in out.parents) and
         shutil.disk_usage(out.parent).free >= 2*1024*MIB, "isolated output")
    with exclusive(out):
        attach_private_job()
        if args.action == "build":
            plan = prepare(local(args.prior), out, args.plan_sha)
            build(out, plan, environment(out), start)
        else:
            need(out.is_dir() and not (out / "store").exists(), "new collection only")
            collect(out, args.build_sha, environment(out), start)


if __name__ == "__main__":
    main()
