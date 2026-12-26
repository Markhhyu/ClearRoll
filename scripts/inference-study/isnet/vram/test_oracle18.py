"""Independent DIR-18 admission and host witnesses on 3fbc73c.

Synthetic rows only. No files, clocks, device calls or launch authority.
The extra quiet prefix never replaces a single original observation. A
completed prefix may only start a fresh protected path. Compare outcomes
only on complete paths. No counting prefixes as trials of the next stage.
"""
from copy import deepcopy
import unittest

from test_dir09_oracle import check, number, flags
import test_oracle13 as old
import test_oracle15 as host
import test_oracle17 as last


NS = 10**9
N = 24
LABELS = "ARRA"
SCHEDULE = {"ar24": 4, "idle": 0, "iq12": 2}
calibration = last.calibration
holdout = last.holdout


def _point(row):
    check(type(row) is list and len(row) == 9, "shape")
    ns, free, gpu, temp, ac, disk, clear, cpu, lock = row
    number(ns, 0, 10**16, True)
    number(free, 0, 8192, True)
    number(gpu, 0, 100, True)
    number(temp, 0, 150, True)
    number(cpu, 0, 100)
    check(all(type(x) is bool for x in (ac, disk, clear, lock)), "flags")
    return 0 < temp < 85 and ac and disk and clear and lock


def quiet(rows, floor):
    """End-of-read ns. First 24 qualifying consecutive reads, never best 24."""
    number(floor, 4507, 8192, True)
    check(type(rows) is list and 1 <= len(rows) <= 181, "length")
    end = 180*NS
    prev = 0
    for i, row in enumerate(rows):
        safe = _point(row)
        prev = number(row[0], prev+NS if i else 0, prev+2*NS, True)
        tail = rows[max(0, i-N+1):i+1]
        values = [x[1] for x in tail]
        if not safe:
            verdict = "stopped"
        elif (prev <= end and len(tail) == N and min(values) >= floor
              and max(values)-min(values) <= 128
              and all(x[2] < 15 and x[7] < 30 for x in tail)):
            verdict = "eligible"
        elif prev >= end:
            verdict = "unadmitted"
        else:
            continue
        check(i+1 == len(rows), "post-terminal")
        return verdict
    return "pending"


def events(rows):
    """Single uninterrupted axis only. A jump in either direction at low
    busy remains observable. A jump and a high point can coincide. Neither
    the process nor memory attribution follows from this classification.
    """
    out = []
    for i, row in enumerate(rows):
        check(_point(row), "unsafe diagnostic")
        check(not i or row[0] > rows[i-1][0], "clock")
        delta = row[1]-rows[i-1][1] if i else None
        busy = row[2] >= 15
        if busy or (i and abs(delta) > 128):
            out.append((i, busy, delta))
    return tuple(out)


def retry(stage, *, state, launches, done, resource, released, cooldown_ns, attempt):
    """Only the second attempt at a completely new synthetic gate.

    Resource is attested from the complete old trace, including both locks,
    STOP and cleanup. Any transition, locked check or launch seals the batch.
    """
    check(stage in ("quiet", "dense", "triplet") and state == "unadmitted", "sealed")
    check(resource is released is True, "not pure resource or not released")
    number(attempt, 2, 2, True)
    number(launches, 0, 0, True)
    number(done, 0, 0, True)
    number(cooldown_ns, 60*NS, 10**16, True)
    return True


def locked(log, floor):
    """Complete original locked four-point record including both interim sets."""
    number(floor, 4096, 8192, True)
    check(set(log) == {"regular", "interim", "sensors"}, "observation fields")
    regular, interim = log["regular"], log["interim"]
    check(len(regular) == 4 and len(interim) == 40, "coverage")
    prev = 0
    for i, row in enumerate(regular):
        check(type(row) is list and len(row) == 8, "regular")
        check(_point(row+[True]), "safety")
        stamp, free, gpu, *_, cpu = row
        number(stamp, prev+(5000 if i in (1, 2) else int(i > 0)), prev+7000, True)
        check(free >= floor and gpu < 30 and cpu < 40, "resource")
        prev = stamp
    levels = [x[1] for x in regular]
    check(max(levels)-min(levels) <= 256, "locked jitter")
    old.sensors(log["sensors"])
    old.interim(interim, floor, stop=None, launches=0, done=0, retry=False,
                complete=True, drained=True)
    for i, (pair, seq, stamp, free, fault) in enumerate(interim):
        number(pair, 1+i//20, 1+i//20, True)
        number(seq, 1+i%20, 1+i%20, True)
        check(regular[pair-1][0]-.5 <= stamp/10**6 <= regular[pair][0]+.5, "interim timing")
    return max(levels)-min(levels)


def high_floor(d24):
    return max(5509, last.high_floor(d24))


def pilot_floor(d24, demands):
    return max(5509, last.pilot_floor(d24, demands))


def spacer(kind, accepted, *, protected, released, reviewed, sameVersion, complete):
    """Require a whole independent intervening gate AFTER freezing and BEFORE
    requesting a holdout. idle is a no-launch full path, including locked().
    A 12 MP ARRA run, any B batch or a partial run is not a spacer here.
    """
    check(kind in SCHEDULE and protected is released is reviewed is sameVersion is complete
          is True, "independent gate")
    number(accepted, SCHEDULE[kind], SCHEDULE[kind], True)
    return True


def life(rows, floor=4507):
    """DIR-17 normalized summaries with four fresh children and three distinct
    images each. A drops immediately, R retains until the pre-preview release.
    R must rebuild for the third new inference. Compare R minus A separately
    at positions 2-1 and 3-4. Do not infer a pressure policy or general win.
    """
    number(floor, 4507, 8192, True)
    check(len(rows) == 4, "incomplete host batch")
    totals = []
    for r, role in zip(rows, LABELS, strict=True):
        flags(r, host.PROOFS+last.PROOFS)
        retain = role == "R"
        check(r["role"] == role and r["keep"] is retain
              and r["when"] == ("before" if retain else "after"), "placement")
        states = "011100010" if retain else "000000000"
        check(len(r["loaded"]) == 9 and all(actual is (bit == "1")
              for actual, bit in zip(r["loaded"], states, strict=True)), "residency")
        check(len(r["unloads"]) == 2, "cleanup")
        for count in r["unloads"]:
            number(count, int(retain), int(retain), True)
        number(r["freshDml"], 3, 3, True)
        check(len(r["maskMs"]) == len(r["stagesMs"]) == 3, "fresh inference")
        for ai, ms in zip(r["stagesMs"], r["maskMs"], strict=True):
            old.segment_ms(ai, ms)
            check(ai[1] > 0, "Run")
        others = sum(number(r["otherMs"][k], .000001, 240000)
                     for k in ("preview", "export", "unload", "cleanup"))
        elapsed = number(r["elapsedSec"], .001, 240)
        check(sum(r["maskMs"])+others <= 1000*elapsed+1, "through exit")
        pre = number(r["preflightFree"], floor, 8192, True)
        low = number(r["free"], 1536, pre, True)
        peak = number(r["peak"], .001, 6144)
        number(r["heap"], .001, peak+512)
        number(r["working"], .001, 6144)
        number(r["shared"], 0, 2048)
        number(r["gapMs"], .001, 1000)
        check(abs(pre-low-peak) <= 512, "counter disagreement")
        totals.append(elapsed)
    check(sum(totals) < 900, "deadline")
    return tuple(totals)


def _rows(n, free=4800):
    return [[(i+1)*NS, free, 14, 84, True, True, True, 29.99, True] for i in range(n)]


class Timing18(unittest.TestCase):
    def test_quiet(self):
        rows = _rows(24, 4507)
        rows[0][1] += 128
        self.assertEqual(quiet(rows[:-1], 4507), "pending")
        self.assertEqual(quiet(rows, 4507), "eligible")
        self.assertEqual(quiet(rows, 4608), "pending")
        self.assertRaises(ValueError, quiet, rows+_rows(25)[-1:], 4507)
        for field, value in ((1, 4506), (1, 4636), (2, 15), (7, 30)):
            r = _rows(25, 4507)
            r[0][field] = value
            self.assertEqual(quiet(r[:24], 4507), "pending")
            self.assertEqual(quiet(r, 4507), "eligible")
        for field, value in ((3, 0), (3, 85), (4, False), (5, False), (6, False), (8, False)):
            r = deepcopy(rows)
            r[-1][field] = value
            self.assertEqual(quiet(r, 4507), "stopped")
        for field, value in ((0, 24*NS-1), (0, 25*NS+1), (1, True), (4, 1), (7, float("nan"))):
            r = deepcopy(rows)
            r[-1][field] = value
            self.assertRaises(ValueError, quiet, r, 4507)

    def test_deadline(self):
        rows = _rows(180, 5508)
        self.assertEqual(quiet(rows, 5509), "unadmitted")
        for row in rows[-24:]:
            row[1] = 5509
        self.assertEqual(quiet(rows, 5509), "eligible")
        rows[-1][0] += 1
        self.assertEqual(quiet(rows, 5509), "unadmitted")
        self.assertEqual(high_floor(2715), 5509)
        self.assertGreater(high_floor(2800), 5509)
        self.assertGreaterEqual(pilot_floor(2724, [2008, 2724, 3912]), 6216)

    def test_events(self):
        rows = _rows(4)
        rows[1][1] -= 128
        rows[2][1] -= 257
        rows[3][2] = rows[0][2] = 15
        self.assertEqual(events(rows), ((0, True, None), (2, False, -129), (3, True, 257)))

    def test_no_backfill(self):
        kw = dict(stage="quiet", state="unadmitted", launches=0, done=0, resource=True,
                  released=True, cooldown_ns=60*NS, attempt=2)
        self.assertIs(retry(**kw), True)
        for field, value in (("stage", "handoff"), ("stage", "locked"), ("launches", False),
                             ("launches", 1), ("done", 1), ("resource", 1), ("released", False),
                             ("cooldown_ns", 60*NS-1), ("attempt", 3), ("state", "stopped")):
            self.assertRaises(ValueError, retry, **dict(kw, **{field:value}))

    def test_locked(self):
        rows = [r[:-1] for r in _rows(4)]
        for row, stamp in zip(rows, (500, 6100, 11700, 12300)):
            row[0] = stamp
        log = dict(regular=rows, sensors=[[i, None, None, 90] for i in range(1, 5)],
                   interim=[[k, i, (rows[k-1][0]+250*i)*10**6, 4507, None]
                            for k in (1, 2) for i in range(1, 21)])
        rows[-1][1] += 256
        self.assertEqual(locked(log, 4507), 256)
        rows[-1][1] += 1
        self.assertRaises(ValueError, locked, log, 4507)
        rows[-1][1] -= 1
        for key in ("interim", "regular", "sensors"):
            self.assertRaises(ValueError, locked, dict(log, **{key:log[key][1:]}), 4507)
        log["interim"][-1][3] -= 1
        self.assertRaises(ValueError, locked, log, 4507)

    def test_spacer(self):
        ok = dict(protected=True, released=True, reviewed=True, complete=True, sameVersion=True)
        for key, n in SCHEDULE.items():
            self.assertIs(spacer(key, n, **ok), True)
            self.assertRaises(ValueError, spacer, key, n+1, **ok)
            for field in ok:
                self.assertRaises(ValueError, spacer, key, n, **dict(ok, **{field:1}))
        self.assertRaises(ValueError, spacer, "ar12", 4, **ok)

    def test_clock_boundaries(self):
        early = [[100, 20, 30, 40, 200, 250] for _ in range(8)]
        for phase in last.PHASES:
            self.assertTrue(calibration(early)[phase]["within_fixed"])
        for j, phase in enumerate(last.PHASES):
            late = deepcopy(early)
            late[0][j] += 5.1
            self.assertFalse(calibration(late)[phase]["within_fixed"])
            self.assertFalse(holdout(early, late)[phase]["reproduced"])
        late = deepcopy(early)
        late[2][-1] += .001
        self.assertTrue(all(not result["reproduced"] for result in holdout(early, late).values()))
        self.assertRaises(ValueError, calibration, early[1:])

    def test_arra(self):
        rows = [dict(role=a, keep=a == "R", loaded=[c == "1" for c in host.LOADED[a]],
                     when="before" if a == "R" else "after", unloads=[int(a == "R")]*2,
                     freshDml=3, stagesMs=[[100, 50, 1], [1, 50, 1], [100, 50, 1]],
                     maskMs=[160, 60, 160], elapsedSec=30, peak=2600, working=3000,
                     preflightFree=4507, free=1907, heap=2400, shared=50, gapMs=250,
                     otherMs=dict(preview=20, export=805, unload=7, cleanup=8),
                     **dict.fromkeys(host.PROOFS+last.PROOFS, True)) for a in LABELS]
        self.assertEqual(life(rows), (30,)*4)
        self.assertRaises(ValueError, life, rows, 4508)
        for key in host.PROOFS+last.PROOFS:
            self.assertRaises(ValueError, life, [dict(rows[0], **{key:1}), *rows[1:]])
        for change in (dict(role="B"), dict(loaded=rows[0]["loaded"]), dict(freshDml=2),
                       dict(when="after"), dict(unloads=[1, 0]), dict(free=1535),
                       dict(gapMs=1001), dict(peak=2087), dict(elapsedSec=.7)):
            self.assertRaises(ValueError, life, [rows[0], dict(rows[1], **change), *rows[2:]])
