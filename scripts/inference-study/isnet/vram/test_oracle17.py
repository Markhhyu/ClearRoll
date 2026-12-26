"""DIR-17 independent preregistration on dd3fbab. In-memory synthetic tests only.

No artifact lookup, process launch, or experiment authorization. The owner checks
the double lock, unbroken protection and sampling, adapter and binary identity,
input/output comparison, unique children, bounded release and clean exit. Preserve
every stopped attempt separately. No pooling or imputation, including first pairs.
"""
from copy import deepcopy
from fractions import Fraction
import math
from statistics import median
import struct
import unittest

from test_dir09_oracle import check, flags, number
import test_oracle15 as prior
import test_oracle16 as previous


LABELS = "ABBABAAB"
PHASES = ("prepare", "run", "preview", "export", "total")
PROOFS = ("isnet", "preview", "tiff16", "icc", "orientation", "sameMasks",
          "continuous", "pressureClear")


def _calibration(rows):
    """Eight fresh default synchronous hosts, milliseconds in acquisition order.

    Only the two segmenter log fields have fixed 0.1 ms precision.
    Keep all reported decimals on RPC and exit-inclusive clocks. The old 5/25/0
    check and the calibration-derived bounds are independent descriptive tests.
    """
    check(len(rows) == 8, "incomplete batch")
    samples, warnings = [], []
    for row in rows:
        check(len(row) == 6, "columns")
        values = [Fraction(str(number(x, .000001, 240000))) for x in row[:5]]
        check(all((x*10).denominator == 1 for x in values[:2]), "log precision")
        check(sum(values[:4]) <= values[4]+1, "wall clock")
        samples.append(values)
        warnings.append(number(row[5], .000001, 1000) > 250)
    check(sum(x[-1] for x in samples) < 900000, "batch deadline")
    arms = [[i for i, role in enumerate(LABELS) if role == a] for a in "AB"]
    warned = tuple(sum(warnings[i] for i in positions) for positions in arms)
    result = {}
    for channel, name in enumerate(PHASES):
        values = tuple(x[channel] for x in samples)
        pairs = tuple(values[i]-values[i-1] for i in (1, 3, 5, 7))
        maxima = tuple(max(values[i] for i in positions) for positions in arms)
        limits = max(map(abs, pairs)), abs(maxima[1]-maxima[0]), abs(warned[1]-warned[0])
        result[name] = dict(pairs=tuple(map(float, pairs)),
                            ab=(float(pairs[0]), float(pairs[3])),
                            ba=(float(pairs[1]), float(pairs[2])),
                            maxima=tuple(map(float, maxima)), warned=warned,
                            limits=limits,
                            center=float(median(values)),
                            within_fixed=all(a <= b for a, b in zip(limits, (5, 25, 0))))
    return result


def calibration(rows):
    """Expose serializable bounds while preserving exact comparisons in holdout."""
    result = _calibration(rows)
    for phase in result.values():
        pair, peak, warned = phase["limits"]
        phase["limits"] = (float(pair), float(peak), warned)
    return result


def holdout(early, late):
    """Freeze all early bounds before opening the independent later batch."""
    first, second = _calibration(early), _calibration(late)
    report = {}
    for j, name in enumerate(PHASES):
        checks = tuple(y <= x for x, y in zip(first[name]["limits"], second[name]["limits"]))
        a, b = ([Fraction(str(row[j])) for row in batch] for batch in (early, late))
        report[name] = dict(checks=checks, reproduced=all(checks),
                            shifts=tuple(float(y-x) for x, y in zip(a, b)),
                            center_shift=float(median(b)-median(a)))
    return report


def life(rows):
    """ABRRBA, three different 4000x3000 PNGs per child, three fresh DML Runs.

    Nine task states: before and after each of the first two Runs, before
    preview, after export, before and after Run three, after final unload.
    B releases after the second export, R before preview. A always releases.
    R alone cannot establish any automatic eviction or a pressure response.
    """
    check(len(rows) == 6, "lifecycle batch")
    totals = prior.lifecycle(rows)
    for r in rows:
        flags(r, PROOFS)
        pre = number(r["preflightFree"], 4507, 8192, True)
        low = number(r["free"], 1536, pre, True)
        peak = number(r["peak"], .001, 6144)
        number(r["working"], .001, 6144)
        number(r["shared"], 0, 2048)
        number(r["heap"], .001, peak+512)
        number(r["gapMs"], .001, 1000)
        check(abs(pre-low-peak) <= 512, "counter disagreement")
    check(sum(totals) < 900, "batch deadline")
    return totals


def release_for_budget(pre_mib, post_mib):
    """Synthetic decision only. A protection failure never becomes a fallback."""
    number(pre_mib, 4507, 8192, True)
    number(post_mib, 1536, 8192, True)
    required = 2715+1536+256+512
    return pre_mib < required+1082 or post_mib < required


def idle(row):
    """Check a fresh retained return with different inputs and no intervening RPC.

    Both system pressure and default TTL use the same host log message. Even
    a consistent time window does not identify the cause. The host touches
    last_used during the Run, before the mask RPC returns.
    """
    flags(row, ("continuous", "distinctInputs", "defaultTimeout", "noCache", "noFallback",
                "isnet", "preview", "tiff16", "icc", "orientation", "clean", "drained"))
    for key, value in (("timeoutSec", 90), ("idleRpcs", 0), ("events", 1),
                       ("released", 1), ("freshDml", 2), ("unloadedBeforePreview", 1)):
        number(row[key], value, value, True)
    states = (False, True, False, True, False)
    check(all(x is y for x, y in zip(row["loaded"], states, strict=True)), "return states")
    start = number(row["sinceFirstMaskStartSec"], 90, 240)
    end = number(row["sinceFirstMaskEndSec"], 0, min(start, 130))
    elapsed = number(row["elapsedSec"], start, 240)
    check(start < elapsed and start > end, "time order")
    check(type(row["systemPressureSeen"]) is bool or row["systemPressureSeen"] is None,
          "pressure evidence")
    return dict(eventWindowSec=(end, start), systemPressureSeen=row["systemPressureSeen"])


def controls(rows):
    """Two anonymized life17 control records after independent output comparison."""
    check(len(rows) == 2, "control batch")
    decisions = []
    for arm, row in zip("IQ", rows, strict=True):
        check(row["arm"] == arm, "control order")
        pre, free = row["decision"]
        check(pre == number(row["preflightFree"], 4507, 8192, True), "preflight")
        predicted = release_for_budget(pre, free)
        early = arm == "I" or predicted
        check(row["early"] is early, "budget placement")
        number(row["restored"], 3800, 8192, True)
        state = ("0101" if arm == "I" else "0111")+("000" if early else "110")
        check(all(bit is (expected == "1") for bit, expected in
                  zip(row["states"], state, strict=True)), "return states")
        if arm == "I":
            start, end = row["idle"]
            number(start, 90, 240)
            number(end, .001, 130)
            check(start > end, "idle clock")
        else:
            check("idle" not in row, "unexpected idle")
        number(row["directmlInferences"], 2, 2, True)
        for k in ("exitCode", "cacheHits", "cpuFallbacks", "restarts"):
            number(row[k], 0, 0, True)
        check(len(row["unload"]) == 1 and len(row["windows"]) == 11, "windows")
        count, duration = row["unload"][0]
        number(count, 1, 1, True)
        number(duration, .000001, 240000)
        number(row["gapMs"], .001, 1000)
        number(row["free"], 1536, pre, True)
        number(row["peak"], .001, 6144)
        number(row["working"], .001, 6144)
        number(row["shared"], 0, 2048)
        number(row["heap"], .001, row["peak"]+512)
        check(abs(pre-row["free"]-row["peak"]) <= 512, "counter disagreement")
        check(len(row["rounds"]) == 2, "rounds")
        cost = duration+number(row["viewMs"], .000001, 240000)
        cost += number(row["exportMs"][0], .000001, 240000)
        for trial, ai in zip(row["rounds"], row["stages"], strict=True):
            prior.segment_ms(ai, trial["maskMs"])
            check(ai[1] > 0, "Run")
            cost += trial["maskMs"]+number(trial["openMs"], .000001, 240000)
        elapsed = number(row["elapsedSec"], .001, 240)
        check(cost+16500 <= elapsed*1000+1 and
              (arm != "I" or row["idle"][0] < elapsed), "time")
        decisions.append(early)
    return tuple(decisions)


def high_floor(d24):
    """Pre-screen lower bound, never sufficient for a native or DNG launch.

    Preserve all larger dynamic thresholds. Require a new complete 12/24/target
    PNG ladder, then equal-sized Bayer DNG and independent approval for A.
    No repeated RAW open, substitution, resizing or reuse of stopped batches.
    """
    demand = max(Fraction(2715), Fraction(str(number(d24, 0, 8192))))
    return max(5496, math.ceil(1792 + demand*32741376/24000000))


def pilot_floor(d24, demands):
    """Full ladder in order. RGB32F target plane >256 MiB gives S >=512 MiB."""
    check(len(demands) == 3, "ladder")
    peaks = [Fraction(str(number(x, .001, 8192))) for x in demands]
    return max(high_floor(d24), high_floor(demands[1]),
               math.ceil(max(peaks)+2304))


def screen(points, required):
    """Replay a completed gate-held target window, without reading any evidence."""
    number(required, 5496, 8192, True)
    check(1 <= len(points) <= 125, "window")
    last = longest = streak = 0
    trigger = None
    for i, (ms, free, gpu, temp, ac, disk, clear, cpu, locks) in enumerate(points):
        check(last < 600000 and streak < 3, "extra points")
        number(ms, last+(5000 if i else 0), last+7000, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 1, 84, True)
        number(cpu, 0, 100)
        check(ac is disk is clear is locks is True, "safety")
        streak = streak+1 if free >= required and gpu < 30 and cpu < 40 else 0
        longest = max(longest, streak)
        last = ms
        if trigger is None and gpu >= 15 and free >= 4507 and ms < 600000 and streak < 3:
            trigger = i
    check(streak == 3 or last >= 600000, "partial")
    return dict(state="eligible" if streak == 3 else "unadmitted",
                longest=longest, trigger=trigger)


def burst(result):
    """One bounded three-point window can never qualify for six-vote attribution."""
    rows = result["rows"]
    elapsed = number(result["elapsed"], .001, 4.7)
    check(elapsed < 4.7 and len(rows) == 3, "deadline")
    high = 0
    intervals = 0
    for r in rows:
        number(r["free"], 4507, 8192, True)
        number(r["temp"], 1, 84, True)
        high += number(r["gpu"], 0, 100, True) >= 15
        number(r["mhz"], 1, 10**6, True)
        number(r["mw"], 1, 10**6, True)
        wall = number(r["wall"], 0, 1000*elapsed)
        number(r["cpu"], 0, wall+32)
        p = r["panel"]
        levels = [number(x, 0, 100) for x in p["byType"]]
        check(len(levels) == len(previous.TYPES) and p["kind"] in previous.TYPES, "types")
        top = number(p["busy"], 0, 100)
        check(top == max(levels) == levels[previous.TYPES.index(p["kind"])], "winner")
        check(type(p["unique"]) is bool and
              (not p["unique"] or not top or levels.count(top) == 1), "tie")
        number(p["largest"], 0, top)
        number(p["delta"], 0, 100)
        number(p["unmatched"], 0, 2**32-1, True)
        number(p["skew"], 0, 2)
        intervals += number(p["interval"], .5, 2)
    check(intervals <= elapsed+.000001, "clock")
    return dict(high=high, winner=None)


TIERS = ((1024, 1024), (1023, 1024), (1025, 1024), (1031, 1024),
         (1024, 1023), (1024, 1025), (1024, 1031))
ROLES = ("S128", "H128", "P128", "P167")
ORDER = ROLES + ROLES[::-1]


def shape(width, height, role):
    """Single-axis tiers only. All dimensions are in pixels and buffers in bytes."""
    check(type(width) is type(height) is int and (width, height) in TIERS and
          role in ROLES, "geometry")
    b = int(role[1:])
    n, tail = divmod(height-1, b)
    row = 12*width
    size = row*height
    aligned = (size+15) & ~15
    commands = (5 if role == "S128" else 4)*(n+1)
    buffers = dict(coeffs=96, input_frame=size, old_acc_inplace=size, strip_buffer=b*row,
                   forward_checkpoints=n*6*row, bottom_forward=row,
                   backward_carry_slot=6*row, staging_upload=96+2*aligned,
                   staging_readback=aligned)
    return dict(width=width, height=height, lines=3*width, strip_rows=b, strip_count=n+1,
                mode="stream" if role == "S128" else "fused", tail=tail+1,
                commands=commands, barriers=commands+3, submissions=1,
                output_count=size//4, output_bytes=size, requested=buffers,
                shared_bytes=32768 if role == "H128" else 0)


def wire(source167, actual, width, height, role):
    """Verify against the locked mixed-2026 reference, including old accumulation."""
    g = shape(width, height, role)
    check(type(actual) is type(source167) is bytes and
          len(actual) == len(source167) == 136+2*g["output_bytes"], "wire size")
    check(struct.unpack_from("<8s5I3f", source167) ==
          (b"IIR10IN1", 1, width, height, 167, 15, .25, .5, .75), "reference")
    check(actual[:20] == source167[:20] and
          struct.unpack_from("<I", actual, 20)[0] == g["strip_rows"] and
          memoryview(actual)[24:] == memoryview(source167)[24:], "input")


def plane(expected, actual, width, height, role):
    """Every bit including signed zero, tail, both seam neighbors and endpoints."""
    g = shape(width, height, role)
    check(type(expected) is type(actual) is bytes and len(actual) == g["output_bytes"]
          and expected == actual, "word mismatch")
    check(all(math.isfinite(x) for x, in struct.iter_unpack("<f", actual)), "nonfinite")
    return dict(words=g["output_count"], tail=g["tail"],
                seams=tuple(range(g["strip_rows"], height, g["strip_rows"])))


def stats(raw, width, height, role, wall_ms, elapsed_sec):
    """One process. Report host submit-to-fence, G-to-drain and through-exit."""
    g = shape(width, height, role)
    requested = g.pop("requested")
    g.pop("tail")
    g.pop("shared_bytes")
    g.update(result="ok", active_mask=7, fused_fma=True, input_format="IIR10IN1",
             output_format="raw_f32_le", allocation_count=9, verification_surface="none",
             heap_usage_is_peak=False, vendor_id=0x10de)
    for key, v in g.items():
        check(type(raw.get(key)) is type(v) and raw[key] == v, key)
    total = local = 0
    for (purpose, size), a in zip(requested.items(), raw["allocs"], strict=True):
        check(a["purpose"] == purpose and type(a["device_local"]) is bool
              and (a["device_local"] or purpose.startswith("staging_")), "buffer")
        number(a["requested_bytes"], size, size, True)
        count = number(a["allocation_bytes"], size, 256 << 20, True)
        total += count
        if a["device_local"]:
            local += count
        for prefix in ("active", "peak"):
            number(a[prefix+"_bytes_after"], total, total, True)
            number(a[prefix+"_local_after"], local, local, True)
    number(total, 1, 256 << 20, True)
    number(raw["device_memory_peak_bytes"], total, total, True)
    number(raw["device_local_peak_bytes"], local, local, True)
    number(elapsed_sec, 7.45, 100)
    number(wall_ms, .000001, 1000*elapsed_sec)
    check(raw["timing"]["boundary"] == previous.BOUNDARY, "boundary")
    return number(raw["timing"]["elapsed_ms"], .000001, wall_ms), wall_ms, elapsed_sec


def promotion(done, width, height):
    """All prior tiers independently reviewed; no replacement or partial batch."""
    shape(width, height, ROLES[0])
    priors = TIERS[:TIERS.index((width, height))]
    check(len(done) == len(priors), "order")
    for (w, h), receipt in zip(priors, done, strict=True):
        number(receipt["width"], w, w, True)
        number(receipt["height"], h, h, True)
        check(tuple(receipt["roles"]) == ORDER, "schedule")
        flags(receipt, ("clean", "protected", "reviewed"))
        check(len(receipt["matched"]) == 8, "coverage")
        for words in receipt["matched"]:
            number(words, 3*w*h, 3*w*h, True)
        if number(receipt["warnings"], 0, 8, True):
            flags(receipt, ("warningReview",))


def tile_bytes(width, height, tw, th, strip, target):
    """Offline tile request model only. One carry bank per split direction.

    No claim about actual execution or numerical equivalence across boundaries.
    The comparison uses the worst tile size for every grid position.
    """
    number(width, 1, 4096, True)
    number(height, 1, 4096, True)
    check(width*height <= 4194304, "pixel limit")
    number(tw, 1, width, True)
    number(th, 1, height, True)
    number(strip, 1, min(167, th), True)
    number(target, 1, 1 << 63, True)
    def aligned(n):
        return 16*((n+15)//16)
    carry = aligned(72*height)*(tw < width) + aligned(72*width)*(th < height)
    # Two device planes, two upload planes, one readback. Coefficients twice.
    plane_cost = 5*aligned(12*tw*th)+192
    scratch = aligned(12*tw*strip)+aligned(72*tw*((th-1)//strip))
    scratch += aligned(12*tw)+aligned(72*tw)
    peak = plane_cost+carry+scratch
    check(peak <= min(256 << 20, target), "tile budget")
    count = ((width+tw-1)//tw)*((height+th-1)//th)
    return dict(count=count, carry=carry, requested=peak, all_tiles=peak*count)


class Independent17(unittest.TestCase):
    def test_tile(self):
        result = tile_bytes(4096, 1024, 4096, 128, 128, 64 << 20)
        self.assertEqual(result["count"], 8)
        self.assertEqual(result["carry"], 294912)
        self.assertEqual(result["requested"], 5*6291456+192+6291456+49152+2*294912)
        self.assertRaises(ValueError, tile_bytes, 4096, 1024, 4096, 128, 128,
                          result["requested"]-1)
        self.assertRaises(ValueError, tile_bytes, 4096, 1025, 4096, 128, 128, 64 << 20)
        self.assertRaises(ValueError, tile_bytes, 2048, 2048, 2048, 2048, 168, 64 << 20)

    def test_counters(self):
        case = (1023, 1024, "P167")
        raw = shape(*case)
        req = raw.pop("requested")
        raw.pop("tail")
        raw.pop("shared_bytes")
        raw.update(result="ok", active_mask=7, fused_fma=True, input_format="IIR10IN1",
                   output_format="raw_f32_le", allocation_count=9, verification_surface="none",
                   heap_usage_is_peak=False, vendor_id=0x10de, allocs=[],
                   timing=dict(elapsed_ms=7, boundary=previous.BOUNDARY))
        local = total = 0
        for purpose, size in req.items():
            actual = 256*((size+255)//256)
            total += actual
            is_local = not purpose.startswith("staging_")
            local += actual*is_local
            raw["allocs"].append(dict(purpose=purpose, requested_bytes=size,
                                      device_local=is_local, allocation_bytes=actual,
                                      active_bytes_after=total, peak_bytes_after=total,
                                      active_local_after=local, peak_local_after=local))
        raw.update(device_memory_peak_bytes=total, device_local_peak_bytes=local)
        self.assertEqual(stats(raw, *case, 10, 12), (7, 10, 12))
        for change in (dict(device_local_peak_bytes=total), dict(lines=3072),
                       dict(width=1024, height=1023), dict(barriers=30), dict(submissions=True)):
            self.assertRaises(ValueError, stats, dict(raw, **change), *case, 10, 12)
        self.assertRaises(ValueError, stats, raw, *case, 6, 12)
        raw["allocs"][5]["requested_bytes"] += 12
        self.assertRaises(ValueError, stats, raw, *case, 10, 12)

    def test_budget(self):
        self.assertFalse(release_for_budget(6101, 5019))
        self.assertTrue(release_for_budget(6100, 5019))
        self.assertTrue(release_for_budget(6101, 5018))
        self.assertTrue(release_for_budget(4507, 1536))
        for values in ((4506, 5019), (6101, 1535), (True, 5019), (6101, math.nan)):
            self.assertRaises(ValueError, release_for_budget, *values)

    def test_control_order(self):
        q = dict(arm="Q", preflightFree=6101, decision=[6101, 5019], early=False,
                 restored=5019, states=[x == "1" for x in "0111110"], directmlInferences=2,
                 exitCode=0, cacheHits=0, cpuFallbacks=0, restarts=0, unload=[[1, 80]],
                 windows=[[10, 810]]*11, gapMs=150, free=3900, peak=2201, working=800,
                 shared=50, heap=2100, rounds=[dict(maskMs=300, openMs=40)]*2,
                 stages=[[150, 120, 1], [1, 99, 1]], elapsedSec=24, viewMs=40,
                 exportMs=[400, 200, 120])
        i = dict(q, arm="I", idle=[91, 90.7], elapsedSec=116, early=True,
                 states=[x == "1" for x in "0101000"])
        self.assertEqual(controls([i, q]), (True, False))
        self.assertRaises(ValueError, controls, [q, i])
        for change in (dict(early=True), dict(restored=3799), dict(idle=[91, 90.7]),
                       dict(decision=[6101, 5018]), dict(unload=[[True, 80]]),
                       dict(cacheHits=1), dict(elapsedSec=12), dict(states=i["states"])):
            self.assertRaises(ValueError, controls, [i, dict(q, **change)])
        early = dict(q, early=True, decision=[6101, 5018], restored=3800,
                     states=[x == "1" for x in "0111000"])
        self.assertEqual(controls([i, early]), (True, True))

    def test_idle(self):
        row = dict(continuous=True, distinctInputs=True, defaultTimeout=True, noCache=True,
                   noFallback=True, isnet=True, preview=True, tiff16=True, icc=True,
                   orientation=True, clean=True, drained=True, timeoutSec=90, idleRpcs=0,
                   events=1, released=1, freshDml=2, unloadedBeforePreview=1,
                   loaded=[False, True, False, True, False], sinceFirstMaskStartSec=91,
                   sinceFirstMaskEndSec=89.9, elapsedSec=121, systemPressureSeen=None)
        self.assertIsNone(idle(row)["systemPressureSeen"])
        self.assertTrue(idle(dict(row, systemPressureSeen=True))["systemPressureSeen"])
        for change in (dict(events=0), dict(released=True), dict(timeoutSec=120),
                       dict(idleRpcs=1), dict(defaultTimeout=False), dict(freshDml=1),
                       dict(loaded=[False, True, True, True, False]), dict(elapsedSec=90),
                       dict(sinceFirstMaskStartSec=89.99), dict(sinceFirstMaskEndSec=131)):
            self.assertRaises(ValueError, idle, dict(row, **change))

    def test_target_and_trigger(self):
        rows = [[i*6000, 5496, 15, 84, True, True, True, 39, True] for i in range(101)]
        self.assertEqual(screen(rows[:3], 5496), dict(state="eligible", longest=3, trigger=0))
        self.assertRaises(ValueError, screen, rows[:2], 5496)
        self.assertRaises(ValueError, screen, rows[:4], 5496)
        self.assertEqual(screen(rows, 5497)["state"], "unadmitted")
        rows[0][8] = 1
        self.assertRaises(ValueError, screen, rows, 5497)
        panel = dict(kind="3d", byType=[15]+[0]*6, busy=15, unique=True, largest=9,
                     delta=15, interval=1, skew=.05, unmatched=0)
        r = dict(gpu=20, free=4507, temp=44, mhz=500, mw=20000, wall=6, cpu=3, panel=panel)
        result = dict(elapsed=3.4, rows=[r]*3)
        self.assertEqual(burst(result), dict(high=3, winner=None))
        self.assertRaises(ValueError, burst, dict(result, elapsed=4.7))
        self.assertRaises(ValueError, burst, dict(result, rows=[r]*4))
        panel["byType"][1] = 15
        self.assertRaises(ValueError, burst, result)

    def test_calibration(self):
        first = [(p, 20, 30.001, 120, 15000, 250)
                 for p in (100, 95, 101, 102, 103, 104, 102, 104.9)]
        prep = calibration(first)["prepare"]
        self.assertEqual(prep["limits"], (5, .9, 0))
        self.assertEqual(prep["ab"], (-5, 2.9))
        self.assertEqual(prep["ba"], (1, 1))
        self.assertTrue(prep["within_fixed"])
        later = [(p+100, 22, 30.002, 130, 16000, 250) for p, *_ in first]
        result = holdout(first, later)
        self.assertTrue(all(x["reproduced"] for x in result.values()))
        self.assertEqual(result["prepare"]["center_shift"], 100)
        self.assertEqual(result["preview"]["shifts"], (.001,)*8)
        for j, name in enumerate(PHASES):
            bad = [list(row) for row in first]
            bad[1][j] -= .1 if j < 2 else .001
            self.assertFalse(holdout(first, bad)[name]["checks"][0])
        bad = [list(row) for row in first]
        bad[-1][0] = 105
        self.assertEqual(holdout(first, bad)["prepare"]["checks"], (True, False, True))
        bad[0][5] = 250.001
        self.assertFalse(holdout(first, bad)["total"]["checks"][2])
        self.assertFalse(calibration(bad)["run"]["within_fixed"])
        for j, x in ((0, True), (1, .01), (2, math.nan), (3, 0), (4, 1), (5, 1000.1)):
            bad = [list(row) for row in first]
            bad[7][j] = x
            self.assertRaises(ValueError, calibration, bad)
        self.assertRaises(ValueError, calibration, first[:-1])

    def test_lifecycle(self):
        rows = [dict(role=a, keep=a != "A", loaded=[c == "1" for c in prior.LOADED[a]],
                     when="before" if a == "R" else "after", unloads=[int(a != "A")]*2,
                     freshDml=3, stagesMs=[[100, 50, 1], [1, 50, 1], [100, 50, 1]],
                     maskMs=[160, 60, 160], elapsedSec=30, peak=2600, working=3000,
                     preflightFree=4507, free=1907, heap=2400, shared=50, gapMs=250,
                     otherMs=dict(preview=20, export=805, unload=7, cleanup=8),
                     **dict.fromkeys(prior.PROOFS+PROOFS, True)) for a in "ABRRBA"]
        self.assertEqual(life(rows), (30,)*6)
        for key in prior.PROOFS+PROOFS:
            bad = deepcopy(rows)
            bad[0][key] = 1
            self.assertRaises(ValueError, life, bad)
        for change in (dict(loaded=rows[1]["loaded"]), dict(when="after"), dict(freshDml=2),
                       dict(free=1535), dict(gapMs=1000.1), dict(peak=2087), dict(heap=3113),
                       dict(shared=2049), dict(working=6145), dict(unloads=[1, 0])):
            bad = deepcopy(rows)
            bad[2].update(change)
            self.assertRaises(ValueError, life, bad)
        self.assertRaises(ValueError, life, rows[:5])

    def test_high_block(self):
        self.assertEqual(high_floor(2715), 5496)
        self.assertEqual(high_floor(3000), 5885)
        self.assertEqual(pilot_floor(2715, (1900, 2715, 3400.01)), 5705)
        self.assertRaises(ValueError, pilot_floor, 2715, (1900, 2715))
        for x in (True, math.nan, -1):
            self.assertRaises(ValueError, high_floor, x)

    def test_geometry_and_order(self):
        done = []
        for i, (w, h) in enumerate(TIERS):
            promotion(done, w, h)
            for role in ROLES:
                g = shape(w, h, role)
                if role == "P167":
                    self.assertEqual(g["tail"], h-1002)
                    self.assertEqual(g["commands"], 28)
                else:
                    self.assertEqual(g["tail"], (128, 128, 128, 128, 127, 1, 7)[i])
                self.assertEqual((-g["lines"]) % 64, (0, 3, 61, 43, 0, 0, 0)[i])
                self.assertEqual(g["requested"]["bottom_forward"], 12*w)
                if i == 0:
                    self.assertEqual(g, previous.shape(1024, role))
            done.append(dict(width=w, height=h, roles=ORDER, matched=[w*h*3]*8,
                             reviewed=True, clean=True, protected=True, warnings=0))
        self.assertRaises(ValueError, shape, 1023, 1023, "P128")
        self.assertRaises(ValueError, shape, 1024., 1023, "P167")
        self.assertRaises(ValueError, shape, 1024, 1023, "H96")
        self.assertRaises(ValueError, promotion, done[:2], 1024, 1031)
        for change in (dict(roles=ROLES*2), dict(reviewed=1), dict(protected=False),
                       dict(matched=[1024*1024*3]*7), dict(warnings=1)):
            r = dict(done[0], **change)
            self.assertRaises(ValueError, promotion, [r], 1023, 1024)

    def test_one_row_tail(self):
        w, h = 1024, 1025
        n = 12*w*h
        expected = bytes(n)
        proof = plane(expected, expected, w, h, "H128")
        self.assertEqual(proof["tail"], 1)
        self.assertEqual(proof["seams"], tuple(range(128, 1025, 128)))
        for i in (0, 128*12*w-4, 128*12*w, 1024*12*w, n-4):
            bad = expected[:i] + struct.pack("<f", -0.) + expected[i+4:]
            self.assertRaises(ValueError, plane, expected, bad, w, h, "H128")
        bad = expected[:-4] + struct.pack("<f", math.inf)
        self.assertRaises(ValueError, plane, bad, bad, w, h, "H128")
        self.assertRaises(ValueError, plane, expected, expected[:-4], w, h, "S128")
