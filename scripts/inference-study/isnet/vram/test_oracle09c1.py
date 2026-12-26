"""DIR09-CONT1 independent decision witnesses against 4e757fe.

Only normalized synthetic records. No driver, device, clock or file access.
The previous independent oracle supplies the unchanged protection, frame,
quality and pair checks. A successful numerical decision still needs review
of deployment, source, collection and the gate receipts before another run.
"""
from copy import deepcopy
from fractions import Fraction
from statistics import median
import unittest

import test_dir09_oracle as old
from test_dir09_oracle import SMALL, LARGE, check, flags, number


CHAIN = ("float12", "plain12", "probe24", "sync24", "budget24", "float24", "plain24")
ORDERS = dict(old.ORDERS, float="DC")
NS = 10**9


def limits(label, demands12=()):
    """Independent D diagnostic never consumes a candidate slot."""
    check(label in (*CHAIN, "diagnostic12"), "scope")
    if label.endswith("12"):
        return (4096 if label == "diagnostic12" else 4608), 4096
    line = old.floor(LARGE, 1306.03515625, [1522.89453125, 1643, *demands12])
    return line, line


def screen(rows, dense, floor):
    """Return (eligible, exhausted by resource shortage alone).

    Dense timestamps are ns; the legacy triplet uses ms. No post-deadline
    restart. Its last point may finish beyond 180 s. A failed safety check
    cannot be reclassified as natural pressure to justify another attempt.
    """
    unit, n = (NS, 12) if dense else (1000, 3)
    last, streak, resource_only, shortage = 0, [], True, False
    check(type(rows) is list and rows, "missing screen")
    for i, row in enumerate(rows):
        check(last < 180 * unit and len(row) == 9, "expired")
        ts, free, gpu, temp, ac, disk, clear, cpu, unlocked = row
        number(ts, 0, 182 * NS if dense else 187000, True)
        number(ts - last, (unit if dense else 5000) if i else 0,
               2 * unit if dense else 7000, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(cpu, 0, 100)
        number(temp, 0, 150, True)
        check(all(type(x) is bool for x in (ac, disk, clear, unlocked)), "sensor")
        safe = ac and disk and clear and unlocked and 0 < temp < 85
        resource_only &= safe
        light = (free >= (4096 if dense else floor) and gpu < (15 if dense else 30)
                 and cpu < (30 if dense else 40))
        shortage |= not light
        streak = (streak + [free])[-n:] if safe and light else []
        stable = not dense or not streak or max(streak) - min(streak) <= 256
        shortage |= not stable
        if len(streak) == n and stable and (not dense or ts <= 180 * unit):
            check(i + 1 == len(rows), "extra point")
            return True, False
        last = ts
    check(last >= 180 * unit, "incomplete")
    return False, resource_only and shortage


def schedule(label, attempts, demands12=()):
    """One initial batch and at most one new batch, never a splice.

    acquired/released are integer ns in one receipt timeline. Each attempt
    retains its own original dense and triplet points and sealed identity.
    """
    floor, _ = limits(label, demands12)
    check(1 <= len(attempts) <= 2, "attempt count")
    count = len(ORDERS[label[:-2]])
    retry = False
    for i, a in enumerate(attempts):
        flags(a, ("sealed", "clean", "drained", "fresh", "wholeGate"))
        check(a["label"] == label and type(a["id"]) is str and a["id"], "identity")
        check(type(a["acquired"]) is int and type(a["released"]) is int
              and 0 <= a["acquired"] < a["released"], "receipt")
        if i:
            first = attempts[0]
            check(retry and a["id"] != first["id"] and a["offLock"] is True
                  and a["acquired"] - first["released"] >= 60 * NS, "offset")
        complete = old.terminal(a["state"], a["hosts"], a["done"], count,
                                stopped=a["state"] != "passed", drained=a["drained"],
                                retried=False)
        eligible, resource = screen(a["dense"], True, floor)
        if eligible:
            eligible, resource = screen(a["points"], False, floor)
            resource &= all(x[4] and x[5] and x[6] and x[8] and 0 < x[3] < 85
                            for x in a["dense"])
        else:
            check(not a.get("points"), "skipped dense")
        check(not complete or (eligible and a["locked"] is True), "unqualified")
        if a["state"] == "unadmitted":
            check(not eligible and a["locked"] is False, "post-admission failure")
        retry = (i == 0 and a["state"] == "unadmitted" and resource
                 and a["resourceOnly"] is True and a["noOtherFailure"] is True)
    return dict(accepted=count if complete else 0, offset=retry)


def candidate(label, group, demands12=()):
    """Normalized observations; D/C carry no inferred submission timings."""
    check(label in CHAIN, "candidate")
    kind, dims = label[:-2], SMALL if label.endswith("12") else LARGE
    check(group["dims"] == dims and group["kind"] == kind
          and group["threshold"] == limits(label, demands12)[1], "line")
    flags(group, ("deviceLossRejected", "lockedDeployments", "noWarmup", "matched"))
    arms = group["arms"]
    check([a["variant"] for a in arms] == list(ORDERS[kind]), "order")
    for a in arms:
        flags(a, ("tiff16", "uncached", "icc", "orientation"))
    if kind == "float":
        number(group["elapsed"], .001, 900)
        check(sum(a["elapsedSec"] for a in arms) <= group["elapsed"] + .002
              and group["elapsed"] < 900, "deadline")
        for a in arms:
            old.protection(a, group["threshold"], 8)
            flags(a, old.QUALITY + ("linearSrgb", "uncachedExr", "fullRgb32", "sameHost"))
            check(a["lock"] == group["locks"][a["variant"]] and a["lock"]
                  and a["dims"] == dims and a["execution"] == "default" and a["budget"] is None
                  and a["nodes"] is None and a["batches"] == [] and a["stageRequests"] is None
                  and a["ev"] == -.25, "precision scope")
        return old.quality_fp32(dims, **group["fp32"])
    result = old.compare(**{k: group[k] for k in
                           ("kind", "dims", "arms", "threshold", "elapsed", "matched", "locks")})
    if kind == "plain":
        return result["deviceBenefit"]
    return result["requestPass"] and all(all(pair) for pair in result["actualReuse"])


def next_batch(decisions, *, prior, locked):
    """Only an independently accepted prefix can advance. No product switch."""
    check(prior is True and locked is True and len(decisions) <= len(CHAIN), "prerequisites")
    for i, (name, measured, reviewed) in enumerate(decisions):
        check(name == CHAIN[i] and type(measured) is bool and type(reviewed) is bool, "chain")
        if not (measured and reviewed):
            check(i == len(decisions) - 1, "after veto")
            return None
    return CHAIN[len(decisions)] if len(decisions) < len(CHAIN) else None


def diagnostic(arms, *, elapsed, matched, lock):
    """Same D in both arms. B clocks are normalized to one monotonic ns axis.

    Each B tick contains (wait start, wake, end, cpu before, cpu after,
    optional extra-check telemetry). Unsupported readings stay None.
    Never infer scheduler activity just by subtracting CPU from wall time.
    """
    check([a["variant"] for a in arms] == list("ABBABAAB") and matched is True
          and type(lock) is str and lock, "diagnostic")
    number(elapsed, .001, 900)
    check(sum(a["elapsedSec"] for a in arms) <= elapsed + .008 and elapsed < 900, "time")
    warnings, cycles, validation = [], [], []
    for a in arms:
        flags(a, old.QUALITY + ("tiff16", "noAddedWait", "sameD"))
        warnings.append(old.protection(a, 4096, 8))
        detailed = a["variant"] == "B"
        check(a["lock"] == lock and a["dims"] == SMALL and a["execution"] == "default"
              and a["nodes"] is None and a["batches"] == [] and a["budget"] is None
              and a["extraClock"] is detailed, "scope")
        number(a["externalCpu"], 0, 40)
        check(a["externalCpu"] < 40, "external load")
        number(a["exportMs"], .001, 1000 * a["elapsedSec"])
        c = a["cycleNs"]
        check(len(c) == a["ticks"] and all(type(t) is int and 79000000 <= t for t in c)
              and sum(c) <= a["elapsedSec"] * NS, "coverage")
        missing = a["missing"]
        check(type(missing) is list and sorted(set(missing)) == missing and
              all(type(i) is int and 0 <= i < len(c) for i in missing), "missing")
        valid, end = [], 0
        for i, cycle in enumerate(c):
            end += cycle
            if i not in missing:
                valid.append(end)
        check(len(valid) >= 40 and
              abs(max(y-x for x, y in zip(valid, valid[1:])) - a["gapMs"]*10**6) <= len(c),
              "valid gap")
        cycles.append(c)
        if not detailed:
            check(a.get("detail") is None, "altered A")
            continue
        d = a["detail"]
        check(len(d["ticks"]) == len(c), "detailed coverage")
        previous = cpu = extra = 0
        for i, (start, wake, end, before, after, telemetry) in enumerate(d["ticks"]):
            check(all(type(x) is int for x in (start, wake, end, before, after))
                  and previous <= start < wake <= end and wake - start >= 79000000
                  and cpu <= before <= after and end - start <= c[i] + 2
                  and (not i or abs(end - previous - c[i]) <= 2), "tick clock")
            if telemetry is not None:
                extra += 1
                stamp, mhz, mw = telemetry
                number(stamp, wake, end, True)
                for value in (mhz, mw):
                    if value is not None:
                        check(type(value) is int and value > 0, "unknown sensor")
            previous, cpu = end, after
        check(extra + len(c) + 1 == a["calls"] and d["ticks"][0][-1] is not None,
              "extra checks")
        infer, inferred, enter, reply, verified = d["marks"]
        check(all(type(t) is int for t in d["marks"])
              and d["ticks"][0][0] <= infer < inferred <= enter < reply < verified <= previous,
              "marks")
        check(0 <= reply - enter - a["exportMs"] * 10**6 + 2 <= 5000000, "RPC duration")
        validation.append([i for i, t in enumerate(d["ticks"])
                           if max(t[2] - c[i], reply) < min(t[2], verified)])
    pairs = [(0, 1), (3, 2), (5, 4), (6, 7)]
    delta = [median(cycles[b]) - median(cycles[a]) for a, b in pairs]
    worst = [max(max(cycles[p[j]]) for p in pairs) for j in (0, 1)]
    warned = [sum(warnings[p[j]] for p in pairs) for j in (0, 1)]
    stable = (max(map(abs, delta)) <= 5000000 and abs(worst[1] - worst[0]) <= 25000000
              and warned[0] == warned[1])
    timing = {key: [Fraction(str(arms[b][key])) - Fraction(str(arms[a][key]))
                    for a, b in pairs] for key in ("elapsedSec", "exportMs")}
    return dict(stable=stable, warnings=warned, deltaNs=delta, worstNs=worst, timing=timing,
                validationOverlap=validation if stable else None, causal=False)


def _rows(count, dense, free):
    return [[i * (NS if dense else 5000), free, 0, 50, True, True, True, 5, True]
            for i in range(count)]


def _attempts():
    a = dict(id="one", label="float12", acquired=0, released=200*NS,
             state="unadmitted", hosts=0, done=0, resourceOnly=True, noOtherFailure=True,
             clean=True, drained=True, sealed=True, fresh=True, wholeGate=True, locked=False,
             dense=_rows(12, True, 4096), points=_rows(37, False, 4607))
    b = dict(deepcopy(a), id="two", acquired=260*NS, released=460*NS, offLock=True,
             state="passed", hosts=2, done=2, locked=True, resourceOnly=False,
             points=_rows(3, False, 4608))
    return [a, b]


def _candidate(label):
    dims = SMALL if label.endswith("12") else LARGE
    kind = label[:-2]
    if kind == "float":
        g = old._group("plain", dims)
        g.update(kind=kind, arms=g["arms"][:2],
                 fp32=dict(maximum=.00003, count=3*dims[0]*dims[1], outliers=360,
                           finite=True, linear=True, uncached=True, sameRecipe=True,
                           isolated=True, orientation=True, icc=True))
        for a in g["arms"]:
            a.update(linearSrgb=True, uncachedExr=True, fullRgb32=True, sameHost=True, ev=-.25)
    else:
        g = old._group(kind, dims)
    for a in g["arms"]:
        a["tiff16"] = True
    g.update(deviceLossRejected=True, lockedDeployments=True, noWarmup=True)
    return g


def _diagnostic():
    arms = [old._arm(tag, "diagnostic", SMALL) for tag in "ABBABAAB"]
    for a in arms:
        a.update(noAddedWait=True, tiff16=True, sameD=True, externalCpu=5, calls=281,
                 missing=[0])
        if a["variant"] == "B":
            ticks = []
            t = 0
            for i, cycle in enumerate(a["cycleNs"]):
                sensor = (t + 85000000, 1200, None) if i % 6 == 0 else None
                ticks.append((t, t + 80000000, t + cycle, 0, 0, sensor))
                t += cycle
            a["detail"] = dict(ticks=ticks, marks=[4*NS, 6*NS, 12*NS, 13*NS, 14*NS])
    return dict(arms=arms, elapsed=300, matched=True, lock=old.LOCKS["D"])


class Continuation(unittest.TestCase):
    def test_offsets_and_terminal_failures(self):
        a, b = _attempts()
        self.assertTrue(schedule("float12", [a])["offset"])
        self.assertEqual(schedule("float12", [a, b]), dict(accepted=2, offset=False))
        for key, value in (("id", "one"), ("offLock", False), ("acquired", 260*NS-1),
                           ("label", "plain12"), ("fresh", False), ("done", 1),
                           ("points", _rows(37, False, 4607))):
            self.assertRaises(ValueError, schedule, "float12", [a, dict(b, **{key: value})])
        for change in (dict(clean=False), dict(drained=False), dict(locked=True),
                       dict(hosts=1), dict(state="stopped"), dict(noOtherFailure=False),
                       dict(resourceOnly=False), dict(points=a["points"][:-1])):
            self.assertRaises(ValueError, schedule, "float12", [dict(a, **change), b])
        denied = dict(deepcopy(a), id="two", offLock=True, acquired=260*NS, released=460*NS)
        self.assertEqual(schedule("float12", [a, denied]), dict(accepted=0, offset=False))
        self.assertRaises(ValueError, schedule, "float12", [a, denied, b])
        for k, v in ((3, 85), (4, False), (5, False), (6, False), (8, False)):
            unsafe = deepcopy(a)
            unsafe["points"][0][k] = v
            self.assertFalse(schedule("float12", [unsafe])["offset"])
        for k, v in ((2, 30), (7, 40)):
            busy = _rows(37, False, 4700)
            for row in busy:
                row[k] = v
            self.assertTrue(schedule("float12", [dict(a, points=busy)])["offset"])

    def test_screens(self):
        a, b = _attempts()
        self.assertTrue(schedule("float12", [dict(a, dense=_rows(181, True, 4095),
                                                 points=[])])["offset"])
        last = _rows(181, True, 4095)
        for row in last[-12:]:
            row[1] = 4096
        self.assertTrue(screen(last, True, 4608)[0])
        last[-1][0] += 1
        self.assertFalse(screen(last, True, 4608)[0])
        self.assertRaises(ValueError, screen, b["points"] + [[15000] + b["points"][0][1:]],
                          False, 4608)
        self.assertEqual(limits("plain12"), (4608, 4096))
        self.assertEqual(limits("probe24", [2715.01]), (4508, 4508))
        self.assertEqual(limits("probe24", [3000]), (4792, 4792))

    def test_precision_and_protection(self):
        for label in ("float12", "float24"):
            g = _candidate(label)
            boundary = g["fp32"]["count"] // 100000
            g["fp32"]["outliers"] = boundary
            self.assertTrue(candidate(label, g))
            for change in (dict(outliers=boundary+1), dict(maximum=.000030000001),
                           dict(count=3), dict(maximum=float("nan")), dict(finite=False),
                           dict(icc=False), dict(isolated=False), dict(linear=False)):
                self.assertRaises(ValueError, candidate, label,
                                  dict(g, fp32=dict(g["fp32"], **change)))
            for change in (dict(uncachedExr=False), dict(ev=0), dict(sameHost=False),
                           dict(tiff16=False), dict(rgb16=False), dict(firstMs=1000.01),
                           dict(free=1535), dict(calls=240), dict(gapMs=1000.01),
                           dict(windows=[(5, 549.99)]*8), dict(drained=False)):
                bad = deepcopy(g)
                bad["arms"][1].update(change)
                self.assertRaises(ValueError, candidate, label, bad)

    def test_chain_and_veto(self):
        decisions = []
        auth = dict(prior=True, locked=True)
        for label in CHAIN:
            self.assertEqual(next_batch(decisions, **auth), label)
            self.assertTrue(candidate(label, _candidate(label)))
            for pair in ((False, True), (True, False)):
                self.assertIsNone(next_batch([*decisions, (label, *pair)], **auth))
            decisions.append((label, True, True))
        self.assertIsNone(next_batch(decisions, **auth))
        self.assertRaises(ValueError, next_batch, decisions[1:], **auth)
        self.assertRaises(ValueError, next_batch, [("float12", False, True), decisions[1]], **auth)
        self.assertRaises(ValueError, next_batch, [], prior=True, locked=False)
        self.assertRaises(ValueError, candidate, "probe24", _candidate("probe24"), [3020])

    def test_submission_and_reuse(self):
        for name in ("sync24", "budget24", "probe24"):
            for change in (dict(fillVisible=False), dict(sameBarriers=False),
                           dict(batches=[1]), dict(budget=23999999), dict(execution="other")):
                g = _candidate(name)
                g["arms"][1].update(change)
                self.assertRaises(ValueError, candidate, name, g)
        g = _candidate("probe24")
        edges = g["arms"][2]["nodes"]["edge"]
        edges[6][4] = edges[9][4] = 199
        self.assertFalse(candidate("probe24", g))
        g = _candidate("probe24")
        arm = g["arms"][2]
        other = arm["nodes"]["req"][7]
        for k in (4, 5, 9):
            other[k] = arm["stageRequests"][0] + 4097
        self.assertFalse(candidate("probe24", g))

    def test_each_plain_pair_and_global_tail(self):
        for name in ("plain12", "plain24"):
            for i, j in ((0, 1), (3, 2), (4, 5), (7, 6)):
                self.assertEqual(ORDERS["plain"][i] + ORDERS["plain"][j], "DC")
                for k in ("heapPeak", "peak", "free"):
                    g = _candidate(name)
                    g["arms"][j][k] = g["arms"][i][k]
                    self.assertFalse(candidate(name, g))
                g = _candidate(name)
                g["arms"][j]["exportMs"] += .000001
                self.assertFalse(candidate(name, g))
                g["arms"][0]["exportMs"] = 1001
                self.assertTrue(candidate(name, g))
            # C6 beats D4, but not its own control D7. Pooling can hide this.
            g = _candidate(name)
            g["arms"][4]["peak"] = 2800
            g["arms"][6]["peak"] = 2501
            self.assertFalse(candidate(name, g))

    def test_disturbance_first(self):
        g = _diagnostic()
        report = diagnostic(**g)
        self.assertTrue(report["stable"])
        self.assertFalse(report["causal"])
        self.assertEqual(report["validationOverlap"], [list(range(130, 140))]*4)
        a = g["arms"][3]
        a["cycleNs"] = [95000000]*239 + [225000000]
        a["gapMs"] = 225
        self.assertTrue(diagnostic(**g)["stable"])
        a["cycleNs"] = [94999999]*239 + [225000000]
        self.assertIsNone(diagnostic(**g)["validationOverlap"])
        for ns, ok in ((275000000, True), (275000001, False)):
            group = _diagnostic()
            arm = group["arms"][0]
            arm["cycleNs"][-1] = ns
            arm["gapMs"] = ns / 10**6
            self.assertFalse(diagnostic(**group)["stable"])
            arm["cycleNs"][0] = ns
            arm["cycleNs"][-1] = 250000000
            arm["gapMs"] = 250
            self.assertEqual(diagnostic(**group)["stable"], ok)

    def test_diagnostic_integrity(self):
        for field, value in ((0, 2000000), (1, 100), (2, 2), (3, 1000),
                             (5, (85000000, 1200, 0)), (5, None)):
            g = _diagnostic()
            rows = g["arms"][1]["detail"]["ticks"]
            rows[0] = list(rows[0])
            rows[0][field] = value
            self.assertRaises(ValueError, diagnostic, **g)
        g = _diagnostic()
        g["arms"][7]["detail"]["marks"][-1] = 13*NS
        self.assertRaises(ValueError, diagnostic, **g)
