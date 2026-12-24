"""Lossless column order for the repeated OS samples in the public JSONL."""

import json
import sys
from pathlib import Path

import exercise_replay as er
import navigation_summary as nav
from overlap_summary import read_records
from raw_checks import check


def unpack(rows, phase):
    result = []
    samples = []
    for row in rows:
        if isinstance(row, list):
            columns = er.SAMPLE
            if phase == "control":
                columns = (
                    columns
                    + ["through"]
                    + (["host_vram_mib"] if len(row) == len(columns) + 2 else [])
                )
                samples.append(dict(zip(columns, row, strict=True)))
            else:
                result.append({"sample": dict(zip(columns, row, strict=True))})
        else:
            if samples:
                check("report" in row and "samples" not in row, "unexpected series")
                row = dict(row, samples=samples)
                samples = []
            result.append(row)
    check(not samples, "trailing samples")
    return result


def compact(rows, phase):
    for item in rows:
        if "sample" in item:
            yield [item["sample"][k] for k in er.SAMPLE]
        elif "samples" in item:
            check(phase == "control", "mode")
            for sample in item["samples"]:
                yield [
                    sample[k]
                    for k in er.SAMPLE + ["through", "host_vram_mib"]
                    if k in sample
                ]
            yield {k: v for k, v in item.items() if k != "samples"}
        else:
            yield item


def audit(rows, phase):
    if phase == "control":
        return nav.parse(rows)
    check(phase in ("soak", "sync"), "phase")
    return er.replay(rows, phase)


def write_receipt(src, phase, dest):
    rows = read_records(src)
    audit(rows, phase)
    output = list(compact(rows, phase))
    check(unpack(output, phase) == rows, "round trip")
    with dest.open("x", encoding="ascii", newline="\n") as f:
        for row in output:
            print(json.dumps(row, allow_nan=False, separators=(",", ":")), file=f)


if __name__ == "__main__":
    phase, path, *extra = sys.argv[1:]
    if extra:
        (dest,) = extra
        write_receipt(Path(path), phase, Path(dest))
    else:
        print(
            json.dumps(
                audit(unpack(read_records(Path(path)), phase), phase), allow_nan=False
            )
        )
