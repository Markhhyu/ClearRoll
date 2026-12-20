"""Fixed-slot WebView repeat. No native changes during the formal paired run."""

import contextlib
import json
import sys
from pathlib import Path

import attribution as m
import attribution_capture as detailed
import attribution_summary as study
from raw_checks import check


def schedule(pilot=False):
    for mode, b in m.schedule(pilot):
        yield ("lean" if mode == ("plain" if pilot else "ticks") else mode), b


class Light(detailed.Collector):
    def begin(self, folder, env):
        self.folder = folder
        self.action = self.trace = self.gen = 0
        # Only the export-safety pilot uses the original device slots.
        if self.device:
            super().begin(folder, env)

    def bind(self, events, gpu):
        row = detailed.desk.read(self.folder / "step.json")
        self.action += 1
        check(row["action"] == self.action and len(row["stamps"]) <= 128, "slots")
        stamps = row["stamps"]

        def one(name, optional=False, predicate=lambda _: True):
            matches = [s for s in stamps if s[1] == name and predicate(s)]
            if optional and not matches:
                return [0, None, 0]
            check(len(matches) == 1, "light " + name, n=len(matches))
            return matches[0]

        gen = one("arm")[2]
        check(gen > self.gen, "generation")
        self.gen = gen

        def current(s):
            return s[2] == gen

        state = [one(key)[0] for key in m.STATE]
        timer = [one(key, predicate=current)[0] for key in ("exposure", "arm", "fire")]
        tiers = []
        for index, event in enumerate(events):
            tag = event["trace"]
            trace = int(tag.removeprefix("view-"))
            check(tag == f"view-{trace}" and trace > self.trace, "light trace")
            self.trace = trace
            js = []
            for key in m.JS:
                target = None if key in ("descriptor", "keysSent") else tag
                stamp = one(
                    key,
                    predicate=lambda s, i=index, t=target: current(s) and s[3] == m.TIERS[i] and s[4] == t,
                )
                js.append(stamp[0])
            tiers.append([trace, js, row["host"][index], gen, index + 1])
        queued = one("queued", True)

        def previous(s):
            return s[2] < gen and s[3] == "full" and s[4] is None

        prev = one("thumbDone", True, lambda s: s[2] < gen)
        check(
            all(s[2] == prev[2] for s in stamps if s[1] in ("header", "reply") and previous(s)),
            "unbound prior response",
        )
        aux = [
            queued[2],
            queued[0],
            one("admit", predicate=current)[0],
            prev[2],
            prev[0],
            one("header", True, previous)[0],
            one("reply", True, previous)[0],
            one("printKey", predicate=current)[0],
            one("cameraKey", predicate=current)[0],
            one("thumbStart", predicate=current)[0],
            one("sent", True, lambda s: current(s) and s[4] is None)[0],
            sum(s[1] == "invoke" and s[4] is None for s in stamps),
        ]
        record = [self.action, gen, state, timer, *tiers, aux]
        tail = record if gpu else [None, None, *record]
        decompose([e["us"] for e in events] + gpu + tail, self.action)
        return tail


@contextlib.contextmanager
def collector():
    obj = Light()
    try:
        yield obj
    finally:
        if hasattr(obj, "mem"):
            obj.mem.close()


def phase(item, gen, tier, start):
    tag, js, host, g, number = item
    m.numbers([tag, g, number], 3)
    m.numbers(js, 14)
    m.numbers(host, 6)
    check(tag > 0 and gen == g and number == tier + 1 and js == sorted(js), "light binding")
    values = m.spans(
        m.JS[:6] + ["gradeWire", "ipc", "decode", "fetch", "bytes", "reply", "received"],
        [start] + js[:7] + js[8:],
    )
    total, mask, grade, view, pack, read = host
    # Existing host total is nested in invoke, and view includes the local pass.
    check(total > 0 and min(pack, read) > 0 and view >= grade, "host stages")
    values.update(
        commandRoundTrip=values.pop("ipc") - total,
        mask=mask,
        localRecord=grade,
        otherView=view - grade,
        packAndGpuFlush=pack,
        readback=read,
        hostRest=total - mask - view - pack - read,
    )
    check(min(values["commandRoundTrip"], values["hostRest"]) >= -250, "light envelope")
    return {m.TIERS[tier] + "." + k: v for k, v in values.items()}


def decompose(row, action):
    check(type(row) is list and len(row) == 11, "light row")
    first, final, _, _, aid, gen, state, timer, live, full, aux = row
    for tier in (live, full):
        check(type(tier) is list and len(tier) == 5, "light tier")
        m.numbers([tier[0]], 1)
        m.numbers(tier[1], len(m.JS))
    m.numbers([first, final, aid, gen], 4)
    m.numbers(state, len(m.STATE))
    m.numbers(timer, 3)
    m.numbers(aux, 12)
    check(
        0 < first < final < 15000000 and action == aid and gen > 0 and live[0] < full[0], "light endpoints"
    )
    exposure, arm, fire = timer
    queued, wait, admit, prior, done, header, reply, print_key, camera_key, thumb, sent, count = aux
    check(0 < count <= 2 and sent >= thumb, "light auxiliary")
    check(state[-1] <= admit <= live[1][0], "admission")
    if queued:
        check(queued + 1 == gen and state[-1] <= wait <= admit, "queue")
    else:
        check(wait == 0, "unexpected wait")
    check(
        (not queued and not prior and not done)
        or (queued and 0 < prior == gen - 2 and wait <= done <= admit),
        "previous thumbnail",
    )
    check(max(header, reply) <= done and (not header or header <= reply), "previous response")
    lr, fr = live[1][-1], full[1][-1]
    check(
        lr <= first and lr <= exposure <= arm and fire - arm >= 399000 and fr <= final and fr <= thumb,
        "light timer",
    )
    check(
        full[1][1] <= min(print_key, camera_key) <= max(print_key, camera_key) <= full[1][2], "cache keys"
    )
    common = m.spans(m.STATE, [0] + state)
    common["admission"] = (wait if queued else admit) - state[-1]
    common["inFlight"] = admit - wait if queued else 0
    common.update(phase(live, gen, 0, admit))
    suffix = phase(full, gen, 1, fire)
    a = dict(common, liveCanvas=first - lr)
    b = dict(
        common,
        toExposure=exposure - lr,
        toArm=arm - exposure,
        delay=400000,
        timerExcess=fire - arm - 400000,
        **suffix,
        fullCanvas=final - fr,
    )
    check(sum(a.values()) == first and sum(b.values()) == final, "light closure")
    return a, b


def diagnostics(row):
    first, final, _, _, _, _, _, (_, arm, fire), live, full, aux = row
    q, wait, admit, prior, done, header, reply, print_key, camera_key, thumb, sent, count = aux
    return {
        "arm": arm,
        "fire": fire,
        "overlap": max(0, min(first, fire) - arm),
        "inFlight": admit - wait if q else 0,
        "priorThumbDone": done if prior else None,
        "priorHeader": header or None,
        "priorReply": reply or None,
        "liveSync": live[1][7] - live[1][6],
        "fullSync": full[1][7] - full[1][6],
        "printKey": print_key - full[1][1],
        "cameraKey": camera_key - full[1][1],
        "printLast": int(print_key > camera_key),
        "thumbBeforeSubmit": max(0, final - thumb),
        "thumbSent": sent - thumb if sent else None,
        "auxiliary": count,
    }


def perturb_failed(flags):
    return any(
        flag.split()[2] in {"perturb", "flip", "level_ci"} for flag in flags if len(flag.split()) >= 3
    )


def apply_streak(result, previous_flags):
    check(perturb_failed(previous_flags), "missing initial perturbation failure")
    result["perturbation_streak"] = 2 if perturb_failed(result["hard_failures"]) else 0
    if result["perturbation_streak"] == 2:
        result.update(passed=False, fallback_action="ROLLBACK_REQUIRED")
    return result


def observations(data):
    # Conditional medians are descriptive. Do not use them as ledger components.
    from statistics import median

    def stats(rows):
        if not rows:
            return None
        return {
            "count": len(rows),
            "queued": sum(bool(r[-1][0]) for r in rows),
            "priorHeaders": sum(bool(r[-1][5]) for r in rows),
            "priorReplies": sum(bool(r[-1][6]) for r in rows),
            "first": median(r[0] for r in rows),
            "inFlight": median(diagnostics(r)["inFlight"] for r in rows),
            "excludingInFlight": median(r[0] - diagnostics(r)["inFlight"] for r in rows),
            "afterPrior": max((r[-1][2] - r[-1][4] for r in rows if r[-1][0]), default=None),
        }

    for arm in m.ARMS:
        rows = [r for b in data["ticks"] for r in b[arm]]
        yield (
            arm,
            {
                "plainSlow": sum(r[0] >= 500000 for b in data["plain"] for r in b[arm]),
                "slow": stats([r for r in rows if r[0] >= 500000]),
                "other": stats([r for r in rows if r[0] < 500000]),
                "printLast": sum(r[-1][7] > r[-1][8] for r in rows),
                "overlapCount": sum(diagnostics(r)["overlap"] > 0 for r in rows),
                "excess": median(r[7][2] - r[7][1] - 400000 for r in rows),
            },
        )


def repeat(data, stops, initial):
    previous = []
    for i in range(2):
        for tail in (False, True):
            previous.extend("initial quantile " + f for f in study.perturb(initial, i, tail)["flags"])
    out = study.summary(data, stops, sys.modules[__name__])
    out["observationsUs"] = dict(observations(data))
    return apply_streak(out, previous)


if __name__ == "__main__":
    pilot = "--pilot" in sys.argv
    data = study.parse(study.ref.read_records(Path(sys.argv[1])), pilot, sys.modules[__name__])
    stops = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))
    if pilot:
        result = {"pairs": len(data["ticks"]), "passed": not study.rollback(stops)}
    else:
        initial = study.parse(study.ref.read_records(Path(sys.argv[3])))
        result = repeat(data, stops, initial)
    print(json.dumps(result, allow_nan=False))
    sys.exit(0 if result["passed"] else 2)
