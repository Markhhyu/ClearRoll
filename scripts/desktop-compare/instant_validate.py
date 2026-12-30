"""P527 offline audit of anonymous records. Never import a host or read a file."""
from copy import deepcopy
import math

from instant_stats import Invalid, TOL, check, gesture, navigation, number, times


EV = [round(.78 * math.sin(i * 2 * math.pi / 90), 4) for i in range(90)] + [-.3127]
ORDERS = ("TQR", "QRT", "RTQ", "RQT", "QTR", "TRQ")


def bracket(i):
    x = EV[i] * 4
    return sorted({math.floor(x), math.ceil(x)})


def integers(obj, keys):
    check(all(type(obj[k]) is int for k in keys.split()), "non-integer counter")


def drag_row(row, pilot):
    p, g = row["policy"], row["gesture"]
    grid = p in "KI"
    fs, jobs, ts = g["frames"], g["jobs"], g["arrivals"]
    integers(g, "internal anchors")
    integers(row, "reuse minilab")
    check(number(row["seed_ms"]) and (row["seed_ms"] > 0) == grid, "seed copy")
    check(g["internal"] == len(jobs) and g["anchors"] == len(jobs) + int(grid)
          and (grid or not jobs), "anchor count")
    if pilot:
        check(row["photo"] == "A" and ts == [0]*91 and
              [f["i"] for f in fs] == list(range(91)) + ([90] if grid else []),
              "drag pilot coverage")
    else:
        gesture(row)
        check(all(i*1000/60-.001 <= t < i*1000/60+12 for i,t in enumerate(ts)), "input jitter")
        check(row["total"] + TOL >= g["edit"] + row["drain"] + row["seed_ms"], "seed cost")
    reuse = 0 if p == "H" else len(jobs) + sum(f["kind"] == "native" for f in fs)
    check(row["manual"] == len(jobs)+sum(f["kind"] == "native" for f in fs), "manual EV")
    check(row["reuse"] == reuse and row["minilab"] in (0, reuse), "print constants")
    # The initial +0.25 EV was already shown as generation 1. Internal
    # renders consume generations but never receive a presentation sequence.
    have = {1} if grid else set()
    n, prev, host_end = 0, -1, ts[0]
    for seq, f in enumerate(fs, 2):
        integers(f, "seq generation i")
        i = f["i"]
        correction = i == prev == 90
        start, previous_host = n, host_end
        while n < len(jobs) and jobs[n]["generation"] < f["generation"]:
            j = jobs[n]
            integers(j, "i k observed generation")
            u, o = j["i"], j["observed"]
            check(j["generation"] == seq+n and 0 <= u <= o < 90, "anchor generation or source")
            if pilot:
                check(o == u, "pilot observation")
            else:
                times(j, "begin end")
                check(ts[o]-TOL <= j["begin"] <= ts[o+1]+TOL
                      and host_end-TOL <= j["begin"] < j["end"], "anchor timing")
                host_end = j["end"]
            n += 1
        chunk = jobs[start:n]
        check(f["seq"] == seq and f["generation"] == seq+n, "unexplained generation")
        if p == "K" and seq == 2:
            expected = [(0,k) for k in range(-4,5) if k != 1]
            if not pilot and i == 90 and len(chunk) < len(expected):
                expected = expected[:len(chunk)]
        elif p == "I" and i < 90:
            expected = [(i,k) for k in bracket(i) if k not in have]
            if chunk and not pilot:
                check(f["begin"]-TOL <= chunk[0]["begin"] and
                      host_end <= f["begin"] + f["host"] + TOL, "advance preparation")
        elif p == "I" and not pilot and not correction and chunk:
            # Release can interrupt acquisition of a pair. Only the first
            # knot of the discarded request can remain before input 90.
            u = chunk[0]["i"]
            missing = [k for k in bracket(u) if k not in have]
            check(prev < u < 90 and len(missing) == 2 and host_end + TOL >= ts[-1],
                  "orphan preparation")
            expected = [(u, missing[0])]
        else:
            expected = []
        check([(j["i"], j["k"]) for j in chunk] == expected, "wrong anchor bracket")
        have.update(k for _,k in expected)
        pair = bracket(i)
        ready = have.issuperset(pair)
        route = "native" if correction or not ready else "knot" if len(pair) == 1 else "blend"
        check(f["kind"] == route and (number(f["engine"]) if route == "native"
              else f["engine"] is None), "frame route")
        if not pilot:
            # The producer may overlap the previous GPU receipt, but two
            # producer jobs and two display submissions cannot overlap.
            earliest = previous_host if p == "I" and i < 90 else host_end
            check(f["begin"] + TOL >= earliest and number(f["display"]) and f["display"] > 0
                  and f["end"]-f["display"]+TOL >= max(f["begin"]+f["host"],
                      fs[seq-3]["end"] if seq > 2 else ts[0]), "overlapping work")
            host_end = f["begin"] + f["host"]
        prev = i
    check(n == len(jobs) and (not pilot or not grid or len(have) == 9), "orphan job")
    if not pilot:
        check(abs(g["prep"] - sum(j["end"]-j["begin"] for j in jobs)) <= TOL, "prep cost")
    return len(fs) + 2


def nav_row(row, pilot):
    p, steps, trace = row["policy"], row["steps"], row["trace"]
    if pilot:
        check([s["photo"] for s in steps] == ["B", "C"], "navigation pilot coverage")
    else:
        navigation(row)
    check(len(trace) == 2, "missing switch trace")
    for i, (s,t) in enumerate(zip(steps, trace, strict=True)):
        integers(s, "live_seq full_seq")
        integers(t, "group strips flushes bayer live_path full_path")
        check(s["hit"] is False and s["reuse"] is False and number(s["decode"]) and s["decode"] > 0
              and (s["live_seq"],s["full_seq"]) == (2*i+2,2*i+3)
              and number(s["diagnostic_ms"]) and (s["diagnostic_ms"] > 0) == pilot, "visit evidence")
        group, strips = t["group"], t["strips"]
        check(t["bayer"] == 1 and strips > 0 and (2 <= group <= 4 if p in "BN" else group == 1)
              and t["flushes"] == (strips+group-1)//group and t["full_path"] == 0
              and t["live_path"] == (2 if p in "TN" else 1), "switch path")
        if pilot:
            continue
        times(s, "lookup drain full_display live_view full_view live_engine full_engine")
        opened = "trim_ms params_ms upload_ms demosaic_ms build_ms reply_ms"
        times(t, opened + " setup_ms work_ms")
        check(0 < t["work_ms"] <= t["demosaic_ms"]-t["setup_ms"]+.01
              and sum(t[k] for k in opened.split()) + s["decode"] <= s["open"]+.02
              and s["full"] + s["solve"] <= s["total"]+TOL, "switch accounting")
        for tier, prior, display in (("live","open","display"), ("full","live","full_display")):
            parts = [t[tier+"_"+k+"_ms"] for k in ("tier","process","output","film","read")]
            build, process, output, film, read = parts
            check(all(map(number, parts)) and 0 < film <= process+.01 and read <= output+.01
                  and build+process+output <= s[tier+"_view"]+.02 and s[display] > 0
                  and s[prior]+s[tier+"_view"]+s[display] <= s[tier]+TOL, "view accounting")
    return 5


def batch(data, kind, pilot):
    check(data["kind"] == kind and data["pilot"] is pilot and data["hz"] == 165, "batch setup")
    orders = ORDERS[:1] if pilot else ORDERS
    policies = "HPIK" if kind == "drag" else "DBNT"
    slots = ("0132", "1203", "2310", "3021", "0213", "3120")
    order = [(b,a,policies[int(j)]) for b,arms in enumerate(orders) for a in arms
             for j in slots[(b+2*"TQR".index(a))%6]]
    rows = data["rows"]
    check([(r["block"],r["arm"],r["policy"]) for r in rows] == order, "batch order")
    check(len(data["loads"]) == len(orders) and all(number(v) and v <= 100 for v in data["loads"])
          and number(data["seconds"]) and data["seconds"] > 0, "incomplete batch")
    for row in rows:
        integers(row, "block count checks maximum")
        if not pilot:
            times(row, "total drain settle peak")
            check(0 < row["settle"] <= row["drain"] < row["total"] and row["peak"] > 0, "drain")
        count = drag_row(row, pilot) if kind == "drag" else nav_row(row, pilot)
        expected = count if pilot else (2 if kind == "drag" else 1)
        check(row["count"] == count and row["checks"] == expected
              and row["maximum"] in (0,1), "GPU coverage")
    return dict(rows=len(rows), checks=sum(r["checks"] for r in rows),
                receipts=sum(r["count"] for r in rows))


def validate(drag, nav, pixels, navpilot):
    """Validate formal runs and diagnostic coverage independently. Return only counters."""
    try:
        return dict(drag=batch(drag,"drag",False), nav=batch(nav,"nav",False),
                    pixels=batch(pixels,"drag",True), navpilot=batch(navpilot,"nav",True))
    except (KeyError, IndexError, TypeError, OverflowError):
        raise Invalid("malformed audit record") from None


def self_check(drag, nav, pixels, navpilot):
    """Mutate copied rows only. Call validate first on original records."""
    k = next(r for r in drag["rows"] if r["policy"] == "K")
    i = next(r for r in pixels["rows"] if r["policy"] == "I")
    p = next(r for r in drag["rows"] if r["policy"] == "P")
    d = nav["rows"][0]
    cases = [(k, ("gesture","jobs",0,"observed"), 90, drag_row, False),
             (k, ("gesture","jobs",0,"begin"), -1, drag_row, False),
             (k, ("gesture","frames",0,"generation"), 2, drag_row, False),
             (i, ("gesture","jobs",0,"k"), 1, drag_row, True),
             (p, ("gesture","jobs"), k["gesture"]["jobs"], drag_row, False),
             (d, ("steps",0,"hit"), True, nav_row, False),
             (d, ("trace",0,"live_path"), 3, nav_row, False),
             (navpilot, ("rows",), navpilot["rows"][:-1], lambda r,p: batch(r,"nav",p), True)]
    for source, path, value, fn, pilot in cases:
        obj = target = deepcopy(source)
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        try:
            fn(obj, pilot)
        except Invalid:
            continue
        raise Invalid("negative control accepted")
    return len(cases)
