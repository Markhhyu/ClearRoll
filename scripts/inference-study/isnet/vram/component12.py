"""Matched B2/B3 fusion, stripped 37 x 341, B=167 case. Reuse DIR-10 launch protections."""
import struct
from math import isfinite
from unittest.mock import patch

import component10 as old
import iir12
from ladder import check, number
import replay10


P = old.WIDTH * old.HEIGHT * 12
B = 167
MODES = ("stream", "fused", "fused", "stream")


def compare(expected, actual, mode, strip):
    # Compare the single final plane against the immutable DIR-10 reference
    # without uploading auxiliary states or copying them back on either side.
    head = old.layout("stream", strip)[0]
    check(mode in MODES and strip == B and expected.startswith(head), "header")
    cpu = expected[len(head):len(head)+P]
    check(len(cpu) == len(actual) == P, "size")
    check(all(isfinite(x) for buf in (cpu, actual)
              for x, in struct.iter_unpack("<f", buf)), "nonfinite")
    if cpu != actual:
        return dict(field="output", mismatchedWords=sum(
            a != b for a,b in zip(struct.iter_unpack("<I", cpu), struct.iter_unpack("<I", actual))))


def run_one(*args):
    import capture_vk10 as capture
    previous = capture.compare_stats

    def reduced(raw, mode, strip):
        check(strip == B and raw["input_format"] == "IIR10IN1", "input")
        iir12.validate_measured_stats(raw, mode)
        return dict(previous(raw, mode, strip),
                    schedule=[raw[k] for k in ("commands", "barriers", "submissions")])

    with patch.object(capture, "compare_stats", reduced), patch.object(old, "compare", compare):
        return capture.run_one(*args)


def validate(row, mode, strip):
    base = dict(row)
    schedule = base.pop("schedule")
    check(strip == B and type(strip) is int, "strip")
    old.validate(base, mode, strip)
    commands = 12 if mode == "fused" else 15
    for actual, expected in zip(schedule, (commands, commands+3, 1), strict=True):
        number(actual, expected, expected, True)
    expected = iir12.allocations(mode)["entries"]
    for (size, _, local), item in zip(row["allocations"], expected, strict=True):
        check(size == item["requested_bytes"] and (local or item["kind"] == "staging"),
              "allocation layout")


def replay(g):
    check(g["batch"] in ("fusion-1", "fusion-2"), "identity")
    early = replay10.screen(g, "edge12", 2008)
    if early is not None:
        return early
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense","points",
                     "entries","elapsed","exact"} and g["state"] == "passed" and g["exact"] is True,
          "shape")
    for count in (g["hosts"], g["done"], len(g["entries"])):
        number(count, 4, 4, True)
    total = 0
    for rec, mode in zip(g["entries"], MODES, strict=True):
        validate(rec, mode, B)
        total += rec["sample"]["elapsedSec"] + rec["checks"][-1][0]/1000
    number(g["elapsed"], total-.004, 900)
    check(g["elapsed"] < 900, "time")
    return dict(accepted=4, exact=True, physicalBenefitProven=False)
