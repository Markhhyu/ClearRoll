"""P527 first visits. Keep native diagnostics numeric and free of host log text."""
from math import isfinite
import re
from time import perf_counter as now

from exact_nav import solve
from motion_host import START, POST, check
from motion_probe import sample


def _idle(h, c):
    check(not h.held and not h.parked and not h.host.early and c.active is None
          and h.mem[16:28] == bytes(12), "navigation pending")
    pressure = h.pressure()
    check(not any(pressure[k] for k in ("pending", "in_flight", "estimated_in_flight_bytes",
                                       "cache_entries", "cache_bytes", "hits", "joins")),
          "unexpected prefetch")


def visit(h, c, photo, ref, diagnostic):
    """All cumulative timings start before closing the previous session."""
    check(photo in ("B", "C") and h.session and photo != h.photo, "navigation state")
    _idle(h, c)
    previous = h.session
    started = now()
    info = h.acquire(photo, START)
    opened = now()
    check(h.session and h.session != previous and h.photo == photo and info["hit"] is False
          and info["reuse"] is False and info["decode"] > 0, "fresh open required")
    params = h.params
    row = dict(photo=photo, open=(opened-started)*1000, decode=info["decode"],
               lookup=info["lookup"], hit=False, reuse=False)
    overhead = 0.
    for tier, key in (("live", "start"), ("full", "full")):
        label = photo + tier
        begin = now()
        f = h.view(POST, h.geom[photo], tier)
        rendered = now()
        check(f["photo"] == photo and f["tier"] == tier and not f["cached"]
              and sample(h, f["slot"]) == ref[photo][key]["sample"], "wrong source frame")
        done, display = c.show(f, label if diagnostic else "")
        check(not h.held and c.active is None and c.seq == f["generation"] and display > 0,
              "missing display receipt")
        row[tier] = (done-started)*1000 - overhead
        row[tier+"_view"] = (rendered-begin)*1000
        row[tier+"_engine"] = f["engine"]
        row[tier+"_seq"] = c.seq
        row["display" if tier == "live" else "full_display"] = display
        if diagnostic:
            cp = c.checks[label]
            check(cp["expected"] == ref[photo][key]["whole"] and cp["photo"] == photo
                  and cp["generation"] == f["generation"] and cp["seq"] == c.seq
                  and cp["maximum"] <= 1, "wrong diagnostic frame")
            overhead += (now()-done)*1000
    begin = now()
    metered = solve(h)
    end = now()
    check(metered == ref[photo]["solve"], "deferred meter")
    h.verify(params)
    _idle(h, c)
    row.update(solve=(end-begin)*1000, total=(end-started)*1000-overhead,
               drain=(now()-end)*1000, diagnostic_ms=overhead)
    return row


_FIELDS = {
    "rcd": "group strips flushes setup_ms work_ms",
    "open": "bayer trim_ms params_ms upload_ms demosaic_ms build_ms reply_ms",
    "view": "live path tier_ms process_ms output_ms film_ms read_ms",
}


def _parse(line, kind):
    parts = line.split()
    keys = _FIELDS[kind].split()
    check(parts[:2] == ["P527", kind] and len(parts) == len(keys)+2, "native marker order")
    values = {}
    for key, token in zip(keys, parts[2:], strict=True):
        name, _, raw = token.partition("=")
        ms = key.endswith("_ms")
        check(name == key and re.fullmatch(r"[0-9]{1,9}\.\d{3}" if ms else r"[0-9]{1,9}", raw),
              "native numeric field")
        values[key] = float(raw) if ms else int(raw)
    return values


def traces(h, steps):
    """After host shutdown, match A-live, then two new live/full pairs in visit order."""
    check(h.policy in ("D", "B", "T", "N") and len(steps) == 2 and
          {s["photo"] for s in steps} == {"B", "C"}, "navigation trace scope")
    lines = [s for s in h.host.stderr if s.startswith(("P527 rcd ", "P527 open ", "P527 view "))]
    check(len(lines) == 11 and h.host.stderr.count("K916 lazy meter") == 5
          and "K916 transient" not in h.host.stderr, "native trace counts")
    rows = []
    for j, step in enumerate([None, *steps]):
        offset = 0 if not j else 4*j-1
        rcd = _parse(lines[offset], "rcd")
        opened = _parse(lines[offset+1], "open")
        live = _parse(lines[offset+2], "view")
        group, strips = rcd["group"], rcd["strips"]
        check(opened["bayer"] == 1 and strips > 0 and
              (2 <= group <= 4 if h.policy in ("B", "N") else group == 1)
              and rcd["flushes"] == (strips+group-1)//group
              and 0 < rcd["work_ms"] <= opened["demosaic_ms"]-rcd["setup_ms"]+.01,
              "RCD path")
        check(live["live"] == 1 and live["path"] == (2 if h.policy in ("T", "N") else 1),
              "live tier path")
        if step is None:
            continue
        full = _parse(lines[offset+3], "view")
        check(full["live"] == 0 and full["path"] == 0, "full tier path")
        check(sum(v for k, v in opened.items() if k.endswith("_ms")) + step["decode"]
              <= step["open"]+.02, "open accounting")
        result = dict(**rcd, **opened)
        for tier, v in (("live", live), ("full", full)):
            check(0 < v["film_ms"] <= v["process_ms"]+.01 and
                  0 <= v["read_ms"] <= v["output_ms"]+.01 and
                  v["tier_ms"] + v["process_ms"] + v["output_ms"] <= step[tier+"_view"]+.02,
                  "render accounting")
            result.update({tier+"_"+k: val for k, val in v.items() if k != "live"})
        check(all(isfinite(v) for v in result.values()), "native timing")
        rows.append(result)
    return rows
