"""Independent DIR-13 acceptance witnesses against 4859953.

Normalized evidence only. Source review, immutable inputs and paired gate
receipts must establish identity, cache bypass and the safety flags. No
capture imports, file I/O, clocks, threads, subprocesses or device access.
"""
from copy import deepcopy
from fractions import Fraction
from statistics import median
import unittest

import test_oracle12 as prior
from test_dir09_oracle import LARGE, LOCKS, check, number, flags


NS = 10**9
HEIGHTS = (32, 64, 96, 128, 167)


def segment_ms(ai, rpc):
    """The old log rounds to 0.1 ms. execute_segmenter includes normalization.
    release also spans status/observation. RPC residual is not a fourth ORT hop.
    """
    number(rpc, .001, 240000)
    check(len(ai) == 3, "three durations required")
    for t in ai:
        number(t, 0, 240000)
        check((10*Fraction(str(t))).denominator == 1, "log precision")
    residual = Fraction(str(rpc)) - sum(Fraction(str(t)) for t in ai)
    check(residual >= -Fraction(15, 100), "RPC shorter than rounded phases")
    return (*ai, float(residual), rpc)


def history(first, second):
    """Only complete original D arms. Medians are per metric, not additive."""
    rounds = []
    for packet, identity in zip((first, second), ("sync24-1", "cross24-1")):
        g = packet["data"]
        check(g["batch"] == identity and g["state"] == "passed"
              and packet["receipt"][-1] == 0 and g["done"] == g["hosts"] == 8,
              "historical group")
        flags(g, ("clean", "match"))
        check(g["raw"] is False and len(g["entries"]) == 8, "scope")
        selected = []
        for tag, rec in zip("DCCDDCCD", g["entries"]):
            e = rec["entry"]
            s = e["sample"]
            r = s["row"]
            check(e["variant"] == tag and e["execution"] == "sync"
                  and e["nodes"] is None and e["batches"] == [] and s["trace"] == []
                  and r["dims"] == list(LARGE), "mode")
            check(r["opens"] == r["directmlInferences"] == 1 and
                  r["exitCode"] == r["cacheHits"] == r["cpuFallbacks"] == r["restarts"] == 0
                  and r["verified"] is True and r["printCached"] is False, "fresh")
            if tag == "D":
                selected.append(segment_ms(s["aiMs"], r["rpcMs"]["mask_preview"]))
        rounds.append(tuple(median(c) for c in zip(*selected)))
    return dict(rounds=rounds, shifts=tuple(y-x for x,y in zip(*rounds)),
                pureRunMeasured=False, causal=False)


def sessions(stamps, ai, rpc):
    """One steady clock in integer ns. Bounds may include zero-length work.
    A nested measurement must not be added to its parent duration.
    """
    segment_ms(ai, rpc)
    check(type(stamps) is list and len(stamps) == 23 and stamps[0] == 0, "timeline")
    previous = 0
    for t in stamps:
        previous = number(t, previous, 10**18, True)
    phases = [stamps[i] for i in (0,16,19,22)]
    for logged, a, b in zip(ai, phases, phases[1:]):
        check(abs(b-a-Fraction(str(logged))*10**6) <= 50_000, "phase mismatch")
    check(0 < stamps[-1] <= Fraction(str(rpc))*10**6, "not nested")
    return [b-a for a,b in zip(stamps, stamps[1:])]


def interim(records, floor, *, stop, launches, done, retry, complete, drained):
    """Original two sets of twenty checks. A failed query has no free value.
    Termination before the next main check must leave the real prefix intact.
    """
    check(retry is False and complete is True and launches == done == 0, "locked attempt")
    if drained is not True:
        return "quarantine"
    prev = -1
    for i, rec in enumerate(records):
        pair, seq, when, value, failure = rec
        check((pair, seq) == (1+i//20, 1+i%20) and i < 40, "missing check")
        prev = number(when, prev+1, 900*NS, True)
        if failure is not None:
            check(i == len(records)-1 and failure == stop and launches == done == 0,
                  "post-failure evidence")
            if failure == "interim-free":
                number(value, 0, floor-1, True)
            else:
                check(failure in ("stop", "exclusive", "query", "clock")
                      and value is None, "invented reading")
            return "stopped"
        number(value, floor, 8192, True)
    check(stop is None and len(records) == 40, "incomplete coverage")
    return "continue"


def perturbation(order, times, warnings):
    """Input arrays in integer ns. Pair B-A, compare maxima across arms."""
    check(order == "ABBABAAB" and len(times) == len(warnings) == 8, "order")
    check(all(type(w) is bool for w in warnings), "warnings")
    for row in times:
        for t in row:
            number(t, 0, 240*NS, True)
    diffs = [median(times[b])-median(times[a]) for a,b in prior.PAIRS]
    peaks = [max(max(times[i]) for i in side) for side in zip(*prior.PAIRS)]
    counts = [sum(warnings[i] for i in side) for side in zip(*prior.PAIRS)]
    return dict(delta=diffs, maxima=peaks, warnings=counts,
                stable=(max(map(abs,diffs)) <= 5_000_000
                        and abs(peaks[0]-peaks[1]) <= 25_000_000
                        and counts[0] == counts[1]))


def environment(arms):
    times = []
    for a in arms:
        flags(a, ("sameClock", "sameBase", "sameCalls", "complete",
                  "sameWait", "noLiveIO", "protected"))
        check(a["changed"] == (["environment"] if a["role"] == "B" else [])
              and len(a["ns"]) == 16 and min(a["ns"]) > 0, "measurement")
        times.append(a["ns"])
    return perturbation("".join(a["role"] for a in arms), times,
                        [max(row)>NS//4 for row in times])


def sensors(rows):
    """One extension per full locked check. Missing NVML is not a zero."""
    check(len(rows) == 4, "sensor coverage")
    for i,(index, clock, power, disk) in enumerate(rows):
        number(index, i+1, i+1, True)
        number(disk, 1, 2**63, True)
        for v in (clock, power):
            if v is not None:
                number(v, 1, 2**32-1, True)


def group(kind, arms, *, elapsed, locks, matched, demand=2008):
    """No subtraction across groups and no causal inference from a pass.
    'launches' in interim refers to launches on this one admission attempt.
    """
    roles = {"AA": "D"*8, "AB": "ABBABAAB", "repeat": "D"*4}
    check(kind in roles and [a["role"] for a in arms] == list(roles[kind]), "order")
    check(matched is True and locks["D"], "deployment")
    if kind == "AB":
        check(locks["A"] != locks["B"] and locks["A"][0] == locks["B"][0]
              and locks["A"][0] != locks["D"] and locks["A"][1] is False
              and locks["B"][1] is True, "different probe or switch")
    number(elapsed, .001, 900)
    check(elapsed < 900 and sum(a["elapsedSec"]+a["admitSec"] for a in arms)
          <= elapsed+.001*len(arms), "duration")
    _, floor = prior.prior.ten.limits(LARGE, [demand])
    stats, stamps, warnings, exports = [], [], [], []
    signatures = {}
    for i,a in enumerate(arms):
        flags(a, prior.QUALITY + ("fullDrainClock", "freshProcess", "sameBuildInputs",
                                  "lockedFixture",
                                  "noWarmup", "tiff16", "snapshotMatched", "modeVerified",
                                  "samePreview", "environmentApproved"))
        role = a["role"]
        check(a["lock"] == locks[role] and a["lock"] and a["dims"] == LARGE
              and a["execution"] == "sync" and a["budget"] is None
              and a["batches"] == [] and a["nodes"] is a["stageRequests"] is None
              and a["changed"] == (["sessionClock"] if role == "B" else []), "scope")
        number(a["exitCode"], 0, 0, True)
        number(a["admitSec"], 10, 900)
        check(prior.stable(a["lockedFree"], a["pre"], floor), "jitter")
        sensors(a["sensors"])
        interim(a["interim"], floor, stop=None, launches=0, done=0, retry=False,
                complete=True, drained=True)
        check(a["interim"][-1][2] <= a["admitSec"]*NS, "interim time")
        warnings.append(prior.prior.nine.protection(a, floor, 8))
        ai = segment_ms(a["ai"], a["maskRpc"])
        if role == "B":
            sessions(a["session"], a["ai"], a["maskRpc"])
        else:
            check(a["session"] is None, "extra instrument")
        stamps.append([int(Fraction(str(ai[0]))*10**6)])
        labels = ("AB", "BA", "BA", "AB")[i] if kind == "repeat" else "A"
        check(len(a["exports"]) == len(labels), "export count")
        block = []
        for label,op in zip(labels, a["exports"]):
            flags(op, ("newPath", "verified", "unchangedExceptExposure", "fullSize"))
            check(op["cached"] is False and op["ev"] == (-.125 if label=="A" else -.25),
                  "cache or recipe")
            sig = op["signature"]
            check(sig and signatures.setdefault(label, sig) == sig, "pixel or ICC mismatch")
            t = number(op["rpc"], .001, 1000*a["elapsedSec"])
            print_ms = number(op["print"], 0, t)
            encode = number(op["encode"], 0, t)
            check(print_ms + encode <= t + .1, "print/encode outside export")
            block.append((t, print_ms, encode, t-print_ms-encode))
        check(sum(v[0] for v in block)+ai[-1] <= 1000*a["elapsedSec"], "overlap")
        stats.append((*ai, *block[0], a["elapsedSec"]))
        exports.extend(block)
    if kind == "repeat":
        check(signatures["A"] != signatures["B"], "stale export")
    def differences(rows, pairs):
        return [tuple(y-x for x,y in zip(rows[a],rows[b])) for a,b in pairs]
    ordered = ((0,1),(2,3),(4,5),(6,7))
    compare = perturbation(roles[kind], stamps, warnings) if kind == "AB" else None
    data = exports if kind == "repeat" else stats
    position = None
    if kind == "repeat":
        position = {}
        for label in "AB":
            first, second = [[row for i,row in enumerate(exports)
                              if i%2==slot and prior.AB[i]==label] for slot in (0,1)]
            position[label] = tuple(median(y)-median(x)
                                    for x,y in zip(zip(*first), zip(*second)))
    return dict(secondMinusFirst=differences(data, ordered),
                treatment=None if kind=="AA" else differences(data, prior.PAIRS),
                hostSeconds=[a["elapsedSec"] for a in arms], positionByExposure=position,
                perturbation=compare, causal=False, absoluteColdProven=False)


def _arm(role):
    a = prior._budget_arm("D", LARGE)
    del a["noExtraExport"], a["noExtraClocks"], a["exportMs"]
    a.update(role=role, execution="sync", budget=None,
             lock=LOCKS["D"] if role=="D" else ("probe", role=="B"),
             sameBuildInputs=True, samePreview=True, environmentApproved=True,
             fullDrainClock=True, admitSec=13, maskRpc=2200, ai=[1900,100,100],
             changed=["sessionClock"] if role=="B" else [], session=None,
             sensors=[[i+1, 500, None, 10**10] for i in range(4)],
             interim=[[1+i//20,1+i%20,(i+1)*250000000,4600,None] for i in range(40)],
             exports=[dict(ev=-.125, newPath=True, verified=True, cached=False,
                           unchangedExceptExposure=True, fullSize=True, signature="a",
                           rpc=500, print=300, encode=150)])
    if role == "B":
        a["session"] = list(range(16)) + [1900000000]*3 + [2000000000]*3 + [2100000000]
    return a


def geometry(b, width=37, height=341):
    """Logical active-channel work only. Explicit storage excludes spills."""
    check(type(b) is int and b in HEIGHTS and (width, height) in
          ((37, 341), (7008, 4672)), "geometry")
    n = (height+b-1)//b
    rows = [b]*(n-1) + [height-(n-1)*b]
    row, plane = width*12, width*12*height
    launched = (width*3+63)//64*64
    return dict(rows=rows, effective=width*3, launched=launched,
                full=(2,5,1), fullTraffic=9*plane,
                stream=(5*n, 5*n+3, 1), fused=(4*n, 4*n+3, 1),
                scratch=(b+6*n+1)*row, state=(30*(n-1)+2)*row,
                logical=(14*plane, 12*plane), spillOnce=2*plane,
                tailUseful=rows[-1]*row, measuredResidency=None)


def offline(b, record, reference):
    """The locked full-plane CPU output must survive both strip paths."""
    m = geometry(b)
    flags(record, ("sameInput", "allActive", "preciseMix", "oldAccReadBeforeWrite",
                   "seams", "endpoints", "lowWordsChecked", "sameArithmetic",
                   "sameWire", "dependencies"))
    check(record["rows"] == m["rows"], "tail")
    n = len(m["rows"])
    prefix = [(phase,i) for i in range(n) for phase in ("A1","A2")]
    for role,back in (("stream", ("B1","B2","B3")), ("fused", ("B1","B23"))):
        suffix = [(phase,i) for i in reversed(range(n)) for phase in back]
        check(record[role]["dispatch"] == prefix+suffix, "dispatch order")
        prior.prior.exact_plane(reference, record[role]["output"])
    return dict(cpu=True, deviceVerified=False)


def pressure(b, *, declared, compiled, measured, parity, statistics, cpu):
    """Distinguish the actual array declaration from the host's strip size."""
    model = geometry(b)
    for value in (compiled, measured, parity, statistics, cpu):
        check(type(value) is bool, "status")
    check(type(declared) is int and b <= declared <= 167, "private capacity")
    check(not measured or compiled and cpu, "device before prerequisites")
    check(not parity or measured, "inferred GPU parity")
    check(not statistics or measured, "inferred GPU measurements")
    return dict(model=model, perInvocation=4*declared,
                launchDeclaration=model["launched"]*4*declared,
                deviceVerified=measured and parity and statistics,
                physicalBenefitProven=False, spillKnown=False)


class Frozen13(unittest.TestCase):
    def test_original_sync_control_only(self):
        def packet(label, prep, run):
            entries = []
            for tag in "DCCDDCCD":
                row = dict(dims=list(LARGE), opens=1, directmlInferences=1, exitCode=0,
                           cacheHits=0, cpuFallbacks=0, restarts=0, verified=True,
                           printCached=False, rpcMs=dict(mask_preview=2500))
                sample = dict(aiMs=[prep if tag=="D" else 0, run, 15], trace=[], row=row)
                entries.append(dict(entry=dict(variant=tag, execution="sync", nodes=None,
                                               batches=[], sample=sample)))
            return dict(receipt=[0,1,2,0], data=dict(batch=label, state="passed", done=8,
                        hosts=8, clean=True, match=True, raw=False, entries=entries))

        a, b = packet("sync24-1", 1800, 100), packet("cross24-1", 1900, 90)
        result = history(a, b)
        self.assertEqual(result["shifts"], (100, -10, 0, -90, 0))
        self.assertFalse(result["pureRunMeasured"] or result["causal"])
        self.assertRaises(ValueError, history, b, a)
        for key, value in (("execution", "default"), ("variant", "C"), ("batches", [1])):
            bad = deepcopy(b)
            bad["data"]["entries"][3]["entry"][key] = value
            self.assertRaises(ValueError, history, a, bad)
        b["data"]["entries"][7]["entry"]["sample"]["row"]["cacheHits"] = 1
        self.assertRaises(ValueError, history, a, b)

    def test_environment_external_clock(self):
        arms = [dict(role=x, sameClock=True, sameBase=True, sameCalls=True, complete=True,
                     sameWait=True, noLiveIO=True, protected=True,
                     changed=[] if x=="A" else ["environment"],
                     ns=[100_000_000]*15+[200_000_000] if x=="A"
                     else [105_000_000]*15+[225_000_000]) for x in prior.AB]
        self.assertTrue(environment(arms)["stable"])
        for change in ([105_000_001]*15+[225_000_000], [105_000_000]*15+[225_000_001]):
            bad = deepcopy(arms)
            bad[1]["ns"] = change
            self.assertFalse(environment(bad)["stable"])
        arms[0]["ns"][-1] = 250_000_000
        arms[1]["ns"][-1] = 250_000_001
        self.assertFalse(environment(arms)["stable"])
        arms[-1]["ns"].pop()
        self.assertRaises(ValueError, environment, arms)

    @staticmethod
    def run_group(kind, arms):
        return group(kind, arms, elapsed=380, matched=True,
                     locks=dict(D=LOCKS["D"], A=("probe", False), B=("probe", True)))

    def test_independent_process_controls(self):
        control = [_arm("D") for _ in range(8)]
        aa = self.run_group("AA", control)
        self.assertIsNone(aa["treatment"])
        self.assertFalse(aa["causal"] or aa["absoluteColdProven"])
        self.assertRaises(ValueError, self.run_group, "AB", control)
        arms = [_arm(x) for x in prior.AB]
        arms[0]["ai"][0] += 5
        passed = self.run_group("AB", arms)
        self.assertTrue(passed["perturbation"]["stable"])
        self.assertEqual(passed["treatment"][0][0], -5)
        self.assertFalse(passed["causal"])
        self.assertRaises(ValueError, group, "AB", arms, elapsed=380, matched=True,
                          locks=dict(D=LOCKS["D"], A=("probe", False), B=("other", True)))
        for change in (dict(ai=[1905.1,100,100]), dict(gapMs=250.001)):
            bad = deepcopy(arms)
            bad[0].update(change)
            self.assertFalse(self.run_group("AB", bad)["perturbation"]["stable"])
        for change in (dict(firstMs=1000.01), dict(free=1535), dict(session=arms[1]["session"]),
                       dict(sensors=arms[0]["sensors"][:-1]), dict(environmentApproved=False),
                       dict(uncached=False), dict(freshProcess=False), dict(drained=False),
                       dict(lock=arms[1]["lock"]), dict(lockedFree=[4700]*3+[4957])):
            bad = deepcopy(arms)
            bad[0].update(change)
            self.assertRaises(ValueError, self.run_group, "AB", bad)
        arms[4]["session"] = None
        self.assertRaises(ValueError, self.run_group, "AB", arms)

    def test_exposure_and_position_are_distinct(self):
        arms = [_arm("D") for _ in range(4)]
        for x,order in zip(arms, ("AB", "BA", "BA", "AB")):
            a = x["exports"][0]
            b = dict(a, ev=-.25, signature="b", rpc=490)
            x["exports"] = [a,b] if order=="AB" else [b,a]
        result = self.run_group("repeat", arms)
        self.assertEqual([row[0] for row in result["treatment"]], [-10]*4)
        self.assertEqual([row[0] for row in result["secondMinusFirst"]], [-10,10,10,-10])
        self.assertEqual(result["positionByExposure"], dict(A=(0,)*4,B=(0,)*4))
        self.assertEqual(result["hostSeconds"], [30]*4)
        for change in (dict(cached=True), dict(newPath=False), dict(ev=-.125),
                       dict(verified=False), dict(signature="a"), dict(encode=199)):
            bad = deepcopy(arms)
            bad[2]["exports"][0].update(change)
            self.assertRaises(ValueError, self.run_group, "repeat", bad)

    def test_one_offset_only_before_project_locks(self):
        a, b = prior.prior.screens._attempts()
        a.update(id="aa24-1", stage="triplet", receiptNs=[0, 1, 200*NS],
                 floor=4507, rc=1, points=prior.prior.screens._rows(37, False, 4506))
        points = [[i*5*NS, 4608, 0, 50, True, True, True, 5, True] for i in range(5)]
        b.update(id="aa24-2", stage="complete", receiptNs=[260*NS, 261*NS, 400*NS],
                 floor=4507, elapsedNs=80*NS, hosts=8, done=8, rc=0, handoff=points)

        def run(*seq):
            return prior.receipt("aa24", seq, dims=LARGE, count=8)

        self.assertEqual(run(a,b)["accepted"], 8)
        self.assertRaises(ValueError, run, a, b, b)
        self.assertRaises(ValueError, run, a, dict(b, receiptNs=[260*NS-1, 261*NS, 400*NS]))
        for change in (dict(locked=True), dict(stage="handoff"), dict(stage="query"),
                       dict(drained=False), dict(hosts=1), dict(noOtherFailure=False)):
            self.assertRaises(ValueError, run, dict(a, **change), b)

    def test_phase_precision_and_nesting(self):
        stamps = list(range(16)) + [1050000]*3 + [3000000]*3 + [4000000]
        ai = [1, 2, 1]
        parts = sessions(stamps, ai, 4)
        self.assertEqual(sum(parts), 4000000)
        self.assertEqual(parts[15], 1049985)
        for index, change in ((0,1), (3,1), (18,3000001), (19,3000000.5), (22,4000001)):
            bad = stamps.copy()
            bad[index] = change
            self.assertRaises(ValueError, sessions, bad, ai, 4)
        self.assertRaises(ValueError, sessions, stamps[:-1], ai, 4)
        for offset in (-50000, -50001, 50000, 50001):
            bad = list(range(16)) + [1000000+offset]*3 + [3000000]*3 + [4000000]
            if abs(offset) == 50000:
                self.assertEqual(sum(sessions(bad, ai, 4)), 4000000)
            else:
                self.assertRaises(ValueError, sessions, bad, ai, 4)
        self.assertEqual(segment_ms(ai, 3.85)[3], -.15)
        self.assertRaises(ValueError, segment_ms, ai, 3.8499999)
        for bad in ([1, 2], [1, float("nan"), 1], [1.01, 2, 1], [True, 2, 1]):
            self.assertRaises(ValueError, segment_ms, bad, 6)

    def test_no_missing_interim_and_no_survivors(self):
        good = [[1+i//20, 1+i%20, (i+1)*250000000, 4507, None] for i in range(40)]
        args = dict(stop=None, launches=0, done=0, retry=False, complete=True, drained=True)

        def run(rows, **changes):
            return interim(rows, 4507, **dict(args, **changes))

        self.assertEqual(run(good), "continue")
        for bad in (good[:-1], good[1:], good[:20]+good[19:], good[::-1]):
            self.assertRaises(ValueError, run, bad)
        for i in (0,19,20,39):
            failed = deepcopy(good[:i+1])
            failed[-1][3:] = [4506, "interim-free"]
            self.assertEqual(run(failed, stop="interim-free"), "stopped")
            for change in (dict(retry=True), dict(done=1), dict(complete=False)):
                self.assertRaises(ValueError, run, failed, stop="interim-free", **change)
            failed[-1][3:] = [None, "query"]
            self.assertEqual(run(failed, stop="query"), "stopped")
            failed[-1][3] = 0
            self.assertRaises(ValueError, run, failed, stop="query")
        self.assertEqual(run(good, drained=False), "quarantine")

    def test_model_compile_device_separate(self):
        for b,n,tail in zip(HEIGHTS, (11,6,4,3,3), (21,21,53,85,7)):
            model = geometry(b)
            self.assertEqual(model["rows"], [b]*(n-1)+[tail])
            self.assertEqual(model["fullTraffic"], 9*151404)
            self.assertEqual(model["scratch"], (b+6*n+1)*444)
            self.assertEqual(model["stream"], (5*n,5*n+3,1))
            self.assertEqual(model["fused"], (4*n,4*n+3,1))
            self.assertEqual((model["effective"], model["launched"]), (111,128))
            self.assertEqual(model["state"], (30*(n-1)+2)*444)
            self.assertEqual(model["tailUseful"], tail*444)
            self.assertEqual(model["logical"][0]-model["logical"][1], model["spillOnce"])
            self.assertEqual(sum(geometry(b,7008,4672)["rows"]), 4672)
            off = dict(declared=167, compiled=True, measured=False, parity=False,
                       statistics=False, cpu=True)
            self.assertEqual(pressure(b, **off)["launchDeclaration"], 85504)
            self.assertFalse(pressure(b, **off)["deviceVerified"])
            on = dict(off, declared=b, measured=True, parity=True, statistics=True)
            result = pressure(b, **on)
            self.assertTrue(result["deviceVerified"])
            self.assertFalse(result["physicalBenefitProven"] or result["spillKnown"])
            self.assertEqual(result["perInvocation"], 4*b)
            for change in (dict(declared=b-1), dict(compiled=False),
                           dict(cpu=False), dict(measured=False)):
                self.assertRaises(ValueError, pressure, b, **dict(on, **change))

    def test_tail_order_and_every_float_word(self):
        reference = bytes(151404)
        for b in HEIGHTS:
            rows = [min(b,341-i) for i in range(0,341,b)]
            data = dict(sameInput=True, allActive=True, preciseMix=True,
                        oldAccReadBeforeWrite=True, seams=True, endpoints=True,
                        lowWordsChecked=True, sameArithmetic=True, sameWire=True,
                        dependencies=True, rows=rows)
            for name in ("stream","fused"):
                work = []
                for j in range(len(rows)):
                    work.extend([("A1",j),("A2",j)])
                for j in reversed(range(len(rows))):
                    work.append(("B1",j))
                    if name == "stream":
                        work.extend([("B2",j),("B3",j)])
                    else:
                        work.append(("B23",j))
                data[name] = dict(dispatch=work, output=reference)
            self.assertEqual(offline(b, data, reference), dict(cpu=True, deviceVerified=False))
            for key in ("dependencies", "lowWordsChecked", "seams", "oldAccReadBeforeWrite"):
                self.assertRaises(ValueError, offline, b, dict(data, **{key:False}), reference)
            for name in ("stream", "fused"):
                bad = deepcopy(data)
                bad[name]["dispatch"][-2:] = reversed(bad[name]["dispatch"][-2:])
                self.assertRaises(ValueError, offline, b, bad, reference)
                bad = deepcopy(data)
                bad[name]["output"] = reference[:-1]+bytes([128])
                self.assertRaises(ValueError, offline, b, bad, reference)
