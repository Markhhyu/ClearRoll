"""Windows x64, eight anonymous approved ARW copies only. Never pass a library."""

import shutil
from pathlib import Path
from time import monotonic

import gpu_study as gpu
from raw_pairs import CALLS, GROUPS, check, describe
from reopen_audit import Host, failure, labels_for, sequence, stages, valid, validate_open

raw = gpu.raw
CELLS = ("same", "same_export", "different", "different_export")
HISTORICAL_BASE = "015fa463d0dd9396c9626eb64393d87fb2e816a9"


def schedule(block):
    if block == "trace":
        # Include the historical different-photo/export cell at GROUPS[5].
        return [(g, "A", "fresh") for g in GROUPS] + [
            (g, "D", CELLS[(j + 2) % 4]) for j, g in enumerate(GROUPS)
        ]
    check(block in ("one", "two"), "unknown block")
    flip = int(block == "two")
    result = [
        (g, arm, "fresh") for j, g in enumerate(GROUPS) for arm in ("AC" if (j + flip) % 2 == 0 else "CA")
    ]
    for turn in range(2):
        for j in range(8):
            k = (j + turn * 3) % 8
            cell = CELLS[(k + turn * 2 + flip) % 4]
            for arm in "AC" if (j + flip) % 2 == 0 else "CA":
                result.append((GROUPS[k], arm, cell))
    return result


def compare(refs, group, cell, first, other):
    # Never learn a target image from a second open. The first independent
    # control is checked against another process before the block can pass.
    if cell == "fresh":
        check(other is None and all(first), "bad control")
        check(refs.setdefault(group, first) == first, "control mismatch")
        check(len({v[0][1] for v in refs.values()}) == len(refs), "indistinguishable controls")
        return
    check(group in refs and first[:2] == refs[group][:2], "wrong first image")
    if cell.endswith("_export"):
        check(first[2:] == refs[group][2:], "wrong TIFF or ICC")
    else:
        check(first[2:] == (None, None), "unexpected export")
    target = group if cell.startswith("same") else group % 8 + 1
    check(other == refs[target][0], "wrong second image")


def check_work(work, arm, fresh, export):
    if arm != "C":
        check(work == {}, "instrumented baseline")
        return
    wanted = list(gpu.PHASES[1:])
    if fresh:
        wanted = wanted[:-2]
    if not export:
        wanted.remove("export")
    check(list(work) == wanted, "incomplete counts")
    for label, c in work.items():
        check(set(c) == set(CALLS) and all(type(n) is int and n >= 0 for n in c.values()), "bad counts")
        n = c["dispatches"]
        check(c["allocs"] == c["updates"] == c["binds"] == n and c["pushes"] == 0, "unexpected route")
        check(c["submits"] > 0 and (n > 0) == (label not in ("set", "reset")), "missing work")
    check(work["hit"]["dispatches"] < work["switch"]["dispatches"], "unexpected film work")


def validate_row(row):
    fresh, export = row["cell"] == "fresh", row["cell"] == "fresh" or row["cell"].endswith("_export")
    steps = sequence(fresh, export)
    check(
        type(row["exit_code"]) is int and row["exit_code"] == 0 and row["matched"] is True, "failed process"
    )
    check(
        row["last_ok"] == "shutdown" and type(row["requests"]) is int and row["requests"] == len(steps),
        "incomplete run",
    )
    m = row["metrics"]
    keys = {label for label, method in steps if method != "memory_report"}
    keys.update((*gpu.STAGES, "render", "rss_mib", "heap_mib", "cpu_ms"))
    if export:
        keys.add("encode_write")
    check(set(m) == keys and all(valid(v) for v in m.values()), "invalid timings")
    check(set(row["opens"]) == ({"open"} if fresh else {"open", "photo_open"}), "missing open")
    for values in row["opens"].values():
        validate_open(values)
    check_work(row["work"], row["arm"], fresh, export)
    if row["arm"] == "D":
        ids = {i: name for i, (name, _) in enumerate(steps, 1)}
        labels = {ids.get(i, "startup"): names for i, names in labels_for(ids).items()}
        check(set(row["trace"]) == set(labels), "missing trace")
        for phase, names in labels.items():
            trace = row["trace"][phase]
            check(set(trace) == set(names) and all(valid(v) for v in trace.values()), "invalid trace")
    else:
        check(row["trace"] == {}, "wrong trace mode")


def stats(items):
    return {k: describe([m[k] for m in items]) for k in items[0]}


def trace_stats(rows):
    traces = [r["trace"] for r in rows if r["arm"] == "D"]
    return {phase: stats([t[phase] for t in traces]) for phase in traces[0]} if traces else {}


def summarize(rows, block):
    expected = schedule(block)
    check([(r["group"], r["arm"], r["cell"]) for r in rows] == expected, "missing or reordered process")
    for i, r in enumerate(rows, 1):
        check(type(r["group"]) is int and type(r["ordinal"]) is int and r["ordinal"] == i, "wrong process")
        validate_row(r)

    result = {}
    for arm, cell in sorted({(a, c) for _, a, c in expected}):
        subset = [r for r in rows if (r["arm"], r["cell"]) == (arm, cell)]
        result[arm + "_" + cell] = {
            "n": len(subset),
            "metrics": stats([r["metrics"] for r in subset]),
            "open": stats([r["opens"]["open"] for r in subset]),
            "reopen": stats([r["opens"]["photo_open"] for r in subset]) if cell != "fresh" else None,
        }
    return result


def capture(build, folder, arm, cell, photos, deadline, audit):
    fresh = cell == "fresh"
    export = fresh or cell.endswith("_export")
    audit.update(fresh=fresh, export=export, phase="launch")
    host = None
    trace = {}
    try:
        with gpu.process(build, folder, arm, deadline, audit, factory=Host) as host:
            first, other, mode = gpu.exercise(
                host, photos, export=export, fresh=fresh, same=cell.startswith("same")
            )
    finally:
        if host is not None:
            log = folder / "host.log"
            check(log.stat().st_size <= 16 << 20, "oversized log")
            data = log.read_bytes()
            if arm == "D":
                # On EOF the missing end marker must not mask the original error.
                if audit.get("last_ok") == "shutdown" and audit.get("exit_code") == 0:
                    trace = stages(data, host.ids, audit)
                else:
                    try:
                        stages(data, host.ids, audit)
                    except (KeyError, ValueError):
                        audit["incomplete_trace"] = True
            else:
                check(b"CR65 " not in data, "unexpected stage instrumentation")
    audit["phase"] = "evidence"
    check((host.last is not None) == (arm == "C"), "wrong counter mode")
    return (
        first,
        other,
        mode,
        {
            "metrics": host.metrics,
            "work": host.work,
            "opens": host.opens,
            "trace": trace,
            "pid": audit["pid"],
            "last_ok": audit["last_ok"],
            "requests": len(host.ids),
            "exit_code": audit["exit_code"],
        },
    )


def identity(builds):
    frozen = {k: raw.identity(b) for k, b in builds.items()}
    check(len({b["host_sha256"] for b in frozen.values()}) == len(builds), "duplicate build")
    check(len({b["assets_sha256"] for b in frozen.values()}) == 1, "different assets")
    scripts = list(raw.HERE.glob("reopen*.py")) + [raw.HERE / "gpu_study.py"]
    return {"builds": frozen, "collector": {p.name: gpu.sha(p) for p in scripts}}


def run(args):
    builds, files, out = gpu.paths(args)
    builds["D"] = builds.pop("B")
    block = args.block
    plan = schedule(block)
    out.mkdir()
    deadline = monotonic() + 2700
    rows, refs = [], {}
    audit = {"phase": "freeze"}
    try:
        hashes = [gpu.sha(f) for f in files]
        check(len(set(hashes)) == 8, "duplicate input")
        frozen = identity(builds)
        raw.save(
            out / "plan.json",
            dict(
                historical_base=HISTORICAL_BASE,
                block=block,
                schedule=plan,
                recipe=gpu.replay.RECIPE,
                view=raw.VIEW,
                timeout_s=raw.TIMEOUT,
                **frozen,
            ),
        )
        for i, (g, arm, cell) in enumerate(plan, 1):
            audit = {"phase": "preflight", "ordinal": i, "cell": cell, "arm": arm, "block": block}
            state = raw.preflight(out, deadline)
            check(raw.binary(builds[arm]) == frozen["builds"][arm]["host_sha256"], "changed host")
            with gpu.scratch(out) as folder:
                audit["phase"] = "copy"
                indices = [g - 1]
                photos = [folder / "frame.arw"]
                if cell.startswith("different"):
                    photos.append(folder / "other.arw")
                    indices.append(g % 8)
                for p, k in zip(photos, indices, strict=True):
                    shutil.copyfile(files[k], p)
                    check(gpu.sha(p) == hashes[k], "changed copy")
                if cell.startswith("same"):
                    photos.append(photos[0])
                first, other, mode, evidence = capture(
                    builds[arm], folder, arm, cell, photos, deadline, audit
                )
                for p, k in zip(photos[: len(indices)], indices, strict=True):
                    check(gpu.sha(p) == gpu.sha(files[k]) == hashes[k], "input drift")
                if not rows:
                    math_mode = mode
                check(mode == math_mode, "math mode drift")
                compare(refs, g, cell, first, other)
                row = dict(ordinal=i, group=g, arm=arm, cell=cell, state=state, matched=True, **evidence)
                validate_row(row)
                raw.save(out / f"run-{i:02}.json", row)
                rows.append(row)
            if i % 8 == 0:
                print(f"{block}: {i} complete", flush=True)
        audit = {"phase": "summarize"}
        check(identity(builds) == frozen and hashes == [gpu.sha(f) for f in files], "identity drift")
        result = summarize(rows, block)
        check(monotonic() < deadline, "batch timeout")
        raw.save(
            out / "report.json",
            {
                "status": "measured",
                "diagnostic_only": True,
                "product_eligible": False,
                "processes": len(rows),
                "plan_sha256": gpu.sha(out / "plan.json"),
                "cells": result,
                "timing_only_ms": trace_stats(rows),
            },
        )
    except BaseException as error:
        raw.save(out / "failure.json", dict(completed=len(rows), **failure(audit, error)))
        raise


if __name__ == "__main__":
    parser = gpu.PrivateCLI(description=__doc__)
    for arg in (*gpu.ARMS, "copies", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--block", choices=("one", "two", "trace"), required=True)
    try:
        run(parser.parse_args())
    except Exception:  # noqa: BLE001 - never echo a private path or diagnostic
        raise SystemExit("Reopen failed. Check local failure.json.") from None
