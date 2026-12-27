"""M-Q3 bounded offline replayer for synthetic files only."""

import io
import json
import os
import stat
import struct
import sys
from pathlib import Path

from host_cases import (
    EXPORTS,
    ORDER,
    H,
    Session,
    W,
    applied_range,
    check,
    cold_warm,
    digest,
    encoded,
    make_png,
    pair,
    same,
)
from host_contract import verify_stream

MAX = 12 * 2**20


def read_only(p, limit=MAX):
    check(p.resolve(strict=True) == p.absolute(), "indirect path")
    attr = p.lstat()
    check(
        stat.S_ISREG(attr.st_mode)
        and not getattr(attr, "st_file_attributes", 0) & 0x400
        and attr.st_nlink == 1
        and 0 < attr.st_size <= limit,
        "non-regular or oversized file",
    )
    with p.open("rb") as f:
        value = f.read(limit + 1)
    check(len(value) == attr.st_size, "changed file")
    return value


def write(path, data):
    with path.open("xb") as f:
        check(f.write(data) == len(data), "short write")


def bad(_):
    raise ValueError("nonfinite JSON")


def distinct(items):
    keys = dict(items)
    check(len(keys) == len(items), "duplicate property")
    return keys


def parse(data):
    result = json.loads(data.decode("utf-8"), object_pairs_hook=distinct, parse_constant=bad)
    check(type(result) is dict, "not an object")
    encoded(result)
    return result


def exact(f, n):
    data = f.read(n)
    check(len(data) == n, "truncated stream")
    return data


def unpack(f, request=False):
    prefix = exact(f, 8)
    size, n = struct.unpack("<II", prefix)
    check(2 <= size < 2**20 and n in (0, W * H * 8) and not (request and n), "frame size")
    raw = exact(f, size)
    data = exact(f, n)
    return parse(raw), data, prefix + raw + data


def packet(head):
    raw = encoded(head)
    check(2 <= len(raw) < 2**20, "request size")
    return struct.pack("<II", len(raw), 0) + raw


def consume(folder, role, exchange, resources, device, exporting):
    def image(name):
        path = folder / (name + ".png")
        check(read_only(path, 2**20) == make_png(name), "wrong source")
        return str(path)

    def tiff(name):
        check(name in EXPORTS, "export key")
        target = folder / (name + ".tif")
        if exporting:
            check(not os.path.lexists(target), "existing export")
        return str(target), lambda: read_only(target, 2**20)

    program = Session(role, exchange, image, tiff, resources, device)
    return program.run(), program


def replay(folder, role, resources, device):
    check(role in ORDER, "unknown role")
    expected = {x + ".tif" for x in EXPORTS} | {
        "A.png",
        "B.png",
        "stdin",
        "stdout",
        "stderr",
        "status.json",
        "empty",
    }
    same(sorted(p.name for p in folder.iterdir()), sorted(expected), "trial files")
    check(
        (folder / "empty").resolve(strict=True) == folder / "empty"
        and not list((folder / "empty").iterdir()),
        "cwd",
    )
    status = parse(read_only(folder / "status.json", 65536))
    same(sorted(status), ["duration", "exit", "files", "role"], "status")
    same([status["role"], status["exit"]], [role, 0], "exit")
    check(type(status["duration"]) is float and 0 < status["duration"] < 105, "process duration")
    same(inventory(folder), status["files"], "recording changed")
    incoming = io.BytesIO(read_only(folder / "stdin"))
    outgoing = io.BytesIO(read_only(folder / "stdout"))
    packets = []

    def exchange(req):
        prior, _, whole = unpack(incoming, True)
        packets.append(prior)
        same(prior, req, "unexpected request")
        check(whole == packet(req), "unregistered request encoding")
        return unpack(outgoing)[:2]

    result, run = consume(folder, role, exchange, resources, device, False)
    check(not incoming.read(1) and not outgoing.read(1), "additional frames")
    verify_stream(role, packets, run.seen, folder)
    return result, run


def inventory(folder):
    files = {}
    for name in ["stdin", "stdout", "stderr", "A.png", "B.png", *[f"{k}.tif" for k in EXPORTS]]:
        path = folder / name
        if name == "stderr" and path.stat().st_size == 0:
            check(
                path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1,
                "stderr type",
            )
            files[name] = digest(b"")
        else:
            files[name] = digest(read_only(path))
    return files


def report(root, device, resources, until):
    cohorts = {"M": [], "R": []}
    sessions = {}
    rows = {}
    check(until in ORDER, "terminal role")
    for role in ORDER[: ORDER.index(until) + 1]:
        base = root / role
        row, session = replay(base / "trial", role, resources[role[0]], device)
        same(row, parse(read_only(base / "observed.json", 65536)), "live vs replay")
        name = role[0]
        cohorts[name].append(session)
        row["meter_span"] = applied_range(cohorts[name])
        if role.endswith("C0"):
            sessions[name] = session
        else:
            pair(sessions[name], session)
            if role.endswith("P"):
                sessions[name + "P"] = session
            elif role.endswith("W"):
                row["meter_difference"] = cold_warm(sessions[name + "P"], session)
        rows[role] = row
    return rows


if __name__ == "__main__":
    check(
        len(sys.argv) == 6,
        "offline replay requires study root, device, M resources, R resources and last role",
    )
    root, name, m, r, final = sys.argv[1:]
    print(
        json.dumps(report(Path(root).absolute(), name, {"M": Path(m), "R": Path(r)}, final), sort_keys=True)
    )
