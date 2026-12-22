"""DIR-10 independent witnesses against df5b1cc. Synthetic records only.

No capture, transformation, compiler or device imports. These contracts use
normalized evidence alongside review of the locked source. Fixture flags
are not substitutes for actual pixel comparisons, ownership or gate receipts.
"""
from copy import deepcopy
from fractions import Fraction
import math
from statistics import median
import unittest

import test_dir09_oracle as prior
import test_oracle09c1 as continuation
from test_dir09_oracle import SMALL, LARGE, check, number, flags


def path(event):
    """Distinguish branch selection, release of the last ref and actual reuse."""
    flags(event, ("observed", "noNewWait", "sameBarriers", "sameMath", "safeExit"))
    components = event["components"]
    number(components, 0, 100, True)
    for k in ("sameLayer", "outputAlias", "selected", "sync", "queued", "fits"):
        check(type(event[k]) is bool, "path flags")
    check(len(event["sigma"]) == 3, "RGB")
    sigmas = [number(x, -math.inf, math.inf) for x in event["sigma"]]
    target = (event["sameLayer"] and components == 1 and not event["outputAlias"]
              and all(0 < x < 3 for x in sigmas))
    check(event["selected"] is target, "actual path")
    if not target:
        flags(event, ("original", "noEarlyReset"))
        check(not event.get("claimedReuse"), "fallback credit")
        return "fallback"
    flags(event, ("zeroVisible", "oldNotReadAgain", "horizontalUsesNewLoan"))
    read, vertical, reset, borrow, write = event["sequence"]
    check(all(type(t) is int for t in event["sequence"])
          and 0 < read < vertical < reset < borrow < write, "last read")
    refs = number(event["refsBeforeReset"], 1, math.inf, True)
    check(number(event["refsAfterReset"], 0, math.inf, True) == refs-1, "ownership")
    source, output = event["source"], event["output"]
    for block, loan in (source, output, event["written"]):
        check(type(block) is int and type(loan) is int and 0 < block <= loan, "storage")
    check(output == event["written"] and source[1] < output[1], "loan identity")
    check(not (event["sync"] and event["queued"]), "sync unfinished")
    reused = source[0] == output[0]
    check(event["claimedReuse"] is reused, "reuse claim")
    if reused:
        check(refs == 1 and event["fits"] and event["action"] == 2, "unsafe recycle")
        flags(event, ("uninterrupted", "orderedAccess"))
        return "reused"
    check(event["action"] in (1, 2) and
          (event["action"] == 1) == (output[0] == output[1]), "allocation")
    return "retained" if refs > 1 else "other"


def plain(dims, arms, *, threshold, elapsed, matched, locks, mode="default"):
    """Strict per-pair signs and a single, unrounded ratio of group maxima."""
    check(dims in (SMALL, LARGE) and mode in ("default", "sync", "budget")
          and (dims == LARGE or mode == "default"), "mode")
    check([a["variant"] for a in arms] == list("DCCDDCCD"), "order")
    number(threshold, 4096 if dims == SMALL else 4507, 8192, True)
    number(elapsed, .001, 900)
    check(matched is True and sum(a["elapsedSec"] for a in arms) <= elapsed + .008
          and elapsed < 900, "group")
    pairs = ((0, 1), (3, 2), (4, 5), (7, 6))
    for a in arms:
        flags(a, prior.QUALITY + ("tiff16", "noWarmup", "noExtraClocks", "lockedFixture",
                                  "modeVerified", "instrumentedQualification"))
        check(a["dims"] == dims and a["lock"] == locks[a["variant"]] and a["lock"]
              and a["execution"] == mode and a["nodes"] is None
              and a["batches"] == [] and a["stageRequests"] is None
              and a["budget"] == (24000000 if mode == "budget" else None), "plain")
        prior.protection(a, threshold, 8)
        number(a["heapPeak"], .000001, 8192)
        number(a["exportMs"], .000001, 1000*a["elapsedSec"])
    delta = {k: [arms[j][k]-arms[i][k] for i, j in pairs]
             for k in ("heapPeak", "peak", "free", "shared", "elapsedSec", "exportMs")}
    d, c = [max(Fraction(str(arms[i]["exportMs"])) for i in side) for side in zip(*pairs)]
    passed = (max(delta["heapPeak"]) < 0 and max(delta["peak"]) < 0
              and min(delta["free"]) > 0 and 100*c <= 105*d)
    return dict(mode=mode, passed=passed, tail=c/d, delta=delta, retainDefault=True)


def quality(recipe, arms, comparison, *, matched, elapsed, locks):
    """No requirement that the same two sites dominate a different recipe."""
    check(recipe in ("A", "B") and matched is True
          and [a["variant"] for a in arms] == list("TODC"), "quality")
    for seconds, group in zip(elapsed, (arms[:2], arms[2:]), strict=True):
        number(seconds, .001, 900)
        check(sum(a["elapsedSec"] for a in group) <= seconds + .002 and seconds < 900,
              "deadline")
    for a in arms:
        flags(a, prior.QUALITY + ("tiff16", "fixtureVerified", "recipeVerified"))
        check(a["lock"] == locks[a["variant"]] and a["lock"] and a["dims"] == SMALL
              and a["execution"] == "default" and a["budget"] is None
              and a["recipe"] == recipe, "identity")
        flags(a["regions"], ("edge", "gradient", "saturation", "texture"))
        if recipe == "A":
            flags(a, ("originalFilm", "changedExposure"))
        else:
            flags(a, ("changedFilm", "seedVerified", "grain", "halation", "glare"))
        prior.protection(a, 4096, 8)
        frames = a["exports"]
        if a["variant"] in ("D", "C"):
            flags(a, ("linearSrgb", "exr32", "uncachedExr", "sameHost"))
            check(frames == {} and a["nodes"] is None and a["batches"] == [], "plain EXR")
            continue
        flags(a, ("sameBarriers", "fillVisible", "noPersistentReuse"))
        check(set(frames) == {"tiff"}, "one traced output")
        for record in frames.values():
            flags(record, ("fullFrame", "fresh", "sameComponent", "sourceMatched"))
            for site in (2, 5):
                chosen = a["variant"] == "O"
                life = prior.lifetime(record["edges"], site, chosen, "default")
                check(life["reused"] == chosen, "reuse evidence")
            number(record["submits"], 1, 4096, True)
            number(record["flushes"], 1, 4096, True)
    x, y = (a["exports"]["tiff"] for a in arms[:2])
    check((x["submits"], x["flushes"]) == (y["submits"], y["flushes"])
          and len(arms[0]["batches"]) == len(arms[1]["batches"]) > 0, "sync")
    return prior.quality_fp32(SMALL, **comparison)


def limits(dims, demands12, *, diagnostic=False):
    """Preserve measured lower-tier demand, including every new completed group."""
    check(type(diagnostic) is bool and (not diagnostic or dims == SMALL), "diagnostic tier")
    floor = prior.floor(dims, 1306.03515625, [1522.89453125, 1643, 1523, 2008, 1557, *demands12])
    return (4608 if dims == SMALL and not diagnostic else floor), floor


def attempts(label, receipts, *, floor, count):
    """Never combine attempts. Check request time separately from lock entry."""
    check(1 <= len(receipts) <= 2 and label, "attempts")
    offset = False
    for i, a in enumerate(receipts):
        check(a["id"] == f"{label}-{i+1}", "batch")
        flags(a, ("sealed", "drained", "clean", "fresh", "wholeGate"))
        request, start, end = a["receiptNs"]
        check(all(type(t) is int for t in a["receiptNs"])
              and 0 <= request <= start < end, "receipt")
        if i:
            check(offset and a["offLock"] is True
                  and request - receipts[0]["receiptNs"][-1] >= 60*10**9, "offset")
        complete = prior.terminal(a["state"], a["hosts"], a["done"], count,
                                  stopped=a["state"] != "passed", drained=True, retried=False)
        dense, resource = continuation.screen(a["dense"], True, floor)
        duration = a["dense"][-1][0]
        if dense:
            ok, resource = continuation.screen(a["points"], False, floor)
            duration += a["points"][-1][0] * 10**6
            resource &= all(p[4] and p[5] and p[6] and p[8] and 0 < p[3] < 85 for p in a["dense"])
        else:
            check(not a.get("points"), "triplet without dense")
            ok = False
        if complete:
            check(ok and a["locked"] is True, "admission")
            duration += number(a["elapsedNs"], 1, 900*10**9-1, True)
        check(duration <= end-start, "coverage")
        offset = (not i and a["state"] == "unadmitted" and not ok and resource
                  and a["locked"] is False and a["noOtherFailure"] is True)
    return dict(accepted=count if complete else 0, offset=offset)


def _target():
    return dict(observed=True, noNewWait=True, sameBarriers=True, sameMath=True,
                safeExit=True, components=1, sameLayer=True, outputAlias=False,
                sigma=[.1, 1, 2.999999], selected=True, sync=False, queued=True,
                fits=True, zeroVisible=True, oldNotReadAgain=True,
                horizontalUsesNewLoan=True, sequence=[48, 50, 51, 52, 56],
                refsBeforeReset=1, refsAfterReset=0, source=(4, 8), output=(4, 11),
                written=(4, 11), action=2, claimedReuse=True, uninterrupted=True,
                orderedAccess=True)


def _quality(recipe):
    arms = [prior._arm(tag, "probe", SMALL) for tag in "TODC"]
    for a in arms:
        a.update(tiff16=True, fixtureVerified=True, recipeVerified=True, recipe=recipe,
                 changedFilm=recipe == "B", seedVerified=True, grain=recipe == "B",
                 halation=recipe == "B", glare=recipe == "B", originalFilm=recipe == "A",
                 changedExposure=True, exports={},
                 regions=dict(edge=True, gradient=True, saturation=True, texture=True))
        if a["variant"] in ("T", "O"):
            a["exports"]["tiff"] = dict(fullFrame=True, fresh=True, sameComponent=True,
                                         sourceMatched=True, edges=a["nodes"]["edge"],
                                         submits=3, flushes=1)
        else:
            a.update(linearSrgb=True, uncachedExr=True, exr32=True, sameHost=True)
    return dict(recipe=recipe, arms=arms, locks=prior.LOCKS, matched=True, elapsed=(80, 90),
                comparison=continuation._candidate("float12")["fp32"])


def disturbance(polls, factor):
    """Freeze the clock screen separately from claims about changing a factor."""
    check(factor in ("clock", "submission", "idle", "process"), "factor")
    check([p["role"] for p in polls] == list("ABBABAAB"), "pairs")
    for p in polls:
        flags(p, ("sameD", "sameFixture", "protected", "matched", "freshInferences"))
        check(p["factor"] == factor, "mixed factors")
        is_b = p["role"] == "B"
        check(p["changed"] == ([factor] if is_b else []), "single variable")
        if factor == "idle":
            check(p["extraIdleNs"] == (10**10 if is_b else 0), "idle target")
        if factor == "process":
            check(p["inferences"] == 2 and p["hosts"] == (1 if is_b else 2),
                  "process comparison")
        c = p["cycles"]
        check(len(c) == p["ticks"] and len(c) >= 40 and
              all(type(t) is int and t >= 79000000 for t in c), "cycle coverage")
        number(p["gapMs"], .001, 1000)
        check(len(p["windows"]) >= 8, "missing windows")
        for count, width in p["windows"]:
            number(count, 5, len(c), True)
            number(width, 550, 1000)
    pairs = ((0, 1), (3, 2), (5, 4), (6, 7))
    delta = [median(polls[j]["cycles"]) - median(polls[i]["cycles"]) for i, j in pairs]
    worst = [max(max(polls[i]["cycles"]) for i in side) for side in zip(*pairs)]
    warnings = [sum(polls[i]["gapMs"] > 250 for i in side) for side in zip(*pairs)]
    stable = (max(map(abs, delta)) <= 5000000 and abs(worst[1]-worst[0]) <= 25000000
              and warnings[0] == warnings[1])
    return dict(stable=stable, detailsAllowed=factor == "clock" and stable, causal=False)


def iir_cpu(cases, *, sameArithmetic, reviewed):
    """Necessary offline gate for one small intermediate-component GPU trial."""
    check(sameArithmetic is True and reviewed is True, "independent CPU evidence")
    tail = False
    for c in cases:
        flags(c, ("finite", "sameOrder", "globalSeeds", "stateExact", "seams",
                  "noClobber", "fullCoverage", "preciseAccumulate"))
        w, h, rows = c["width"], c["height"], c["rows"]
        for x in (w, h, rows):
            number(x, 1, math.inf, True)
        n = (h+rows-1)//rows
        check(c["ranges"] == [(r, min(r+rows, h)) for r in range(0, h, rows)], "strips")
        check(c["forward"] == list(range(1, n)) and c["backward"] == list(range(n-2, -1, -1)),
              "checkpoint and carry")
        count = 3*w*h
        number(c["count"], count, count, True)
        number(c["maximum"], 0, 3e-5)
        number(c["outliers"], 0, count, True)
        check(c["outliers"]*100000 <= count, "quantization")
        tail |= rows == 167 and n >= 2 and h % rows != 0
    check(tail, "missing partial 167 strip")
    return dict(smallReview=True, deviceApproved=False, highTierApproved=False)


class Fir(unittest.TestCase):
    def test_two_recipes(self):
        for recipe in "AB":
            g = _quality(recipe)
            self.assertTrue(quality(**g))
            for index, key in ((0, "mask"), (1, "sameBarriers"), (2, "uncachedExr"),
                               (3, "exr32"), (3, "tiff16"), (3, "icc"),
                               (3, "changedExposure" if recipe == "A" else "seedVerified")):
                bad = deepcopy(g)
                bad["arms"][index][key] = False
                self.assertRaises(ValueError, quality, **bad)
            for changes in (dict(maximum=.0000300001), dict(outliers=361),
                            dict(count=35999999), dict(finite=False)):
                self.assertRaises(ValueError, quality, **dict(
                    g, comparison=dict(g["comparison"], **changes)))
            g["arms"][1]["exports"]["tiff"]["edges"] = g["arms"][0]["nodes"]["edge"]
            self.assertRaises(ValueError, quality, **g)

    def test_boundary(self):
        for long_edge, expected in ((6562, True), (6563, False)):
            a = dict(_target(), sigma=[long_edge*16/35000]*3, selected=expected,
                     original=not expected, claimedReuse=expected, noEarlyReset=not expected)
            self.assertEqual(path(a), "reused" if expected else "fallback")
    def test_selected_is_not_reused(self):
        a = _target()
        self.assertEqual(path(a), "reused")
        self.assertEqual(path(dict(a, sync=True, queued=False)), "reused")
        other = dict(a, output=(6, 11), written=(6, 11), claimedReuse=False)
        self.assertEqual(path(other), "other")
        alias = dict(other, refsBeforeReset=2, refsAfterReset=1)
        self.assertEqual(path(alias), "retained")
        self.assertRaises(ValueError, path, dict(alias, claimedReuse=True))
        for change in (dict(refsBeforeReset=2, refsAfterReset=1), dict(sync=True),
                       dict(action=1), dict(fits=False), dict(noNewWait=False),
                       dict(source=(4, 11)), dict(uninterrupted=False),
                       dict(written=(4, 8)), dict(orderedAccess=False),
                       dict(sequence=[48, 50, 52, 51, 56]), dict(observed=False)):
            self.assertRaises(ValueError, path, dict(a, **change))

    def test_guards(self):
        for change in (dict(sameLayer=False), dict(components=0), dict(components=4),
                       dict(outputAlias=True), dict(sigma=[1, 3, .5]),
                       dict(sigma=[1, .5, 0]), dict(sigma=[3, 4, 5])):
            a = dict(_target(), **change)
            self.assertRaises(ValueError, path, a)
            b = dict(a, selected=False, original=True, noEarlyReset=True, claimedReuse=False)
            self.assertEqual(path(b), "fallback")
            self.assertRaises(ValueError, path, dict(b, noEarlyReset=False))
        self.assertRaises(ValueError, path, dict(_target(), sigma=[1, 1, math.nan]))

    def test_per_pair_and_tail(self):
        for dims, mode in ((SMALL, "default"), (LARGE, "default"),
                           (LARGE, "sync"), (LARGE, "budget")):
            g = prior._group("plain", dims)
            del g["kind"]
            g["mode"] = mode
            for a in g["arms"]:
                a.update(tiff16=True, noExtraClocks=True, noWarmup=True,
                         lockedFixture=True, modeVerified=True, instrumentedQualification=True,
                         execution=mode, budget=24000000 if mode == "budget" else None)
            self.assertTrue(plain(**g)["passed"])
            for i, j in ((0, 1), (3, 2), (4, 5), (7, 6)):
                for k in ("peak", "heapPeak", "free"):
                    copy = deepcopy(g)
                    copy["arms"][j][k] = copy["arms"][i][k]
                    self.assertFalse(plain(**copy)["passed"])
                copy = deepcopy(g)
                copy["arms"][j]["exportMs"] += 1e-6
                self.assertFalse(plain(**copy)["passed"])
                copy["arms"][i]["exportMs"] = 1001
                self.assertTrue(plain(**copy)["passed"])
            for change in (dict(directML=False), dict(mask=False), dict(tiff16=False),
                           dict(execution="other"), dict(budget=23999999),
                           dict(rgb16=False), dict(noExtraClocks=False), dict(free=1535),
                           dict(gapMs=1000.001), dict(windows=[(5, 549.999)]*8)):
                copy = deepcopy(g)
                copy["arms"][5].update(change)
                self.assertRaises(ValueError, plain, **copy)


class Isolation(unittest.TestCase):
    def test_dynamic_limits(self):
        self.assertEqual(limits(SMALL, []), (4608, 4096))
        self.assertEqual(limits(SMALL, [], diagnostic=True), (4096, 4096))
        self.assertEqual(limits(LARGE, [2008]), (4507, 4507))
        self.assertEqual(limits(LARGE, [2715.001, 1500]), (4508, 4508))
        self.assertEqual(limits(LARGE, [3100]), (4892, 4892))

    def test_offset_before_request(self):
        a, b = continuation._attempts()
        ns = 10**9
        a.update(id="A-1", receiptNs=[0, 1, 200*ns])
        b.update(id="A-2", receiptNs=[260*ns, 261*ns, 400*ns], elapsedNs=80*ns)
        def compare(items):
            return attempts("A", items, floor=4608, count=2)
        self.assertTrue(compare([a])["offset"])
        self.assertEqual(compare([a, b])["accepted"], 2)
        self.assertRaises(ValueError, compare, [a, dict(b, receiptNs=[260*ns-1, 261*ns, 400*ns])])
        self.assertRaises(ValueError, compare, [a, b, b])
        for change in (dict(locked=True), dict(clean=False), dict(hosts=1),
                       dict(noOtherFailure=False), dict(state="stopped")):
            self.assertRaises(ValueError, compare, [dict(a, **change), b])
        for i, value in ((3, 85), (4, False), (5, False), (6, False), (8, False)):
            bad = deepcopy(a)
            bad["points"][0][i] = value
            self.assertRaises(ValueError, compare, [bad, b])

    def test_single_factor(self):
        arms = [dict(role=t, sameD=True, sameFixture=True, protected=True, matched=True,
                     freshInferences=True, factor="clock", changed=["clock"] if t == "B" else [],
                     ticks=160, windows=[(10, 850)]*8, gapMs=200,
                     cycles=[100000000]*159+[200000000]) for t in "ABBABAAB"]
        b = arms[2]
        b.update(cycles=[105000000]*159+[225000000], gapMs=225)
        self.assertTrue(disturbance(arms, "clock")["detailsAllowed"])
        for change in (dict(cycles=[105000001]*159+[225000000]),
                       dict(cycles=[99000000]*159+[225000001], gapMs=225.000001)):
            group = deepcopy(arms)
            group[2].update(change)
            self.assertFalse(disturbance(group, "clock")["detailsAllowed"])
        arms[0].update(gapMs=250, cycles=[100000000]*159+[250000000])
        b.update(gapMs=250.000001, cycles=[100000000]*159+[250000001])
        self.assertFalse(disturbance(arms, "clock")["stable"])
        b.update(changed=["clock", "submission"])
        self.assertRaises(ValueError, disturbance, arms, "clock")

    def test_cpu_before_vulkan(self):
        c = dict(width=17, height=335, rows=167, ranges=[(0, 167), (167, 334), (334, 335)],
                 forward=[1, 2], backward=[1, 0], count=17*335*3, maximum=0, outliers=0,
                 finite=True, sameOrder=True, globalSeeds=True, stateExact=True, seams=True,
                 noClobber=True, fullCoverage=True, preciseAccumulate=True)
        auth = dict(sameArithmetic=True, reviewed=True)
        self.assertFalse(iir_cpu([c], **auth)["deviceApproved"])
        for change in (dict(backward=[0, 1]), dict(forward=[1]), dict(globalSeeds=False),
                       dict(stateExact=False), dict(seams=False), dict(maximum=math.nan),
                       dict(outliers=1), dict(ranges=c["ranges"][:-1])):
            self.assertRaises(ValueError, iir_cpu, [dict(c, **change)], **auth)
        self.assertRaises(ValueError, iir_cpu, [c], sameArithmetic=True, reviewed=False)
