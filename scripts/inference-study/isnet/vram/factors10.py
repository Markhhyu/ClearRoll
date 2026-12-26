"""Single-variable D arms. Detailed clocks never enter device-benefit comparisons."""
from contextlib import ExitStack, contextmanager
from time import perf_counter_ns, sleep
from unittest.mock import patch

import ladder as L
from ladder import check, number
import replay09 as source
import replay10
import system09c1 as clocks
import test_oracle10 as oracle

FACTORS = dict(diag12="clock", submit12="submission", idle12="idle", process12="process")
ORDER = "ABBABAAB"


def collect(name, role, context, guard, image, basic, native, started, repeat=False):
    import capture09
    import dir_capture
    import capture2 as c
    factor = FACTORS[name]
    changed = role == "B"
    check(factor != "clock", "use locked clocks collector directly")
    detailed = False
    started.detailed = detailed
    timing = factor == "submission" and changed
    extra = {}
    collector = capture09.one
    with ExitStack() as stack:
        if timing:
            original = dir_capture.one

            def submit(ctx, gate, photo, size, tag, mode, enabled):
                check(tag == "D" and not enabled and mode == "default", "submission")
                return original(ctx, gate, photo, size, tag, mode, True)
            stack.enter_context(patch.object(dir_capture, "one", submit))
        if factor == "idle" and changed:
            original_infer = c.infer

            def delayed(*args):
                begin = perf_counter_ns()
                sleep(10)  # controlled treatment, sampler and all guards stay active
                extra["idleNs"] = perf_counter_ns()-begin
                return original_infer(*args)
            stack.enter_context(patch.object(c, "infer", delayed))
        if repeat:
            check(factor == "process" and changed, "process")
            from repeat10 import second_session as second_pass
            stack.enter_context(second_pass(guard, image, extra))
        (x, signature), coverage, detail = collector(
            context, guard, image, oracle.SMALL, "D", "diagnostic", basic, native, started)
    if timing:
        # Retain every batch in a separate, explicitly checked clock series.
        extra["submissions"] = x.pop("batches")
        x["batches"] = []
    if repeat:
        check(extra.pop("signature") == signature, "repeat mismatch")
    return x, signature, coverage, detail, extra


def arm(name, role, rec):
    factor = FACTORS[name]
    record = dict(rec)
    extra = record.pop("extra")
    changed = role == "B"
    row = record["entry"]["sample"]["row"]
    if factor == "submission" and changed:
        check(set(extra) == {"submissions"} and 1 <= len(extra["submissions"]) <= 4096, "timing")
        for count in extra["submissions"]:
            number(count, 0, 4096, True)
        check(max(extra["submissions"]) >= 1, "empty")
    elif factor == "idle" and changed:
        check(set(extra) == {"idleNs"}, "idle")
        number(extra["idleNs"], 10**10, 11*10**9, True)
        check(row["elapsedSec"] >= 10, "idle")
    elif factor == "process" and changed:
        from repeat10 import validate
        validate(extra, record)
    else:
        check(extra == {}, "mixed")
    with patch.dict(L.COUNTS, dict(opens=2, directmlInferences=2)
                    if factor == "process" and changed else {}):
        source.arm(record, "A", oracle.SMALL, "diagnostic", 4096)


def replay(g, name):
    check(g["batch"] in (name+"-1", name+"-2"), "identity")
    number(g["floor"], 4096, 4096, True)
    probe = dict(g)
    # These independent D groups inherit the original diagnostic screen.
    dense, resource = replay10.prior.oracle.screen(g["dense"], True, 4096)
    ok = False
    if dense:
        ok, resource = replay10.prior.oracle.screen(g["points"], False, 4096)
        resource &= all(p[4] and p[5] and p[6] and p[8] and 0 < p[3] < 85 for p in g["dense"])
    check(g["clean"] is True and g["raw"] is False, "scope")
    fields = {"batch","floor","raw","hosts","done","state","clean","dense"}
    if not ok:
        for count in (g["done"], g["hosts"]):
            number(count, 0, 0, True)
        check(set(g) == fields | ({"points"} if dense else set()) and
              g["state"] == "unadmitted" and g["done"] == g["hosts"] == 0, "admission")
        return dict(accepted=0, retry=resource and g["batch"].endswith("-1"))
    check(g["state"] == "passed" and g["match"] is True and g["float"] is None
          and set(g) == fields | {"points","match","entries","elapsed","float"}, "batch")
    if name == "diag12":
        return clocks.assess(probe)
    factor = FACTORS[name]
    expected = 12 if factor == "process" else 8
    for value in (g["done"], g["hosts"], len(g["entries"])):
        number(value, expected, expected, True)
    number(g["elapsed"], .001, 900)
    offset, polls, total = 0, [], 0
    for role in ORDER:
        size = 2 if factor == "process" and role == "A" else 1
        records = g["entries"][offset:offset+size]
        offset += size
        for record in records:
            arm(name, role, record)
        rows = [r["entry"]["sample"]["row"] for r in records]
        total += sum(r["elapsedSec"] for r in rows)
        cycles = [t for r in records for t in r["detail"]["cycles"]]
        windows = [(z["count"], z["spanMs"]) for r in records for k,z in
                   r["diagnostic"]["segments"].items() if k != "tail"]
        if factor == "process" and role == "B":
            windows.extend(records[0]["extra"]["windows"])
        polls.append(dict(role=role, cycles=cycles, ticks=sum(r["coverage"][0] for r in records),
                          windows=windows, gapMs=max(r["gapMs"] for r in rows),
                          factor=factor, changed=[factor] if role=="B" else [],
                          extraIdleNs=10**10 if factor=="idle" and role=="B" else 0,
                          sameD=True, sameFixture=True, matched=True, protected=True,
                          hosts=size, inferences=sum(r["directmlInferences"] for r in rows),
                          freshInferences=True))
    check(total <= g["elapsed"]+.001*expected and g["elapsed"] < 900, "duration")
    return dict(accepted=expected, **oracle.disturbance(polls, factor))
