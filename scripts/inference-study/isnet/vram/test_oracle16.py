"""DIR-16 independent preregistration against 9facbd7. Pure in-memory checks.

Use the four sizes in order, including the final odd size. At each size run
the six arms forward then backward in 12 fresh processes. Retain the first
pair. No pooling or promotion after a partial tier, bit mismatch, nonfinite
result, missing release, warning pending review or other unreviewed fault.
The owner verifies immutable deployment, mixed seed 2026, CPU and SPIR-V
artifacts, ownership, admission, telemetry and cleanup independently of the
calculations below. A fence is a host observation, not a shader timestamp.
"""
from copy import deepcopy
from collections import Counter
import math
import struct
import unittest

from test_dir09_oracle import check, number
import test_oracle15 as previous


SIDES = (512, 1024, 2048, 1031)
ROLES = ("S128", "P128", "H128", "P167", "H96", "P96")
ORDER = ROLES + ROLES[::-1]
BOUNDARY = (
    "host steady_clock from immediately before vkQueueSubmit to immediately "
    "after vkWaitForFences; includes GPU upload copies, all compute "
    "dispatches and final-output result copy; DIR10_READY/G and "
    "DIR10_DRAINED/X handshake waits, CPU map, finite validation, file "
    "writes and vkQueueWaitIdle drain are outside the timer")


def shape(side, role):
    check(type(side) is int and side in SIDES and role in ROLES, "tier or arm")
    b = int(role[1:])
    n, tail = divmod(side-1, b)
    row = side*12
    size = row*side
    aligned = (size+15) & ~15
    commands = (5 if role == "S128" else 4)*(n+1)
    buffers = dict(coeffs=96, input_frame=size, old_acc_inplace=size, strip_buffer=b*row,
                   forward_checkpoints=n*6*row, bottom_forward=row,
                   backward_carry_slot=6*row, staging_upload=96+2*aligned,
                   staging_readback=aligned)
    return dict(width=side, height=side, lines=3*side, strip_rows=b, strip_count=n+1,
                mode="stream" if role == "S128" else "fused", tail=tail+1,
                commands=commands, barriers=commands+3, submissions=1,
                output_count=3*side*side, output_bytes=size, requested=buffers,
                shared_bytes=256*b if role.startswith("H") else 0)


def dispatches(side, role):
    """Return direction, first row, row count, pass, groups and idle threads."""
    spec = shape(side, role)
    b = spec["strip_rows"]
    strips = list(range(0, side, b))
    schedule = []
    for direction, starts, stages in (
            (1, strips, ("horizontal", "checkpoint")),
            (-1, reversed(strips), ("horizontal", "forward", "backward")
             if role == "S128" else ("horizontal", "fused"))):
        for first in starts:
            rows = min(side-first, b)
            for stage in stages:
                lanes = 3*(rows if stage == "horizontal" else side)
                groups = (lanes+63)//64
                schedule.append((direction, first, rows, stage, groups, groups*64-lanes))
    return schedule


def wire(source167, actual, side, role):
    """Compare against the independently locked full input without staging padding."""
    g = shape(side, role)
    check(type(actual) is type(source167) is bytes and
          len(actual) == len(source167) == 136+2*g["output_bytes"], "wire size")
    check(struct.unpack_from("<8s5I3f", source167) ==
          (b"IIR10IN1", 1, side, side, 167, 15, .25, .5, .75), "reference")
    check(actual[:20] == source167[:20] and
          struct.unpack_from("<I", actual, 20)[0] == g["strip_rows"] and
          memoryview(actual)[24:] == memoryview(source167)[24:], "input")


def plane(expected, actual, side):
    size = shape(side, "S128")["output_bytes"]
    check(type(expected) is type(actual) is bytes and len(expected) == size and
          expected == actual, "word mismatch")
    check(all(math.isfinite(x) for x, in struct.iter_unpack("<f", actual)), "nonfinite")


def stats(raw, side, role, wall_ms, elapsed_sec):
    """Frozen counter and timing contract, including 16-byte staging alignment."""
    if side in previous.SIDES:
        return previous.stats(raw, side, role, wall_ms, elapsed_sec)
    g = shape(side, role)
    requested = g.pop("requested")
    g.pop("tail")
    g.pop("shared_bytes")
    g.update(result="ok", active_mask=7, fused_fma=True, input_format="IIR10IN1",
             output_format="raw_f32_le", allocation_count=9, verification_surface="none",
             heap_usage_is_peak=False, vendor_id=0x10de)
    for key, value in g.items():
        check(type(raw.get(key)) is type(value) and raw[key] == value, key)
    total = local = 0
    for (key, size), allocation in zip(requested.items(), raw["allocs"], strict=True):
        check(allocation["purpose"] == key and type(allocation["device_local"]) is bool
              and (allocation["device_local"] or key.startswith("staging_")), "buffer")
        number(allocation["requested_bytes"], size, size, True)
        count = number(allocation["allocation_bytes"], size, 256 << 20, True)
        total += count
        if allocation["device_local"]:
            local += count
        for prefix in ("active", "peak"):
            number(allocation[prefix+"_bytes_after"], total, total, True)
            number(allocation[prefix+"_local_after"], local, local, True)
    number(total, 1, 256 << 20, True)
    number(raw["device_memory_peak_bytes"], total, total, True)
    number(raw["device_local_peak_bytes"], local, local, True)
    number(elapsed_sec, 7.45, 100)
    number(wall_ms, .000001, 1000*elapsed_sec)
    check(raw["timing"]["boundary"] == BOUNDARY, "boundary")
    return number(raw["timing"]["elapsed_ms"], .000001, wall_ms), wall_ms, elapsed_sec


def association(points):
    """24 B observations, no warmups. Row: card %, verified winner class or None.

    Only uniquely leading, same-adapter engines with at least 15% and a
    confirming counter may vote. A tie, disagreement or weak engine on a
    high-card observation remains in the denominator. This is an association
    check, not workload admission, historical attribution or a causal test.
    """
    check(len(points) == 24, "B coverage")
    votes = Counter()
    high = 0
    for gpu, label in points:
        if number(gpu, 0, 100) >= 15:
            high += 1
            if label is not None:
                check(type(label) is str and label, "label")
                votes[label] += 1
    winner = next((k for k, n in votes.items() if high >= 6 and 2*n > high), None)
    return high, winner


TYPES = ("3d", "compute", "copy", "videodecode", "videoencode", "videoprocessing", "other")


def votes(rows):
    """Recompute votes from the anonymous panel. Warmup is never a vote."""
    check(len(rows) == 48, "diagnostic size")
    points = []
    for index, sample in enumerate(rows):
        block, point = divmod(index, 6)
        role = "ABBABAAB"[block]
        number(sample["block"], block, block, True)
        number(sample["index"], point, point, True)
        check(sample["role"] == role, "diagnostic role")
        card = number(sample["gpu"], 0, 100, True)
        panel = sample["panel"]
        if role == "A":
            check(panel is None, "A panel")
            continue
        kind = panel["kind"]
        check(kind in TYPES and type(panel["unique"]) is bool, "engine")
        usage = number(panel["busy"], 0, 100)
        delta = number(panel["delta"], 0, 100)
        number(panel["largest"], 0, usage)
        number(panel["interval"], .5, 2)
        skew = number(panel["skew"], 0, 2)
        missing = number(panel["unmatched"], 0, 2**32-1, True)
        levels = [number(x, 0, 100) for x in panel["byType"]]
        check(len(levels) == len(TYPES) and max(levels) == usage == levels[TYPES.index(kind)],
              "category maximum")
        check(not panel["unique"] or usage == 0 or levels.count(usage) == 1, "hidden tie")
        eligible = (not missing and panel["unique"] and usage >= 15 and delta >= 15 and
                    abs(usage-delta) <= 2 and skew <= .1)
        points.append((card, kind if eligible else None))
    high, winner = association(points)
    return dict(high=high, winner=winner, votes=dict(Counter(
        label for card, label in points if card >= 15 and label is not None)))


def promotion(done, side):
    """Normalized receipts in tier order. Keep unsuccessful attempts outside done."""
    check(type(side) is int and side in SIDES and len(done) == SIDES.index(side), "tier order")
    for prior, receipt in zip(SIDES[:len(done)], done, strict=True):
        number(receipt["side"], prior, prior, True)
        check(tuple(receipt["roles"]) == ORDER and receipt["reviewed"] is True and
              receipt["clean"] is True and receipt["protected"] is True, "not qualified")
        for words in receipt["matched"]:
            number(words, 3*prior*prior, 3*prior*prior, True)
        check(len(receipt["matched"]) == 12, "readbacks")
        if number(receipt["warnings"], 0, 12, True):
            check(receipt["warningReview"] is True, "warning")


class Independent16(unittest.TestCase):
    def test_votes(self):
        panel = dict(kind="copy", unique=True, busy=15, delta=17, largest=9,
                     interval=1, skew=.1, unmatched=0, byType=[0, 0, 15, 0, 0, 0, 0])
        rows = [dict(block=b, index=i, role=role, gpu=15 if b in (0, 1) else 14,
                     panel=deepcopy(panel) if role == "B" else None)
                for b, role in enumerate("ABBABAAB") for i in range(6)]
        self.assertEqual(votes(rows), dict(high=6, winner="copy", votes={"copy": 6}))
        for field, value in (("delta", 14.999), ("skew", .100001), ("unique", False),
                             ("unmatched", 1)):
            rows[6]["panel"][field] = value
            self.assertEqual(votes(rows)["votes"], {"copy": 5})
            rows[6]["panel"] = deepcopy(panel)
        for i in range(6, 9):
            rows[i]["panel"]["delta"] = 17.001
        self.assertIsNone(votes(rows)["winner"])
        rows[9]["panel"]["byType"][1] = 15
        self.assertRaises(ValueError, votes, rows)
        self.assertRaises(ValueError, votes, rows[:-1])

    def test_population(self):
        def observe(high, voters):
            return association([(15, "compute")]*voters + [(15, None)]*(high-voters)
                               + [(14, "copy")]*(24-high))
        self.assertEqual(observe(5, 5), (5, None))
        self.assertEqual(observe(6, 3), (6, None))
        self.assertEqual(observe(6, 4), (6, "compute"))
        self.assertEqual(association([(30, "copy"), (30, "compute")]*12), (24, None))
        self.assertRaises(ValueError, association, [(100, "copy")]*23)
        self.assertRaises(ValueError, association, [(True, "copy")]*24)

    def test_promotion(self):
        done = []
        for side in SIDES:
            promotion(done, side)
            done.append(dict(side=side, roles=list(ORDER), reviewed=True, clean=True,
                             protected=True, matched=[3*side*side]*12, warnings=0,
                             warningReview=False))
        self.assertRaises(ValueError, promotion, done[:2], 1031)
        for key, value in (("side", 1031), ("matched", [3*2048**2]*11),
                           ("matched", [3*2048**2-1]*12), ("warnings", 1),
                           ("roles", ROLES*2), ("reviewed", 1), ("clean", False),
                           ("protected", False)):
            bad = deepcopy(done[:3])
            bad[-1][key] = value
            self.assertRaises(ValueError, promotion, bad, 1031)
        done[2].update(warnings=1, warningReview=True)
        promotion(done[:3], 1031)

    def test_geometry(self):
        for side in previous.SIDES:
            for role in ROLES:
                self.assertEqual(shape(side, role), previous.shape(side, role))
        for role, strips, tail, idle in zip(
                ROLES, (9, 9, 9, 7, 11, 11), (7, 7, 7, 29, 71, 71),
                (43, 43, 43, 41, 43, 43), strict=True):
            g = shape(1031, role)
            self.assertEqual((g["strip_count"], g["tail"]), (strips, tail))
            self.assertEqual(g["output_bytes"], 12_755_532)
            self.assertEqual(g["requested"]["staging_upload"], 25_511_168)
            self.assertEqual(g["requested"]["staging_readback"], 12_755_536)
            plan = dispatches(1031, role)
            self.assertEqual(len(plan), g["commands"])
            self.assertEqual(g["barriers"], len(plan)+3)
            self.assertEqual(plan[2*strips-2][-1], idle)
            self.assertEqual(plan[2*strips-2][1:3], (1031-tail, tail))
            self.assertEqual(plan[2*strips][1:3], (1031-tail, tail))
            self.assertTrue(all(op[-2:] == (49, 43) for op in plan if op[3] != "horizontal"))
        for bad in (1030, 1025, 1031., 2049, True):
            self.assertRaises(ValueError, shape, bad, "H96")

    def test_odd_wire_and_mask(self):
        head = struct.pack("<8s5I3f", b"IIR10IN1", 1, 1031, 1031, 167, 15, .25, .5, .75)
        n = 12_755_532
        source = head + bytes(96+2*n)
        actual = source[:20] + struct.pack("<I", 128) + source[24:]
        wire(source, actual, 1031, "H128")
        for offset in (24, 44, 136, 136+n, len(actual)-1):
            bad = actual[:offset] + b"\x01" + actual[offset+1:]
            self.assertRaises(ValueError, wire, source, bad, 1031, "H128")
        del source, actual, bad
        expected = bytes(n)
        plane(expected, expected, 1031)
        for i in (0, 96*3093, 128*3093-1, 167*3093, 1024*3093, n//4-1):
            bad = expected[:4*i] + b"\x01" + expected[4*i+1:]
            self.assertRaises(ValueError, plane, expected, bad, 1031)
        bad = expected[:-4] + struct.pack("<f", math.inf)
        self.assertRaises(ValueError, plane, bad, bad, 1031)
        self.assertRaises(ValueError, plane, expected, expected+b"\0"*4, 1031)
