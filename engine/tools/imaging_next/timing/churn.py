"""Pair the final 250D -> 50D switch with and without LRU eviction in one host."""

import hashlib
import math
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from replay import FILMS, HEIGHT, PAPER, WIDTH, require, run_pilot

STOCKS = dict(zip("ABCDE", (*FILMS, "kodak_portra_400", "kodak_ektar_100", "kodak_gold_200")))
ROUTES = {"resident": "ABCDBA", "evicted": "ACDEBA"}
PARAMS = {"print_stock": PAPER, "auto_exposure": False, "grain_active": False,
          "halation_active": False, "glare_active": False}
TIMINGS = ("set_params_ms", "render_ms", "switch_ms", "repeat_ms")


def schedule(pairs):
    # The initial A is opened once. Each final A is the next arm's starting A.
    for pair in range(-1, pairs):
        order = ("resident", "evicted") if pair % 2 == 0 else ("evicted", "resident")
        for arm in order:
            for stock in ROUTES[arm][1:]:
                yield pair, arm, stock


def check_frame(reply, pixels, cached):
    image = reply["image"]
    require(reply["tier"] == "full" and reply["process_version"] == 2
            and reply["print_cached"] is cached, "wrong view or print cache state")
    require((image["width"], image["height"], image["row_bytes"]) == (WIDTH, HEIGHT, WIDTH * 8)
            and image["format"] == "rgba16" and image["color_space"] == "sRGB"
            and image["processed"] is True and len(pixels) == WIDTH * HEIGHT * 8,
            "wrong frame format or payload")


def summary(rows, pairs):
    observed = [(r["pair"], r["arm"], r["stock"]) for r in rows]
    require(pairs >= 2 and pairs % 2 == 0 and observed == list(schedule(pairs)), "incomplete churn pairs")
    digests = {}
    target = {"resident": [], "evicted": []}
    lookups = set()
    for row in rows:
        stock = row["stock"]
        digest = row["pixel_sha256"]
        require(digests.setdefault(stock, digest) == digest, "stock pixel drift")
        if stock != "A":
            continue
        # Only test the final B -> A. The host combines CAM16 and exposure LUT
        # counters. CAM16 is already warm and its collection never evicts.
        before, after = row["setup_before"], row["setup_after"]
        require(before["setup_tc_luts"] == after["setup_tc_luts"] == 4
                and before["setup_cam16"] == after["setup_cam16"], "unexpected setup occupancy")
        misses = after["misses"] - before["misses"]
        hits = after["hits"] - before["hits"]
        require(misses == int(row["arm"] == "evicted") and hits >= 0 and hits + misses > 0,
                "unexpected setup hits or misses")
        lookups.add(hits + misses)
        if row["pair"] >= 0:
            target[row["arm"]].append(row)
    require(len(set(digests.values())) == len(STOCKS), "identical frames for distinct stocks")
    require(len(lookups) == 1, "unequal setup lookup counts")

    def stats(values):
        return {"p50": median(values), "p95": sorted(values)[math.ceil(.95 * len(values)) - 1]}

    result = {}
    for key in TIMINGS:
        hot = [row[key] for row in target["resident"]]
        cold = [row[key] for row in target["evicted"]]
        require(all(math.isfinite(t) and t > 0 for t in hot + cold), "invalid timing")
        result[key] = {"resident": stats(hot), "evicted": stats(cold),
                       "paired_evicted_minus_resident": stats([b - a for a, b in zip(hot, cold)])}
    return result


def pilot(host, photo, resources, api, pairs):
    def call(method, params=None):
        header, data = host.call(method, params)
        require(header.get("ok"), (method, header.get("error")))
        return header["result"], data

    hello, _ = call("hello")
    device = hello["backend"]
    require(device["available"] and device["api"] == "vulkan" and device["render_core"] == "native-vulkan"
            and hello["capabilities"]["backend"]["vulkan_api_version"] == api
            and Path(hello["resources_dir"]).resolve() == resources, "wrong backend or resources")

    def setup():
        reply, _ = call("hello")
        counters = reply["capabilities"]["backend"]["session_cache"]
        return {k: counters[k] for k in ("hits", "misses", "setup_cam16", "setup_tc_luts")}

    initial = dict(PARAMS, film_stock=STOCKS["A"])
    opened, _ = call("open", {"path": str(photo), "process_version": 2, "params": initial})
    require(opened["process_version"] == 2 and all(opened["params"][k] == v for k, v in initial.items()),
            "wrong initial recipe")
    sid = opened["session"]
    view = {"session": sid, "tier": "full", "long_edge": WIDTH, "format": "rgba16", "display": "srgb"}
    first, reference = call("render_view", view)
    check_frame(first, reference, False)
    rows = []
    for pair, arm, stock in schedule(pairs):
        request = {"session": sid, "delta": {"film_stock": STOCKS[stock]}}
        before = setup()
        t0 = perf_counter_ns()
        changed, _ = call("set_params", request)
        t1 = perf_counter_ns()
        frame, pixels = call("render_view", view)
        t2 = perf_counter_ns()
        cached, repeat = call("render_view", view)
        t3 = perf_counter_ns()
        after = setup()
        expected = dict(PARAMS, film_stock=STOCKS[stock])
        require(changed["invalidated"] == "shoot" and all(changed["params"][k] == v for k, v in expected.items()),
                "wrong stock change or recipe")
        check_frame(frame, pixels, False)
        check_frame(cached, repeat, True)
        require(pixels == repeat, "cached frame differs")
        require(stock != "A" or pixels == reference, "50D differs from initial frame")
        rows.append({"pair": pair, "arm": arm, "stock": stock, "pixel_sha256": hashlib.sha256(pixels).hexdigest(),
                     "setup_before": before, "setup_after": after,
                     "set_params_ms": (t1 - t0) / 1e6, "render_ms": (t2 - t1) / 1e6,
                     "switch_ms": (t2 - t0) / 1e6, "repeat_ms": (t3 - t2) / 1e6})
    memory, _ = call("memory_report")
    call("close", {"session": sid})
    call("shutdown")
    require(host.p.wait(timeout=15) == 0, "host did not exit normally")
    return {"device": device, "api": api, "paper": PAPER, "process_version": 2, "pairs": pairs,
            "stocks": STOCKS, "routes": ROUTES, "target": "B->A", "warmup_pair": -1,
            "host_peak_rss_bytes": memory.get("process_peak_rss_bytes"),
            "pool_frame_high_water_bytes": memory["pool"]["frame_high_water_bytes"],
            "summary": summary(rows, pairs), "samples": rows}


if __name__ == "__main__":
    run_pilot(pilot, __doc__, "synthetic host B->A churn")
