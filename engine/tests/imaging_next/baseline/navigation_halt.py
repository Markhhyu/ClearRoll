"""Reproduce SUP n02 within-process observations. Never splice into a comparison."""

import json
import sys
from itertools import pairwise
from pathlib import Path

import desktop_records as dr
from navigation_tables import KEYS, window
from raw_checks import check


def halt(rows):
    output = {}
    check(len(rows) == 13, "isolation")
    for i, mode in enumerate("OAB"):
        header, body, cleanup = rows[4 * i : 4 * i + 3]
        dr.nav.public(header, "mode block admission")
        check(
            (header["mode"], header["block"]) == (mode, 0)
            and cleanup == {"inventory": True},
            "order",
        )
        dr.nav.resource(header["admission"], True)
        if mode == "B":
            dr.nav.public(body, "interrupted")
            samples = body["interrupted"]
            check(len(samples) == 429 and samples[0]["wall_s"] < 2, "stop count")
            for s in samples:
                dr.er.sample(
                    s, " through" + (" host_vram_mib" if "host_vram_mib" in s else "")
                )
                dr.er.number(s["through"])
                if "host_vram_mib" in s:
                    dr.er.number(s["host_vram_mib"])
                else:
                    check(s["wall_s"] <= 17, "missing VRAM")
                check(s["wall_s"] <= s["through"] <= s["wall_s"] + 5, "duration")
            check(
                all(
                    0 < b["wall_s"] - a["wall_s"] <= 5
                    and a["through"] <= b["wall_s"] + 0.001
                    for a, b in pairwise(samples)
                ),
                "sequence",
            )
            continue
        check(rows[4 * i + 3] == {"done": 0}, "incomplete")
        result = dr.nav.process(body, mode, 0)
        output[mode] = {}
        for name in ("new", "repeat", "series"):
            stage = result[name]
            a, b = stage["work"][:2]
            data = body["samples"]
            output[mode][name] = {
                "prior_window": window(data, a - 4, a),
                "busy": window(data, a, b),
                "tail": window(data, b, b + 30),
                "curves": {k: stage[k] for k in KEYS},
            }
    check(
        rows[-2:] == [{"empty": True}, {"stop": "adapter", "used": 7042, "temp": 58}],
        "original stop",
    )
    return output


def archive(rows):
    halt(rows)
    for row in dr.compact(rows, "control"):
        if isinstance(row, dict) and "interrupted" in row:
            yield from list(dr.compact([{"samples": row["interrupted"]}], "control"))[
                :-1
            ]
            yield {"interrupted": True}
        else:
            yield row


def restore(rows):
    check(rows[-4] == {"interrupted": True}, "halt")
    original = dr.unpack(rows[:-4] + [{"report": None}], "control")
    return original[:-1] + [{"interrupted": original[-1]["samples"]}] + rows[-3:]


if __name__ == "__main__":
    path = Path(sys.argv[1])
    rows = dr.read_records(path)
    if len(sys.argv) == 3:
        out = list(archive(rows))
        check(restore(out) == rows, "lossless")
        with Path(sys.argv[2]).open("x", encoding="ascii", newline="\n") as dst:
            for r in out:
                print(json.dumps(r, allow_nan=False, separators=(",", ":")), file=dst)
    else:
        print(json.dumps(halt(restore(rows)), allow_nan=False))
