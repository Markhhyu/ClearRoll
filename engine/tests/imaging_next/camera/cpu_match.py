"""CPU string matcher only. This cannot attest to pixel or matrix effects."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from c1_cases import HINTS, LEGACY, WANTED

INPUT = ("\n".join(HINTS) + "\n").encode("ascii")


def interpret(raw: bytes) -> dict:
    # Allow the native text stream's platform newline, never strip hint bytes.
    if b"\r" in raw:
        if raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") != raw:
            raise ValueError("inconsistent newline")
        raw = raw.replace(b"\r\n", b"\n")
    rows = raw.split(b"\n")
    if len(rows) != 22 or rows[-1]:
        raise ValueError("incomplete or extra record")
    results = []
    for i, (line, hint, legacy, desired) in enumerate(
        zip(rows[:-1], HINTS, LEGACY, WANTED, strict=True), 1
    ):
        cells = line.decode("ascii").split("\t")
        if len(cells) != 5 or cells[:3] != [str(i), str(len(hint)), hint]:
            raise ValueError(f"unexpected row {i}")
        observed = cells[4]
        if cells[3] != str(len(observed)) or observed != legacy:
            raise ValueError(f"unexpected legacy selection at {i}")
        results.append({"row": i, "hint": hint, "target": desired, "observed": observed})
    misses = [v["row"] for v in results[:20] if v["observed"] != v["target"]]
    return {
        "scope": "cpu_matcher_only",
        "rows": results,
        "wrong_colour_rows": misses,
        "colour_rows": 20,
        "rejection_rows": sum(not x for x in WANTED[:20]),
        "c1_passed": False,
        "allow_c2": False,
    }


def run(exe: Path, out: Path):
    out.mkdir()
    (out / "stdin").write_bytes(INPUT)
    proc = subprocess.run(
        [exe.resolve(strict=True)], input=INPUT, capture_output=True, timeout=5, check=False
    )
    (out / "stdout").write_bytes(proc.stdout)
    (out / "stderr").write_bytes(proc.stderr)
    if proc.returncode != 0 or proc.stderr:
        raise ValueError(f"non-clean process ({proc.returncode})")
    doc = interpret(proc.stdout)
    (out / "selection.json").write_text(json.dumps(doc, indent=2) + "\n", "ascii")
    return doc["wrong_colour_rows"]


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("executable", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    print(json.dumps(run(args.executable, args.output)))
