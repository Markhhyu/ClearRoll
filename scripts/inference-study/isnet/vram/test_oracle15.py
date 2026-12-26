"""Independent DIR-15 preregistration against cc83e07. Offline only.

Early/late original-host 24 MP sync A/A are separate eight-process batches.
Each uses a single open, inference and export per process. No cache, fallback,
restarts or changed output. Never fill a failed batch from another run.
Keep 79 ms as a diagnostic for new cycles only, including early wakes in the
evidence. Never reinterpret the stopped DIR-14 observation. The 5/25 ms clock
test remains separate from natural variation. Lock calibration before holdout.
Use fixed pseudo-labels ABBABAAB only for analysis. Keep the first pair.
Freeze the maximum absolute prepare pair difference, the absolute difference
of group maxima and the absolute difference in counts of warned processes.
Do not raise any bound after the second batch, or infer equivalence from it.

ABRRBA uses six fresh hosts. A auto-releases after each Run. Only B and R
keep the session for the second fresh image. R unloads before Vulkan and B
after. Verify the third fresh inference after unload and final cleanup.
An explicit unload simulates a policy, not OS pressure. Report observations
separately from the no-Run API study. Count no cached result as inference.

GPU tiers: 512, 1024, 2048 in order. Require complete forward and reverse
runs in distinct processes, all finite binary32 words equal to the locked
full CPU output. The owner checks inputs, SPIR-V and source identity, adapter
limits, DIR-10 admission, handshake, clocks through exit and batch receipts.
No promotion on error, partial data, missing review or unconfirmed cleanup.
Warn above 250 ms. Stop above 1000 ms. No production or speed conclusions.
"""
from copy import deepcopy
from fractions import Fraction
import math
from statistics import median
import struct
import unittest

from test_dir09_oracle import check, flags, number
from test_oracle13 import segment_ms


SIDES = (512, 1024, 2048)
ROLES = ("S128", "P128", "H128", "P167", "H96", "P96")
ORDER = ROLES + ROLES[::-1]
LABELS = "ABBABAAB"
HOSTS = "ABRRBA"
LOADED = dict(A="000000000", B="011111010", R="011100010")
PROOFS = ("sameDeploy", "sameRecipe", "freshProcess", "distinctInputs", "sameOutputs",
          "noFallback", "noCache", "syncVulkan", "noIdleEviction", "residencyWindows",
          "drained", "clean")


def calibration(prepare_ms, gaps_ms):
    """Eight original rows in acquisition order. Threshold units: 0.1 ms, count."""
    check(len(prepare_ms) == len(gaps_ms) == 8, "incomplete batch")
    ticks = []
    for v in prepare_ms:
        tick = Fraction(str(number(v, 0, 240000)))*10
        check(tick.denominator == 1, "prepare precision")
        ticks.append(int(tick))
    warnings = [number(x, .000001, 1000) > 250 for x in gaps_ms]
    pairs = tuple(ticks[i+1]-ticks[i] for i in (0, 2, 4, 6))
    by_arm = {arm: [i for i, label in enumerate(LABELS) if label == arm] for arm in "AB"}
    maxima = tuple(max(ticks[i] for i in ix) for ix in by_arm.values())
    warned = tuple(sum(warnings[i] for i in ix) for ix in by_arm.values())
    limits = (max(map(abs, pairs)), abs(maxima[1]-maxima[0]), abs(warned[1]-warned[0]))
    return dict(ticks=tuple(ticks), center=median(ticks), peak=max(ticks),
                pairs=pairs, ab=(pairs[0], pairs[3]), ba=(pairs[1], pairs[2]),
                maxima=maxima, warned=warned, limits=limits,
                within_fixed=limits[0] <= 50 and limits[1] <= 250 and limits[2] == 0)


def holdout(early, late):
    """Inputs are two (prepare_ms, gaps_ms) tuples from independently sealed batches."""
    a, b = calibration(*early), calibration(*late)
    tests = tuple(y <= x for x, y in zip(a["limits"], b["limits"], strict=True))
    return dict(checks=tests, reproduced=all(tests), center_shift=b["center"]-a["center"],
                shifts=tuple(y-x for x, y in zip(a["ticks"], b["ticks"], strict=True)))


def lifecycle(rows):
    """Normalized independent checks after verifying RPC logs and all gates.

    loaded positions are before/after #1, before/after #2, before/after render
    (preview and export), before/after #3, after cleanup. Read the actual task,
    not the DLL-loaded flag. unloads counts refer to the arm's scheduled release
    and final cleanup. Explicit unload RPC time is outside the segmenter log.
    """
    totals = []
    for arm, row in zip(HOSTS, rows, strict=True):
        check(row["role"] == arm and row["keep"] is (arm != "A"), "host order")
        flags(row, PROOFS)
        expected = [x == "1" for x in LOADED[arm]]
        check(len(row["loaded"]) == 9 and all(a is b for a, b in
              zip(row["loaded"], expected, strict=True)), "loaded state")
        check(row["when"] == ("before" if arm == "R" else "after"), "release placement")
        count = int(arm != "A")
        for x in row["unloads"]:
            number(x, count, count, True)
        check(len(row["unloads"]) == 2, "release count")
        number(row["freshDml"], 3, 3, True)
        check(len(row["stagesMs"]) == len(row["maskMs"]) == 3, "Run count")
        for ai, rpc in zip(row["stagesMs"], row["maskMs"], strict=True):
            segment_ms(ai, rpc)
            check(ai[1] > 0, "missing execution")
        other = row["otherMs"]
        for key in ("preview", "export", "unload", "cleanup"):
            number(other[key], .000001, 240000)
        elapsed = number(row["elapsedSec"], .000001, 240)
        check(sum(row["maskMs"])+sum(other[k] for k in
              ("preview", "export", "unload", "cleanup")) <= 1000*elapsed+1, "drain clock")
        totals.append(elapsed)
    return tuple(totals)


class Calibration15(unittest.TestCase):
    def test_limits(self):
        early = ([100, 95, 101, 102, 103, 104, 102, 104.9], [250]*8)
        a = calibration(*early)
        self.assertEqual(a["limits"], (50, 9, 0))
        self.assertEqual(a["pairs"], (-50, 10, 10, 29))
        self.assertTrue(a["within_fixed"])
        shifted = ([200, 195, 201, 202, 203, 204, 202, 204.9], [250]*8)
        b = holdout(early, shifted)
        self.assertTrue(b["reproduced"])
        self.assertEqual(b["shifts"], (1000,)*8)
        self.assertEqual(b["center_shift"], 1000)
        for index, value, checks in ((1, 94.9, (False, True, True)),
                                     (7, 105, (True, False, True))):
            later = list(early[0])
            later[index] = value
            self.assertEqual(holdout(early, (later, early[1]))["checks"], checks)
        late = (early[0], [250]*7+[250.1])
        self.assertEqual(holdout(early, late)["checks"], (True, True, False))
        self.assertFalse(calibration(*late)["within_fixed"])
        for bad in (True, math.nan, -1, 1.001):
            self.assertRaises(ValueError, calibration, [bad]+[10]*7, [250]*8)
        self.assertRaises(ValueError, calibration, [10]*7, [250]*7)
        self.assertRaises(ValueError, calibration, [10]*8, [250]*7+[1000.001])

    def test_host_schedule(self):
        rows = []
        for arm in HOSTS:
            rows.append(dict(role=arm, keep=arm != "A", loaded=[x == "1" for x in LOADED[arm]],
                             when="before" if arm == "R" else "after",
                             unloads=[int(arm != "A")]*2, freshDml=3,
                             stagesMs=[[1000, 50, 1], [1, 50, 1], [800, 50, 1]],
                             maskMs=[1100, 100, 900], elapsedSec=10,
                             otherMs=dict(preview=20, export=800, unload=15, cleanup=15),
                             **dict.fromkeys(PROOFS, True)))
        self.assertEqual(lifecycle(rows), (10,)*6)
        for i, change in ((0, dict(keep=True)), (1, dict(loaded=rows[2]["loaded"])),
                          (2, dict(when="after")), (3, dict(unloads=[1, 0])),
                          (4, dict(freshDml=2)), (5, dict(noFallback=False)),
                          (5, dict(noCache=False)), (2, dict(sameOutputs=1)),
                          (3, dict(maskMs=[1100, 100, 300])), (4, dict(elapsedSec=2))):
            bad = deepcopy(rows)
            bad[i].update(change)
            self.assertRaises(ValueError, lifecycle, bad)
        self.assertRaises(ValueError, lifecycle, rows[:-1])


def shape(side, role):
    """N includes the final strip even when it has exactly B rows."""
    check(type(side) is int and side in SIDES and role in ROLES, "tier or arm")
    b = int(role[1:])
    n = (side+b-1)//b
    lines = 3*side
    row = lines*4
    plane_bytes = row*side
    commands = n*(5 if role[0] == "S" else 4)
    requested = dict(coeffs=96, input_frame=plane_bytes, old_acc_inplace=plane_bytes,
                     strip_buffer=b*row, forward_checkpoints=(n-1)*6*row,
                     bottom_forward=row, backward_carry_slot=6*row,
                     staging_upload=96+2*plane_bytes, staging_readback=plane_bytes)
    return dict(width=side, height=side, lines=lines, strip_rows=b, strip_count=n,
                mode="stream" if role[0] == "S" else "fused", tail=side-b*(n-1),
                commands=commands, barriers=commands+3, submissions=1,
                output_count=side*lines, output_bytes=plane_bytes, requested=requested,
                shared_bytes=256*b if role[0] == "H" else 0)


def wire(source167, actual, side, role):
    """Source is a separately locked IIR10IN1 mixed seed 2026 input.

    Compare coefficient lows, all input and accumulator bytes. Avoid another
    full copy of the 2048 wire while checking the single mutable uint32.
    """
    geometry = shape(side, role)
    check(type(source167) is type(actual) is bytes and
          len(source167) == len(actual) == 136+2*geometry["output_bytes"], "wire length")
    check(struct.unpack_from("<8s5I3f", source167) ==
          (b"IIR10IN1", 1, side, side, 167, 15, .25, .5, .75), "input reference")
    check(struct.unpack_from("<I", actual, 20)[0] == geometry["strip_rows"] and
          actual[:20] == source167[:20] and
          memoryview(actual)[24:] == memoryview(source167)[24:], "changed input")


def plane(expected, actual, side):
    """Full output only. Strict equality includes subnormals and signed zero."""
    check(type(side) is int and side in SIDES, "side")
    check(type(expected) is type(actual) is bytes and len(expected) == 12*side*side
          and expected == actual, "word mismatch")
    check(all(math.isfinite(v) for v, in struct.iter_unpack("<f", actual)), "nonfinite")


def stats(raw, side, role, wall_ms, elapsed_sec):
    """Check the raw host counters against independent sizes and clocks."""
    g = shape(side, role)
    requested = g.pop("requested")
    g.pop("tail")
    g.pop("shared_bytes")
    g.update(result="ok", active_mask=7, fused_fma=True, input_format="IIR10IN1",
             output_format="raw_f32_le", allocation_count=9, verification_surface="none",
             heap_usage_is_peak=False, vendor_id=0x10de)
    for k, expected in g.items():
        check(type(raw.get(k)) is type(expected) and raw[k] == expected, k)
    total = local = 0
    for (purpose, size), a in zip(requested.items(), raw["allocs"], strict=True):
        check(a["purpose"] == purpose and type(a["device_local"]) is bool
              and (a["device_local"] or purpose.startswith("staging_")), "buffer")
        number(a["requested_bytes"], size, size, True)
        count = number(a["allocation_bytes"], size, 256 << 20, True)
        total += count
        if a["device_local"]:
            local += count
        for k in ("active_bytes_after", "peak_bytes_after"):
            number(a[k], total, total, True)
        for k in ("active_local_after", "peak_local_after"):
            number(a[k], local, local, True)
    number(total, 1, 256 << 20, True)
    number(raw["device_memory_peak_bytes"], total, total, True)
    number(raw["device_local_peak_bytes"], local, local, True)
    number(elapsed_sec, 7.45, 100)
    number(wall_ms, .000001, 1000*elapsed_sec)
    submit = number(raw["timing"]["elapsed_ms"], .000001, wall_ms)
    check(raw["timing"]["boundary"] == (
        "host steady_clock from immediately before vkQueueSubmit to immediately "
        "after vkWaitForFences; includes GPU upload copies, all compute "
        "dispatches and final-output result copy; DIR10_READY/G and "
        "DIR10_DRAINED/X handshake waits, CPU map, finite validation, file "
        "writes and vkQueueWaitIdle drain are outside the timer"), "clock scope")
    return submit, wall_ms, elapsed_sec


class Tier15(unittest.TestCase):
    def test_tail_and_capacity(self):
        for side, tails, counts in ((512, (128, 11, 32), (4, 4, 6)),
                                    (1024, (128, 22, 64), (8, 7, 11)),
                                    (2048, (128, 44, 32), (16, 13, 22))):
            for role, j in zip(ROLES, (0, 0, 0, 1, 2, 2), strict=True):
                rec = shape(side, role)
                self.assertEqual((rec["tail"], rec["strip_count"]), (tails[j], counts[j]))
                self.assertLess(sum(rec["requested"].values()), 256 << 20)
                self.assertEqual(rec["commands"], counts[j]*(5 if role == "S128" else 4))
                self.assertEqual(rec["barriers"], rec["commands"]+3)
            self.assertEqual(shape(side, "H128")["shared_bytes"], 32768)
            self.assertEqual(shape(side, "H96")["shared_bytes"], 24576)
            self.assertEqual(shape(side, "P96")["shared_bytes"], 0)
        self.assertEqual(sum(shape(2048, "P167")["requested"].values()), 257704128)
        for side, role in ((511, "P96"), (2049, "P167"), (512, "H167"), (512., "S128")):
            self.assertRaises(ValueError, shape, side, role)

    def test_full_plane_and_wire(self):
        size = 512*512*12
        zero = bytes(size)
        plane(zero, zero, 512)
        for y in (0, 95, 96, 127, 128, 166, 167, 501, 511):
            p = y*512*12
            bad = zero[:p] + b"\x01" + zero[p+1:]
            self.assertRaises(ValueError, plane, zero, bad, 512)
        self.assertRaises(ValueError, plane, zero, zero[:-1] + b"\x80", 512)
        self.assertRaises(ValueError, plane, zero, zero, 1024)
        inf = struct.pack("<f", math.inf) + zero[4:]
        self.assertRaises(ValueError, plane, inf, inf, 512)
        header = struct.pack("<8s5I3f", b"IIR10IN1", 1, 512, 512, 167, 15, .25, .5, .75)
        source = header + bytes(96+2*size)
        actual = source[:20] + struct.pack("<I", 96) + source[24:]
        wire(source, actual, 512, "P96")
        self.assertRaises(ValueError, wire, source, actual, 512, "P128")
        for p in (24, 44, 136, 136+size):
            bad = actual[:p] + b"\x01" + actual[p+1:]
            self.assertRaises(ValueError, wire, source, bad, 512, "H96")
