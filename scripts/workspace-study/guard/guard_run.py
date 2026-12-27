"""M-Q2: build isolated copies from Q1 inputs. Never apply a patch to a checkout."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUEUE = Path.cwd() / "scripts/workspace-study/queue"
sys.path.insert(0, str(QUEUE))

import queue_run as q
from queue_sources import REVS, check, digest, git, isolated, new_root, put, read, state, store

SESSION = "src/state/session.ts"
ORIGINAL = {
    "M": "f429afb1a144f33272009042795ec07beb01da69882cf392f6fea212931e90a5",
    "R": "f67ee4803f29d3c1af4320f78c93a9075ccc8031c3ef8219e7dfb3f0502541c9",
}
CANDIDATE = "solve_candidate.ts.inc"
EDGE = "guard_edge.test.ts"
ROSTER = "edge_cases.json"
TOOLS = (CANDIDATE, EDGE, ROSTER, "PLAN.md", "guard_run.py", "guard_verify.py")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replace_once(data, old, new):
    check(data.count(old) == 1, "anchor")
    return data.replace(old, new)


def revised(raw, code, protect, probe):
    check(sha(raw) == ORIGINAL[code], "unregistered editor")
    if protect:
        start = raw.index(b"export async function solveNow()")
        end = raw.index(b"export function resetParams()", start)
        block = raw[start:end]
        check(block == original_block(), "different solve function")
        changed = (HERE / CANDIDATE).read_bytes()
        check(changed.endswith(b"\n") and b"\r" not in changed, "candidate line ending")
        raw = replace_once(raw, block, changed + b"\n")
    if probe:
        # Observe calls before coalescing. The disk-backed test never executes these substitutions.
        raw = replace_once(
            raw,
            b"  return sessionRuntime.requestPrint(opts, scheduledAt);",
            b"  return guardProbe.print();",
        )
        for func in ("scheduleSave", "pushUndo"):
            anchor = ("function " + func + "() {").encode()
            raw = replace_once(raw, anchor, anchor + ("\n  guardProbe." + func + "++;").encode())
        raw += b"""
export const guardProbe = {
  sync: renderSync, queue: sidecarPersistence, lifecycle: hostLifecycle, frameOpen,
  print: async (): Promise<void> => {}, scheduleSave: 0, pushUndo: 0,
};
"""
    return raw


def observed_queue(raw):
    # Identical post-case assertion in both arms. Never modify the experiment body.
    anchor = b"  },30_000);"
    observer = b"""    if (['newer', 'away', 'back'].includes(mode)) {
      const outcomes = data.logs.filter((row: any[]) => row[0] === 'outcome');
      eq(outcomes.length, 1);
      eq(outcomes[0][2], process.env.Q_MODE === 'base');
    }
"""
    return replace_once(raw, anchor, observer + anchor)


def original_block():
    obj = git("cat-file", "blob", REVS["M"][0] + ":desktop/" + SESSION)
    check(sha(obj) == ORIGINAL["M"], "upstream")
    start = obj.index(b"export async function solveNow()")
    return obj[start : obj.index(b"export function resetParams()", start)]


def suite():
    cases = read(HERE / ROSTER)
    check(isinstance(cases, list) and len(set(cases)) == len(cases) == 55, "edge roster")
    check(all(n.isascii() and n.replace("-", "").isalnum() for n in cases), "test name")
    return cases


def register(deps, build):
    check(QUEUE.resolve() == q.HERE and HERE.resolve() == HERE, "entry")
    suite()
    base = q.stamp(deps, build)
    check(
        q.CASES
        == ["normal", "rejected", "newer", "away-control", "away", "back", "first", "drop", "restart"],
        "Q1 cases",
    )
    inputs = {}
    for code in "MR":
        src = deps / code / SESSION
        check(
            q.regular(src).read_bytes() == git("cat-file", "blob", REVS[code][0] + ":desktop/" + SESSION),
            "session",
        )
        inputs[code] = {
            "versions": {
                m: sha(revised(src.read_bytes(), code, m in ("disk", "edge"), m in ("sentinel", "edge")))
                for m in ("base", "disk", "sentinel", "edge")
            },
            "locales": {
                name: sha(git("cat-file", "blob", REVS[code][0] + ":assets/i18n/" + name))
                for name in ("en.json", "zh-Hans.json")
            },
            "ts": digest(q.regular(deps / code / "node_modules/typescript/lib/typescript.js")),
        }
    return {
        "q1": sha((json.dumps(base, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()),
        "q1_validator": digest(QUEUE / "queue_verify.py"),
        "observed": sha(observed_queue((QUEUE / q.TARGET.name).read_bytes())),
        "inputs": inputs,
        "tools": {n: digest(q.regular(HERE / n)) for n in TOOLS},
        "order": {"base": "MDR", "disk": "MDR", "sentinel": "MR", "edge": "MR"},
    }


def make_area(area, home, arm, kind, pinned):
    code = "M" if arm == "D" else arm
    versions = pinned["inputs"][code]
    scratch = Path(tempfile.mkdtemp(dir=home, prefix="guard-"))
    copy = scratch / "desktop"
    copy.mkdir()
    store(area / "generated.json", {"copy": scratch.name, "kind": kind, "version": code})
    for name, lock in versions["locales"].items():
        path = scratch / "assets/i18n" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        put(path, git("cat-file", "blob", REVS[code][0] + ":assets/i18n/" + name))
        check(digest(path) == lock, "locale")
    manifest = dict(read(home.parent / "frontend.json")[code]["files"])
    for name, lock in manifest.items():
        path = Path(name)
        check(
            not path.is_absolute() and ".." not in path.parts and q.regular(home / path) == home / path,
            "key",
        )
        dest = copy / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        if name == SESSION:
            raw = revised(
                (home / path).read_bytes(), code, kind in ("disk", "edge"), kind in ("sentinel", "edge")
            )
            put(dest, raw)
            lock = manifest[name] = versions["versions"][kind]
        else:
            shutil.copyfile(home / path, dest)
        check(digest(dest) == lock, "copy changed")
    if kind in ("base", "disk"):
        test = QUEUE / q.TARGET.name
        files = [(test, q.TARGET)]
    else:
        files = [(HERE / n, q.TARGET.parent / n) for n in (EDGE, ROSTER)]
    for src, rel in files:
        data = src.read_bytes()
        if rel == q.TARGET:
            data = observed_queue(data)
            check(sha(data) == pinned["observed"], "observed test changed")
        else:
            check(sha(data) == pinned["tools"][src.name], "edge input changed")
        put(copy / rel, data)
        manifest[rel.as_posix()] = sha(data)
    check(state(copy) == manifest and SESSION in manifest, "test manifest")

    def verify():
        check(state(copy) == manifest, "source mutation")
        for name, lock in versions["locales"].items():
            check(digest(scratch / "assets/i18n" / name) == lock, "locale drift")

    return copy, files[0][1].as_posix(), verify


def run_local(args, cwd, env, log):
    begin = time.monotonic()
    with log.open("xb") as file:
        result = subprocess.run(
            args,
            env=env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=file,
            stderr=subprocess.STDOUT,
            timeout=180,
            check=False,
        )
    check(result.returncode == 0 and time.monotonic() - begin <= 180, "process failed: see private log")


def run(deps, build, arm, kind, root, pin, preflight=False):
    area = root / arm
    area.mkdir()
    home = deps / ("M" if arm == "D" else arm)
    env = isolated(area)
    copy, target, verify = make_area(area, home, arm, kind, pin)
    entry = q.regular(home / "node_modules/vitest/vitest.mjs")
    env.update(Q_ARM=arm, Q_AREA=str(area), Q_EXE=str(q.exe(build, arm)), Q_MODE=kind)
    if preflight:
        # Only the harness needs Node's Promise.withResolvers declaration.
        include = [SESSION, "src/**/*.d.ts"]
        if kind == "edge":
            include.append(target)
        store(
            copy / "guard-check.json",
            {
                "extends": "./tsconfig.web.json",
                "include": include,
                "compilerOptions": {
                    "noEmit": True,
                    "incremental": False,
                    **(
                        {
                            "types": ["vite/client", "node"],
                            "lib": [
                                "ES2023",
                                "ES2024.Promise",
                                "DOM",
                                "DOM.Iterable",
                                "WebWorker.ImportScripts",
                            ],
                        }
                        if kind == "edge"
                        else {}
                    ),
                },
            },
        )
        compiler = q.regular(home / "node_modules/typescript/bin/tsc")
        run_local(
            ["node", compiler, "-p", "guard-check.json", "--pretty", "false"], copy, env, area / "types.log"
        )
        run_local(
            ["node", entry, "list", target, "--no-staticParse", "--no-file-parallelism", "--maxWorkers=1"],
            copy,
            env,
            area / "list.log",
        )
        collected = (area / "list.log").read_text("utf-8")
        names = q.CASES if kind in ("base", "disk") else ["sentinel"] if kind == "sentinel" else suite()
        check(
            target.split("/")[-1] in collected
            and collected.count("isolated ") == len(names)
            and all("isolated " + n in collected for n in names),
            "not discovered",
        )
        verify()
        print("preflight", kind, arm, flush=True)
        return
    names = q.CASES if kind in ("base", "disk") else ["sentinel"] if kind == "sentinel" else suite()
    report = area / "report.json"
    run_local(
        [
            "node",
            entry,
            "run",
            target,
            "--no-file-parallelism",
            "--maxWorkers=1",
            "--bail=1",
            "--reporter=json",
            "--outputFile",
            report,
        ],
        copy,
        env,
        area / "runner.log",
    )
    verify()
    data = read(report)
    check(
        data["success"] is True
        and data["numTotalTests"] == data["numPassedTests"] == len(names)
        and len(data["testResults"]) == 1,
        "test count",
    )
    results = data["testResults"][0]["assertionResults"]
    check(
        [r["title"] for r in results] == ["isolated " + n for n in names]
        and all(r["status"] == "passed" and not r["failureMessages"] for r in results),
        "test order",
    )
    signatures = {}
    for name in names:
        path = q.regular(area / (name + ".json"))
        receipt = read(path)
        check(
            receipt["mode"] == name and receipt["arm"] == arm and receipt["logs"][-1][0] == "finish",
            "case receipt",
        )
        signatures[name] = digest(path)
    print(kind, arm, len(signatures), flush=True)
    return signatures


def main(mode, frontend, compiled, path, *expected):
    check(mode in ("preflight", "seal", "formal"), "mode")
    frontend, compiled = q.regular(frontend), q.regular(compiled)
    check(frontend != compiled, "inputs")
    pin = register(frontend, compiled)
    if mode == "formal":
        check(
            len(expected) == 2
            and digest(q.regular(expected[0])) == expected[1]
            and read(Path(expected[0])) == pin,
            "registration",
        )
    else:
        check(not expected, "argument count")
    root = new_root(path)
    store(root / "pinned.json", pin)
    fingerprint = digest(root / "pinned.json")
    print(mode, fingerprint, "Q1", pin["q1"], flush=True)
    if mode == "seal":
        return
    if mode == "preflight":
        for kind in pin["order"]:
            (root / kind).mkdir()
            for arm in "MR":
                run(frontend, compiled, arm, kind, root / kind, pin, True)
        return
    from guard_verify import validate_arm, verify

    signatures = {}
    for kind, arms in pin["order"].items():
        part = root / kind
        part.mkdir()
        signatures[kind] = {}
        for arm in arms:
            sig = run(frontend, compiled, arm, kind, part, pin)
            validate_arm(root, kind, arm, sig)
            signatures[kind][arm] = sig
    check(pin == register(frontend, compiled), "input drift")
    store(root / "complete.json", {"pin": fingerprint, "signatures": signatures})
    index = digest(root / "complete.json")
    verify(root, fingerprint, index)
    print("complete", index)


if __name__ == "__main__":
    main(*sys.argv[1:])
