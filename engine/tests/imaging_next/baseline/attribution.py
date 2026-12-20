"""Per-edit checkpoints in integer microseconds. No arithmetic on foreign epochs."""

from raw_checks import check

STATE = ["mutate", "equal", "snapshot", "undo", "store", "save"]
JS = [
    "descriptor",
    "keysSent",
    "keysReady",
    "cloneStart",
    "cloned",
    "grade",
    "invoke",
    "sent",
    "header",
    "decoded",
    "fetch",
    "bytes",
    "reply",
    "received",
]
HOST = [
    "parse",
    "paramsCopy",
    "enqueue",
    "queue",
    "dispatch",
    "profiles",
    "viewRequest",
    "unpack",
    "snapshot",
    "prepare",
    "preRender",
    "render",
    "reply",
]
TIERS = ("live", "full")
ARMS = ("S1", "D128", "O128")
BLOCKS = 16


def schedule(pilot=False):
    for block in range(4 if pilot else BLOCKS):
        # Each sample sees both mode orders in each arm direction.
        modes = ("pilot", "plain") if pilot else ("plain", "ticks")
        if not pilot and (block % 2) ^ (block // 8):
            modes = modes[::-1]
        for mode in modes:
            yield mode, block


def numbers(a, n):
    check(type(a) is list and len(a) == n and all(type(x) is int and 0 <= x < 10**8 for x in a), "numbers")


def spans(names, points):
    numbers(points, len(names) + 1)
    check(points == sorted(points), "clock order")
    return {k: b - a for k, a, b in zip(names, points, points[1:])}


def split_tier(row, index, generation, gpu, start):
    check(type(row) is list and len(row) == 5, "tier shape")
    trace, js, rust, host, link = row
    numbers([trace], 1)
    numbers(js, len(JS))
    numbers(rust, 9)
    numbers(host, 14)
    numbers(link, 11)
    rid, size, header, serde, lock, wire, before, copy, cmd = rust
    req, gen, tier, tag, local, view, pack, read, hit, route, sync = link
    check(
        0 < rid == req < 8192
        and size > 0
        and generation == gen
        and tier == index + 1
        and trace == tag > 0
        and hit == route == 1
        and sync == js[7] - js[6],
        "tier binding",
    )
    check(host[0] == 0 and js == sorted(js) and js[0] >= start, "phase")
    # Split the invoke envelope once. Synchronous invoke may overlap native work.
    parts = spans(
        JS[:6] + ["gradeWire", "ipc", "decode", "fetch", "bytes", "reply", "received"],
        [start] + js[:7] + js[8:],
    )
    bridge = parts.pop("ipc") - cmd
    rust_gap = cmd - copy - before - wire
    pipe = wire - host[-1]
    check(min(bridge, pipe, rust_gap) >= -250 and 0 <= before - header - serde - lock <= 2, "envelope")
    parts.update(
        bridgeGap=bridge,
        cmdClone=copy,
        rustOther=rust_gap,
        headerCopy=header,
        encodeDrop=serde,
        conn=before - header - serde,
        pipeGap=pipe,
    )
    h = spans(HOST, host)
    render = h.pop("render")
    check(
        view >= local >= 0
        and 0 < gpu < 400000
        and render > 0
        and gpu <= render + 250
        and min(pack, read) > 0,
        "render path",
    )
    h.update(
        localRecord=local,
        otherViewRecord=view - local,
        packAndGpuFlush=pack,
        readback=read,
        renderGap=render - view - pack - read,
    )
    check(h["renderGap"] >= -250, "render envelope")
    parts.update({"host." + k: v for k, v in h.items()})
    check(sum(parts.values()) == js[-1] - start, "tier closure")
    return {TIERS[index] + "." + k: v for k, v in parts.items()}


def decompose(row, action):
    check(type(row) is list and len(row) == 11, "row")
    first, final, g0, g1, aid, gen, state, timer, live, full, aux = row
    numbers(row[:6], 6)
    numbers(timer, 3)
    check(type(aux) is list and len(aux) == 5, "aux")
    numbers(aux[:3], 3)
    check(0 < first < final < 15000000 and aid == action and gen > 0, "endpoints")
    numbers(state, len(STATE))
    exposure, arm, fire = timer
    prefix = spans(STATE, [0] + state)
    prefix.update(split_tier(live, 0, gen, g0, state[-1]))
    suffix = split_tier(full, 1, gen, g1, fire)
    check(live[0] < full[0] and live[2][0] < full[2][0], "reuse")
    lr, fr = live[1][-1], full[1][-1]
    check(lr <= first and lr <= exposure <= arm <= fire <= fr <= final, "timer order")
    check(fire - arm >= 399000, "early timer")
    thumb, thumbSent, thumbDone, saves, count = aux
    numbers([count], 1)
    check(count <= 2 and type(saves) is list and len(saves) <= 8, "auxiliary count")
    last = 0
    for entry in saves:
        numbers(entry, 4)
        rev, save, encoded, saved = entry
        check(
            rev > last
            and (
                (not save and not encoded and saved > 0)
                or (0 < save <= encoded and (not saved or encoded <= saved))
            ),
            "save order",
        )
        last = rev
    check(
        fr <= thumb
        and (not thumbSent or thumb <= thumbSent)
        and (not thumbDone or thumb <= thumbSent <= thumbDone and thumbSent > 0)
        and (not thumbSent or count > 0),
        "aux order",
    )
    a = dict(prefix, liveCanvas=first - lr)
    b = dict(
        prefix,
        toExposure=exposure - lr,
        toArm=arm - exposure,
        delay=400000,
        timerExcess=fire - arm - 400000,
        **suffix,
        fullCanvas=final - fr,
    )
    check(sum(a.values()) == first and sum(b.values()) == final, "closure")
    return a, b


def diagnostics(row):
    first, final, g0, g1, _, _, _, (_, arm, fire), live, full, aux = row
    thumb, sent, done, saves, count = aux
    return {
        "arm": arm,
        "fire": fire,
        "overlap": max(0, min(first, fire) - arm),
        "liveGpu": g0,
        "fullGpu": g1,
        "liveSync": live[-1][-1],
        "fullSync": full[-1][-1],
        "liveBytes": live[2][1],
        "fullBytes": full[2][1],
        "thumbBeforeSubmit": max(0, final - thumb),
        "thumbSent": sent - thumb if sent else None,
        "thumbDone": done - thumb if done else None,
        "sidecar": sum(end - start for _, start, end, _ in saves if start)
        if any(s[1] for s in saves)
        else None,
        "carry": sum(not start for _, start, _, _ in saves),
        "auxiliary": count,
        "saveBeforeSubmit": sum(
            max(0, min(end or final, final) - start) for _, start, _, end in saves if start
        ),
    }
