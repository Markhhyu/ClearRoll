"""Fresh #421 fields and precise CPU histories. Requires independent build and run approvals."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import shutil
import sys
import time

from precision_cases import driver
from precision_check import (HERE, PREVIOUS, WARM, audit, check, digest, histories, load, local,
                             matrix, need, prior, regular, save)
from precision_variant import ARMS, render

MIB = prior.MIB
TOOLS = ("precision_cases.py", "precision_check.py", "precision_study.py", "precision_variant.py",
         "PLAN.md")
RAW = "setup_cache.cpp"


def tool_hashes():
    return {f: digest(HERE / f) for f in TOOLS}


def sources(folder, key, anchor):
    # The archived build pins all fifty files of M's original source tree.
    # Compile fresh objects. Never borrow archives, executables or link products.
    need(anchor["tree"] == prior.CORE and anchor["tools"] == prior.identities(), "core or tool drift")
    core = folder / "source"
    core.mkdir()
    for member, expected in anchor["artifacts"].items():
        if not member.startswith("source/"):
            continue
        path = Path(member)
        need(len(path.parts) == 2 and path.suffix in (".cpp", ".hpp"), "core member")
        source = regular(key / path)
        need(digest(source) == expected, "archived core drift")
        shutil.copyfile(source, folder / path)
        need(digest(folder / path) == expected, "copied core drift")
    cpp = sorted(p for p in core.glob("*.cpp") if p.name != RAW)
    need(len(cpp) == 21 and len(list(core.iterdir())) == 50, "core shape")
    raw = (core / RAW).read_bytes()
    for arm in ARMS:
        target = folder / arm
        target.mkdir()
        (target / RAW).write_bytes(render(raw, arm))
    need((folder / "fields" / RAW).read_bytes() == (key / "fields" / RAW).read_bytes(), "parent source")
    trial = folder / "trial.cpp"
    trial.write_bytes(driver((PREVIOUS / "trial.cpp").read_bytes()))
    return [*cpp, trial]


def build(folder, warm, key, start):
    anchor = audit(key)
    tools = tool_hashes()
    plan = histories.prepare(warm, folder, WARM)
    need(plan == load(key / "plan.json"), "inputs differ from #421")
    save(folder / "matrix.json", matrix(plan))
    units = sources(folder, key, anchor)
    work = folder / "build"
    work.mkdir()
    env = prior.environment(folder)
    compiler = shutil.which("g++")
    need(compiler and digest(Path(compiler)) == anchor["compiler_sha"], "compiler")
    options = [compiler, "-std=c++20", "-O2", "-DNDEBUG", "-msse4.2", "-static",
               "-I", str(folder / "source")]
    began = time.monotonic()

    def compile_one(name, flags):
        prior.execute(options + flags, work, env, began+240-time.monotonic(), name)
        need(prior.size(folder) < prior.LIMIT - 24*MIB, "build budget")

    compile_one("common", ["-c", *map(str, units)])
    common = sorted(work.glob("*.o"))
    need(len(common) == 22 and not (work / "setup_cache.o").exists(), "common objects")
    for arm in ARMS:
        compile_one(arm + "-compile", ["-c", str(folder / arm / RAW), "-o", arm + ".o"])
        compile_one(arm + "-link", [*map(str, common), arm + ".o", "-Wl,-Map," + arm + ".map",
                                    "-o", str(folder / arm / "trial.exe")])
    elapsed = time.monotonic() - began
    artifacts = {p.relative_to(folder).as_posix(): digest(p) for p in folder.rglob("*")
                 if p.is_file() and p.relative_to(folder).parts[0] not in ("engine", "private")}
    need(elapsed < 240 and tools == tool_hashes(), "compilation")
    save(folder / "build.json", {"tools": tools, "tree": prior.CORE, "artifacts": artifacts,
                                 "compiler": compiler, "compiler_sha": anchor["compiler_sha"],
                                 "compile_s": elapsed, "prepare_s": time.monotonic()-start,
                                 "bytes": prior.size(folder)})
    print("Built without sampling.", digest(folder / "build.json"))


def verify(folder, key, pinned):
    need(digest(regular(folder / "build.json")) == pinned, "build identity")
    build_info = load(folder / "build.json")
    anchor = audit(key)
    need(build_info["tree"] == anchor["tree"] == prior.CORE and
         build_info["tools"] == tool_hashes() and anchor["tools"] == prior.identities() and
         build_info["compiler_sha"] == anchor["compiler_sha"] and build_info["compile_s"] < 240,
         "build binding")
    for member, expected in build_info["artifacts"].items():
        path = Path(member)
        need(not path.is_absolute() and ".." not in path.parts, "artifact path")
        if path.parts[0] == "build" and path.suffix in (".stdout", ".stderr"):
            log = local(folder / path)
            need(log.is_file() and log.stat().st_size == 0 and digest(log) == expected, "compiler log")
        else:
            prior.verify_file(folder / path, expected)
    for name in ("common", *(f"{arm}-{step}" for arm in ARMS for step in ("compile", "link"))):
        for stream in ("stdout", "stderr"):
            need(f"build/{name}.{stream}" in build_info["artifacts"], "missing compiler stream")
    for arm in ARMS:
        need((folder / arm / RAW).read_bytes() == render((folder / "source" / RAW).read_bytes(), arm),
             "candidate drift")
    need((folder / "trial.cpp").read_bytes() == driver((PREVIOUS / "trial.cpp").read_bytes()), "driver")
    need(load(folder / "matrix.json") == matrix(load(key / "plan.json")), "case order")
    histories.resources(folder / "engine")
    return build_info


def collect(folder, key, pinned, start):
    info = verify(folder, key, pinned)
    env = prior.environment(folder)
    cases = load(folder / "matrix.json")["cases"]
    (folder / "store").mkdir()
    deadline = start + 600 - info["prepare_s"]
    stable, results = {}, {}
    for arm in ARMS:
        totals, main, acquired = Counter(), Counter(), {}
        for index, case in enumerate(cases):
            need(prior.size(folder) < prior.LIMIT - 16*MIB and
                 shutil.disk_usage(folder).free >= 2*1024*MIB, "disk")
            job = folder / arm / case["id"]
            job.mkdir()
            save(job / "case.json", case)
            inputs = {s["root"] + "/" + s["stock"] + ".json" for s in case["steps"]}
            inputs.update(("delta.json", "matrix.json", "plan.json", arm + "/trial.exe"))
            for path in inputs:
                prior.verify_file(folder / path, info["artifacts"][path])
            prior.execute([str(folder / arm / "trial.exe")], job, env,
                          min(30, deadline-time.monotonic()), case["id"], trial=True)
            need(prior.size(job) <= 15*MIB, "case size")
            outcomes = check(folder, key, arm, case, stable)
            acquired[case["id"]] = outcomes
            totals.update(outcomes)
            if case["group"] == "main":
                main.update(outcomes)
            if index == 29:
                controls = dict(totals)
                expected = (Counter(build=56, reuse=48, error=7, wrong_table=1) if arm == "fields"
                            else Counter(build=57, reuse=48, error=7))
                need(totals == expected and main == Counter(build=12, reuse=8), "prior controls")
            need(time.monotonic() < deadline, "batch deadline")
        need(len(acquired) == 42 and totals.total() == 153, "incomplete arm")
        if arm == "precise":
            need(totals == Counter(build=84, reuse=62, error=7), "precise outcome")
        results[arm] = {"cases": acquired, "main": dict(main), "controls": controls, "total": dict(totals)}
        save(folder / arm / "summary.json", results[arm])
        print(arm, controls, dict(totals), flush=True)
    verify(folder, key, pinned)
    for path in (folder / "store").iterdir():
        need(digest(regular(path)) == path.name, "archive drift")
    used = prior.size(folder)
    need(used < prior.LIMIT - MIB and time.monotonic() < deadline, "budget")
    save(folder / "summary.json", {"build": pinned, "arms": results, "before_summary_bytes": used,
                                   "collect_s": time.monotonic()-start, "host": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    for action in ("build", "verify", "collect"):
        command = sub.add_parser(action)
        command.add_argument("--key", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
        if action == "build":
            command.add_argument("--warm", type=Path, required=True)
        else:
            command.add_argument("--build-sha", required=True)
    args = parser.parse_args()
    need(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64")
    start = time.monotonic()
    out, key = local(args.out), local(args.key)
    need(out.parent.is_dir() and not any((p / ".git").exists() for p in out.parents) and
         not out.is_relative_to(key) and not key.is_relative_to(out) and
         shutil.disk_usage(out.parent).free >= 2*1024*MIB, "isolated output")
    with prior.exclusive(out):
        prior.attach_private_job()
        if args.action == "build":
            build(out, local(args.warm), key, start)
        elif args.action == "verify":
            print("Verified without sampling.", verify(out, key, args.build_sha)["tree"])
        else:
            need(out.is_dir() and not (out / "store").exists(), "new collection only")
            collect(out, key, args.build_sha, start)


if __name__ == "__main__":
    main()
