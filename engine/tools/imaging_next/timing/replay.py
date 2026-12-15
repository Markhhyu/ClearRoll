"""B4 host-only A/A pilot. Synthetic PNG, same executable and device, no UI timings."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import sys
from threading import Timer
from time import perf_counter_ns

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parents[1] / "tests"))
from freeze import build_manifest, check_lock, sha
from host_smoke import Host, write_png

FILMS = ("kodak_vision3_50d", "kodak_vision3_250d")
PAPER = "kodak_2383"
WIDTH, HEIGHT = 960, 640


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def summary(rows, pairs):
    result = {}
    for film in FILMS:
        selected = [r for r in rows if r["film"] == film and r["pair"] >= 0]
        order = [(i, arm) for i in range(pairs) for arm in ("AB" if i % 2 == 0 else "BA")]
        require([(r["pair"], r["arm"]) for r in selected] == order, "incomplete A/A pairs")
        require(len({r["pixel_sha256"] for r in selected}) == 1, "A/A pixel drift")
        differences = []
        for i in range(0, len(selected), 2):
            times = {r["arm"]: r["switch_ms"] for r in selected[i:i + 2]}
            differences.append(100 * (times["B"] / times["A"] - 1))
        def stats(numbers):
            return {"p50": median(numbers), "p95": sorted(numbers)[math.ceil(len(numbers) * .95) - 1]}
        result[film] = {"switch_ms": stats([r["switch_ms"] for r in selected]),
                        "repeat_ms": stats([r["repeat_ms"] for r in selected]),
                        "paired_delta_percent": stats(differences),
                        "absolute_paired_delta_percent": stats([abs(d) for d in differences])}
    require(len({r["pixel_sha256"] for r in rows}) == 2, "stock selection has no effect")
    return result


def pilot(host, photo, resources, api, pairs):
    def call(method, params=None):
        header, data = host.call(method, params)
        require(header.get("ok"), (method, header.get("error")))
        return header["result"], data

    hello, _ = call("hello")
    device = hello["backend"]
    caps = hello["capabilities"]["backend"]
    require(device["available"] and device["api"] == "vulkan" and device["render_core"] == "native-vulkan"
            and caps["vulkan_api_version"] == api and Path(hello["resources_dir"]).resolve() == resources,
            "wrong backend or resources")

    def setup():
        reply, _ = call("hello")
        counters = reply["capabilities"]["backend"]["session_cache"]
        return {k: counters[k] for k in ("hits", "misses", "setup_cam16", "setup_tc_luts")}

    params = {"film_stock": FILMS[1], "print_stock": PAPER, "auto_exposure": False,
              "grain_active": False, "halation_active": False, "glare_active": False}
    opened, _ = call("open", {"path": str(photo), "process_version": 2, "params": params})
    sid = opened["session"]
    view = {"session": sid, "tier": "full", "long_edge": WIDTH, "format": "rgba16", "display": "srgb"}
    rows = []
    baseline = {}
    for pair in range(-1, pairs):
        for arm in ("AB" if pair % 2 == 0 else "BA"):
            for film in FILMS:
                before = setup()
                t0 = perf_counter_ns()
                changed, _ = call("set_params", {"session": sid, "delta": {"film_stock": film}})
                result, pixels = call("render_view", view)
                t1 = perf_counter_ns()
                again, repeat = call("render_view", view)
                t2 = perf_counter_ns()
                after = setup()
                effective = changed["params"]
                require(effective["film_stock"] == film and effective["print_stock"] == PAPER,
                        "wrong stock or paper")
                require(all(effective[k] is False for k in ("auto_exposure", "grain_active",
                                                            "halation_active", "glare_active")),
                        "unexpected effects")
                require(result["print_cached"] is False and again["print_cached"] is True,
                        "print cache control failed")
                require(pixels == repeat and len(pixels) == WIDTH * HEIGHT * 8, "invalid cached frame")
                digest = hashlib.sha256(pixels).hexdigest()
                require(baseline.setdefault(film, digest) == digest, "unstable stock output")
                if pair >= 0:
                    require(after["misses"] == before["misses"] and after["hits"] > before["hits"],
                            "unexpected setup cache trajectory in warm pair")
                rows.append({"pair": pair, "arm": arm, "film": film, "pixel_sha256": digest,
                             "setup_before": before, "setup_after": after,
                             "switch_ms": (t1 - t0) / 1e6, "repeat_ms": (t2 - t1) / 1e6})
    memory, _ = call("memory_report")
    call("close", {"session": sid})
    call("shutdown")
    require(host.p.wait(timeout=15) == 0, "host did not exit normally")
    return {"device": device, "api": api, "pairs": pairs, "paper": PAPER, "process_version": 2,
            "host_peak_rss_bytes": memory.get("process_peak_rss_bytes"),
            "pool_frame_high_water_bytes": memory["pool"]["frame_high_water_bytes"],
            "summary": summary(rows, pairs), "samples": rows}


def run_pilot(run, description, scope):
    parser = argparse.ArgumentParser(description=description)
    for flag in ("build", "manifest", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=12)
    parser.add_argument("--api", choices=("1.0", "1.2"), default="1.2")
    args = parser.parse_args()
    if not 2 <= args.pairs <= 100 or args.pairs % 2:
        parser.error("--pairs must be even and within 2..100")
    build = args.build.resolve()
    identity = json.loads(args.manifest.read_text(encoding="utf8"))["identity"]
    check_lock(identity, build_manifest(build))
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    photo = out / "chart.png"
    write_png(str(photo), WIDTH, HEIGHT)
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("SPK_", "SPEKTRAFILM_", "CLEARROLL_HOST_"))}
    for var in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CLEARROLL_TEST_DATA_DIR",
                "WEBVIEW2_USER_DATA_FOLDER"):
        env[var] = str(out)
    env.update(SPEKTRAFILM_VULKAN_API=args.api, SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
    resources = build / "engine/resources"
    host = Host([str(build / "engine/host/clearroll-host.exe"), "--resources", str(resources)], env=env)
    timer = Timer(300, host.p.kill)
    timer.start()
    try:
        report = run(host, photo, resources, args.api, args.pairs)
    finally:
        timer.cancel()
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)
    check_lock(identity, build_manifest(build))
    report.update(manifest_sha256=sha(args.manifest), fixture_sha256=sha(photo),
                  scope=f"{scope}; setup counters combine CAM16 and tc_lut")
    (out / "report.json").write_text(json.dumps(report, allow_nan=False, indent=2), encoding="utf8")
    print(json.dumps(report["summary"]))


def main():
    run_pilot(pilot, __doc__, 'synthetic host A/A')


if __name__ == "__main__":
    main()
