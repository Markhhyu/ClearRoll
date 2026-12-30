"""One new native arm, checked against independently read DNG tags and frozen observations."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import unpack_from
import subprocess
import sys
from time import monotonic

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS / "raw_phase"), str(TOOLS)]
try:
    from analyze import encode_plane, decode_plane, fields, inspect, parse, planes, read, require, vector
    from phase_fixture import CASES, dng
    from raw_phase.capture import clean_env, compact, fresh, remaining
    from raw_origin.generate import baseline
finally:
    del sys.path[:2]


def matrix():
    for case, prior in zip(CASES, baseline(), strict=True):
        data = dng(case)
        require(prior["case"] == case.key and prior["input_sha256"] == sha256(data).hexdigest(), "input drift")
        yield case, prior, data


def reference(data):
    """Read only the pinned little-endian fixtures, independently of LibRaw and Case coordinates."""
    tags = {}
    for i in range(unpack_from("<H", data, 8)[0]):
        at = 10 + 12 * i
        key, kind, n, offset = unpack_from("<HHII", data, at)
        if key in (273, 279, 33422, 50713, 50714, 50829):
            size, code = {1: (1, "B"), 3: (2, "H"), 4: (4, "I")}[kind]
            tags[key] = unpack_from(f"<{n}{code}", data, at + 8 if n * size <= 4 else offset)
    y, x, end_y, end_x = tags[50829]
    top, left = y + y % 2, x + x % 2
    offset = tags[273][0]
    rows, cols = tags[50713]
    levels = tags[50714]
    spatial = len(levels) == 4
    common, extra = (0, list(levels)) if spatial else (levels[0], [0] * 4)
    expected = [
        levels[((r - y) % rows) * cols + (c - x) % cols]
        for r in (top, top + 1)
        for c in (left, left + 1)
    ]
    patch = [unpack_from("<H", data, offset + 2 * (r * 48 + c))[0] for r in (8, 9) for c in (8, 9)]
    require(patch == expected, "black patch disagrees with declared pattern")
    black = [common, 0, 0, 0, 0, rows, cols, *extra]
    return expected, {
        "active": [y, x, end_x - x, end_y - y],
        "landed": [top, left, end_x - left, end_y - top],
        "selection": [1, 1, 0, 0, offset, offset, tags[279][0]],
        "layout": [0x01040000, 0, 48, 40, 16, 1, 32803, 1, 0, 40],
        "ifd_black": black,
        "parsed_black": black,
        "unpack_black": black,
        "ifd_filters": sum(tags[33422][i % 4] << (2 * i) for i in range(16)),
        "delta": [top - y, left - x],
    }


def compare(case, prior, data, row):
    fields(row, "case input_sha256 origin candidate")
    require(row["case"] == case.key == prior["case"], "case identity")
    require(row["input_sha256"] == prior["input_sha256"] == sha256(data).hexdigest(), "input identity")
    base = inspect(case, prior)
    truth, source = reference(data)
    source["fc"] = prior["libraw"]["unpack"]["fc"]
    require(compact(row["origin"]) == compact(source), "same-open IFD provenance")
    expected = prior["production"]
    candidate = row["candidate"]
    require(type(candidate) is dict and candidate.keys() == expected.keys(), "candidate fields")
    require(vector(candidate["black"], 4) == truth, "spatial black residual")
    others = {k: v for k, v in candidate.items() if k not in ("black", "bayer")}
    require(compact(others) == compact({k: expected[k] for k in others}), "non-black field changed")
    _, active = planes(case)
    require(decode_plane(candidate["bayer"], active) == active, "candidate Bayer mismatch")
    differences = sum(a != b for a, b in zip(truth, expected["black"], strict=True))
    require(differences == (4 if len(case.black) == 4 and any(source["delta"]) else 0), "change set")
    return differences, base["mismatched_pixels"], len(active)


def replay(path):
    slots, changed, affected, positions = 0, 0, 0, 0
    for args, row in zip(matrix(), read(path), strict=True):
        n, affected_pixels, count = compare(*args, row)
        changed += int(n != 0)
        slots += n
        positions += count
        affected += affected_pixels
    require((changed, slots, affected, positions) == (24, 96, 28740, 97304), "frozen matrix coverage")
    return {
        "scope": "synthetic_single_ifd_only",
        "cases": len(CASES),
        "original_black_mismatch_cases": changed,
        "candidate_black_mismatch_cases": 0,
        "changed_slots": slots,
        "affected_positions": affected,
        "matched_bayer_codes": positions,
        "unchanged_cases": len(CASES) - changed,
        "nomination_allowed": False,
        "real_error_signed": False,
    }


def collect(probe, out, frozen=None):
    probe = probe.resolve(strict=True)
    require(probe.is_file() and probe.name in ("raw_origin.exe", "raw_origin"), "invalid probe")
    deadline = monotonic() + 180
    lock = probe.with_name("origin.running")
    with lock.open("x", encoding="ascii") as owner:
        owner.write(str(os.getpid()))
    try:
        out = fresh(out)
        env = clean_env(out)
        path = out / "observations.jsonl"
        with (out / "stderr.log").open("xb") as log, path.open("x", encoding="ascii", newline="\n") as stream:
            try:
                for index, (case, prior, data) in enumerate(matrix()):
                    directory = out / f"{index:03}"
                    directory.mkdir()
                    fixture = directory / "fixture.dng"
                    with fixture.open("xb") as target:
                        target.write(data)
                    log.write(f"{index:03} {case.key}\n".encode())
                    log.flush()
                    output = directory / "origin.json"
                    with output.open("xb") as stdout:
                        subprocess.run(
                            [str(probe), str(os.getpid())],
                            env=env,
                            cwd=directory,
                            stdin=subprocess.DEVNULL,
                            stdout=stdout,
                            stderr=log,
                            timeout=remaining(deadline),
                            check=True,
                        )
                    require(fixture.read_bytes() == data, "fixture changed")
                    require(output.stat().st_size <= 65536, "oversize observation")
                    arm = parse(output.read_bytes())
                    arm["bayer"] = encode_plane(arm["bayer"], planes(case)[1])
                    row = {
                        "case": case.key,
                        "input_sha256": prior["input_sha256"],
                        "origin": arm.pop("origin"),
                        "candidate": arm,
                    }
                    stream.write(compact(row) + "\n")
                    stream.flush()
                    compare(case, prior, data, row)
                summary = replay(path)
                if frozen is not None:
                    require(replay(frozen) == summary, "frozen replay mismatch")
                    for actual, expected in zip(read(path), read(frozen), strict=True):
                        # Both arrays were already decoded and compared. Ignore only compression format.
                        for item in (actual, expected):
                            del item["candidate"]["bayer"]["xor_z"]
                        require(actual == expected, f"frozen observation drift at {actual['case']}")
                remaining(deadline)
            except BaseException as exc:
                log.write(f"STOP {type(exc).__name__}: {exc}\n".encode("utf-8"))
                raise
        with (out / "summary.json").open("x", encoding="ascii") as report:
            print(compact(summary), file=report)
        return summary
    finally:
        lock.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--probe", type=Path)
    action.add_argument("--replay", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    if (args.probe and not args.out) or (args.replay and (args.out or args.reference)):
        parser.error("use --probe with --out, or --replay alone")
    result = replay(args.replay) if args.replay else collect(args.probe, args.out, args.reference)
    print(json.dumps(result, indent=2, sort_keys=True))
