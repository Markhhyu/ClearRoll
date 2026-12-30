"""Capture only the 80 fixed micro-DNGs. Each native arm opens one file once."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from analyze import check_raw, encode_plane, inspect, parse, planes, read, require, summarize
from phase_fixture import CASES, dng
from pins import LIBRAW, PRODUCT, check_product


def fresh(directory):
    path = directory.absolute()
    for part in (path, *path.parents):
        require(not part.is_symlink() and not part.is_junction(), "linked output")
    path.mkdir(exist_ok=False)
    return path


def clean_env(out):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CLEARROLL_", "SPEKTRALAB_", "WEBVIEW2_", "SPEKTRAFILM_", "OMP_"))
    }
    for name in ("APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR", "WEBVIEW2_USER_DATA_FOLDER", "TEMP"):
        folder = out / name
        folder.mkdir()
        env[name] = str(folder)
    env.update(TMP=env["TEMP"], TMPDIR=env["TEMP"], SPEKTRALAB_RAW_THREADS="1", OMP_NUM_THREADS="1")
    return env


def compact(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def remaining(deadline):
    budget = deadline - monotonic()
    if budget <= 0:
        raise TimeoutError("matrix deadline exceeded")
    return min(10, budget)


def check_reproduction(observations, reference):
    """Validate both complete matrices, then compare observations independent of zlib's byte choices."""
    summary = summarize(read(observations))
    summarize(read(reference))
    for left, right in zip(read(observations), read(reference), strict=True):
        for arm, plane in (("libraw", "sensor"), ("production", "bayer")):
            del left[arm][plane]["xor_z"]
            del right[arm][plane]["xor_z"]
        require(left == right, f"observation drift at {left['case']}")
    return summary


def capture(probe, out, reference=None):
    check_product()
    deadline = monotonic() + 180
    probe = probe.resolve(strict=True)
    require(probe.name in ("raw_phase", "raw_phase.exe") and probe.is_file(), "invalid probe")
    lock = probe.with_name("raw-phase.running")
    with lock.open("x", encoding="ascii") as owner:
        owner.write(str(os.getpid()))
    try:
        out = fresh(out)
        env = clean_env(out)
        observations = out / "observations.jsonl"
        with (out / "stderr.log").open("xb") as log, observations.open("x", encoding="ascii") as stream:
            try:
                for case in CASES:
                    directory = out / case.key
                    directory.mkdir()
                    path = directory / "fixture.dng"
                    data = dng(case)
                    with path.open("xb") as target:
                        target.write(data)
                    row = {"case": case.key, "input_sha256": sha256(data).hexdigest()}
                    sensor, active = planes(case)
                    for arm, field, expected in (("libraw", "sensor", sensor), ("production", "bayer", active)):
                        require(path.read_bytes() == data, "fixture changed between arms")
                        log.write(f"{case.key} {arm}\n".encode())
                        log.flush()
                        output = directory / f"{arm}.json"
                        cmd = [str(probe), arm, *map(str, case.start), str(os.getpid())]
                        with output.open("xb") as stdout:
                            subprocess.run(
                                cmd,
                                cwd=directory,
                                env=env,
                                stdin=subprocess.DEVNULL,
                                stdout=stdout,
                                stderr=log,
                                timeout=remaining(deadline),
                                check=True,
                            )
                        require(output.stat().st_size <= 65536, "native output limit")
                        arm_data = parse(output.read_bytes())
                        arm_data[field] = encode_plane(arm_data[field], expected)
                        row[arm] = arm_data
                        if arm == "libraw":
                            check_raw(case, arm_data)
                    require(path.read_bytes() == data, "fixture changed during readback")
                    stream.write(compact(row) + "\n")
                    stream.flush()
                    inspect(case, row)
                summary = (
                    check_reproduction(observations, reference)
                    if reference is not None
                    else summarize(read(observations))
                )
                remaining(deadline)
            except BaseException as exc:
                log.write(f"STOP {type(exc).__name__}: {exc}\n".encode("utf-8"))
                raise
        with (out / "summary.json").open("x", encoding="ascii") as stream:
            print(json.dumps(summary, indent=2, sort_keys=True), file=stream)
        print(compact(summary))
        print(f"product={PRODUCT} libraw={LIBRAW} reference_compared={reference is not None}")
    finally:
        lock.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    try:
        capture(args.probe, args.out, args.reference)
    except Exception as exc:
        sys.exit(f"STOP {type(exc).__name__}: {exc}")
