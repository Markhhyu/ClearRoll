"""DIR-12 independent contracts frozen against 94dd8f7.

Pure in-memory witnesses, without capture imports. Inputs are normalized
evidence. The acquisition lock, source review and the sealed receipts must
establish facts that counters cannot (e.g. shader order, atomic publication,
uncached pixels, identity and cleanup). Never infer those flags from timing.
"""
from copy import deepcopy
from statistics import median
import unittest

import test_oracle11 as prior
from test_dir09_oracle import LARGE, SMALL, QUALITY, LOCKS, check, flags, number


NS = 10**9
AB = "ABBABAAB"
PAIRS = ((0, 1), (3, 2), (5, 4), (6, 7))


def dense(rows):
    """Prefix validator. A missing poll is never fabricated or interpolated."""
    last, window, state = 0, [], "pending"
    for i, row in enumerate(rows):
        check(state == "pending" and len(row) == 9, "post-terminal point")
        t, free, gpu, temp, ac, disk, clear, cpu, unlocked = row
        number(t, last + (NS if i else 0), last + 2 * NS, True)
        last = t
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(x) is bool for x in (ac, disk, clear, unlocked)), "sensor")
        light = (free >= 4096 and gpu < 15 and cpu < 30 and 0 < temp < 85
                 and ac and disk and clear and unlocked)
        window = (window + [free])[-12:] if light else []
        if len(window) == 12 and max(window)-min(window) <= 256 and t <= 180*NS:
            state = "eligible"
        elif t >= 180*NS:
            state = "unadmitted"
    return state


def screen_fault(prefix, offending, *, stage, snapshot, primary, raised, secondary,
                 cleanup, atomic, drained, launches, done, retry):
    """Use the real failed point for a timestamp error. A failed acquisition
    with no returned row supplies only the successful prefix and error site.
    """
    check(isinstance(primary, BaseException) and raised is primary, "first error")
    check(len(secondary) == len(cleanup) and
          all(e is f for e, f in zip(secondary, cleanup)), "secondary errors")
    check(retry is False and launches == done == 0 and dense(prefix) == "pending",
          "cannot retry or promote")
    if stage == "clock":
        check(type(offending) is list and len(offending) == 9, "lost failed point")
        t = offending[0]
        last = prefix[-1][0] if prefix else 0
        check(type(t) is int and not last + (NS if prefix else 0) <= t <= last + 2*NS,
              "timestamp within limits")
    else:
        check(stage == "query" and offending is None, "invented point")
    if drained is not True:
        return "quarantine"
    if atomic is not True:
        check(snapshot is None and cleanup, "partial publication")
        return "unverified"
    check(snapshot == dict(stage=stage, prefix=prefix, offending=offending),
          "incomplete prefix or wrong point")
    return "stopped"


def disturbance(arms):
    """Paired nanosecond durations on the same external clock.

    Sixteen runs of the same 12 prefix validations in each arm. The new
    path includes terminal publish and readback, never I/O inside a poll.
    """
    check([a["role"] for a in arms] == list(AB), "order")
    for a in arms:
        flags(a, ("sameClock", "sameInputs", "sameQueries", "protected",
                  "noLiveIO", "sameWait", "complete", "allPrefixes"))
        detailed = a["role"] == "B"
        check(a["changed"] == (["record"] if detailed else []) and
              a["includesPublishReadback"] is detailed, "factor")
        check(len(a["ns"]) == 16, "short")
        for t in a["ns"]:
            number(t, 1, 240*NS, True)
    delta = [median(arms[j]["ns"])-median(arms[i]["ns"]) for i, j in PAIRS]
    peaks = [max(max(arms[i]["ns"]) for i in side) for side in zip(*PAIRS)]
    warnings = [sum(max(arms[i]["ns"]) > NS//4 for i in side) for side in zip(*PAIRS)]
    return (max(map(abs, delta)) <= 5_000_000 and abs(peaks[1]-peaks[0]) <= 25_000_000
            and warnings[0] == warnings[1])


def stable(points, pre, floor):
    """All four locked checks plus the last independent reserve check."""
    check(len(points) == 4, "incomplete admission")
    levels = [number(x, floor, 8192, True) for x in (*points, pre)]
    return max(levels)-min(levels) <= 256


def handoff(points, floor):
    """Last three accepted pre-screen rows followed by two handoff rows.
    Time is normalized to one monotonic ns axis. No reset of the streak.
    """
    check(len(points) == 5, "incomplete handoff")
    last, levels = None, []
    for t, free, gpu, temp, ac, disk, clear, cpu, outside in points:
        number(t, 0, 10**16, True)
        if last is not None:
            number(t-last, 5*NS, 7*NS, True)
        last = t
        levels.append(number(free, floor, 8192, True))
        number(gpu, 0, 29, True)
        number(temp, 1, 84, True)
        number(cpu, 0, 30)
        check(cpu < 30 and ac is disk is clear is outside is True, "handoff")
    check(max(levels)-min(levels) <= 256, "handoff range")
    return True


def receipt(label, attempts, *, dims, count, demand=2008):
    """Only the original dense and triplet resource rejections can retry."""
    high, _ = prior.ten.limits(dims, [demand])
    for a in attempts:
        if a["state"] == "unadmitted":
            check(a["stage"] in ("dense", "triplet") and not a.get("handoff"),
                  "later failure cannot retry")
            check((a["stage"] == "triplet") == bool(a.get("points")), "screen stage")
        if a["state"] == "passed":
            rows = a["handoff"]
            handoff(rows, high)
            check([x[1:] for x in rows[:3]] == [x[1:] for x in a["points"][-3:]],
                  "substituted points")
            check(all(t//10**6 == y[0] for (t,*_),y in zip(rows[:3],a["points"][-3:])),
                  "timestamp mismatch")
            _, start, end = a["receiptNs"]
            check(a["dense"][-1][0]+rows[-1][0]+a["elapsedNs"] <= end-start,
                  "handoff excluded from receipt")
    return prior.attempts(label, attempts, dims=dims, count=count, demand=demand)


def budget(dims, arms, *, elapsed, locks, matched, demand=2008):
    check(dims in (LARGE, SMALL), "tier")
    _, floor = prior.ten.limits(dims, [demand])
    for a in arms:
        check(stable(a["lockedFree"], a["pre"], floor), "jitter")
        flags(a, ("freshProcess", "noExtraExport", "snapshotMatched"))
    result = prior.device(dims, "budget", arms, elapsed=elapsed, matched=matched,
                          locks=locks, demand=demand)
    second = [arms[i+1]["exportMs"]-arms[i]["exportMs"] for i in range(0, 8, 2)]
    return dict(result, secondMinusFirst=second, speedupProven=False)


def _budget_arm(tag, dims):
    a = prior.nine._arm(tag, "budget", dims)
    return dict(a, noWarmup=True, tiff16=True, exitCode=0, noExtraClocks=True,
                lockedFixture=True, modeVerified=True, instrumentedQualification=True,
                freshProcess=True, noExtraExport=True, snapshotMatched=True,
                lockedFree=[4700]*4)


class FrozenScreen12(unittest.TestCase):
    def test_failed_clock_exact_prefix_and_first_error(self):
        prefix = prior.screens._rows(11, True, 4096)
        first, second = ValueError("timestamp"), OSError("publish")

        def witness(t):
            failed = [t, *prefix[-1][1:]]
            return dict(prefix=prefix, offending=failed, stage="clock",
                        snapshot=deepcopy(dict(prefix=prefix, offending=failed, stage="clock")),
                        primary=first, raised=first, secondary=[], cleanup=[],
                        atomic=True, drained=True, launches=0, done=0, retry=False)

        for t in (11*NS, 12*NS):
            case = witness(t)
            self.assertRaises(ValueError, screen_fault, **case)
            self.assertEqual(dense(prefix + [case["offending"]]), "eligible")
        for t in (11*NS-1, 12*NS+1):
            case = witness(t)
            self.assertEqual(screen_fault(**case), "stopped")
            self.assertRaises(ValueError, dense, prefix + [case["offending"]])
            for change in (dict(retry=True), dict(launches=1), dict(done=1),
                           dict(raised=ValueError("timestamp")), dict(offending=None),
                           dict(cleanup=[second]), dict(snapshot=None),
                           dict(snapshot=dict(case["snapshot"], prefix=prefix[:-1]))):
                self.assertRaises(ValueError, screen_fault, **dict(case, **change))
        case.update(atomic=False, snapshot=None, secondary=[second], cleanup=[second])
        self.assertEqual(screen_fault(**case), "unverified")
        self.assertEqual(screen_fault(**dict(case, drained=False)), "quarantine")
        query = dict(prefix=prefix, offending=None, stage="query")
        self.assertEqual(screen_fault(**dict(case, **query, atomic=True, snapshot=query,
                                            secondary=[], cleanup=[])), "stopped")

    def test_deadline_streak_and_locked_variation(self):
        points = prior.screens._rows(181, True, 4096)
        for row in points[:-12]:
            row[1] -= 1
        points[-1][1] += 256
        self.assertEqual(dense(points), "eligible")
        points[-1][0] += 1
        self.assertEqual(dense(points), "unadmitted")
        points[-1][0] -= 1
        points[-1][1] += 1
        self.assertEqual(dense(points), "unadmitted")
        self.assertRaises(ValueError, dense, points + [points[-1]])
        self.assertTrue(stable([4700]*4, 4444, 4096))
        self.assertFalse(stable([4700]*4, 4443, 4096))
        self.assertFalse(stable([4643, 4627, 4314, 4311], 4310, 4096))
        self.assertRaises(ValueError, stable, [4507]*4, 4506, 4507)

    def test_external_clock_overhead(self):
        arms = [dict(role=x, sameClock=True, sameInputs=True, sameQueries=True,
                     protected=True, noLiveIO=True, sameWait=True, complete=True,
                     allPrefixes=True, includesPublishReadback=x == "B",
                     changed=["record"] if x == "B" else [],
                     ns=[100_000_000]*15+[200_000_000] if x == "A"
                     else [105_000_000]*15+[225_000_000]) for x in AB]
        self.assertTrue(disturbance(arms))
        for change in (dict(ns=[105_000_001]*15+[225_000_000]),
                       dict(ns=[105_000_000]*15+[225_000_001])):
            bad = deepcopy(arms)
            bad[AB.index("B")].update(change)
            self.assertFalse(disturbance(bad))
        bad = deepcopy(arms)
        bad[0]["ns"][-1] = 250_000_000
        bad[1]["ns"][-1] = 250_000_001
        self.assertFalse(disturbance(bad))
        for key in ("noLiveIO", "sameWait", "sameQueries", "complete",
                    "allPrefixes", "includesPublishReadback"):
            bad = deepcopy(arms)
            bad[1][key] = False
            self.assertRaises(ValueError, disturbance, bad)

    def test_later_transition_never_grants_offset(self):
        a, b = prior.screens._attempts()
        a.update(id="budget12-1", stage="triplet", receiptNs=[0, 1, 200*NS],
                 floor=4096, rc=1)
        points = [[i*5*NS, 4608, 0, 50, True, True, True, 5, True] for i in range(5)]
        b.update(id="budget12-2", stage="complete", receiptNs=[260*NS, 261*NS, 400*NS],
                 floor=4096, elapsedNs=80*NS, hosts=8, done=8, rc=0, handoff=points)

        def run(seq):
            return receipt("budget12", seq, dims=SMALL, count=8)

        self.assertEqual(run([a, b])["accepted"], 8)
        self.assertRaises(ValueError, run, [a, dict(b, receiptNs=[260*NS-1, 261*NS, 400*NS])])
        for update in (dict(locked=True), dict(stage="handoff"), dict(noOtherFailure=False),
                       dict(hosts=1), dict(drained=False), dict(stage="clock")):
            self.assertRaises(ValueError, run, [dict(a, **update), b])
        stopped = dict(a, state="stopped", stage="handoff", points=b["points"])
        self.assertFalse(run([stopped])["offset"])
        self.assertRaises(ValueError, run, [stopped, b])
        points[-1][1] += 256
        self.assertTrue(handoff(points, 4608))
        for i, slot, change in ((-1, 1, 4865), (0, 1, 4607), (1, 7, 30),
                                (-1, 2, 30), (-2, 8, False), (4, 0, 20*NS-1),
                                (3, 0, 17*NS+1)):
            modified = deepcopy(points)
            modified[i][slot] = change
            self.assertRaises(ValueError, handoff, modified, 4608)


def order_control(kind, arms, *, matched, locks, elapsed, demand=2008):
    """One run per condition. Compare position separately from treatment.

    'AA' and 'DC' use separate 24 MP sync processes throughout. 'repeat'
    uses four D processes with two exports in each. No timing subtraction
    across experiments and no causal label for an order contrast.
    """
    order = {"AA": "D"*8, "DC": "DCCDDCCD", "repeat": "D"*4}
    check(kind in order and [a["variant"] for a in arms] == list(order[kind]),
          "diagnostic order")
    check(matched is True and 0 < elapsed < 900 and
          sum(a["elapsedSec"] for a in arms) <= elapsed+.001*len(arms), "group")
    _, floor = prior.ten.limits(LARGE, [demand])
    times, totals = [], []
    for a in arms:
        flags(a, QUALITY + ("freshProcess", "noWarmup", "modeVerified", "noExtraClocks",
                            "snapshotMatched", "tiff16", "lockedFixture", "fullDrainClock"))
        check(a["dims"] == LARGE and a["execution"] == "sync" and a["budget"] is None
              and a["nodes"] is None and a["stageRequests"] is None and not a["batches"]
              and a["lock"] == locks[a["variant"]] and a["lock"], "scope")
        number(a["exitCode"], 0, 0, True)
        check(stable(a["lockedFree"], a["pre"], floor), "jitter")
        prior.nine.protection(a, floor, 8)
        exports = a["exports"]
        check(len(exports) == (2 if kind == "repeat" else 1), "extra export")
        block = []
        for op in exports:
            flags(op, ("newPath", "matched", "sameRecipe", "fullSize", "verified"))
            check(op["cached"] is False, "cached export")
            block.append(number(op["rpcMs"], .000001, a["elapsedSec"]*1000))
        check(sum(block) <= a["elapsedSec"]*1000, "RPC coverage")
        times.extend(block)
        totals.append(a["elapsedSec"])
    def position(t):
        return [t[i+1]-t[i] for i in range(0, len(t), 2)]
    return dict(secondMinusFirst=position(times), hostSeconds=totals,
                candidateMinusOriginal=([times[j]-times[i] for i,j in prior.PAIRS]
                                        if kind == "DC" else None),
                causal=False, deviceBenefitProven=False)


def fusion(arms, *, cpu, input_lock, elapsed):
    """S is DIR-11 without logs. F fuses only B2 and B3 within one column."""
    check([a["role"] for a in arms] == list("SFFS") and input_lock, "paired order")
    check(0 < elapsed < 900 and sum(a["elapsedSec"] for a in arms) <= elapsed+.004,
          "deadline")
    for a in arms:
        flags(a, ("allActive", "fusedFma", "sameArithmetic", "freshProcess",
                  "sourceLocked", "cpuCrossChecked", "lowWordsChecked", "endpoints",
                  "seams", "oldAccReadBeforeWrite", "exactCarry", "oneCarrySlot",
                  "forwardThenBackward", "preciseMix", "dependencies", "fence",
                  "drainedBeforeExit", "sameWire", "sameStaging", "onlyOutput",
                  "cpuCompareOutside", "sameTimingBoundary", "noDebug"))
        check(a["inputLock"] == input_lock and a["shape"] == (37, 341, 167)
              and a["rows"] == [167, 167, 7] and a["seed"] == 2026
              and a["pattern"] == "mixed", "fixture")
        check(stable(a["lockedFree"], a["pre"], 4096), "jitter")
        prior.nine.protection(a, 4096, 2)
        number(a["exitCode"], 0, 0, True)
        joined = a["role"] == "F"
        check(a["localForwardWords"] == (167 if joined else 0), "private array")
        top = [(phase, i) for i in range(3) for phase in ("A1", "A2")]
        back = ("B1", "B23") if joined else ("B1", "B2", "B3")
        order = top + [(phase, i) for i in (2, 1, 0) for phase in back]
        check(a["schedule"] == order, "order")
        for key, n in (("dispatches", len(order)), ("barriers", len(order)+3),
                       ("submissions", 1)):
            number(a[key], n, n, True)
        check(a["requested"] == [96, 151404, 151404, 74148, 5328, 444, 2664,
                                 302912, 151408], "extra buffer")
        number(a["wallMs"], .000001, 1000*a["elapsedSec"])
        number(a["submitMs"], .000001, a["wallMs"])
        prior.exact_plane(cpu, a["output"])
    return dict(accepted=4, physicalBenefitProven=False, nextTier=False)


class FrozenPairs12(unittest.TestCase):
    def test_budget_two_independent_tiers(self):
        for dims in (LARGE, SMALL):
            group = [_budget_arm(tag, dims) for tag in "DCCDDCCD"]

            def run(arms):
                return budget(dims, arms, locks=LOCKS, matched=True, elapsed=260)

            result = run(group)
            self.assertTrue(result["passed"])
            self.assertFalse(result["speedupProven"])
            self.assertEqual(result["secondMinusFirst"], [50, -50, 50, -50])
            for i,j in prior.PAIRS:
                for key in ("heapPeak", "free", "peak", "exportMs"):
                    bad = deepcopy(group)
                    bad[j][key] = group[i][key] if key != "exportMs" else 1050.000001
                    self.assertFalse(run(bad)["passed"])
            for change in (dict(lockedFree=[4700, 4700, 4957, 4700]),
                           dict(freshProcess=False), dict(noExtraExport=False),
                           dict(snapshotMatched=False), dict(noExtraClocks=False),
                           dict(uncached=False), dict(rgb16=False), dict(batches=[1]),
                           dict(mask=False), dict(execution="sync"), dict(budget=24000001),
                           dict(firstMs=1000.01), dict(exitCode=1), dict(drained=False)):
                bad = deepcopy(group)
                bad[3].update(change)
                self.assertRaises(ValueError, run, bad)
            self.assertRaises(ValueError, run, group[:-1])

    def test_order_does_not_prove_cause_and_cached_repeat_stops(self):
        op = dict(newPath=True, matched=True, sameRecipe=True, fullSize=True,
                  verified=True, cached=False, rpcMs=500)

        def run(kind, records):
            return order_control(kind, records, matched=True, locks=LOCKS, elapsed=270)

        for kind, order in (("AA", "D"*8), ("DC", "DCCDDCCD"), ("repeat", "D"*4)):
            group = []
            for i,tag in enumerate(order):
                arm = _budget_arm(tag, LARGE)
                times = [500, 490] if kind == "repeat" else [500-10*(i%2)]
                arm.update(execution="sync", budget=None, fullDrainClock=True,
                           exports=[dict(op, rpcMs=t) for t in times])
                group.append(arm)
            r = run(kind, group)
            self.assertFalse(r["causal"] or r["deviceBenefitProven"])
            self.assertEqual(r["secondMinusFirst"], [-10]*4)
            self.assertEqual(r["candidateMinusOriginal"],
                             [-10, 10, -10, 10] if kind == "DC" else None)
            for change in (dict(cached=True), dict(newPath=False), dict(sameRecipe=False),
                           dict(verified=False), dict(matched=False)):
                bad = deepcopy(group)
                bad[1]["exports"][-1].update(change)
                self.assertRaises(ValueError, run, kind, bad)
            self.assertRaises(ValueError, run, kind, group[:-1])
            group[-1]["exports"].append(op)
            self.assertRaises(ValueError, run, kind, group)

    def test_only_in_column_fusion_changes(self):
        reference = bytes(151404)
        group = []
        for role in "SFFS":
            a = prior.nine._arm("D", "default", SMALL)
            phases = ("B1", "B23") if role == "F" else ("B1", "B2", "B3")
            cmds = 12 if role == "F" else 15
            a.update(role=role, lockedFree=[4700]*4, windows=[(6, 600)]*2,
                     shape=(37, 341, 167), seed=2026, pattern="mixed", rows=[167, 167, 7],
                     inputLock="locked", allActive=True, fusedFma=True, sameArithmetic=True,
                     freshProcess=True, sourceLocked=True, cpuCrossChecked=True,
                     lowWordsChecked=True, endpoints=True, seams=True, oldAccReadBeforeWrite=True,
                     exactCarry=True, oneCarrySlot=True, forwardThenBackward=True,
                     preciseMix=True, dependencies=True, fence=True, drainedBeforeExit=True,
                     sameWire=True, sameStaging=True, onlyOutput=True, cpuCompareOutside=True,
                     sameTimingBoundary=True, noDebug=True, exitCode=0,
                     localForwardWords=167 if role == "F" else 0, dispatches=cmds,
                     barriers=cmds+3, submissions=1, wallMs=30, submitMs=1,
                     schedule=[("A1", 0), ("A2", 0), ("A1", 1), ("A2", 1),
                               ("A1", 2), ("A2", 2)] +
                              [(phase, i) for i in (2,1,0) for phase in phases],
                     requested=[96, 151404, 151404, 74148, 5328, 444, 2664, 302912, 151408],
                     output=reference)
            group.append(a)

        def run(items):
            return fusion(items, cpu=reference, input_lock="locked", elapsed=150)

        self.assertEqual(run(group), dict(accepted=4, physicalBenefitProven=False,
                                          nextTier=False))
        for change in (dict(localForwardWords=166), dict(rows=[167, 167, 6]),
                       dict(inputLock="other"), dict(preciseMix=False), dict(seams=False),
                       dict(dependencies=False), dict(oneCarrySlot=False),
                       dict(schedule=group[0]["schedule"]), dict(oldAccReadBeforeWrite=False),
                       dict(lowWordsChecked=False), dict(onlyOutput=False),
                       dict(requested=group[1]["requested"]+[444]), dict(barriers=14),
                       dict(submissions=2), dict(dispatches=15), dict(sameTimingBoundary=False),
                       dict(submitMs=31), dict(output=reference[:-1]+bytes([128]))):
            bad = deepcopy(group)
            bad[1].update(change)
            self.assertRaises(ValueError, run, bad)
        self.assertRaises(ValueError, run, group[::-1][1:])
