"""Real host navigation checks. Pass an approved RAW copy for the optional large-frame run."""
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from host_proof import good
from host_smoke import Host, write_dng_without_preview


def expect_cancel(host, method, params):
    token = {"progress_id": "cancel-" + method}
    good(host, "cancel", token)
    header, pixels = host.call(method, {**params, **token})
    assert not header["ok"] and header["error"]["code"] == "cancelled" and not pixels, method


def exercise(host, photo):
    hello, _ = good(host, "hello")
    assert hello["capabilities"]["raw_navigation_v2"] and "viewport_roi" in hello["view_options"]
    schema, _ = good(host, "params_schema")
    assert "viewport_roi" in schema["navigation_options"]
    source = {"path": str(photo)}
    params = {"grain_active": False, "auto_exposure": False, "glare_active": False,
              "halation_active": False}
    request = {**source, "params": params, "process_version": 2}
    expect_cancel(host, "open", request)
    expect_cancel(host, "thumbnail", {**source, "long_edge": 512})
    half, _ = good(host, "open", {**request, "decode": {"half_size": True}})
    sid = {"session": half["session"]}
    upgrade = {**sid, "decode": {"half_size": False}, "process_version": 2}
    expect_cancel(host, "redecode", upgrade)
    expect_cancel(host, "render_view", {**sid, "tier": "live"})
    full, _ = good(host, "redecode", upgrade)
    assert full.get("bayer_reused") and full["width"] > half["width"], "Bayer upgrade not exercised"
    geometry = {"quarterTurns": 1, "angle": 2.5, "flipV": True,
                "crop": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8}}
    view = {"tier": "full", "long_edge": 0, "geometry": geometry, "display": "srgb",
            "process_version": 2, "no_film": True,
            "adjustments": {"vignette": {"amount": -30, "midpoint": 40},
                            "localAdjustments": [{"kind": "radial", "cx": 0.54, "cy": 0.52,
                                                  "radius": 0.3, "exposure": -0.65}]}}
    for bad in [{"x": -1}, {"width": 0}, {"x": 1.5}, {"y": 65536}]:
        roi = {"x": 0, "y": 0, "width": 8, "height": 8, **bad}
        header, data = host.call("render_view", {**sid, **view, "viewport_roi": roi})
        assert not header["ok"] and not data
    regions = []
    for fmt, stride in [("rgba8", 4), ("rgba16", 8)]:
        base = {**sid, **view, "format": fmt, "no_film": fmt == "rgba8"}
        rendered, pixels = good(host, "render_view", base)
        w, h = (rendered["image"][axis] for axis in ("width", "height"))
        assert len(pixels) == w*h*stride
        for x, y in [(0, 0), (w//2, h//2), (w-37, h-29)]:
            region = {"x": x, "y": y, "width": 37, "height": 29}
            header, data = good(host, "render_view", {**base, "viewport_roi": region})
            assert header["viewport_roi"] == region and header["image"]["width"] == 37
            assert data == b"".join(pixels[(row*w+x)*stride:(row*w+x+37)*stride]
                                    for row in range(y, y+29)), "viewport pixels differ"
            regions.append(({**view, "format": fmt, "no_film": base["no_film"], "viewport_roi": region}, data))
        del pixels
    good(host, "close", sid)
    good(host, "prefetch", {"items": [source]})
    deadline = monotonic() + 20
    while True:
        report, _ = good(host, "memory_report")
        pf = report["prefetch"]
        assert pf["cache_bytes"] + pf["estimated_in_flight_bytes"] <= 220 * 1024**2
        if pf["in_flight"] or pf["cache_entries"]:
            break
        assert monotonic() < deadline, pf
        sleep(0.01)
    # Re-issue the same target while still in flight when the image is large.
    # A fast fixture can also be resident already. Both must still hit.
    good(host, "prefetch", {"items": [source]})
    fresh, _ = good(host, "open", request)
    assert fresh["timings_ms"]["prefetch_hit"] and fresh["prefetch_ms"] >= 0
    assert (fresh["width"], fresh["height"]) == (full["width"], full["height"])
    for tile, expected in regions:
        _, pixels = good(host, "render_view", {**tile, "session": fresh["session"]})
        assert pixels == expected, "upgraded Bayer differs from independent native decode"
    good(host, "close", {"session": fresh["session"]})
    # Retaining a staged half-open must not mark half-size pixels as native.
    retained, _ = good(host, "open", {**request, "retain_for_reverse": True, "decode": {"half_size": True}})
    good(host, "close", {"session": retained["session"]})
    reverse, _ = good(host, "open", {**request, "decode": {"half_size": True}})
    assert reverse["timings_ms"]["prefetch_hit"] and reverse["full_resolution"]
    assert (reverse["width"], reverse["height"]) == (full["width"], full["height"])
    tile, expected = regions[-1]
    _, pixels = good(host, "render_view", {**tile, "session": reverse["session"]})
    assert pixels == expected
    good(host, "close", {"session": reverse["session"]})
    final, _ = good(host, "memory_report")
    print("prefetch joins", final["prefetch"]["joins"], "wait_ms", final["prefetch"]["wait_ms"])
    print("PASS queued cancellation, Bayer upgrade, retarget, 6 native ROI byte comparisons",
          full["width"], full["height"])
    return full["width"] * full["height"]


def budget_and_rollback(command, photo):
    env = {**os.environ, "SPEKTRAFILM_GPU_DEMOSAIC": "0", "CLEARROLL_DISABLE_RAW_NAVIGATION_V2": "1"}
    host = Host(command, env=env)
    try:
        hello, _ = good(host, "hello")
        assert not hello["capabilities"]["raw_navigation_v2"] and "viewport_roi" not in hello["view_options"]
        schema, _ = good(host, "params_schema")
        assert "navigation_options" not in schema
        good(host, "prefetch", {"items": [{"path": str(photo)}]})
        deadline = monotonic() + 20
        while True:
            report, _ = good(host, "memory_report")
            pf = report["prefetch"]
            if not pf["in_flight"] and not pf["pending"]:
                break
            assert monotonic() < deadline
            sleep(0.01)
        assert pf["rejected"] == 1 and not pf["cache_bytes"] and not pf["estimated_in_flight_bytes"], pf
        print("PASS CPU RGB prefetch over budget and fallback capability negotiation")
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, type=Path)
    parser.add_argument("--resources", required=True, type=Path)
    parser.add_argument("--photo", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="raw-navigation-") as folder:
        photo = args.photo or Path(folder) / "diagonal.dng"
        if not args.photo:
            write_dng_without_preview(photo, 173, 555, orientation=6,
                                      sample=lambda x, y: 65535 if x < 10 else 7000 + (x*y) % 40000)
        command = [str(args.host), "--resources", str(args.resources)]
        host = Host(command)
        try:
            pixels = exercise(host, photo.resolve())
            good(host, "shutdown")
            assert host.p.wait(timeout=15) == 0
        finally:
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=15)
        if pixels * 12 > 220 * 1024**2:
            budget_and_rollback(command, photo.resolve())


if __name__ == "__main__":
    main()
