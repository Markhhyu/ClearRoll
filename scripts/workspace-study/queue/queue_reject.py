"""Negative controls for the fixture adapter only, no production queue."""

import json
import subprocess
import sys

from queue_run import exe, regular
from queue_sources import check, digest, new_root, read, store


def negatives():
    head = b'{"seq":1,'
    yield "duplicate", head + b'"op":"finish","op":"finish"}\n'
    yield "escaped", head + b'"op":"save","image":"A.NEF","sidecar":{"a":1,"\\u0061":2}}\n'
    yield "unknown", head + b'"op":"unknown"}\n'
    yield "extra", head + b'"op":"finish","image":"A.NEF"}\n'
    yield "sequence", b'{"seq":2,"op":"finish"}\n'
    yield "blank", b"\n"
    yield "nonrecord", b'["op"]\n'
    yield "truncated", head + b'"op":"finish"}'
    yield "limit", b" " * (2**20) + b"\n"
    yield "image", head + b'"op":"load","image":"../B.NEF"}\n'
    yield "target", head + b'"op":"disk","image":"C.NEF"}\n'
    yield "token_type", head + b'"op":"save","image":"A.NEF","sidecar":{},"withToken":1}\n'
    yield "key", head + b'"op":"save","image":"A.NEF","sidecar":{"_spkRevision":{"key":"x"}}}\n'
    yield "source", head + b'"op":"save","image":"B.NEF","sidecar":{"source":{"path":"x"}}}\n'
    yield "document", head + b'"op":"save","image":"B.NEF","sidecar":false}\n'
    yield "overrun", b"".join(b'{"seq":%d,"op":"disk","image":"A.NEF"}\n' % i for i in range(1, 513))


def check_case(binary, home, name, payload):
    where = home / name
    where.mkdir()
    result = subprocess.run(
        [binary], check=False, input=payload, cwd=where, capture_output=True, timeout=12
    )
    rows = [json.loads(s) for s in result.stdout.splitlines()]
    count = 512 if name == "overrun" else 1
    check(len(rows) == count and not result.stderr and result.returncode == 1, "must fail closed")
    check(all(r == {"seq": i + 1, "ok": True, "value": None} for i, r in enumerate(rows[:-1])), "prefix")
    end = rows[-1]
    check(
        set(end) == {"seq", "ok", "error"}
        and end["seq"] == count
        and end["ok"] is False
        and isinstance(end["error"], str)
        and 0 < len(end["error"]) < 80,
        "invalid protocol result",
    )
    check(not list((where / "fixture/records").iterdir()), "unexpected side effect")
    check(
        all((where / "fixture" / n).read_bytes() == n.encode("ascii") for n in ["A.NEF", "B.NEF"]),
        "fixture mutation",
    )
    return end["error"]


def main(build, out):
    build = regular(build)
    root = new_root(out)
    proof = read(build / "builds.json")
    cases = {}
    for arm in "MDR":
        binary = regular(exe(build, arm))
        check(digest(binary) == proof[arm]["binary"], "arm changed")
        folder = root / arm
        folder.mkdir()
        results = {name: check_case(binary, folder, name, data) for name, data in negatives()}
        check(len(results) == 16, "incomplete")
        if cases:
            check(results == cases["M"], "rejection drift")
        cases[arm] = results
        print(arm, len(results), "rejected", flush=True)
    store(root / "negatives.json", cases)


if __name__ == "__main__":
    main(*sys.argv[1:])
