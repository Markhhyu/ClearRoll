"""Device-free clock, stop and record controls."""
from types import SimpleNamespace as Obj
import unittest

import capture08 as probe
import replay08 as r


def fixture():
    def points(i):
        return [i, 4200, 10, 55, True, True, True, 20]

    def block(arm):
        rows = []
        last = None

        def call(a):
            return [a, a+10**7, [5000, 3000, 1000] if arm == "I" else None]

        for i in range(16):
            t = i*128_000_000
            wake = t+80_000_000
            extra = None
            if last is None or wake-last > 500_000_000:
                extra = call(wake+2_000_000)
                last = extra[1]
            rows.append([t, wake, extra, call(wake+14_000_000), t+105_000_000,
                         t+106_000_000, t+107_000_000, t+128_000_000, 20_000_000])
        return dict(arm=arm, rows=rows)

    return dict(batch="tail08-02", hosts=0, raw=False, state="complete", done=2,
                points=[points(i)+[True] for i in (500, 6000, 11500)],
                checks=[points(i) for i in (500, 6000, 11500, 12200)], pre=4200, low=4000,
                blocks={pair: [block(pair[int(tag == "B")]) for tag in "ABBABAAB"]
                        for pair in ("PN", "NI")}, hz=10**6, cpu=[20]*50, elapsed=55)


class TailTests(unittest.TestCase):
    def test_recorded_result_and_cadence(self):
        d = r.L.read(r.L.HERE / "dir08.json")
        report = r.replay(d)
        self.assertEqual(report["pairs"], 8)
        self.assertFalse(report["meetsScreen"])
        self.assertFalse(report["renderAllowed"])
        for k, counts in (("PN", [3, 4]), ("NI", [2, 1])):
            self.assertEqual(report["reports"][k]["oracle"]["over"], counts)
        self.assertFalse(report["reports"]["NI"]["oracle"]["disturbanceScreen"])
        d["blocks"]["NI"][1]["rows"][0][2] = None
        with self.assertRaises(ValueError):
            r.replay(d)

    def test_schedule(self):
        data = fixture()
        result = r.replay(data)
        self.assertFalse(result["renderAllowed"])
        self.assertFalse(result["meetsScreen"])
        self.assertEqual(result["pairs"], 8)
        for edit in ("repeat", "gap", "swap", "lost", "nested", "extra", "clock"):
            d = fixture()
            arm = d["blocks"]["NI"][1]
            rows = arm["rows"]
            if edit == "repeat":
                rows[0][2] = None
            if edit == "gap":
                rows[-1][7] += 872_000_001
            if edit == "swap":
                arm["arm"] = "N"
            if edit == "lost":
                rows.pop()
            if edit == "nested":
                rows[1][3][2][0] = 7000
            if edit == "extra":
                # 4*128 - 12 = exactly 500 ms since the extra check. Not due.
                rows[4][2] = [592000000, 594000000, [1, 1, 1]]
            if edit == "clock":
                rows[-1][8] = False
            with self.assertRaises(ValueError, msg=edit):
                r.replay(d)

    def test_protection(self):
        for k, value in (("low", 1535), ("cpu", [40]*10), ("hosts", 1), ("done", 1),
                         ("elapsed", 900), ("raw", 1), ("private", "x")):
            with self.assertRaises(ValueError):
                r.replay(dict(fixture(), **{k: value}))
        d = fixture()
        d.update(state="stopped", done=0, failure=dict(stage="regular", factor="PN", index=3,
                                                       tick=10), reason="external-load")
        with self.assertRaises(ValueError):
            r.replay(d)
        for key in ("cpu", "elapsed", "blocks", "hz"):
            del d[key]
        self.assertEqual(r.replay(d)["pairs"], 0)

    def test_sampler(self):
        state = {}
        now = 0
        calls = []

        def clock():
            nonlocal now
            now += 1_000_000
            return now

        def wait(seconds):
            nonlocal now
            self.assertEqual(seconds, .08)
            now += 80_000_000

        def census():
            calls.append(now)

        args = dict(guard=Obj(free=clock), read=clock, health=clock, failure=state,
                    now=clock, cpu=lambda: 0, event=Obj(wait=wait))
        b = probe.block("P", census, **args)
        ticks, _ = r.normalized(b["rows"], "P", 10**6)
        self.assertEqual(len(calls), 16+sum(t["dup"] is not None for t in ticks))

        def failed():
            raise RuntimeError("external-load")

        with self.assertRaisesRegex(RuntimeError, "external-load"):
            probe.block("P", failed, **args)
        self.assertEqual(state, {"stage": "extra", "tick": 0})

    def test_clock_and_split_stop_immediately(self):
        for fail in ("origin", "cpu", "last-cpu", "missing", "over"):
            state = {}
            count = 0
            ns = 0

            def clock():
                nonlocal ns
                if fail == "origin":
                    raise RuntimeError("origin")
                ns += 1_000_000
                return ns

            def cpu():
                if fail == "cpu" or fail == "last-cpu" and count:
                    raise RuntimeError("cpu")
                return 0

            def census():
                nonlocal count
                count += 1
                return {"missing": None, "over": [99999, 2, 1]}.get(fail, [1, 1, 1])

            with self.assertRaises(RuntimeError):
                probe.block("I", census, Obj(free=clock), clock, clock, state, hz=10**6,
                            now=clock, cpu=cpu, event=Obj(wait=lambda _: False))
            self.assertEqual(state, {"stage": "clock", "tick": 0})
            self.assertEqual(count, {"origin": 0, "cpu": 0, "last-cpu": 2}.get(fail, 1))

    def test_monitor_contract(self):
        from contextlib import ExitStack
        for fail in (None, "prime_error", "error", "errors", "unexpected"):
            query = Obj(error=None, prime_error=None, errors={}, counters=dict(local=1, shared=2))
            if fail:
                setattr(query, fail, "error")
            reads = []
            kernel = Obj(CloseHandle=Obj(errcheck=None))
            tm = Obj(GPU=dict(query.counters), launch=Obj(k=kernel),
                     Monitor=lambda: Obj(query=query, close=lambda: reads.append("closed")),
                     readings=lambda q, pids: reads.append(pids))
            with ExitStack() as stack:
                if fail and fail != "unexpected":
                    with self.assertRaisesRegex(RuntimeError, "initialization"):
                        probe.checked_monitor(tm, stack)
                else:
                    read = probe.checked_monitor(tm, stack)
                    if fail:
                        tm.GPU["engine"] = 3
                        with self.assertRaisesRegex(RuntimeError, "mapping"):
                            read()
                    else:
                        read()
            self.assertEqual(reads, ["closed"] if fail else [[], "closed"])

    def test_failed_counters_and_close(self):
        fake = Obj(collect=lambda: "error", read_array=lambda k: ({}, None))
        q = probe.CheckedQuery(fake)
        with self.assertRaises(RuntimeError):
            q.collect()
        with self.assertRaises(RuntimeError):
            q.read_array("local")
        kernel = Obj(CloseHandle=Obj(errcheck=None))
        with self.assertRaisesRegex(RuntimeError, "close"), probe.checked_close(kernel):
            kernel.CloseHandle.errcheck(False, None, ())
        self.assertFalse(hasattr(kernel.CloseHandle, "errcheck"))
