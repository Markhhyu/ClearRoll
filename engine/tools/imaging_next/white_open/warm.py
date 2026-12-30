"""Isolated CPU-only warm-up witness for the two pinned #416 profiles."""
from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

import numpy as np

from monitor import HERE, attach_private_job, exclusive, occupied
from route import MAIN, MIB, STOCKS, digest, load, local, need, parse, prepare, regular, save, verify_copy
from frame_wire import PARAMS, require_params

CORE = "32930d89cdb24d1065e3508583f981fdcd44c2b1"
CASES = ("OA", "OB", "WAOA", "WBOB", "WAOB", "WBOA", "WAWBOB", "WBWAOA")


def table(path, count=110592):
    data = regular(path).read_bytes()
    values = np.frombuffer(data, dtype="<f8")
    need(values.size == count and np.isfinite(values).all(), "invalid data")
    return data


def difference(actual, target):
    a, b = (np.frombuffer(raw, dtype="<f8") for raw in (actual, target))
    need(a.size == b.size and a.size and a.size % 3 == 0 and
         np.isfinite(a).all() and np.isfinite(b).all(), "invalid comparison")
    changed = a.view("<u8") != b.view("<u8")
    delta = np.abs(a-b)
    return {"elements": int(changed.sum()), "points": int(changed.reshape(-1, 3).any(axis=1).sum()),
            "first": int(changed.argmax()) if changed.any() else None,
            "peak_index": int(delta.argmax()) if changed.any() else None,
            "mean": float(delta.mean()), "p95": float(np.percentile(delta, 95)),
            "peak": float(delta.max())}


def classification(row, prior, old, actual, target, cross):
    need(all(type(row[k]) is int and row[k] >= 0 for k in ("hits", "misses", "slots"))
         and all(type(row[k]) is bool for k in ("same_prior", "same_first")), "statistics types")
    hit = row["hits"] - prior.get("hits", 0)
    miss = row["misses"] - prior.get("misses", 0)
    need((hit, miss) in ((1, 0), (0, 1)) and row["slots"] == row["misses"] <= 3 and
         bool(hit) == (row["same_first"] or row["same_prior"]), "counter or owner drift")
    if not prior:
        need(miss == 1, "expected cold miss")
    if row["same_first"]:
        need(old == actual, "owner data drift")
    if actual == target:
        return "correct_reuse" if hit else "correct_build"
    need(cross and hit and row["same_first"] and actual == old, "unattributed mismatch")
    return "old_warm_table"


def check_case(folder, plan, case, controls):
    root = folder / case
    tokens = [case[i:i+2] for i in range(0, len(case), 2)]
    rows = [parse(line) for line in regular(root / "stdout.jsonl").read_bytes().splitlines()]
    need([r["step"] for r in rows] == tokens, "sequence")
    prior, old, previous, result = {}, None, None, []
    for i, (row, token) in enumerate(zip(rows, tokens)):
        role, letter = token
        route = plan["routes"][letter]
        need(row["root"] == route["root_copy"] and row["white"] == route["white"] and
             {k: row["params"][k] for k in STOCKS} == STOCKS, "effective version")
        if role == "O":
            require_params(row["params"], STOCKS["film_stock"])
        actual, target, sensitivity = (table(root / f"{i}.{name}", n) for name, n in (
            ("actual", 110592), ("target", 110592), ("sensitivity", 243)))
        inputs = {k: row[k] for k in ("params", "window", "surface", "blur", "compress",
                                      "algorithm", "knee", "fourth")}
        control = (inputs, sensitivity, target)
        need(control == controls.setdefault(token, control), "unstable reference")
        if token == "OB":
            need(target != controls["OA"][2], "indistinguishable opens")
        if row["same_prior"]:
            need(actual == previous, "prior data drift")
        if i == 1 or i == 2 and prior["same_first"]:
            need(row["same_prior"] == row["same_first"], "inconsistent ownership")
        elif i == 2:
            need(not (row["same_prior"] and row["same_first"]), "distinct prior owners")
        verdict = classification(row, prior, old, actual, target, letter != tokens[0][1])
        if not i:
            old = actual
        result.append({"step": token, "verdict": verdict,
                       "to_target": difference(actual, target), "to_first": difference(actual, old)})
        previous, prior = actual, row
    return result


def build(folder, env):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=HERE.parents[3], timeout=20, env=env)

    need(git("rev-parse", MAIN + ":engine/src/core").decode().strip() == CORE, "source tree")
    src = folder / "source"
    src.mkdir()
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", CORE))) as archive:
        for name in archive.namelist():
            need(Path(name).name == name and Path(name).suffix in (".cpp", ".hpp"), "core member")
            with (src / name).open("xb") as target:
                target.write(archive.read(name))
    cpp = sorted(src.glob("*.cpp"))
    need(len(cpp) == 22 and len(list(src.iterdir())) == 50, "core shape")
    compiler = shutil.which("g++")
    need(compiler, "g++ required")
    exe = folder / "warm.exe"
    probe = HERE / "warm.cpp"
    cmd = [compiler, "-std=c++20", "-O2", "-DNDEBUG", "-msse4.2", "-static",
           "-I", str(src), str(probe), *map(str, cpp), "-o", str(exe)]
    save(folder / "build.json", {"tree": CORE, "cmd": cmd, "probe": digest(probe),
                                 "compiler": digest(Path(compiler)),
                                 "sources": {p.name: digest(p) for p in src.iterdir()}})
    with (folder / "build.log").open("xb") as log:
        started = time.monotonic()
        subprocess.run(cmd, cwd=folder, env=env, timeout=240, stdin=subprocess.DEVNULL,
                       stdout=log, stderr=log, check=True)
    elapsed = time.monotonic() - started
    save(folder / "compiled.json", {"elapsed_s": elapsed, "exe": digest(exe)})
    need(elapsed < 240, "compile timeout")
    return regular(exe)


def study(folder, plan, start):
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           ("CPATH", "CPLUS_INCLUDE_PATH", "LIBRARY_PATH", "GCC_EXEC_PREFIX", "COMPILER_PATH")
           and not k.upper().startswith(("VK_", "SPK_", "SPEKTRAFILM_", "CLEARROLL_"))}
    env.update(OMP_NUM_THREADS="1", TMP=str(folder), TEMP=str(folder), TMPDIR=str(folder))
    delta = {**PARAMS, **STOCKS}
    save(folder / "delta.json", delta)
    exe = build(folder, env)
    fingerprint = digest(exe)
    controls, results = {}, {}

    def verify():
        need(time.monotonic()-start < 600 and occupied(folder) < 191*MIB, "CPU budget")
        need(digest(exe) == fingerprint and load(folder / "delta.json") == delta and
             load(folder / "plan.json") == plan, "input drift")
        verify_copy(folder, plan)

    for case in CASES:
        verify()
        root = folder / case
        root.mkdir()
        cmd = [str(exe), case]
        with (root / "stdout.jsonl").open("xb") as out, (root / "stderr.log").open("xb") as err:
            started = time.monotonic()
            with subprocess.Popen(cmd, env=env, cwd=root, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=err) as process:
                try:
                    code = process.wait(timeout=min(started+30, start+600) - time.monotonic())
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=2)
                    elapsed = time.monotonic() - started
                    save(root / "receipt.json", {"cmd": cmd, "exe": fingerprint, "pid": process.pid,
                                                  "elapsed_s": elapsed, "exit": process.returncode})
        need(elapsed < 30 and code == 0 and (root / "stderr.log").stat().st_size == 0, "CPU probe")
        verify()
        results[case] = check_case(folder, plan, case, controls)
        save(root / "result.json", results[case])
        print(case, *(r["verdict"] for r in results[case]), flush=True)
    verify()
    save(folder / "warm.json", {"cases": results, "real_host": False,
                                "seconds": time.monotonic()-start})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "front", "back", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    for key in ("exe-sha", "resources-sha", "front-sha", "back-sha"):
        parser.add_argument("--" + key, required=True)
    args = parser.parse_args()
    need(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64")
    start = time.monotonic()
    out = local(args.out)
    need(out.parent.is_dir() and not any((p / ".git").exists() for p in out.parents),
         "isolated output")
    with exclusive(out):
        attach_private_job()
        folder, plan = prepare(args)
        study(folder, {**plan, "runs": list(plan["runs"])}, start)


if __name__ == "__main__":
    main()
