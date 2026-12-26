"""DIR-09 independent synthetic witnesses, frozen against 765ac5a.

No driver imports, clocks, files or devices. These are normalized evidence
contracts, not a wire format. Source review and the acquisition lock are
necessary for facts the counters cannot establish (ownership, shader order,
comparison of private in-memory pixels, barriers, absence of warmup).
Never manufacture those facts from a numeric pass.
"""

from copy import deepcopy
from fractions import Fraction
import math
from statistics import median
import unittest


SMALL = (4000, 3000)
LARGE = (6000, 4000)
ORDERS = dict(probe="TOOT", sync="TO", budget="TO", plain="DCCDDCCD",
              diagnostic="ABBABAAB")
SAFETY = ("sealedBefore", "sealedAfter", "exclusive", "dualLocks", "dense",
          "preselection", "prechecks", "freshDirectory", "power", "disk",
          "cpuGpuTemp", "stopClear", "ownedPidOnly", "freshChecks", "samePdh",
          "deadlines", "noDeviceLoss", "drained", "clean")
QUALITY = ("directML", "oneInference", "release", "noFallback", "vulkan",
           "uncached", "mask", "preview", "rgb16", "icc", "orientation",
           "fullSize", "sameRecipe", "sameInput", "noExtraSync")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(x, low, high, integer=False):
    check(type(x) is int or (not integer and type(x) is float and math.isfinite(x)), "number")
    check(low <= x <= high, "range")
    return x


def flags(record, fields):
    check(all(record.get(k) is True for k in fields), "missing evidence")


def floor(dims, d4, demands12):
    check(dims in (SMALL, LARGE), "tier")
    number(d4, 1, 8192)
    if dims == SMALL:
        return 4096
    check(bool(demands12), "missing 12 MP evidence")
    return max(4507, math.ceil(1792 + max(2715, d4, *(number(x, 1, 8192) for x in demands12))))


def terminal(state, launched, accepted, expected, *, stopped, drained, retried):
    """A stop seals even earlier good arms. An unconfirmed exit is quarantined."""
    check(drained is True and retried is False, "quarantine or retry")
    number(expected, 1, 8, True)
    number(launched, 0, expected, True)
    number(accepted, 0, expected, True)
    if state == "passed":
        check(stopped is False and accepted == launched == expected, "partial")
        return True
    check(state in ("unadmitted", "stopped") and stopped is True and not accepted
          and (state != "unadmitted" or not launched), "surviving arms")
    return False


def protection(arm, threshold, windows):
    flags(arm, SAFETY)
    number(arm["pre"], threshold, 8192, True)
    number(arm["free"], 1536, arm["pre"], True)
    number(arm["elapsedSec"], 0.000001, 240)
    number(arm["peak"], 0.000001, 6144)
    number(arm["shared"], 0, 2048)
    number(arm["working"], 0.000001, 6144)
    number(arm["adapters"], 1, 1, True)
    number(arm["waitMs"], 2000, 240000)
    number(arm["firstMs"], 0.000001, 1000)
    gap = number(arm["gapMs"], 0.000001, 1000)
    check(len(arm["windows"]) == windows, "missing window")
    for count, span in arm["windows"]:
        number(count, 5, 100000, True)
        number(span, 550, 1000)
        check(span <= (count - 1) * gap + 0.00001, "impossible span")
    ticks = number(arm["ticks"], 5 * windows, 100000, True)
    number(arm["calls"], ticks + 2, 2 * ticks + 1, True)
    return gap > 250


def startup(variant, attempts, lock):
    """First-use O and C each get one isolated hello, never an image or a retry."""
    check(variant in ("O", "C") and len(attempts) == 1, "cold scope")
    a = attempts[0]
    check(a["variant"] == variant and type(lock) is str and lock
          and a["before"] == a["after"] == lock, "deployment")
    check(a["rpc"] == ["hello", "shutdown"] and a["cold"] is True
          and a["chronology"] is True and a["warmup"] is False, "first use")
    check(not protection(a, 4096, 1), "registration gap")
    return dict(variant=variant, lock=lock, calibrated=False)


def quality_fp32(dims, count, maximum, outliers, *, finite, linear, uncached,
                 sameRecipe, isolated, orientation, icc):
    check(dims in (SMALL, LARGE), "tier")
    flags(locals(), ("finite", "linear", "uncached", "sameRecipe", "isolated", "orientation", "icc"))
    expected = 3 * math.prod(dims)
    number(count, expected, expected, True)
    number(maximum, 0, 3e-5)
    number(outliers, 0, count, True)
    check(outliers * 100000 <= count, "FP32 outlier fraction")
    return True


def lifetime(edges, site, candidate, mode):
    """Decode DIR-06 Edge records. Release is logged BEFORE the last decrement.

    Only full-size nonpersistent loans are represented. A borrow from another
    storage can be safe but cannot prove reuse of the consumed input.
    """
    check(site in (2, 5) and mode in ("default", "sync", "budget")
          and type(candidate) is bool and 0 < len(edges) <= 512, "site")
    last = 0
    for row in edges:
        check(len(row) == 11 and all(type(v) is int and v >= 0 for v in row), "edge")
        seq, node, _, action, block, loan, refs, queued, _, _, read = row
        check(last < seq and node < 12 and 1 <= action <= 5 and 0 < block <= loan
              and refs > 0 and queued <= 1 and read <= seq, "event")
        if action in (3, 5):
            check(queued == 1 and (action != 3 or read == seq), "unmarked access")
        if action in (1, 2):
            check(refs == 1 and read == 0 and (action == 1) == (block == loan)
                  and not (queued and (action == 1 or mode == "sync")), "loan state")
        last = seq
    rows = [e for e in edges if e[1] == site]
    check(all(e[2] == 0 for e in rows), "multiple components")
    alloc = [e for e in rows if e[3] <= 2]
    writes = [e for e in rows if e[3] == 5]
    check(len(alloc) == 3 and len(writes) == 2, "FIR shape")
    acc, temp, output = alloc
    vertical, horizontal = writes
    check(vertical[4:6] == temp[4:6] and horizontal[4:6] == output[4:6]
          and temp[0] < vertical[0] < horizontal[0] and output[0] < horizontal[0],
          "wrong output")
    before = [e for e in rows if e[3] == 3 and e[0] < vertical[0]]
    between = [e for e in rows if e[3] == 3 and vertical[0] < e[0] < horizontal[0]]
    check(len(before) == len(between) == 2 and before[1][4:6] == acc[4:6]
          and between[0][4:6] == temp[4:6] and between[1][4:6] == acc[4:6], "axes")
    old = before[0]
    check(len({old[4], acc[4], temp[4]}) == 3 and output[4] not in (acc[4], temp[4])
          and len({old[5], acc[5], temp[5], output[5]}) == 4, "alias")
    releases = [e for e in edges if e[3] == 4 and e[5] == old[5]]
    check(len(releases) == 1, "missing final release")
    rel = releases[0]
    check(rel[1] == site and rel[4] == old[4] and rel[6] == 1 and rel[10] == old[0]
          and not any(e[5] == old[5] and e[0] > old[0] and e != rel for e in edges),
          "old loan still used")
    if candidate:
        check(vertical[0] < rel[0] < output[0] < between[0][0], "not consumed")
    else:
        check(output[0] < old[0] and horizontal[0] < rel[0] and output[4] != old[4],
              "modified control")
    check(output[5] > max(old[5], temp[5], acc[5])
          and not any(e[5] == output[5] and e[0] < output[0] for e in edges)
          and not any(e[4] == output[4] and output[0] < e[0] < horizontal[0]
                      for e in edges), "stale output")
    reused = output[4] == old[4]
    if reused:
        check(output[3] == 2 and not any(e[4] == old[4] and rel[0] < e[0] < output[0]
                                       for e in edges), "wrong borrow")
    return dict(lastRead=old[0], release=rel[0], queued=rel[7],
                allocation=output[0], write=horizontal[0], reused=reused)


def frame(nodes, dims, candidate, mode, stage_requests):
    """Use every request site, including work outside film and between stages."""
    check(dims in (SMALL, LARGE), "FIR tier")
    plane = 12 * math.prod(dims)
    check(len(nodes["frame"]) == 1, "frame")
    size, count, submits, flushes = nodes["frame"][0]
    number(size, plane, plane, True)
    number(count, len(nodes["edge"]), len(nodes["edge"]), True)
    for value in (submits, flushes):
        number(value, 0, 4096, True)
    req = {}
    for p in nodes["req"]:
        check(len(p) == 15 and all(type(x) is int and x >= 0 for x in p), "point")
        check(p[0] < 12 and p[0] not in req and p[2] > 0 and 0 <= p[4] <= p[5]
              and sum(p[5:9]) <= p[9] and p[14] <= submits, "scope")
        req[p[0]] = p[4]
    check(set(range(1, 8)) | {9, 11} <= set(req), "sites")
    check(list(stage_requests) == [max(req.get(i, 0) for i in range(8)), req[9], req[11]],
          "stage disagreement")
    peak = max(req.values())
    if not candidate:
        coefficient = 24 * (1 + int(48 * max(dims) / 35000 + 0.5))
        check(abs(peak - 8 * plane - coefficient) <= 4096
              and {k for k, v in req.items() if v == peak} == {2, 5}, "control attribution")
    life = [lifetime(nodes["edge"], site, candidate, mode) for site in (2, 5)]
    return dict(request=peak, life=life, submits=submits, flushes=flushes)


def compare(kind, dims, arms, *, threshold, elapsed, matched, locks):
    """Each input arm is normalized separately. Plain D/C have no transfer clocks.

    A/B denotes the same stock D without/with extra sampler instrumentation.
    Diagnostic cycleNs covers every attempted poll, including missing counters.
    """
    check(kind in ORDERS and dims in (SMALL, LARGE), "scope")
    order = ORDERS[kind]
    check("".join(a["variant"] for a in arms) == order and len(arms) == len(order)
          and all(len(a["variant"]) == 1 for a in arms), "sequence")
    check(matched is True and 0 < number(elapsed, 0, 900) < 900, "comparison or time")
    number(threshold, 4096 if dims == SMALL else 4507, 8192, True)
    check(sum(a["elapsedSec"] for a in arms) <= elapsed + .001 * len(arms), "elapsed")
    traced = kind in ("probe", "sync", "budget")
    mode = kind if kind in ("sync", "budget") else "default"
    warnings, frames, cycles = [], [], []
    for a in arms:
        tag = a["variant"]
        name = "D" if kind == "diagnostic" else tag
        check(name in locks and type(locks[name]) is str and locks[name]
              and locks[name] == a["lock"] and a["dims"] == dims, "identity")
        check(a["execution"] == mode and a["budget"] == (24000000 if kind == "budget" else None),
              "execution")
        flags(a, QUALITY)
        warnings.append(protection(a, threshold, 8))
        number(a["exportMs"], .000001, 1000 * a["elapsedSec"])
        number(a["heapPeak"], .000001, 8192)
        if traced:
            flags(a, ("sameBarriers", "fillVisible", "singleFir", "noPersistentReuse"))
            check(type(a["batches"]) is list and 0 < len(a["batches"]) <= 4096
                  and all(type(x) is int and 0 <= x <= 4096 for x in a["batches"])
                  and max(a["batches"]) > 0, "submits")
            frames.append(frame(a["nodes"], dims, tag == "O", mode, a["stageRequests"]))
        else:
            check(a["nodes"] is None and a["batches"] == [] and a["stageRequests"] is None,
                  "instrumentation")
        if kind == "diagnostic":
            check(dims == LARGE and a["extraClock"] is (tag == "B"), "clock")
            ns = a["cycleNs"]
            check(len(ns) == a["ticks"] and all(type(x) is int and x > 0 for x in ns),
                  "cycle coverage")
            cycles.append(ns)

    pairs = [(i, i + 1) if order[i] == order[0] else (i + 1, i)
             for i in range(0, len(order), 2)]
    result = dict(warnings=warnings, deviceBenefit=False, retainDefault=True)
    if traced:
        drops = []
        for i, j in pairs:
            t, o = frames[i], frames[j]
            check(len(arms[i]["batches"]) == len(arms[j]["batches"])
                  and (t["submits"], t["flushes"]) == (o["submits"], o["flushes"]),
                  "changed submits or flushes")
            drops.append(t["request"] - o["request"])
        result.update(drops=drops, frames=frames,
                      requestPass=min(drops) >= 12 * math.prod(dims) - 4096,
                      actualReuse=[[x["reused"] for x in frames[j]["life"]] for _, j in pairs])
    elif kind == "plain":
        ok = all(arms[j]["heapPeak"] < arms[i]["heapPeak"] and arms[j]["peak"] < arms[i]["peak"]
                 and arms[j]["free"] > arms[i]["free"] for i, j in pairs)
        old = max(Fraction(str(arms[i]["exportMs"])) for i, _ in pairs)
        new = max(Fraction(str(arms[j]["exportMs"])) for _, j in pairs)
        ok = ok and new * 100 <= old * 105
        result.update(deviceBenefit=ok, retainDefault=not ok, tailRatio=new / old)
    else:
        deltas = [median(cycles[j]) - median(cycles[i]) for i, j in pairs]
        worst = [max(max(cycles[p[k]]) for p in pairs) for k in (0, 1)]
        counts = [sum(warnings[p[k]] for p in pairs) for k in (0, 1)]
        result.update(deltaNs=deltas, worstNs=worst,
                      stable=max(map(abs, deltas)) <= 5000000
                      and abs(worst[1] - worst[0]) <= 25000000 and counts[0] == counts[1])
    return result


def promote(dims, *, previous12, independent, cold, probe, sync, budget,
            fp32, deviceLossRejected, plain):
    """A numeric result is never authorization to run a subsequent batch."""
    check(dims in (SMALL, LARGE) and (dims == SMALL or previous12 is True), "order")
    check(all(x is True for x in (independent, cold, probe, sync, budget, fp32,
                                  deviceLossRejected)), "veto")
    check(type(plain) is bool, "device verdict")
    return dict(deviceBenefit=plain, retainDefault=not plain)


def _edges(site, candidate, queued):
    offset = site * 100
    rows = []

    def event(action, block, loan, q=0, read=0):
        seq = offset + len(rows) + 1
        rows.append([seq, site, 0, action, offset + block, offset + loan, 1, q, 1, 0,
                     seq if action == 3 else read])
        return seq

    dst = 1 if candidate else 4
    event(1, 2, 2)
    event(1, 3, 3)
    if not candidate:
        event(1, 4, 4)
    reader = event(3, 1, 1, 1)
    event(3, 2, 2, 1)
    event(5, 3, 3, 1)
    if candidate:
        event(4, 1, 1, queued, reader)
        event(2, 1, 4, queued)
    tmp = event(3, 3, 3, 1)
    acc = event(3, 2, 2, 1)
    event(5, dst, 4, 1)
    event(4, 3, 3, queued, tmp)
    event(4, 2, 2, queued, acc)
    if not candidate:
        event(4, 1, 1, queued, reader)
    return rows


LOCKS = {v: "synthetic-" + v for v in "TOCD"}


def _arm(tag, kind, dims):
    a = dict.fromkeys(SAFETY + QUALITY, True)
    a.update(variant=tag, lock=LOCKS.get(tag, LOCKS["D"]), dims=dims, pre=4700,
             free=2340 if tag == "C" else 2200, peak=2360 if tag == "C" else 2500,
             heapPeak=2300 if tag == "C" else 2440, shared=300, working=700,
             elapsedSec=30, exportMs=1050 if tag == "C" else 1000,
             adapters=1, firstMs=1000, waitMs=2000, ticks=240, calls=284,
             gapMs=250, windows=[(5, 550)] * 8, nodes=None, batches=[], stageRequests=None,
             execution=kind if kind in ("sync", "budget") else "default",
             budget=24000000 if kind == "budget" else None)
    if kind == "diagnostic":
        a.update(extraClock=tag == "B", cycleNs=[100000000] * 239 + [250000000])
    if tag in "TO":
        plane = 12 * math.prod(dims)
        same = (7 if tag == "O" else 8) * plane + (144 if dims == SMALL else 216)
        req = []
        for site in (*range(1, 8), 8, 9, 11):
            value = same if site in (2, 5) else (7 if site <= 7 else 3) * plane
            req.append([site, 0, 100 * site, 1, value, value, 0, 0, 0, value,
                        value, value, plane, 1, 0])
        edges = sum((_edges(site, tag == "O", int(kind != "sync")) for site in (2, 5)), [])
        a.update(sameBarriers=True, fillVisible=True, singleFir=True, noPersistentReuse=True,
                 batches=[0, 1, 3], stageRequests=[same, 3 * plane, 3 * plane],
                 nodes=dict(req=req, frame=[[plane, len(edges), 3, 1]], edge=edges))
    return a


def _group(kind="probe", dims=SMALL):
    return dict(kind=kind, dims=dims, arms=[_arm(t, kind, dims) for t in ORDERS[kind]],
                threshold=4096 if dims == SMALL else 4507, elapsed=500, matched=True, locks=LOCKS)


class Frozen09(unittest.TestCase):
    def test_cold_and_stop(self):
        for tag in "OC":
            a = _arm(tag, "probe", SMALL)
            lock = LOCKS[tag]
            a.update(before=lock, after=lock, cold=True, warmup=False, chronology=True,
                     rpc=["hello", "shutdown"], windows=[(5, 550)])
            self.assertFalse(startup(tag, [a], lock)["calibrated"])
            for bad in (dict(before="other"), dict(after="other"), dict(warmup=True),
                        dict(firstMs=1000.000001), dict(gapMs=250.000001),
                        dict(rpc=["hello", "open", "shutdown"]), dict(chronology=False),
                        dict(drained=False), dict(windows=[(4, 900)])):
                self.assertRaises(ValueError, startup, tag, [dict(a, **bad)], lock)
            self.assertRaises(ValueError, startup, tag, [a, a], lock)
        end = dict(stopped=True, drained=True, retried=False)
        self.assertFalse(terminal("stopped", 2, 0, 8, **end))
        self.assertFalse(terminal("unadmitted", 0, 0, 8, **end))
        self.assertRaises(ValueError, terminal, "stopped", 2, 1, 8, **end)
        for bad in (dict(drained=False), dict(retried=True)):
            self.assertRaises(ValueError, terminal, "stopped", 2, 0, 8, **dict(end, **bad))

    def test_frame_pair_not_site_average(self):
        for dims in (SMALL, LARGE):
            p = 12 * math.prod(dims)
            for mode in ("probe", "sync", "budget"):
                result = compare(**_group(mode, dims))
                self.assertTrue(result["requestPass"])
                self.assertTrue(all(result["actualReuse"][0]))
                self.assertEqual(result["drops"], [p] * (2 if mode == "probe" else 1))
            data = _group("probe", dims)
            o = data["arms"][2]
            # External request moves the second pair right to the tolerance.
            external = o["nodes"]["req"][7]
            external[4] = external[5] = external[9] = o["stageRequests"][0] + 4096
            self.assertEqual(compare(**data)["drops"], [p, p - 4096])
            self.assertTrue(compare(**data)["requestPass"])
            for k in (4, 5, 9):
                external[k] += 1
            self.assertFalse(compare(**data)["requestPass"])
            data["arms"][0]["nodes"]["req"][1][4] -= 1
            self.assertRaises(ValueError, compare, **data)

    def test_block_is_not_loan(self):
        edges = _edges(2, True, 1)
        self.assertTrue(lifetime(edges, 2, True, "default")["reused"])
        # Safe fresh output or a different loaned block does not prove reuse.
        for action, block in ((1, 204), (2, 199)):
            other = deepcopy(edges)
            other[6][3], other[6][7] = action, 0
            other[6][4] = other[9][4] = block
            self.assertFalse(lifetime(other, 2, True, "default")["reused"])
        self.assertRaises(ValueError, lifetime, edges, 2, True, "sync")
        for row, col, val in ((5, 6, 2), (5, 10, 0), (6, 5, 201), (9, 4, 203),
                              (6, 4, 200), (7, 5, 201), (4, 7, 0), (2, 2, 1)):
            bad = deepcopy(edges)
            bad[row][col] = val
            self.assertRaises(ValueError, lifetime, bad, 2, True, "default")
        bad = deepcopy(edges)
        bad.append([220, 3, 0, 3, 201, 201, 1, 1, 1, 1, 220])
        self.assertRaises(ValueError, lifetime, bad, 2, True, "default")

    def test_safety_and_parity_veto(self):
        for key in SAFETY + QUALITY + ("sameBarriers", "fillVisible", "singleFir", "noPersistentReuse"):
            data = _group()
            data["arms"][1][key] = False
            self.assertRaises(ValueError, compare, **data)
        for bad in (dict(pre=4095), dict(free=1535), dict(gapMs=1000.001),
                    dict(windows=[(6, 549.999)] * 8), dict(batches=[1]),
                    dict(lock="other"), dict(execution="sync"), dict(calls=241)):
            data = _group()
            data["arms"][2].update(bad)
            self.assertRaises(ValueError, compare, **data)
        for bad in (dict(elapsed=900), dict(matched=False), dict(arms=[])):
            self.assertRaises(ValueError, compare, **dict(_group(), **bad))
        self.assertEqual(floor(LARGE, 1306.04, [1522.895]), 4507)
        self.assertEqual(floor(LARGE, 1306.04, [2715.01]), 4508)
        self.assertRaises(ValueError, floor, LARGE, 1306, [])
        self.assertRaises(ValueError, floor, (7008, 4672), 1306, [1523])

    def test_plain_strict_and_unrounded(self):
        data = _group("plain")
        self.assertTrue(compare(**data)["deviceBenefit"])
        for key in ("heapPeak", "peak", "free"):
            bad = deepcopy(data)
            bad["arms"][6][key] = bad["arms"][7][key]
            self.assertFalse(compare(**bad)["deviceBenefit"])
        data["arms"][5]["exportMs"] += .000001
        self.assertFalse(compare(**data)["deviceBenefit"])
        data["arms"][0]["batches"] = [1]
        self.assertRaises(ValueError, compare, **data)

    def test_float_and_tier(self):
        q = dict(finite=True, linear=True, uncached=True, sameRecipe=True, isolated=True,
                 orientation=True, icc=True, count=36000000, maximum=3e-5, outliers=360)
        self.assertTrue(quality_fp32(SMALL, **q))
        for bad in (dict(finite=False), dict(linear=False), dict(count=35999999),
                    dict(outliers=361), dict(maximum=.000030001), dict(maximum=math.nan)):
            self.assertRaises(ValueError, quality_fp32, SMALL, **dict(q, **bad))
        status = dict.fromkeys(("previous12", "independent", "cold", "probe", "sync",
                                "budget", "fp32", "deviceLossRejected", "plain"), True)
        for key in status:
            bad = dict(status, **{key: False})
            if key == "plain":
                self.assertTrue(promote(LARGE, **bad)["retainDefault"])
            else:
                self.assertRaises(ValueError, promote, LARGE, **bad)

    def test_probe_disturbance(self):
        data = _group("diagnostic", LARGE)
        for a in data["arms"]:
            if a["variant"] == "B":
                a["cycleNs"] = [105000000] * 239 + [325000000]
                a["gapMs"] = 325
            else:
                a["cycleNs"][-1] = 300000000
                a["gapMs"] = 300
        self.assertTrue(compare(**data)["stable"])
        for pos in (0, -1):
            bad = deepcopy(data)
            if pos == 0:
                bad["arms"][1]["cycleNs"][:-1] = [105000001] * 239
            else:
                bad["arms"][1]["cycleNs"][-1] += 1
            self.assertFalse(compare(**bad)["stable"])
        data["arms"][1]["gapMs"] = 250
        self.assertFalse(compare(**data)["stable"])


if __name__ == "__main__":
    unittest.main()
