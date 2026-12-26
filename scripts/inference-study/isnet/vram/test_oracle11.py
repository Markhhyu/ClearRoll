"""DIR-11 independent contracts against c7730dc. Only synthetic witnesses.

No capture or implementation imports. Checks consume normalized evidence.
Flags need source, lock and receipt verification before any device decision.
"""
from copy import deepcopy
from fractions import Fraction
import math
import struct
import unittest

import test_dir09_oracle as nine
import test_oracle09c1 as screens
import test_oracle10 as ten
from test_dir09_oracle import SMALL, LARGE, check, flags, number


NS = 10**9
PAIRS = ((0, 1), (3, 2), (4, 5), (7, 6))
MODES = {"default": None, "sync": None, "budget": 24000000}
CLOSE = ("reader", "watch", "stdin", "stdout", "stderr", "sampler")


def shutdown(events, *, raised, secondary, attempted, exit_code, terminated,
             reader_done, watch_done, sampler_done, job_empty):
    """Events are the actual exception objects in temporal order.

    A cleanup-only failure also stops. No RPC failure permits skipping
    remaining cleanup. Unknown liveness, unlike a nonzero exit, quarantines.
    """
    check(all(isinstance(e, BaseException) for e in events), "error evidence")
    check(raised is (events[0] if events else None), "first error replaced")
    check(len(secondary) == max(len(events)-1, 0) and
          all(a is b for a, b in zip(secondary, events[1:])), "lost cleanup failure")
    check(all(attempted.count(k) == 1 for k in CLOSE), "incomplete cleanup")
    if terminated:
        check("kill" in attempted and "wait" in attempted[attempted.index("kill")+1:],
              "termination not reaped")
    drained = all(x is True for x in (job_empty, reader_done, watch_done, sampler_done))
    if not drained or type(exit_code) is not int:
        return "quarantine"
    if events or exit_code != 0 or terminated is not False:
        return "stop"
    check("shutdown" in attempted and "wait" in attempted[attempted.index("shutdown")+1:]
          and "kill" not in attempted, "clean exit")
    return "pass"


def registration(polls, *, hello_ns, end_ns):
    """Relative to Host.start, including creation. Each tuple is time,
    absence reason (None for a valid sample) and dedicated MiB or None.
    Query errors are fatal, never converted to missing instances.
    """
    number(hello_ns, 0, 238*NS, True)
    number(end_ns, hello_ns+2*NS, 240*NS, True)
    valid = []
    missing = {"no-instance": 0, "no-positive-local": 0}
    prev = 0
    for stamp, reason, local in polls:
        number(stamp, prev+1, end_ns, True)
        prev = stamp
        if reason is not None:
            check(reason in missing and local is None, "query or invented sample")
            missing[reason] += 1
        else:
            number(local, .000001, 6144)
            valid.append(stamp)
    first = valid[0] if valid else None
    window = [t for t in valid if end_ns-t <= NS]
    width = window[-1]-window[0] if window else None
    gap = max((t-s for s, t in zip(valid, valid[1:])), default=None)
    ok = (first is not None and first <= NS and len(window) >= 5
          and width >= 550000000 and gap <= NS)
    return dict(eligible=ok, first=first, missing=missing, count=len(window),
                span=width, gap=gap, warning=gap is not None and gap > NS//4)


def attempts(label, records, *, dims, count, demand=2008, diagnostic=False):
    """A single offset after a resource-only failure before the project locks.
    The next request, not its eventual acquisition, starts the next attempt.
    """
    high, floor = ten.limits(dims, [demand], diagnostic=diagnostic)
    for a in records:
        number(a["floor"], floor, floor, True)
        number(a["rc"], 0, 1, True)
        check((a["rc"] == 0) == (a["state"] == "passed"), "receipt")
        check(type(a["locked"]) is bool, "lock")
        if a["state"] == "unadmitted":
            check(not a["locked"] and a["noOtherFailure"] is True, "other failure")
            dense, _ = screens.screen(a["dense"], True, high)
            check(not dense or not screens.screen(a["points"], False, high)[0],
                  "admitted already")
    return ten.attempts(label, records, floor=high, count=count)


def disturbance(arms):
    """Same workload, A minimal, B additional measurement only."""
    result = ten.disturbance(arms, "clock")
    for a in arms:
        number(a["firstMs"], .000001, 1000)
        number(a["ticks"], 40, 100000, True)
        number(a["calls"], a["ticks"]+2, 2*a["ticks"]+1, True)
        check(len(a["windows"]) == 8 and sum(n for n, _ in a["windows"]) <= a["ticks"],
              "registration and seven windows")
        for n, span in a["windows"]:
            check(span <= (n-1)*a["gapMs"]+.00001, "window clock")
    return result


def qualification(dims, mode, traced, fp32):
    """Separate traced eligibility from unobserved D/C measurements."""
    check(dims in (SMALL, LARGE) and mode in MODES, "tier")
    check([x["variant"] for x in traced] == ["T", "O"], "control and candidate")
    frames = []
    for x in traced:
        flags(x, nine.QUALITY + ("sameBarriers", "fillVisible", "singleFir", "noPersistentReuse"))
        check(x["dims"] == dims and x["execution"] == mode and
              x["budget"] == MODES[mode] and x["batches"], "trace scope")
        candidate = x["variant"] == "O"
        frame = nine.frame(x["nodes"], dims, candidate, mode, x["stageRequests"])
        check(all(e["reused"] is candidate for e in frame["life"]), "actual borrow")
        frames.append(frame)
    control, candidate = frames
    check(len(traced[0]["batches"]) == len(traced[1]["batches"]) and
          all(control[k] == candidate[k] > 0 for k in ("submits", "flushes")), "submission")
    check(control["request"] - candidate["request"] >= math.prod(dims)*12-4096,
          "whole-frame reduction")
    return nine.quality_fp32(dims, **fp32)


def device(dims, mode, arms, *, elapsed, matched, locks, demand=2008):
    """A complete group can be valid yet fail the paired benefit threshold."""
    _, floor = ten.limits(dims, [demand])
    check(mode in MODES and [x["variant"] for x in arms] == list("DCCDDCCD"), "order")
    check(matched is True and locks["D"] != locks["C"], "identity")
    number(elapsed, .001, 900)
    check(sum(a["elapsedSec"] for a in arms) <= elapsed+.008 and elapsed < 900, "time")
    for a in arms:
        flags(a, nine.QUALITY + ("noWarmup", "noExtraClocks", "tiff16", "lockedFixture",
                                 "modeVerified", "instrumentedQualification"))
        check(a["dims"] == dims and a["lock"] == locks[a["variant"]] and a["lock"] and
              a["execution"] == mode and a["budget"] == MODES[mode], "scope")
        number(a["exitCode"], 0, 0, True)
        check(a["nodes"] is None and a["stageRequests"] is None and
              a["batches"] == [], "observed")
        nine.protection(a, floor, 8)
        number(a["heapPeak"], .000001, min(8192, a["peak"]+512))
        check(abs(a["pre"]-a["free"]-a["peak"]) <= 512, "pid counter")
        number(a["exportMs"], .000001, a["elapsedSec"]*1000)
    differences = {k: [arms[c][k]-arms[d][k] for d, c in PAIRS] for k in
                   ("peak", "heapPeak", "free", "shared", "exportMs", "elapsedSec")}
    max_d, max_c = [max(Fraction(str(arms[j]["exportMs"])) for j in side)
                    for side in zip(*PAIRS)]
    gain = (max(differences["peak"]) < 0 and max(differences["heapPeak"]) < 0 and
            min(differences["free"]) > 0 and max_c*100 <= max_d*105)
    return dict(passed=gain, tail=max_c/max_d, delta=differences, retainDefault=True)


def exact_plane(expected, actual):
    """Caller supplies the locked CPU output and the full GPU output."""
    for payload in (expected, actual):
        check(type(payload) is bytes and len(payload) == 37*341*12, "output bytes")
        check(all(math.isfinite(x) for x, in struct.iter_unpack("<f", payload)), "nonfinite")
    check(expected == actual, "bit difference")


def component(arms, *, elapsed, input_lock, cpu):
    """No debug planes or state log. Both modes emit one RGB plane.
    This check never authorizes a larger tier or extrapolates physical peaks.
    """
    check([a["role"] for a in arms] == list("FSSF") and input_lock, "component")
    number(elapsed, .001, 900)
    check(sum(a["elapsedSec"] for a in arms) <= elapsed+.004 and elapsed < 900, "deadline")
    for a in arms:
        flags(a, ("noDebug", "sameArithmetic", "allActive", "fused", "freshProcess",
                  "sourceLocked", "lowWordsChecked", "endpointsChecked", "seamsChecked",
                  "singleCarryOrFull", "orderedAccess", "fence", "drainedBeforeExit",
                  "sameWire", "sameStaging", "onlyOutput", "cpuCompareOutside"))
        check(a["inputLock"] == input_lock and a["shape"] == (37, 341, 167)
              and a["seed"] == 2026 and a["pattern"] == "mixed", "input")
        nine.protection(a, 4096, 2)
        stream = a["role"] == "S"
        dispatches = 15 if stream else 2
        check((a["dispatches"], a["barriers"], a["submissions"]) ==
              (dispatches, dispatches+3, 1), "synchronization")
        p, line = 37*341*12, 37*12
        align = (p+15)//16*16
        requested = [96, p, p] + ([167*line, 12*line, line, 6*line] if stream else [p, p])
        check(a["requested"] == requested+[96+2*align, align], "allocation layout")
        number(a["wallMs"], .000001, 1000*a["elapsedSec"])
        number(a["submitMs"], .000001, a["wallMs"])
        exact_plane(cpu, a["output"])
    return dict(accepted=4, physicalBenefitProven=False, nextTier=False)


class Frozen11(unittest.TestCase):
    def test_exit_first_failure_even_if_multiple_streams_fail(self):
        good = dict(raised=None, secondary=[], attempted=["shutdown", "wait", *CLOSE],
                    terminated=False, exit_code=0, reader_done=True, watch_done=True,
                    sampler_done=True, job_empty=True)
        self.assertEqual(shutdown([], **good), "pass")
        first = RuntimeError("close RPC")
        e1, e2 = OSError("stdin"), OSError("stdout")
        events = [first, e1, e2]
        bad = dict(good, raised=first, secondary=[e1, e2], exit_code=1, terminated=True,
                   attempted=["close", "kill", "wait", *CLOSE])
        self.assertEqual(shutdown(events, **bad), "stop")
        self.assertEqual(shutdown([e1], **dict(good, raised=e1)), "stop")
        self.assertEqual(shutdown([], **dict(good, exit_code=1)), "stop")
        for change in (dict(raised=e1), dict(raised=RuntimeError("close RPC")),
                       dict(secondary=[e2]), dict(secondary=[e2, e1]),
                       dict(attempted=["kill", *CLOSE]),
                       dict(attempted=["kill", "wait", *CLOSE[:-1]])):
            self.assertRaises(ValueError, shutdown, events, **dict(bad, **change))
        for change in (dict(job_empty=False), dict(reader_done=False), dict(watch_done=False),
                       dict(sampler_done=False), dict(exit_code=None)):
            self.assertEqual(shutdown(events, **dict(bad, **change)), "quarantine")

    def test_registration_without_instance_or_with_late_positive(self):
        def result(ticks, end=3*NS):
            return registration(ticks, hello_ns=NS, end_ns=end)
        absent = [(NS//4, "no-instance", None), (NS//2, "no-positive-local", None)]
        r = result(absent)
        self.assertFalse(r["eligible"])
        self.assertIsNone(r["first"])
        self.assertEqual(r["missing"], {"no-instance": 1, "no-positive-local": 1})
        points = [(t*10**6, None, 16) for t in
                  (1000, 1250, 1500, 1750, 2200, 2300, 2430, 2600, 2750)]
        r = result(absent + points)
        self.assertTrue(r["eligible"] and r["warning"])
        self.assertEqual((r["first"], r["span"], r["count"]), (NS, 550000000, 5))
        for series in ([(NS+1, None, 16)] + points[1:], points[:-1],
                       points[:-1]+[(2750000000-1, None, 16)],
                       points[:1]+points[4:]):
            self.assertFalse(result(series)["eligible"])
        for sample in ((1, None, 0), (1, None, math.inf), (1, "no-instance", 0),
                       (1, "query-error", None), (NS, None, 16)):
            self.assertRaises(ValueError, result, [sample]+points)
        regular = [(t*NS//4, None, 16) for t in range(1, 13)]
        self.assertTrue(result(regular)["eligible"])
        self.assertFalse(result(regular)["warning"])
        self.assertTrue(result(regular[:1]+regular[4:])["eligible"])
        hole = [(NS//4-1, None, 16)] + regular[4:]
        self.assertFalse(result(hole)["eligible"])

    def test_offset_only_if_outside_project_locks_before_launch(self):
        a, b = screens._attempts()
        a.update(id="dc-1", receiptNs=[0, 1, 200*NS], floor=4096, rc=1)
        b.update(id="dc-2", receiptNs=[260*NS, 261*NS, 400*NS], floor=4096,
                 elapsedNs=80*NS, hosts=8, done=8, rc=0)
        def run(seq):
            return attempts("dc", seq, dims=SMALL, count=8)
        self.assertTrue(run([a])["offset"])
        self.assertEqual(run([a, b])["accepted"], 8)
        for change in (dict(rc=0), dict(locked=True), dict(clean=False), dict(hosts=1),
                       dict(noOtherFailure=False), dict(drained=False), dict(state="stopped"),
                       dict(points=b["points"]), dict(wholeGate=False)):
            self.assertRaises(ValueError, run, [dict(a, **change), b])
        self.assertRaises(ValueError, run, [a, dict(b, receiptNs=[260*NS-1, 261*NS, 400*NS])])
        self.assertRaises(ValueError, run, [a, b, b])
        stopped = dict(b, id="dc-1", rc=1, state="stopped", hosts=0, done=0)
        self.assertFalse(run([stopped])["offset"])
        self.assertEqual(ten.limits(LARGE, [2715.01]), (4508, 4508))
        self.assertEqual(ten.limits(SMALL, [], diagnostic=True), (4096, 4096))

    def test_disturbance_limits_and_short_window(self):
        arms = [dict(role=role, factor="clock", sameD=True, sameFixture=True,
                     changed=["clock"] if role == "B" else [], protected=True,
                     matched=True, freshInferences=True, ticks=160, calls=189,
                     firstMs=1000, gapMs=200 if role == "A" else 225,
                     windows=[(7, 550)]*8,
                     cycles=([100000000]*159+[200000000] if role == "A"
                             else [105000000]*159+[225000000])) for role in "ABBABAAB"]
        self.assertTrue(disturbance(arms)["detailsAllowed"])
        for values in (dict(cycles=[105000001]*159+[225000000]),
                       dict(cycles=[105000000]*159+[225000001]), dict(gapMs=250.00001)):
            b = deepcopy(arms)
            b[4].update(values)
            self.assertFalse(disturbance(b)["stable"])
        for values in (dict(firstMs=1000.001), dict(windows=[(7, 549)]*8),
                       dict(calls=161), dict(protected=False), dict(changed=["clock", "idle"])):
            b = deepcopy(arms)
            b[4].update(values)
            self.assertRaises(ValueError, disturbance, b)

    def test_unobserved_modes_signs_and_tail(self):
        for dims in (SMALL, LARGE):
            for mode in MODES:
                a = [dict(nine._arm(tag, mode, dims), noWarmup=True, tiff16=True, exitCode=0,
                          noExtraClocks=True, lockedFixture=True, modeVerified=True,
                          instrumentedQualification=True) for tag in "DCCDDCCD"]
                def run(group):
                    return device(dims, mode, group, elapsed=270, matched=True, locks=nine.LOCKS)
                self.assertTrue(run(a)["passed"])
                self.assertEqual(run(a)["tail"], Fraction(21, 20))
                for d, c in PAIRS:
                    for k in ("peak", "free", "heapPeak", "exportMs"):
                        b = deepcopy(a)
                        b[c][k] = a[d][k] if k != "exportMs" else 1050.0000001
                        self.assertFalse(run(b)["passed"])
                for change in (dict(noExtraClocks=False), dict(batches=[1]), dict(nodes={}),
                               dict(mask=False), dict(uncached=False), dict(noFallback=False),
                               dict(modeVerified=False), dict(budget=24000001), dict(exitCode=1),
                               dict(drained=False), dict(gapMs=1000.01), dict(free=1535)):
                    b = deepcopy(a)
                    b[3].update(change)
                    self.assertRaises(ValueError, run, b)
                self.assertRaises(ValueError, run, a[:-1])
                self.assertRaises(ValueError, run, [a[1], a[0], *a[2:]])

    def test_two_sites_extra_reference_and_real_write(self):
        for dims in (SMALL, LARGE):
            q = dict(count=3*math.prod(dims), maximum=.00003, outliers=30,
                     finite=True, linear=True, uncached=True, sameRecipe=True,
                     isolated=True, orientation=True, icc=True)
            for mode in MODES:
                trace = [nine._arm(t, mode, dims) for t in "TO"]
                self.assertTrue(qualification(dims, mode, trace, q))
                self.assertRaises(ValueError, qualification, dims, mode, trace,
                                  dict(q, outliers=q["count"]//100000+1))
                for site in (2, 5):
                    for action, pos in ((4, 6), (5, 5)):
                        altered = deepcopy(trace)
                        edges = altered[1]["nodes"]["edge"]
                        ordered = edges if action == 4 else reversed(edges)
                        e = next(e for e in ordered if e[1] == site and e[3] == action)
                        e[pos] += 1
                        self.assertRaises(ValueError, qualification, dims, mode, altered, q)
        held = dict(ten._target(), refsBeforeReset=2, refsAfterReset=1)
        self.assertRaises(ValueError, ten.path, held)
        held.update(output=(7, 11), written=(7, 11), claimedReuse=False)
        self.assertEqual(ten.path(held), "retained")

    def test_no_debug_planes_and_no_relaxed_comparison(self):
        output = bytes(151404)
        arms = []
        for role in "FSSF":
            stream = role == "S"
            scratch = [74148, 5328, 444, 2664] if stream else [151404, 151404]
            a = nine._arm("D", "default", SMALL)
            a.update(role=role, shape=(37, 341, 167), seed=2026, pattern="mixed",
                     inputLock="case", windows=[(7, 560)]*2, noDebug=True, sameArithmetic=True,
                     allActive=True, fused=True, freshProcess=True, sourceLocked=True,
                     lowWordsChecked=True, endpointsChecked=True, seamsChecked=True,
                     singleCarryOrFull=True, orderedAccess=True, fence=True,
                     drainedBeforeExit=True, sameWire=True, sameStaging=True, onlyOutput=True,
                     cpuCompareOutside=True, dispatches=15 if stream else 2,
                     barriers=18 if stream else 5, submissions=1, output=output,
                     requested=[96, 151404, 151404, *scratch, 302912, 151408],
                     submitMs=1, wallMs=15)
            arms.append(a)
        def run(items):
            return component(items, elapsed=170, input_lock="case", cpu=output)
        self.assertEqual(run(arms)["accepted"], 4)
        self.assertFalse(run(arms)["physicalBenefitProven"])
        for j in (0, 1):
            for change in (dict(barriers=arms[j]["barriers"]-1), dict(submissions=2),
                           dict(lowWordsChecked=False), dict(orderedAccess=False),
                           dict(requested=arms[j]["requested"]+[5328]), dict(noDebug=False),
                           dict(inputLock="drift"), dict(shape=(37, 341, 64)),
                           dict(wallMs=.1), dict(cpuCompareOutside=False),
                           dict(output=output[:-1]+bytes([128])),
                           dict(output=output[:-4]+struct.pack("<f", math.nan))):
                b = deepcopy(arms)
                b[j].update(change)
                self.assertRaises(ValueError, run, b)
        self.assertRaises(ValueError, run, arms[:3])


if __name__ == "__main__":
    unittest.main()
