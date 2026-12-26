"""Fail-closed checks for the two selected print-cache tests."""

import json
import struct
import sys

from snapshot import digest, require

NAMES = ["blank", "blank_flip", "initial", "after_invalid", "cold_blank", "cold", "warm", "again"]
WIDTH = 96
HEIGHT = 64
GRID = struct.pack(
    "<192f", *(1.5 if 2 <= x <= 5 and 2 <= y <= 4 else 0.0 for y in range(12) for x in range(16))
)


def original(arm, raw):
    require(arm in ("M", "C"), "cache arm")
    events = "010R1" + ("001" if arm == "M" else "000111" * 11 + "1101")
    word = "stale" if arm == "M" else "passed"
    require(raw.decode().splitlines() == [word + " " + events], "wrong failure or cache sequence")
    return {
        "calls": len(events),
        "hits": events.count("1"),
        "misses": events.count("0"),
        "rejected": events.index("R") + 1,
        "stale": arm == "M",
    }


def compare(warm, cold):
    require(
        len(warm) == len(cold) == WIDTH * HEIGHT * 8 and sys.byteorder == "little", "short or wrong image"
    )
    require(warm[6::8] == cold[6::8] and warm[7::8] == cold[7::8], "alpha changed")
    first = None
    changed = 0
    maximum = 0
    peak = None
    pixels = 0
    for i, (v, u) in enumerate(
        zip(struct.iter_unpack("<4H", warm), struct.iter_unpack("<4H", cold), strict=True)
    ):
        require(v[3] == u[3] == 65535, "unexpected alpha")
        pixels += v != u
        for k, (a, b) in enumerate(zip(v[:3], u[:3], strict=True)):
            if a != b:
                point = [i % WIDTH, i // WIDTH, k, a, b, a - b]
                if first is None:
                    first = point
                if abs(a - b) > maximum:
                    peak = point
                maximum = max(maximum, abs(a - b))
                changed += 1
    return {"pixels": pixels, "channels": changed, "max_abs": maximum, "first": first, "peak": peak}


def image_evidence(arm, data):
    require(arm in ("M", "C") and set(data) == set(NAMES), "wrong frame list")
    for key, b in data.items():
        require(len(b) == WIDTH * HEIGHT * 8 and any(b), "missing RGBA16 data " + key)
        require(b[6::8] == b[7::8] == b"\xff" * (WIDTH * HEIGHT), "alpha")
    require(data["initial"] == data["after_invalid"] and data["again"] == data["warm"], "bad repeat")
    require(data["blank_flip"] == data["cold_blank"], "blank mismatch")
    require(
        data["initial"] != data["blank"]
        and data["warm"] != data["blank_flip"]
        and data["cold"] != data["cold_blank"],
        "invisible brush",
    )
    diff = compare(data["warm"], data["cold"])
    require((diff["channels"] > 0) == (arm == "M"), "pixel mismatch")
    return {"diff": diff, "hashes": {key: digest(b) for key, b in data.items()}}


def check_images(arm, root, stdout):
    require(arm in ("M", "C"), "cache arm")
    hits = [0, 1, 0, 1, 0, 0, int(arm == "M"), 1]
    expected = [f"{name} {WIDTH} {HEIGHT} {hit}" for name, hit in zip(NAMES, hits, strict=True)]
    require(stdout.decode().splitlines() == expected, "missing or unexpected draw")
    require((root / "grid.f32").read_bytes() == GRID, "stale grid")

    def get(key):
        return json.loads((root / key).read_bytes())

    devices = []
    for source in ("warm", "cold"):
        device = get(source + "_device.json")["backend"]
        require(
            device["working_precision"] == "float32"
            and device["render_core"] == "native-vulkan"
            and device["gpu_available"] is True
            and device["vulkan_api_version"] == "1.2",
            "wrong device",
        )
        devices.append(device["gpu"])
        memory = get(source + "_end.json")
        require(
            memory["pool"]["pending_bytes"] == 0 and memory["pool"]["pending_buffers"] == 0, "pending work"
        )
        require(memory["persistent"]["sessions"] == [], "session not released")
        p = memory["pressure"]
        require(not p["critical_pending"] and not p["critical_events"] and not p["warn_events"], "pressure")
    require(devices[0] == devices[1] and bool(devices[0]), "device drift")
    report = image_evidence(arm, {k: (root / (k + ".u16")).read_bytes() for k in NAMES})
    return dict(report, device=devices[0], hits=hits, grid=digest(GRID))


def paired(m, c):
    for key in ("grid", "device"):
        require(m[key] == c[key], "paired identity drift")
    for frame in NAMES[:-2]:
        require(m["hashes"][frame] == c["hashes"][frame], "changed control")
    require(m["diff"]["channels"] > 0 and c["diff"]["channels"] == 0, "missing contrast")
