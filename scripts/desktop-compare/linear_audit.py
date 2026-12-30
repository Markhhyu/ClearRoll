"""J641 offline audit. Reads anonymous objects only, never launches a host."""
from instant_validate import ORDERS, drag_row, nav_row, integers
from instant_stats import Invalid, check, number, times


def _drag(row, pilot):
    p, g, marks = row["policy"], row["gesture"], row["marks"]
    frames = g["frames"]
    n = len(frames)
    check(1 <= n <= 91 and g["jobs"] == [] and g["internal"] == g["anchors"] == 0
          and all(f["kind"] == "native" for f in frames), "approximation or preparation")
    times(g, "prep")
    check(g["prep"] == row["seed_ms"] == 0, "unexpected preparation cost")
    integers(row, "manual reuse minilab")
    integers(marks, "ev seed gpu print mini scan")
    check(set(marks) == {"ev", "seed", "gpu", "print", "mini", "scan", "counts"}
          and row["manual"] == row["reuse"] == row["minilab"] == marks["print"] == n,
          "manual and print path")
    ev, gpu = (n if p in "EX" else 0), (n + 1 if p in "GX" else 0)
    counts = marks["counts"]
    check(marks["seed"] == int(ev > 0) and marks["ev"] == ev and marks["gpu"] == gpu
          and marks["mini"] == marks["scan"] == (gpu if pilot else 0)
          and isinstance(counts, list) and len(counts) == (ev if pilot else 0),
          "wrong J641 coverage")
    # A reused allocation alone is not evidence of any successful lookup.
    for pair in counts:
        check(isinstance(pair, (tuple, list)) and len(pair) == 2
              and all(type(v) is int for v in pair)
              and 0 < pair[0] <= pair[1] <= 2400**2 and pair[1] == counts[0][1],
              "missing EV pixel hits or changed dimensions")
    if pilot:
        check(all(number(t) for t in g["arrivals"]), "diagnostic arrivals")
    return drag_row(dict(row, policy="P"), pilot)


def _nav(row, pilot):
    p, tags = row["policy"], row["raw"]
    check(isinstance(tags, list) and len(tags) == (0 if p == "N" else 3),
          "missing or unsolicited RAW markers")
    # A is opened before the two timed switches. Its tag is mandatory too.
    for tag in tags:
        integers(tag, "code rows size")
        times(tag, "ms source")
        check(tag["code"] == 0 and tag["ms"] > 0, "decoder failure")
        common = {"code", "rows", "ms", "source", "size"}
        if p == "C":
            check(set(tag) == common | {"event"} and tag["event"] == "hit"
                  and tag["rows"] == 0 and tag["size"] == 73400320, "cache fallback")
        else:
            integers(tag, "workers")
            check(set(tag) == common | {"workers"} and tag["workers"] == 8
                  and tag["rows"] == {"F": 5120, "S": 4688}[p]
                  and tag["source"] == tag["size"] == 0, "wrong RAW path")
    return nav_row(dict(row, policy="N"), pilot)


def _batch(data, kind, pilot):
    check(data["kind"] == kind and data["pilot"] is pilot and type(data["hz"]) is int
          and data["hz"] == 165, "batch identity")
    orders = ORDERS[:1] if pilot else ORDERS
    drag = kind == "drag"
    policies = "PEGX" if drag else "NFSC"
    rotations = ("0132", "1203", "2310", "3021", "0213", "3120")
    expected = [(b, a, policies[int(i)]) for b, arms in enumerate(orders) for a in arms
                for i in rotations[(b + 2 * "TQR".index(a)) % 6]]
    rows = data["rows"]
    check([(r["block"], r["arm"], r["policy"]) for r in rows] == expected, "batch order")
    check(len(data["loads"]) == len(orders) and all(number(x) and x <= 100 for x in data["loads"])
          and number(data["seconds"]) and data["seconds"] > 0, "incomplete batch")
    for row in rows:
        integers(row, "block count checks maximum")
        times(row, "total drain settle peak")
        check(0 < row["settle"] <= row["drain"] < row["total"] and row["peak"] > 0,
              "unaccounted drain")
        count = _drag(row, pilot) if drag else _nav(row, pilot)
        check(row["count"] == count and row["checks"] == (count if pilot else 2 if drag else 1)
              and row["maximum"] == 0, "window coverage or mismatch")
    return dict(rows=len(rows), checks=sum(r["checks"] for r in rows),
                receipts=sum(r["count"] for r in rows))


def validate(drag, nav, drag_pilot, nav_pilot):
    """Audit each batch independently, with no pooling of diagnostic frames."""
    try:
        return dict(drag=_batch(drag, "drag", False), nav=_batch(nav, "nav", False),
                    drag_pilot=_batch(drag_pilot, "drag", True),
                    nav_pilot=_batch(nav_pilot, "nav", True))
    except (KeyError, IndexError, TypeError, OverflowError, AttributeError):
        raise Invalid("malformed J641 audit record") from None


def _replace(obj, path, value):
    """Copy the changed branch only. Preserve the original record."""
    if not path:
        return value
    result = obj.copy()
    k = path[0]
    result[k] = _replace(obj[k], path[1:], value)
    return result


def self_check(drag, nav, drag_pilot, nav_pilot):
    """Run negative controls on previously validated records, without replay."""
    def cell(batch, policy):
        return next(r for r in batch["rows"] if r["policy"] == policy)

    x, e = cell(drag_pilot, "X"), cell(drag, "E")
    cases = [
        (_drag, x, True, ("marks", "counts", 0), [0, x["marks"]["counts"][0][1]]),
        (_drag, x, True, ("marks", "seed"), 0),
        (_drag, x, True, ("marks", "mini"), 0),
        (_drag, x, True, ("marks", "scan"), 0),
        (_drag, x, True, ("gesture", "frames", 0, "i"), 2),
        (_drag, e, False, ("marks", "counts"), [[1, 1]]),
        (_drag, e, False, ("marks", "ev"), 0),
        (_drag, e, False, ("gesture", "frames", 0, "kind"), "blend"),
        (_drag, e, False, ("gesture", "frames", 0, "generation"), 1),
        (_drag, e, False, ("gesture", "jobs"), [{}]),
        (_drag, cell(drag, "G"), False, ("marks", "scan"), 1),
        (_drag, cell(drag, "P"), False, ("marks", "gpu"), 1),
        (_nav, cell(nav, "N"), False, ("raw",), cell(nav, "F")["raw"]),
        (_nav, cell(nav, "F"), False, ("raw", 0, "rows"), 4688),
        (_nav, cell(nav, "S"), False, ("raw", 1, "workers"), 1),
        (_nav, cell(nav, "C"), False, ("raw", 2, "event"), "miss"),
        (_nav, cell(nav_pilot, "C"), True, ("raw", 0, "size"), 0),
        (_nav, cell(nav_pilot, "N"), True, ("steps", 0, "hit"), True),
    ]
    for batch, kind, pilot in ((drag, "drag", False), (nav, "nav", False),
                               (drag_pilot, "drag", True), (nav_pilot, "nav", True)):
        rows = batch["rows"]
        def audit(obj, diagnostic, label=kind):
            return _batch(obj, label, diagnostic)
        cases.extend([(audit, batch, pilot, ("rows",), rows[1:2] + rows[:1] + rows[2:]),
                      (audit, batch, pilot, ("rows", 0, "maximum"), 1)])
    for fn, source, pilot, path, value in cases:
        try:
            fn(_replace(source, path, value), pilot)
        except Invalid:
            continue
        raise Invalid("negative control accepted")
    return len(cases)
