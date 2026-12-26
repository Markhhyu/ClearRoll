"""DIR08-CONT1 independent synthetic contract, e8e238a. No I/O or worker startup.

The normalized witnesses below are for independent checks, not a wire format.
Use actual relative ns, including dispatch, ACK and guard time. Do not invent
timestamps, status or coverage from aggregate statistics. Verify control-flow
properties separately on the frozen sources. Missing proof cannot pass.

N is the same native baseline in two *separate* crossovers. L defers only
retrieval of three raw QPC intervals. S moves a fresh check onto one bounded
thread; its result remains a synchronous prerequisite to guard and PDH. A late
ACK cannot validate an earlier read. No rendering or future batch is authorized.
"""

import copy
from fractions import Fraction
import unittest

import test_tail08_oracle as frozen


MS = 1_000_000
SECOND = 1000 * MS
ORDER = "ABBABAAB"
POLICY = dict(frozen.POLICY, counters=("local", "shared"), freshSnapshot=True,
              failClosed=True, samePdhThread=True, validUntilExit=True)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(value, low=0, high=900 * SECOND):
    require(type(value) is int and low <= value <= high, "range or type")
    return value


def admission(points, checks, pre, low, cpu, elapsed):
    """Original bounded screen, three checks plus recheck and rolling CPU."""
    require(3 <= len(points) <= 37 and len(checks) == 4, "admission points")
    streak = 0
    for i, (ms, free, gpu, temp, ac, disk, clear, pct, locks) in enumerate(points):
        require(streak < 3 and (i == 0 or prev < 180000), "late screen")
        number(ms, prev+5000 if i else 0, prev+7000 if i else 7000)
        prev = ms
        require(all(type(v) is bool for v in (ac, disk, clear, locks)), "screen status")
        require(type(pct) in (int, float) and 0 <= pct <= 100, "screen load")
        ok = (number(free, 0, 8192) >= 4096 and number(gpu, 0, 100) < 30
              and 1 <= number(temp, 0, 150) <= 84 and ac and disk and clear and locks and pct < 40)
        streak = streak+1 if ok else 0
    require(streak == 3, "unadmitted")
    for i, (ms, free, gpu, temp, ac, disk, clear, pct) in enumerate(checks):
        number(ms, 0, 900000)
        if i:
            number(ms-prev, 1 if i == 3 else 5000, 7000)
        prev = ms
        number(free, 4096, 8192)
        number(gpu, 0, 29)
        number(temp, 1, 84)
        require(ac is disk is clear is True and type(pct) in (int, float) and 0 <= pct < 40,
                "load or guard")
    number(pre, 4096, checks[-1][1])
    number(low, 1536, pre)
    levels = [r[1] for r in checks] + [pre]
    require(max(levels)-min(levels) <= 256, "jitter")
    require(len(cpu) >= 10 and all(type(v) in (int, float) and 0 <= v <= 100 for v in cpu),
            "cpu coverage")
    require(all(sum(cpu[i:i+10]) < 400 for i in range(len(cpu)-9)), "cpu limit")
    number(elapsed, 1, 900*SECOND-1)


def finish(state, *, done, accepted, pending, joined, continued, isolated):
    """No survivors or retries. An unconfirmed exit requires quarantine."""
    require(state in ("complete", "unadmitted", "stopped"), "state")
    require(all(type(v) is bool for v in (joined, continued, isolated)), "shutdown")
    number(pending, 0, 1)
    require(not continued, "continued after failure")
    if state == "complete":
        require(joined and not pending and not isolated, "not drained")
        number(done, 8, 8)
        number(accepted, 4, 4)
    else:
        number(done, 0, 0)
        number(accepted, 0, 0)
        require((joined and not pending) or (isolated and state == "stopped"), "unsafe release")
    return dict(pairs=accepted, release=joined and not pending and not isolated,
                allowRender=False)


def measure(arm, rows, witness, hz, remaining):
    """Each call is [begin, end, clear]. For S, end includes the validated ACK.

    Witness order is the actual call order in this arm. Sequence numbers
    must be unique in the live channel; reset only after drain and teardown.
    """
    require(arm in ("N", "L", "S") and len(rows) == 16, "arm")
    number(remaining, 1)
    number(hz, 1, 10**10)
    previous = 0
    calls = []
    for tick, row in enumerate(rows):
        start, wake, extra, main, g0, g1, p0, end, cpu = row
        for value in (start, wake, g0, g1, p0, end, cpu):
            number(value)
        deadline = min(previous+SECOND, remaining)
        require(previous <= start < wake < g0 < g1 <= p0 < end <= deadline
                and end < remaining, "PDH axis or deadline")
        cursor = wake
        for kind, call in (("extra", extra), ("main", main)):
            if kind == "extra" and call is None:
                continue
            require(type(call) is list and len(call) == 3, "missing call")
            a, b, clear = call
            number(a, cursor, g0)
            number(b, a+1, g0)
            require(clear is True, "check or close failed")
            calls.append((tick, kind, a, b, deadline))
            cursor = b
        previous = end
    require(16 <= len(calls) <= 32, "coverage")
    if arm == "N":
        require(witness is None, "baseline contaminated")
    else:
        require(len(witness["records"]) == len(calls), "dropped or extra result")
        if arm == "L":
            require(set(witness) == {"records", "readAt", "drained", "onlineValidated"}
                    and witness["drained"] is True and witness["onlineValidated"] is True,
                    "buffer or delayed failure")
            number(witness["readAt"], previous, remaining-1)
        else:
            require(set(witness) == {"records", "maxInFlight", "bounded", "drained", "joined"}
                    and witness["bounded"] is witness["drained"] is witness["joined"] is True,
                    "unsafe worker lifetime")
            number(witness["maxInFlight"], 1, 1)
        for seq, (tick, kind, a, b, deadline) in enumerate(calls):
            record = witness["records"][seq]
            number(record[0], seq, seq)
            number(record[1], tick, tick)
            require(record[2] == kind, "stale response")
            if arm == "L":
                require(len(record) == 6, "QPC split")
                ticks = sum(number(v, 0, hz+1) for v in record[3:])
                require(ticks*SECOND <= (b-a+1000)*hz, "nested clock")
            else:
                _, _, _, sent, started, finished, ack, expires, success = record
                for t in (sent, started, finished, ack, expires):
                    number(t)
                require(a <= sent <= started < finished <= ack <= b
                        and ack <= expires <= deadline and success is True, "stale or late ACK")

    def interval(entry):
        if entry is not None:
            return dict(begin=Fraction(entry[0], MS), end=Fraction(entry[1], MS),
                        inner=None, clear=entry[2])

    # L's raw intervals were checked by integer cross-multiplication above.
    # Reuse only the independently frozen outer cadence and completion windows.
    timeline = [dict(start=Fraction(r[0], MS), wake=Fraction(r[1], MS), extra=interval(r[2]),
                     regular=interval(r[3]), end=Fraction(r[7], MS), healthy=True) for r in rows]
    return frozen.arm(timeline, "native07")


def _screen(contrast, summaries):
    require(contrast in ("NL", "NS") and len(summaries) == 8, "contrast")
    pairs = []
    for i, (arm, summary) in enumerate(summaries):
        require(arm == contrast[int(ORDER[i] == "B")], "order")
        if i % 2 == 0:
            pair = {}
        pair[ORDER[i]] = summary
        if i % 2:
            pairs.append((pair["A"], pair["B"]))
    result = frozen.decide(pairs)
    clean = not any(result["over"]) and not any(result["short"])
    # Separate diagnostic non-disturbance from improvement. Neither permits
    # rendering, and neither can override a failed admission or shutdown.
    result.update(bothClean=clean, allowRender=False,
                  meetsScreen=clean and (result["disturbanceScreen"] if contrast == "NL"
                                         else result["strictB"]))
    return result


def verdict(contrast, blocks, hz, policy):
    require(policy == POLICY and all(type(policy[k]) is type(v) for k, v in POLICY.items()),
            "policy changed")
    return _screen(contrast, [(a, measure(a, rows, w, hz, limit))
                              for a, rows, w, limit in blocks])


def review(contrast, blocks, hz):
    """Review the completed raw 9-column records independently of the driver.

    Only a successful guarded call may produce a published interval. The
    clear/healthy flags below denote that contract for the DIR-08 helper.
    They cannot verify real process state, immediate error returns, timeout
    handling, worker exit or deferred readback. Use the source/stub checks too.
    """
    return _screen(contrast, _summaries(blocks, hz))


def _summaries(blocks, hz):
    require(type(blocks) is list and len(blocks) == 8, "incomplete contrast")
    number(hz, 1, 10**10)
    summaries = []
    for block in blocks:
        arm = block["arm"]
        keys = {"arm", "rows"} | ({"acks", "drained"} if arm == "S" else set())
        require(set(block) == keys and type(block["rows"]) is list
                and len(block["rows"]) == 16, "block")
        acks = block.get("acks")
        if arm == "S":
            require(block["drained"] is True and type(acks) is list, "drain")
        timeline = []
        ordinal = 0
        for row in block["rows"]:
            start, wake, extra, main, g0, g1, p0, end, cpu = row
            for t in (start, wake, g0, g1, p0, end, cpu):
                number(t)
            require(wake < g0 < g1 <= p0 < end, "guard or read")
            item = dict(start=Fraction(start, MS), wake=Fraction(wake, MS),
                        end=Fraction(end, MS), healthy=True, extra=None)
            for key, entry in (("extra", extra), ("regular", main)):
                if key == "extra" and entry is None:
                    continue
                require(type(entry) is list and len(entry) == 3, "call")
                a, b, raw = entry
                number(a, wake, g0)
                number(b, a+1, g0)
                if arm == "S":
                    require(ordinal < len(acks) and len(acks[ordinal]) == 3, "missing ACK")
                    seq, begin, finish_ns = acks[ordinal]
                    number(seq, ordinal+1, ordinal+1)
                    number(begin, a, b)
                    number(finish_ns, begin+1, b)
                ordinal += 1
                parts = None
                if arm in ("L", "H"):
                    require(type(raw) is list and len(raw) == 3, "missing QPC")
                    parts = [Fraction(number(v)*1000, hz) for v in raw]
                else:
                    require(raw is None, "unexpected clock")
                item[key] = dict(begin=Fraction(a, MS), end=Fraction(b, MS),
                                 inner=parts, clear=True)
            timeline.append(item)
        if arm == "S":
            require(len(acks) == ordinal, "extra ACK")
        summaries.append((arm, frozen.arm(timeline, "fine" if arm in ("L", "H") else "native07")))
    return summaries


def compare(contrast, blocks, hz):
    """C1-basic01 only. NB and BH each have their own baseline and 128 ticks.

    N is a negative control: a long N cycle may make improvement possible,
    but never excuses a hard stop. H intervals are query, walk+match, clear.
    Unrounded rational differences decide the screen, before display conversion.
    """
    require(contrast in ("NB", "BH"), "basic contrast")
    pairs = []
    summaries = _summaries(blocks, hz)
    for index in range(0, 8, 2):
        left, right = summaries[index:index+2]
        pair = (left, right) if index in (0, 6) else (right, left)
        require((pair[0][0], pair[1][0]) == tuple(contrast), "basic order")
        pairs.append((pair[0][1], pair[1][1]))
    result = frozen.decide(pairs)
    clean = not any(result["over"]) and not any(result["short"])
    ok = result["strictB"] if contrast == "NB" else clean and result["disturbanceScreen"]
    result.update(contrast=contrast, bothClean=clean, meetsScreen=ok, allowRender=False)
    return result


def basic_batch(blocks, hz, *, quiet, admitted, parity_before, parity_after, complete):
    """Require both complete contrasts and independent safety attestation.

    Complete covers the whole batch including exit, current identity, quiet
    lead-in, original preselection, admission, resource checks and zero hosts.
    A stopped batch never contributes surviving pairs. No previous NL/NS rows.
    """
    require(quiet is admitted is complete is True, "missing protection")
    for parity in (parity_before, parity_after):
        require(type(parity) is dict and set(parity) == set("PNBH")
                and all(ok is True for ok in parity.values()), "parity")
    require(list(blocks) == ["NB", "BH"], "missing or reordered contrast")
    nb, bh = [compare(name, blocks[name], hz) for name in ("NB", "BH")]
    return dict(meetsScreen=nb["meetsScreen"] and bh["meetsScreen"],
                allowRender=False, pairs=8, NB=nb, BH=bh)


def basic_snapshot(records, *, current, allowed=(), length, capacity, status=0,
                   cleared=True, fresh=True, compare_ok=True, clock_ok=True):
    """Abstract synthetic integrity witnesses, not an OS layout or a parser.

    Entries use relative byte offsets and synthetic names only. An independent
    decoder must check bounds before dereference, including the final entry.
    A non-success status, incomplete traversal, invalid clock or non-cleared
    local storage invalidates the attempt, even for otherwise clear names.
    The caller must never export the entries or retain them for another tick.
    """
    number(current, 1, 0xffffffff)
    require(allowed in ((), (current,)) and all(type(p) is int for p in allowed), "allowlist")
    number(capacity, 1)
    number(length, 1, capacity)
    require(type(status) is int and status == 0 and cleared is fresh is compare_ok is clock_ok is True,
            "failed snapshot")
    require(type(records) is list and records, "no entries")
    expected, seen = 0, set()
    for i, item in enumerate(records):
        offset, header, step, pid, at, size, maximum, name = item
        number(offset, expected, expected)
        number(header, 1, length-offset)
        number(step, 0, length-offset)
        number(pid, 0, 0xffffffff)
        require(pid not in seen and offset % 8 == 0, "duplicate PID or unaligned")
        seen.add(pid)
        if i+1 == len(records):
            require(step == 0, "unterminated")
            limit = length
        else:
            require(header <= step < length-offset and step % 8 == 0, "invalid link")
            expected = limit = offset+step
        number(size, 0, 65535)
        number(maximum, size, 65535)
        require(size % 2 == maximum % 2 == 0, "name length")
        if pid == 0 and size == 0 and at is None:
            require(name == "" and maximum == 0, "idle")
            continue
        number(at, offset+header, limit-maximum)
        require(at % 2 == 0 and type(name) is str and name and len(name.encode("utf-16-le")) == size
                and not any(c in name for c in ("\x00", "/", "\\")), "basic name")
        require(pid in allowed or name.lower() not in frozen.BLOCKED, "blocked")
    require({0, current} <= seen, "incomplete snapshot")
    return True


def example(arm, ms):
    rows, records = [], []
    last = None
    for i in range(16):
        start, end = i*ms*MS, (i+1)*ms*MS
        wake = start+80*MS
        extra = None
        if last is None or wake-last > 500*MS:
            last = wake+10*MS
            extra = [wake, last, True]
        main = [wake+11*MS, wake+21*MS, True]
        rows.append([start, wake, extra, main, end-3*MS, end-2*MS, end-MS, end, 0])
        for kind, item in (("extra", extra), ("main", main)):
            if item is None:
                continue
            a, b, _ = item
            values = ([60000, 30000, 5000] if arm == "L" else
                      [a, a+1, b-1, b, start+SECOND, True])
            records.append([len(records), i, kind, *values])
    witness = None
    if arm == "L":
        witness = dict(records=records, readAt=end+1, drained=True, onlineValidated=True)
    if arm == "S":
        witness = dict(records=records, maxInFlight=1, bounded=True, drained=True, joined=True)
    return arm, rows, witness, 60*SECOND


class BasicOracle(unittest.TestCase):
    @staticmethod
    def snapshot(first="worker.exe", last="probe.exe.bak"):
        return dict(current=12, length=384, capacity=512, records=[
            [0, 40, 128, 0, None, 0, 0, ""],
            [128, 40, 128, 12, 168, len(first)*2, 72, first],
            [256, 40, 0, 16, 296, len(last)*2, 72, last],
        ])

    def test_names_pid_and_each_snapshot(self):
        self.assertTrue(basic_snapshot(**self.snapshot()))
        for name in frozen.BLOCKED:
            for variant in (name, name.upper(), name.title()):
                self.assertRaises(ValueError, basic_snapshot, **self.snapshot(last=variant))
                own = self.snapshot(first=variant)
                self.assertRaises(ValueError, basic_snapshot, **own)
                self.assertTrue(basic_snapshot(**own, allowed=(12,)))
                self.assertRaises(ValueError, basic_snapshot, **self.snapshot(last=variant),
                                  allowed=(12,))
        for ids in ((12, 16), (16,), (True,), (0,), (12.0,)):
            self.assertRaises(ValueError, basic_snapshot, **self.snapshot(), allowed=ids)
        for bad in ("", "abc\x00.exe", "dir/file", "dir\\file"):
            self.assertRaises(ValueError, basic_snapshot, **self.snapshot(last=bad))

    def test_incomplete_or_corrupt_snapshot(self):
        for edit in (dict(length=0), dict(length=513), dict(length=280), dict(status=-1),
                     dict(status=1), dict(cleared=False), dict(fresh=False), dict(clock_ok=False),
                     dict(compare_ok=False), dict(current=20)):
            self.assertRaises(ValueError, basic_snapshot, **(self.snapshot() | edit))
        for row, col, bad in ((0, 3, 4), (0, 2, 0), (0, 2, 32), (0, 2, 129), (0, 2, 512),
                              (1, 0, 120), (1, 4, 152), (1, 4, 171), (1, 4, 210),
                              (1, 5, 21), (1, 6, 2), (1, 6, 71), (2, 3, 12), (2, 2, 128),
                              (2, 4, 512), (2, 4, 168), (2, 3, 2**32)):
            args = self.snapshot()
            args["records"][row][col] = bad
            self.assertRaises(ValueError, basic_snapshot, **args)

    @staticmethod
    def blocks(contrast, a, b):
        output = []
        for tag in ORDER:
            name = contrast[int(tag == "B")]
            _, rows, _, _ = example("N", a if tag == "A" else b)
            for row in rows:
                for entry in row[2:4]:
                    if entry is not None:
                        entry[2] = [60000, 30000, 5000] if name == "H" else None
            output.append(dict(arm=name, rows=rows))
        return output

    def test_basic_b_and_h_gates(self):
        for contrast, a, b, expected in (("NB", 251, 250, True), ("NB", 250, 250, False),
                                         ("NB", 275, 251, False), ("NB", 160, 140, True),
                                         ("BH", 140, 140, True), ("BH", 140, 145, True),
                                         ("BH", 146, 140, False), ("BH", 251, 251, False)):
            result = compare(contrast, self.blocks(contrast, a, b), 10**7)
            self.assertIs(result["meetsScreen"], expected)
            self.assertFalse(result["allowRender"])
        for contrast, delta, expected in (("NB", 0, True), ("NB", 1, False),
                                          ("BH", 25*MS, True), ("BH", 25*MS+1, False)):
            blocks = self.blocks(contrast, 270, 250) if contrast == "NB" else self.blocks(
                contrast, 140, 140)
            blocks[2]["rows"][-1][7] += delta
            self.assertIs(compare(contrast, blocks, 10**7)["meetsScreen"], expected)

    def test_batch_integrity_and_safety(self):
        parity = dict.fromkeys("PNBH", True)
        meta = dict(quiet=True, admitted=True, complete=True,
                    parity_before=parity, parity_after=parity)
        blocks = dict(NB=self.blocks("NB", 270, 250), BH=self.blocks("BH", 140, 141))
        result = basic_batch(blocks, 10**7, **meta)
        self.assertTrue(result["meetsScreen"])
        self.assertFalse(result["allowRender"])
        for edit in (dict(quiet=False), dict(admitted=False), dict(complete=False),
                     dict(parity_before=dict(parity, P=False)), dict(parity_after=dict(parity, H=1))):
            self.assertRaises(ValueError, basic_batch, blocks, 10**7, **(meta | edit))
        for change in (lambda d: d.pop("NB"), lambda d: d["BH"].pop(),
                       lambda d: d["NB"][0].update(arm="L"),
                       lambda d: d["NB"][1]["rows"][0].__setitem__(2, None),
                       lambda d: d["BH"][1]["rows"][0][3].__setitem__(2, None),
                       lambda d: d["BH"][1]["rows"][0][2][2].__setitem__(0, 100000),
                       lambda d: d["BH"][0]["rows"][1][3].__setitem__(2, [0, 0, 0])):
            bad = copy.deepcopy(blocks)
            change(bad)
            self.assertRaises(ValueError, basic_batch, bad, 10**7, **meta)
        blocks["BH"] = self.blocks("BH", 140, 146)
        self.assertFalse(basic_batch(blocks, 10**7, **meta)["meetsScreen"])


class Cont1Oracle(unittest.TestCase):
    def test_completed_records(self):
        for contrast in ("NL", "NS"):
            blocks = []
            for tag in ORDER:
                a, rows, w, _ = example(contrast[int(tag == "B")], 140 if tag == "A" else 136)
                block = dict(arm=a, rows=rows)
                records = iter(w["records"] if w else ())
                for row in rows:
                    for entry in row[2:4]:
                        if entry is not None:
                            entry[2] = next(records)[3:] if a == "L" else None
                if a == "S":
                    block.update(drained=True, acks=[[v[0]+1, v[4], v[5]] for v in w["records"]])
                blocks.append(block)
            result = review(contrast, blocks, 10**7)
            self.assertTrue(result["meetsScreen"])
            self.assertEqual(result["medianDelta"], [-4]*4)
            if contrast == "NL":
                blocks[1]["rows"][0][2][2][0] = 10**7
            else:
                blocks[1]["acks"][0][0] = 0
            self.assertRaises(ValueError, review, contrast, blocks, 10**7)

    def test_admission(self):
        checks = [[t, 4200, 29, 84, True, True, True, 39] for t in (0, 5000, 12000, 12001)]
        args = dict(points=[r+[True] for r in checks[:3]], checks=checks, pre=4096,
                    low=1536, cpu=[39]*11, elapsed=900*SECOND-1)
        admission(**args)
        for edit in (dict(low=1535), dict(pre=4095), dict(cpu=[39]+[40]*10),
                     dict(elapsed=900*SECOND), dict(points=args["points"][:2])):
            self.assertRaises(ValueError, admission, **(args | edit))

    def test_stop_and_quarantine(self):
        ok = dict(done=0, accepted=0, pending=0, joined=True, continued=False, isolated=False)
        for state in ("stopped", "unadmitted"):
            self.assertFalse(finish(state, **ok)["allowRender"])
            for edit in (dict(done=1), dict(accepted=1), dict(joined=False),
                         dict(pending=1), dict(continued=True)):
                self.assertRaises(ValueError, finish, state, **(ok | edit))
        lost = dict(ok, joined=False, pending=1, isolated=True)
        self.assertFalse(finish("stopped", **lost)["release"])
        self.assertRaises(ValueError, finish, "complete", **dict(lost, done=8, accepted=4))

    def test_l_buffer(self):
        good = example("L", 125)
        measure(*good[:3], 10**7, good[3])
        for edit in (lambda w: w.update(readAt=1), lambda w: w.update(drained=False),
                     lambda w: w.update(onlineValidated=False), lambda w: w["records"].pop(),
                     lambda w: w["records"].reverse(), lambda w: w["records"][0].pop(),
                     lambda w: w["records"][0].__setitem__(3, 99999),
                     lambda w: w["records"][1].__setitem__(4, -1)):
            a, r, w, t = copy.deepcopy(good)
            edit(w)
            self.assertRaises(ValueError, measure, a, r, w, 10**7, t)

    def test_s_single_outstanding_and_no_early_publication(self):
        good = example("S", 125)
        measure(*good[:3], 10**7, good[3])
        for edit in (lambda w: w.update(maxInFlight=2), lambda w: w.update(bounded=False),
                     lambda w: w.update(joined=False), lambda w: w.update(drained=False),
                     lambda w: w["records"].pop(), lambda w: w["records"][1].__setitem__(0, 0),
                     lambda w: w["records"][0].__setitem__(2, "main"),
                     lambda w: w["records"][0].__setitem__(3, 0),
                     lambda w: w["records"][1].__setitem__(6, 125*MS),
                     lambda w: w["records"][1].__setitem__(7, SECOND+1),
                     lambda w: w["records"][1].__setitem__(8, False)):
            a, r, w, t = copy.deepcopy(good)
            edit(w)
            self.assertRaises(ValueError, measure, a, r, w, 10**7, t)
        for arm in "NLS":
            a, r, w, t = example(arm, 125)
            r[0][2][2] = False
            self.assertRaises(ValueError, measure, a, r, w, 10**7, t)
            r[0][2][2] = True
            r[-1][7] += SECOND
            self.assertRaises(ValueError, measure, a, r, w, 10**7, t)

    def test_separate_contrasts(self):
        for name, a, b, expected in (("NL", 135, 140, True), ("NL", 134, 140, False),
                                     ("NL", 251, 251, False), ("NS", 140, 130, True),
                                     ("NS", 140, 140, False), ("NS", 250, 251, False)):
            blocks = [example(name[int(k == "B")], a if k == "A" else b) for k in ORDER]
            result = verdict(name, blocks, 10**7, POLICY)
            self.assertIs(result["meetsScreen"], expected)
            self.assertFalse(result["allowRender"])
            self.assertRaises(ValueError, verdict, name, blocks, 10**7, dict(POLICY, cached=True))
            blocks.reverse()
            self.assertRaises(ValueError, verdict, name, blocks, 10**7, POLICY)


if __name__ == "__main__":
    unittest.main()
