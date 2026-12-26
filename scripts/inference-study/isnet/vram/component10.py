"""Wire format and acceptance for the bounded, isolated IIR middle component."""
from itertools import chain
from math import ceil, isfinite
import struct

import ladder as L
from ladder import check, number

WIDTH, HEIGHT = 37, 341
STRIPS = (167, 64)
MODES = ("full", "stream", "stream", "full")


def payload(values):
    flat = list(values)
    check(all(isfinite(x) for x in flat), "nonfinite")
    return struct.pack(f"<{len(flat)}f", *flat)


def encode(case):
    w, h, b = (case[k] for k in ("width", "height", "strip_rows"))
    check((w, h) == (WIDTH, HEIGHT) and b in STRIPS and case["fused_fma"] is True
          and all(case["active_effective"]), "scope")
    blob = (struct.pack("<8s5I", b"IIR10IN1", 1, w, h, b, 15) +
            payload(case["weight"]) + payload(chain.from_iterable(case["coefficients"])) +
            payload(case["frames"]["input"]) + payload(case["frames"]["old_acc"]))
    check(len(blob) == 136 + 24*w*h, "size")
    return blob


def verify_input(blob, b):
    """Check the actual wire words against the preregistered seed and parameters."""
    import iir10
    check(b in STRIPS, "shape")
    check(blob[:28] == struct.pack("<8s5I", b"IIR10IN1", 1, WIDTH, HEIGHT, b, 15), "header")
    check(blob[28:40] == payload([.25,.5,.75]), "weights")
    coeff = iir10.effective_coefficients((3.2,6.,10.), (True,)*3)
    check(blob[40:136] == payload(chain.from_iterable(coeff["coefficients"])), "coefficients")
    expected = b"".join(payload(iir10._make_pattern(WIDTH*HEIGHT*3, "mixed", 2026, i))
                        for i in (0, 1))
    check(blob[136:] == expected, "seed")


def layout(mode, b):
    check(b in STRIPS and mode in MODES, "shape")
    s, lines, n, strips = mode == "stream", WIDTH*3, WIDTH*HEIGHT*3, ceil(HEIGHT/b)
    dims = (strips-1, lines, strips-1, 0, 0, 0) if s else (0, 0, 0, n, n, n)
    names = (("checkpoints", "bottom_forward", "backward_carry_states") if s else
             ("horizontal_plane", "vertical_forward_plane", "vertical_backward_plane"))
    return struct.pack("<8s16I", b"IIR10OU1", 1, s, WIDTH, HEIGHT, b, strips,
                       lines, 15, n, 6*lines, *dims), ("output", *names)


def reference(case, mode):
    prefix, keys = layout(mode, case["strip_rows"])
    out = bytearray(prefix)
    for k in keys:
        data = case["expected"][k]
        out.extend(payload(chain.from_iterable(data) if k in
                           ("checkpoints","backward_carry_states") else data))
    return bytes(out)


def compare(expected, actual, mode, b):
    head, keys = layout(mode, b)
    check(expected.startswith(head) and actual.startswith(head), "header")
    pos = len(head)
    for k in keys:
        length = WIDTH*HEIGHT*3
        if k == "bottom_forward":
            length = WIDTH*3
        if k in ("checkpoints","backward_carry_states"):
            length = (ceil(HEIGHT/b)-1)*WIDTH*18
        end = pos+4*length
        check(end <= len(actual) and end <= len(expected), "short")
        a = struct.unpack_from(f"<{length}f", expected, pos)
        z = struct.unpack_from(f"<{length}f", actual, pos)
        check(all(map(isfinite, chain(a,z))), "nonfinite")
        if expected[pos:end] != actual[pos:end]:
            return dict(field=k, maximum=max(abs(x-y) for x,y in zip(a,z)),
                        mismatchedWords=sum(x!=y for x,y in zip(
                            struct.iter_unpack("<I", expected[pos:end]),
                            struct.iter_unpack("<I", actual[pos:end]))))
        pos = end
    check(len(actual) == len(expected) == pos, "trailing")
    return None


def costs(b):
    n = ceil(HEIGHT/b)
    p, r = WIDTH*HEIGHT*12, WIDTH*12
    return dict(planes=p, strips=n, tail=HEIGHT-(n-1)*b,
                scratch=b*r+n*r*6+r, extraStateTraffic=5*(n-1)*6*r+2*r,
                fullLogic=9*p, streamLogic=14*p, streamDispatches=5*n)


def validate(row, mode, b):
    check(set(row) == {"local", "total", "heaps", "allocations", "submitMs", "wallMs",
                       "mode", "rows", "checks", "first", "sample", "coverage", "windows"}
          and row["mode"] == mode and row["rows"] == b, "arm")
    L.prechecks(row["checks"], 4096)
    sample = row["sample"]
    check(set(sample) == {"preflightFree", "free", "peak", "adapters", "shared", "working",
                          "samples", "gapMs", "elapsedSec", "extCpuBusyPct", "acPower"}, "sample")
    levels = [p[1] for p in row["checks"]]
    number(sample["preflightFree"], 4096, levels[-1], True)
    levels.append(sample["preflightFree"])
    check(max(levels)-min(levels) <= 256 and sample["acPower"] is True, "admission")
    number(sample["free"], 1536, levels[-1], True)
    number(sample["samples"], 30, 3000, True)
    number(sample["adapters"], 1, 1, True)
    number(sample["gapMs"], .001, 1000)
    number(sample["extCpuBusyPct"], 0, 40)
    check(sample["extCpuBusyPct"] < 40, "load")
    number(sample["elapsedSec"], 7.45, 100)
    for k in ("peak", "working"):
        number(sample[k], .000001, 6144)
    number(sample["shared"], 0, 2048)
    number(row["first"], .001, 1000)
    ticks, calls = row["coverage"]
    number(ticks, sample["samples"], 3000, True)
    number(calls, ticks+2, 2*ticks+1, True)
    check(len(row["windows"]) == 2, "windows")
    for n, span in row["windows"]:
        number(n, 5, sample["samples"], True)
        number(span, 550, 1000)
        check(span <= (n-1)*sample["gapMs"]+.00001, "window span")
    check(sum(n for n,_ in row["windows"]) <= sample["samples"], "samples")
    number(row["wallMs"], .000001, 1000*sample["elapsedSec"])
    number(row["submitMs"], .000001, row["wallMs"])
    number(row["total"], 1, 256 << 20, True)
    number(row["local"], 1, row["total"], True)
    check(row["heaps"] and row["allocations"], "allocations")
    for usage in row["heaps"]:
        if usage is not None:
            number(usage, 0, 1 << 40, True)
    for request, count, local in row["allocations"]:
        number(request, 1, row["total"], True)
        number(count, request, row["total"], True)
        check(type(local) is bool, "local")
    check(sum(a for _,a,_ in row["allocations"]) == row["total"] and
          sum(a for _,a,k in row["allocations"] if k) == row["local"], "memory")
    check(abs(sample["peak"] - (levels[-1]-sample["free"])) <= 512 and
          row["local"]/(1<<20) <= sample["peak"] + 512, "pid-counter")


def replay(g):
    import replay10
    check(g["batch"] in ("vkSmall-1","vkSmall-2"), "scope")
    early = replay10.screen(g, "edge12", 2008)
    if early is not None:
        return early
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense","points",
                     "entries","elapsed","exact"} and g["state"] == "passed" and g["exact"] is True,
          "shape")
    for count in (g["hosts"],g["done"],len(g["entries"])):
        number(count, 8, 8, True)
    total = 0
    for i, rec in enumerate(g["entries"]):
        validate(rec, MODES[i%4], STRIPS[i//4])
        total += rec["sample"]["elapsedSec"] + rec["checks"][-1][0]/1000
    number(g["elapsed"], total-.008, 900)
    check(g["elapsed"] < 900, "time")
    return dict(accepted=8, exact=True)
