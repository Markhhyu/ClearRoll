"""RAW-03A analyzer CLI.

Reads one or more private local probe stage directories and writes a
desensitised JSON summary (counts, ratios, fixed-schema flags and boolean
matches only; no real-photo, stage or output hash/digest values).

    python -B engine/tests/imaging_next/raw03a/raw03a_analyze.py \
        --run ar01_pv1=stage/ar01_pv1 --run ar01_pv2=stage/ar01_pv2 \
        --pair ar01_pv1,ar01_pv2,process_version \
        --out private/summary.json

A manifest JSON with {"runs": {label: dir}, "pairs": [[left, right, variable]],
"actual_sha256": {label: hex}} is accepted with --manifest; actual hashes are
used locally for comparison only and are never copied into the summary.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import raw03a_metrics as metrics

LABEL = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _label(value: str) -> str:
    if not LABEL.match(value):
        raise ValueError("run label must be a short ASCII identifier")
    return value


def _split_assignment(text: str) -> tuple[str, str]:
    if "=" not in text:
        raise ValueError("expected LABEL=VALUE")
    label, value = text.split("=", 1)
    return _label(label), value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--run", action="append", default=[], metavar="LABEL=DIR")
    parser.add_argument("--pair", action="append", default=[], metavar="LEFT,RIGHT,VARIABLE")
    parser.add_argument("--actual-sha256", action="append", default=[], metavar="LABEL=HEX")
    parser.add_argument("--actual-bytes", action="append", default=[], metavar="LABEL=PATH")
    parser.add_argument("--no-verify-model", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--indent", type=int, default=2)
    args = parser.parse_args()

    runs: dict[str, str] = {}
    pairs: list[tuple[str, str, str]] = []
    actual_sha: dict[str, str] = {}
    actual_bytes: dict[str, str] = {}
    if args.manifest:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        for label, directory in manifest.get("runs", {}).items():
            runs[_label(label)] = str(directory)
        for item in manifest.get("pairs", []):
            pairs.append((_label(item[0]), _label(item[1]), str(item[2])))
        for label, digest in manifest.get("actual_sha256", {}).items():
            actual_sha[_label(label)] = str(digest)
        for label, path in manifest.get("actual_bytes", {}).items():
            actual_bytes[_label(label)] = str(path)
    for item in args.run:
        label, directory = _split_assignment(item)
        runs[label] = directory
    for item in args.pair:
        parts = item.split(",")
        if len(parts) != 3:
            raise ValueError("pair must be LEFT,RIGHT,VARIABLE")
        pairs.append((_label(parts[0]), _label(parts[1]), parts[2]))
    for item in args.actual_sha256:
        label, digest = _split_assignment(item)
        actual_sha[label] = digest
    for item in args.actual_bytes:
        label, path = _split_assignment(item)
        actual_bytes[label] = path
    if not runs:
        parser.error("at least one --run or --manifest is required")
    for left, right, _ in pairs:
        if left not in runs or right not in runs:
            parser.error("pair references an unknown run label")

    summaries = {}
    masks = {}
    needed = {label for pair in pairs for label in pair[:2]}
    for label, directory in runs.items():
        summary, mask = metrics.analyze_dir(
            directory, run=label, verify_model=not args.no_verify_model,
            actual_sha256=actual_sha.get(label), actual_bytes=actual_bytes.get(label))
        metrics.validate_summary(summary)
        summaries[label] = summary
        if label in needed:
            masks[label] = mask
        del mask

    comparisons = {}
    for left, right, variable in pairs:
        lp = metrics.load_packed_rgb(runs[left])
        rp = metrics.load_packed_rgb(runs[right])
        comp = metrics.compare_pair(masks[left], masks[right], lp, rp, variable=variable)
        comparisons[f"{left}__vs__{right}"] = comp
        del lp, rp

    result = {
        "tool": "raw03a",
        "schema": 1,
        "runs": summaries,
        "comparisons": comparisons,
    }
    metrics.validate_summary(result)
    text = json.dumps(result, indent=args.indent, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
