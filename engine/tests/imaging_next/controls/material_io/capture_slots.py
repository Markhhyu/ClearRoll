"""Replay the predeclared material slot matrix against a locally built, trusted reader."""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import time
from pathlib import Path

import material_slots as slots


def record(path, data):
    with path.open("xb") as target:
        target.write(data if isinstance(data, bytes) else slots.compact(data).encode() + b"\n")


def helper():
    # verify_selection also installs its own import path. Keep changes local to this command.
    before = sys.path[:]
    folder = Path(__file__).resolve().parent.parent / "pins"
    try:
        sys.path.insert(0, str(folder))
        import verify_selection as seed
    finally:
        sys.path[:] = before
    for module in (seed, seed.audit, seed.verify_fixtures):
        slots.require(Path(module.__file__).resolve().parent == folder, "unexpected helper")
    return seed


def remaining(stop):
    budget = stop - time.monotonic()
    if budget <= 0:
        raise TimeoutError("slot study")
    return min(15.0, budget)


def execute(probe: Path, dest: Path, env=None):
    start = time.monotonic()
    stop = start + 600
    seed = helper()
    probe = probe.resolve(strict=True)
    slots.require(probe.is_file(), "reader")
    digest = hashlib.sha256(probe.read_bytes()).digest()
    dest.mkdir()
    root = dest.resolve() / "fixture"
    files = seed.seed(root)
    source = root / seed.INDEX
    original = source.read_bytes()
    record(dest / "seed.json", original)
    record(dest / "files.json", files)
    expected = files
    results = []
    for case in slots.CASES:
        remaining(stop)
        folder = dest / case.name
        folder.mkdir()
        raw = slots.index(original, case.name)
        record(folder / "index.json", raw)
        slots.require(
            source.resolve() == source and source.stat().st_nlink == 1 and seed.snapshot(root) == expected,
            "drift",
        )
        source.write_bytes(raw)
        expected = {**files, seed.INDEX: seed.sha(raw)}
        slots.require(seed.snapshot(root) == expected, "fixture drift")
        report = seed.audit.audit_catalog(root, "both")
        record(folder / "audit.json", report)
        slots.check_index(case, raw, report)
        reads = []
        for i, space in enumerate(slots.SPACES):
            slots.require(
                seed.snapshot(root) == expected and hashlib.sha256(probe.read_bytes()).digest() == digest,
                "preflight drift",
            )
            p = subprocess.run(
                [probe, ".", case.film, "P", space],
                cwd=root,
                env=env,
                capture_output=True,
                check=False,
                stdin=subprocess.DEVNULL,
                timeout=remaining(stop),
            )
            record(folder / f"{i}.json", p.stdout)
            record(folder / f"{i}.err", p.stderr)
            record(folder / f"{i}.status", {"returncode": p.returncode})
            slots.require(
                not p.returncode and not p.stderr and seed.snapshot(root) == expected, "reader or writes"
            )
            row = slots.strict(p.stdout)
            slots.check_observation(case, i, row)
            reads.append(row)
        results.append({"name": case.name, "raw": raw, "audit": report, "reads": reads})
    output = slots.summarize(original, results)
    slots.require(
        hashlib.sha256(probe.read_bytes()).digest() == digest and output == replay(dest), "reader or replay"
    )
    remaining(stop)
    record(dest / "summary.json", output)
    return output


def replay(folder):
    seed = (folder / "seed.json").read_bytes()
    results = []
    for case in slots.CASES:
        d = folder / case.name
        raw = (d / "index.json").read_bytes()
        report = slots.strict((d / "audit.json").read_bytes())
        reads = []
        for i in range(3):
            status = slots.strict((d / f"{i}.status").read_bytes())
            slots.require(
                slots.exact_json(status, {"returncode": 0}) and not (d / f"{i}.err").read_bytes(), "status"
            )
            reads.append(slots.strict((d / f"{i}.json").read_bytes()))
        results.append({"name": case.name, "raw": raw, "audit": report, "reads": reads})
    return slots.summarize(seed, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--probe", type=Path, help="Trusted compiled selection_probe. Without this option only replay."
    )
    args = parser.parse_args()
    print(slots.compact(execute(args.probe, args.folder) if args.probe else replay(args.folder)))
