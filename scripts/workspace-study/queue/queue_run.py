"""Launch controlled Vitest runs in fresh, offline work areas, never in a product tree."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from queue_build import protocol
from queue_sources import REVS, check, digest, git, isolated, new_root, put, read, state, store
from replay import VERSIONS

HERE = Path(__file__).resolve().parent
ROUTES = ["unframed-route", "loaded-route", "empty-route"]
CASES = ["normal", "rejected", "newer", "away-control", "away", "back", "first", "drop", "restart"]
TARGET = Path("src/state/queue_experiment.test.ts")


def exe(build, arm):
    name = "workspace-check.exe" if os.name == "nt" else "workspace-check"
    return build / arm / "target" / "debug" / name


def files():
    return {
        name: digest(HERE / name)
        for name in (
            "PLAN.md",
            "queue_build.py",
            "queue_sources.py",
            "queue_driver.rs",
            "queue_experiment.test.ts",
            "queue_run.py",
            "queue_reject.py",
            "../replay.py",
        )
    }


def regular(path):
    p = Path(path).absolute()
    check(p.resolve(strict=True) == p, "indirection")
    return p


def inventory(home):
    roots = ("vitest", "vite", "@tauri-apps/api", "zustand", "react", "i18next", "rolldown")
    result = {}
    for name in roots:
        folder = home / "node_modules" / name
        check(folder.is_dir(), "package missing")
        for file in sorted(folder.rglob("*")):
            if file.is_file() and file.suffix in {".cjs", ".mjs", ".js", ".json"}:
                result[file.relative_to(home).as_posix()] = digest(regular(file))
    check(len(result) > 80, "dependency coverage")
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()


def stamp(deps, build):
    protocol()
    versions = read(build / "versions.json")
    check(
        all(
            subprocess.check_output([key, "--version"], timeout=20).decode().strip() == versions[key]
            for key in ["node", "rustc", "cargo"]
        ),
        "tool drift",
    )
    compiled = read(build / "builds.json")
    front = read(deps / "frontend.json")
    packages = {}
    for name, (rev, blob) in VERSIONS.items():
        spec = compiled[name]
        check(spec["commit"] == rev and spec["blob"] == blob, "wrong arm")
        check(spec["sources"]["main.rs"] == digest(HERE / "queue_driver.rs"), "driver changed")
        check(digest(regular(exe(build, name))) == spec["binary"], "binary changed")
        check(digest(build / name / "Cargo.lock") == spec["dependencies"], "Rust dependencies changed")
        check(digest(build / name / "Cargo.toml") == spec["sources"]["Cargo.toml"], "manifest changed")
        for key in ("workspace.rs", "files.rs", "agent_files.rs", "main.rs"):
            check(digest(build / name / "src" / key) == spec["sources"][key], "Rust input changed")
    for arm in ["M", "R"]:
        check(state(deps / arm) == front[arm]["files"], "TS source changed")
        packages[arm] = inventory(deps / arm)
    return {
        "dependencies": packages,
        "frontend": digest(deps / "frontend.json"),
        "builds": digest(build / "builds.json"),
        "node": digest(Path(shutil.which("node"))),
        "tools": files(),
        "versions": versions,
        "python": sys.version,
    }


def invoke(arm, mode, root, home, build, front):
    area = root / arm
    area.mkdir()
    env = isolated(area)
    entry = regular(home / "node_modules" / "vitest" / "vitest.mjs")
    scratch = Path(tempfile.mkdtemp(dir=home, prefix="case-"))
    copy = scratch / "desktop"
    copy.mkdir()
    try:
        resources = {}
        for rel in ("assets/i18n/en.json", "assets/i18n/zh-Hans.json"):
            (scratch / rel).parent.mkdir(parents=True, exist_ok=True)
            blob = git("cat-file", "blob", REVS["R" if arm == "R" else "M"][0] + ":" + rel)
            put(scratch / rel, blob)
            resources[rel] = hashlib.sha256(blob).hexdigest()
        sources = front["files"]
        for name, lock in sources.items():
            rel = Path(name)
            check(
                not rel.is_absolute() and ".." not in rel.parts and (home / rel).resolve() == home / rel,
                "bad source name",
            )
            path = copy / rel
            path.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(home / rel, path)
            check(digest(path) == lock, "copy changed")
        test = HERE / TARGET.name
        put(copy / TARGET, test.read_bytes())
        expected = {**sources, TARGET.as_posix(): digest(test)}
        check(state(copy) == expected, "test version")
        env.update(Q_ARM=arm, Q_AREA=str(area), Q_MODE=mode, Q_EXE=str(exe(build, arm)))
        report = area / "report.json"
        args = [
            "node",
            entry,
            "run",
            TARGET.as_posix(),
            "--no-file-parallelism",
            "--maxWorkers=1",
            "--bail=1",
            "--reporter=json",
            "--outputFile",
            report,
        ]
        start = time.monotonic()
        with (area / "runner.log").open("xb") as log:
            r = subprocess.run(
                args,
                check=False,
                env=env,
                cwd=copy,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=180,
            )
        if r.returncode:
            print("nonzero Vitest exit", r.returncode, "see private report and runner log")
        check(r.returncode == 0 and time.monotonic() - start <= 180, "runner")
        check(state(copy) == expected, "source mutation")
        check(all(digest(scratch / k) == v for k, v in resources.items()), "translation mutation")
        brain = read(report)
        names = ROUTES if mode == "smoke" else CASES
        check(
            brain["success"] is True and brain["numTotalTests"] == brain["numPassedTests"] == len(names),
            "suite",
        )
        check(len(brain["testResults"]) == 1, "test file count")
        outcomes = brain["testResults"][0]["assertionResults"]
        check(
            [row["title"] for row in outcomes] == ["isolated " + n for n in names]
            and all(row["status"] == "passed" and not row["failureMessages"] for row in outcomes),
            "test order",
        )
        result = {}
        for name in names:
            raw = area / (name + ".json")
            evidence = read(raw)
            check(
                evidence["arm"] == arm and evidence["mode"] == name and evidence["logs"][-1][0] == "finish",
                "incomplete case",
            )
            result[name] = digest(raw)
        print(arm, len(result), "cases", flush=True)
        return result
    finally:
        # Keep all receipts outside the copied test source tree.
        store(area / "generated.json", {"copy": scratch.name, "test": digest(HERE / TARGET.name)})


def main(mode, frontend, compiled, path, *expected):
    check(mode in ["seal", "smoke", "formal"], "mode")
    deps, build = regular(frontend), regular(compiled)
    check(deps != build, "disjoint")
    original = stamp(deps, build)
    if mode == "formal":
        check(
            len(expected) == 2
            and digest(regular(expected[0])) == expected[1]
            and read(Path(expected[0])) == original,
            "registration",
        )
    else:
        check(not expected, "argument count")
    root = new_root(path)
    store(root / "pinned.json", original)
    print(mode, digest(root / "pinned.json"), flush=True)
    if mode == "seal":
        return
    front = read(deps / "frontend.json")
    data = {}
    for arm in "MDR":
        code = "M" if arm == "D" else arm
        data[arm] = invoke(arm, mode, root, deps / code, build, front[code])
    check(original == stamp(deps, build), "post verification")
    store(root / "complete.json", {"mode": mode, "signatures": data, "pin": digest(root / "pinned.json")})
    print("complete", digest(root / "complete.json"))


if __name__ == "__main__":
    main(*sys.argv[1:])
