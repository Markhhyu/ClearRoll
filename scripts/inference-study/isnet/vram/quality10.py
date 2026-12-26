"""Synthetic FIR matrix. No runtime override outside this research collector."""
from contextlib import ExitStack
import json
import math
from unittest.mock import patch

import ladder as L
import phase
import replay09 as source
import replay10
from ladder import check, number

DIMS = (4000, 3000)
FILMS = {"edge12": "kodak_vision3_50d", "effects12": "kodak_portra_400"}
REGIONS = ("edge", "gradient", "saturation", "texture")


def recipe(name, stage):
    active = name == "effects12"
    ev = {"preview": .125, "tiff16": -.5 if active else .75, "exr": -.25}[stage]
    return dict(film_stock=FILMS[name], exposure_compensation_ev=ev, grain_seed=120167,
                grain_active=active, halation_active=active, glare_active=active,
                grain_amount=1., halation_amount=1., glare_amount=1.)


def verify_recipe(values, name, stage, *, exact):
    expected = recipe(name, stage)
    check(type(values) is dict and (not exact or set(values) == set(expected)), "recipe fields")
    for k, v in expected.items():
        actual = values.get(k)
        check((type(actual) in (int, float) if type(v) is float else type(actual) is type(v))
              and actual == v, "recipe readback")


def validate_trace(data, dims, effects):
    """Preserve phase's schema and budget checks. engine.cpp:1670 uses 4P with glare."""
    STAGES = phase.STAGES
    check(type(data) is list and len(data) == 3, "events")
    for i, row in enumerate(data):
        check(set(row) == {"stage", "available", "miss", "ok", "estimated", "dims", "begin",
                           "end", "peaks", "estimate", "payload"}, "schema")
        check(row["stage"] == STAGES[i] and row["dims"] == list(dims)
              and all(type(d) is int for d in row["dims"])
              and all(row[k] is True for k in ("available", "miss", "ok"))
              and row["estimated"] is (i < 2), "events")
        for key in ("begin", "end", "peaks"):
            check(type(row[key]) is list and len(row[key]) == 4, "telemetry")
            for value in row[key]:
                number(value, 0, 8192 << 20, True)
        at, requested, capacity, resident = row["peaks"]
        check(0 < at <= requested <= capacity <= resident, "stage")
        # Pending blocks aren't in the endpoint sum. The fourth field is a
        # cumulative frame high-water mark, not part of this snapshot.
        for live, idle, persistent, _ in (row["begin"], row["end"]):
            check(live <= capacity and live + idle + persistent <= resident, "stage endpoint")
        if i < 2:
            size = (5, 4 if effects else 3)[i] * math.prod(dims) * 12
            number(row["estimate"], size, size, True)
            check(row["payload"] is None, "stage")
        else:
            size = 6 * math.prod(dims)
            number(row["payload"], size, size, True)
            check(row["estimate"] is None, "stage")


def fixture(folder, dims):
    from PIL import Image
    import numpy as np
    check(dims == DIMS, "fixture")
    w, h = dims
    x = np.arange(w // 2, dtype=np.uint32)[None, :]
    y = np.arange(h // 2, dtype=np.uint32)[:, None]
    image = np.empty((h, w, 3), dtype=np.uint8)
    # Slanted hard steps and one-pixel lines. No antialiasing.
    image[:h//2, :w//2] = (255 * (((x+y//3) % 211 < 104) ^ (x % 191 == 0)))[..., None]
    image[:h//2, w//2:] = ((x*32//(w//2) + y % 3)[..., None] * [1., .75, .5])
    colours = np.array([[255,0,0],[0,255,0],[0,0,255],[0,255,255],[255,0,255],[255,255,0]],
                       dtype=np.uint8)
    image[h//2:, :w//2] = colours[(x//113+y//83) % 6]
    for channel in range(3):
        image[h//2:, w//2:, channel] = ((x*(47+channel*14)) ^ (y*127) ^ (x*y >> 2)) & 255
    # A bounded central subject keeps the segmentation gate meaningful on all charts.
    for j in range(h//2 - 480, h//2 + 481):
        radius = int(320*(1 - ((j - h//2)/480)**2)**.5)
        image[j, w//2-radius:w//2+radius+1] = (232, 172, 78)
    path = folder / "chart.png"
    check(not path.exists(), "output")
    Image.fromarray(image).save(path)
    with Image.open(path) as decoded:
        check(decoded.mode == "RGB" and np.array_equal(image, np.asarray(decoded)), "fixture")
    return path


def stages(log, dims, mode, effects):
    """Use the original stage checks with explicit per-recipe feature flags."""
    prefix = b"memory_estimate "
    events = [json.loads(line[len(prefix):], object_pairs_hook=L.unique)
              for line in log.splitlines() if line.startswith(prefix)]
    check(mode == "T" and dims == DIMS, "trace mode")
    full = [e for e in events if (e["width"], e["height"]) == dims]
    check(len(full) == 6 and sum(e["stage"] == "output-export" for e in events) == 2, "events")
    data = []
    for i, stage in enumerate(phase.STAGES):
        begin, end = full[2*i:2*i+2]
        for e, tag in ((begin, "begin"), (end, "end")):
            check(e["event"] == tag and e["stage"] == stage and e["cache"] == "miss"
                  and e["model"] == "empirical-planes-v2-observe-only", "events")
            check(all(e[k] is (effects and k in ("grain", "halation", "glare"))
                      for k in phase.FLAGS), "features")
            check(e["estimate_available"] is (i < 2), "estimate")
        check(end["stage_peak_available"] is True and end["success"] is True, "stage")
        data.append(dict(stage=stage, available=True, miss=True, ok=True, estimated=i < 2,
                         dims=list(dims), begin=[begin[k] for k in phase.ENDS],
                         end=[end[k] for k in phase.ENDS], peaks=[end[k] for k in phase.PEAKS],
                         estimate=end.get("estimated_additional_live_bytes"),
                         payload=end.get("output_payload_bytes")))
    validate_trace(data, dims, effects)
    return data


def one(name, context, guard, image, tag, basic, native, started, linear):
    import capture09
    import capture2 as c
    original = c.open_for_export
    reads = []

    def select(host, stage):
        delta = recipe(name, stage)
        host.rpc("set_params", session=host.sid, delta=delta)
        actual = host.rpc("get_params", session=host.sid)[0]["params"]
        verify_recipe(actual, name, stage, exact=False)
        reads.append(stage)
        return actual

    def opened(host, *args):
        size = original(host, *args)
        select(host, "preview")
        return size

    def params(host, ev):
        check(ev in (-.125, -.25), "marker")
        return select(host, "exr" if ev == -.25 else "tiff16")

    traced = tag in "TO"
    check(traced == (linear is None), "collection")
    with ExitStack() as stack:
        stack.enter_context(patch.object(phase, "validate_trace",
                                         lambda data, size: validate_trace(data, size, name == "effects12")))
        stack.enter_context(patch.object(c, "params", params))
        stack.enter_context(patch.object(c, "open_for_export", opened))
        if traced:
            def observe(log, dims, mode):
                return stages(log, dims, mode, name == "effects12")
            stack.enter_context(patch.object(phase, "trace", observe))
        result = capture09.one(context, guard, image, DIMS, tag, "probe" if traced else "float",
                               basic, native, started, linear=linear)
    check(reads == (["preview", "tiff16"] if traced else ["preview", "tiff16", "exr"]), "readback")
    return result


def compare(paths, captures):
    """ZIP blocks are scanlines of planar B,G,R, each row has three width-sized runs."""
    import exr09
    import numpy as np
    w, h = DIMS
    report = exr09.compare(paths, DIMS, captures)
    stats = {region: [0, 0., 0] for region in REGIONS}
    with ExitStack() as stack:
        streams = [stack.enter_context(p.open("rb")) for p in paths]
        offsets = [exr09.header(f, DIMS)[1] for f in streams]
        for i, positions in enumerate(zip(*offsets, strict=True)):
            y = i*16
            rows = min(16, h-y)
            a, b = [exr09.block(f, pos, y, rows*12*w).reshape(rows, 3, w)
                    for f, pos in zip(streams, positions)]
            delta = np.abs(np.subtract(a, b, dtype=np.float64))
            qa, qb = ((np.clip(x, 0, 1)*65535.0 + .5).astype(np.int32) for x in (a, b))
            for n, region in enumerate(REGIONS):
                half = n//2
                first = max(half*(h//2)-y, 0)
                last = min((half+1)*(h//2)-y, rows)
                if first >= last:
                    continue
                s = np.s_[first:last, :, (n%2)*w//2:(1+n%2)*w//2]
                values = stats[region]
                values[0] += delta[s].size
                values[1] = max(values[1], float(delta[s].max()))
                values[2] += int(np.count_nonzero(np.abs(qa[s]-qb[s]) > 1))
    precision(report, stats)
    return report, stats


def precision(report, stats):
    source.rule.quality_fp32(DIMS, **report)
    check(set(stats) == set(REGIONS), "regions")
    for count, maximum, outliers in stats.values():
        number(count, 9000000, 9000000, True)
        number(maximum, 0, 3e-5)
        number(outliers, 0, 90, True)
    check(report["maximum"] == max(s[1] for s in stats.values()) and
          report["outliers"] == sum(s[2] for s in stats.values()), "totals")


def frame(nodes, dims, candidate, mode, stage_requests):
    # A different recipe need not attain its global maximum in the two FIR nodes.
    check(dims == DIMS and mode == "default", "scope")
    _, size, submits, flushes = nodes["frame"][0]
    check(size == len(nodes["edge"]) and submits > 0 and flushes > 0, "frame")
    req = {row[0]: row[4] for row in nodes["req"]}
    check(list(stage_requests) == [max(req.get(i, 0) for i in range(8)), req[9], req[11]],
          "stage disagreement")
    life = [source.rule.lifetime(nodes["edge"], site, candidate, mode) for site in (2, 5)]
    check(all(event["reused"] == candidate for event in life), "reuse")
    return dict(peak=max(req.values()), life=life, submits=submits, flushes=flushes)


def arm(record, tag, name):
    check(name in FILMS, "recipe")
    with (patch.object(source.rule, "frame", frame),
          patch.object(phase, "validate_trace",
                       lambda data, size: validate_trace(data, size, name == "effects12"))):
        return source.arm(record, tag, DIMS, "probe" if tag in "TO" else "float", 4096)


def pair(entries):
    t, o = [e["entry"] for e in entries[:2]]
    check(len(t["batches"]) == len(o["batches"]) and
          t["nodes"]["frame"][0][2:] == o["nodes"]["frame"][0][2:], "submit-count")


def replay(g, name):
    check(name in FILMS and g["batch"] in (name+"-1", name+"-2"), "identity")
    early = replay10.screen(g, name, 2008)
    if early is not None:
        return early
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense","points",
                     "entries","elapsed","match","float","regions","recipe","fixture"} and
          g["match"] is True and g["state"] == "passed" and
          g["fixture"] == list(REGIONS), "quality")
    for actual, stage in zip(g["recipe"], ("preview","tiff16","exr"), strict=True):
        verify_recipe(actual, name, stage, exact=True)
    for count in (g["hosts"], g["done"], len(g["entries"])):
        number(count, 4, 4, True)
    precision(g["float"], g["regions"])
    demand, frames = zip(*(arm(rec, tag, name) for rec, tag in zip(g["entries"], "TODC", strict=True)))
    pair(g["entries"])
    rows = [rec["entry"]["sample"]["row"] for rec in g["entries"]]
    number(g["elapsed"], sum(x["elapsedSec"] for x in rows)-.004, 900)
    check(g["elapsed"] < 900, "deadline")
    return dict(accepted=4, demand=max(demand), free=min(r["free"] for r in rows),
                gap=max(r["gapMs"] for r in rows), frames=frames[:2], maximum=g["float"]["maximum"])
