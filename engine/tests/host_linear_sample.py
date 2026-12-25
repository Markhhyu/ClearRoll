#!/usr/bin/env python3
"""Layer 2's white-balance eyedropper: one patch of the pre-grade linear print.

`sample_linear_print` exists so the front end can solve temperature/tint from
the pixel the viewport actually shows -- the linear ProPhoto print immediately
after print EDR, before Layer 2 and before the display transform. This test
pins the wire contract on a real host:

* it is advertised, accepts an explicit process_version 2 (re-decoding a
  Bayer source when needed) and echoes it, while a PV1 session without an
  explicit version is refused as `unsupported`;
* the patch it returns is exactly the mean of that window of the whole print
  `render_linear_print` publishes, so the eyedropper and the canvas agree;
* above-white values survive (nothing is clamped on the way out);
* the print cache is shared with the viewport, and a print-layer parameter
  change redevelops it instead of returning a stale pixel;
* out-of-range coordinates, a bad radius and an unknown session are readable
  `bad_request` refusals that leave the session untouched.

The optional `--timing-edge 8192` run measures one click on a 45 MP frame:

    py -3 engine/tests/host_linear_sample.py --host build/windows/engine/host/clearroll-host.exe \
        --resources build/windows/engine/resources --timing-edge 8192
"""

import argparse
from array import array
import json
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import time
import zlib

from host_proof import good
from host_smoke import Host, write_png

# 127 x 97 keeps the live tier equal to the source (no downscale), so one print
# pixel is one source pixel and the whole-frame capture below is the
# eyedropper's own input.
PHOTO = (127, 97)
# No stochastic effects: two calls must sample identical pixels (trap 1).
CALM = {"grain_active": False, "glare_active": False, "halation_active": False, "auto_exposure": False}
SAMPLE_KEYS = {"rgb", "width", "height", "radius"}


def patch_mean(payload, width, height, x, y, radius):
    """The window `sample_linear_print` documents: clamped patch, RGB float mean."""
    values = array("f")
    values.frombytes(payload)
    assert len(values) == width * height * 3, (len(values), width, height)
    cx = min(width - 1, max(0, int(math.floor(x * width))))
    cy = min(height - 1, max(0, int(math.floor(y * height))))
    x0, x1 = max(0, cx - radius), min(width - 1, cx + radius)
    y0, y1 = max(0, cy - radius), min(height - 1, cy + radius)
    total = [0.0, 0.0, 0.0]
    for row in range(y0, y1 + 1):
        for column in range(x0, x1 + 1):
            base = (row * width + column) * 3
            for channel in range(3):
                total[channel] += values[base + channel]
    count = (x1 - x0 + 1) * (y1 - y0 + 1)
    return [value / count for value in total], values


def sample(host, params, radius=None, process_version=None):
    request = {"session": params["session"], "x": params["x"], "y": params["y"]}
    if radius is not None:
        request["radius"] = radius
    if process_version is not None:
        request["process_version"] = process_version
    reply, payload = good(host, "sample_linear_print", request)
    assert not payload, "sample_linear_print must not return a pixel payload"
    expected_keys = SAMPLE_KEYS | ({"process_version"} if process_version is not None else set())
    assert set(reply) == expected_keys, reply
    if process_version is not None:
        assert reply["process_version"] == process_version, reply
    rgb = reply["rgb"]
    assert isinstance(rgb, list) and len(rgb) == 3, reply
    for value in rgb:
        assert isinstance(value, (int, float)) and not isinstance(value, bool), reply
        assert math.isfinite(value), reply
    for key in ("width", "height", "radius"):
        assert isinstance(reply[key], int) and not isinstance(reply[key], bool), reply
    assert reply["width"] > 0 and reply["height"] > 0, reply
    assert 0 <= reply["radius"] <= 8, reply
    return reply


def agrees(reply, expected, label):
    for channel, (got, want) in enumerate(zip(reply["rgb"], expected)):
        assert math.isclose(got, want, rel_tol=1e-6, abs_tol=1e-7), (label, channel, got, want)


def reject(host, params, code, fragment):
    reply, payload = host.call("sample_linear_print", params)
    assert not reply.get("ok") and not payload, reply
    assert reply["error"]["code"] == code, reply
    message = reply["error"]["message"]
    assert fragment in message, (fragment, message)
    assert message and message == message.strip(), reply
    return message


def print_of(host, session, reply):
    """The whole-frame capture the eyedropper samples, from the same cache."""
    header, payload = good(host, "render_linear_print", {"session": session, "generation": 1})
    image = header["image"]
    assert header["process_version"] == 2 and image["format"] == "rgb32f", header
    assert image["linear"] and image["color_space"] == "ProPhoto RGB", image
    assert image["row_bytes"] == image["width"] * 12, image
    assert len(payload) == image["height"] * image["row_bytes"], image
    assert (image["width"], image["height"]) == (reply["width"], reply["height"]), (image, reply)
    return header, payload


def exercise(host, photo):
    hello, _ = good(host, "hello")
    assert hello["process_versions"] == [1, 2], hello["process_versions"]
    assert "sample_linear_print" in hello["methods"], hello["methods"]
    assert hello["capabilities"]["backend"]["gpu_available"] is True
    opened, _ = good(host, "open", {"path": str(photo), "process_version": 2, "params": dict(CALM)})
    session = opened["session"]
    assert opened["process_version"] == 2, opened

    # 1. A cold call: no viewport frame yet, so the host develops the print once.
    centre = {"session": session, "x": 0.5, "y": 0.5}
    first = sample(host, centre)
    assert (first["width"], first["height"]) == PHOTO, first
    assert first["radius"] == 2, first
    assert any(value != 0 for value in first["rgb"]), first
    explicit = sample(host, centre, process_version=2)
    assert explicit["rgb"] == first["rgb"] and explicit["width"] == first["width"] and explicit["height"] == first["height"], (explicit, first)

    # 2. Same point twice: identical, because the print is cached and deterministic.
    assert sample(host, centre) == first, "a cached print must not move"
    assert sample(host, {**centre, "radius": None}) == first, "an explicit null radius must mean the default"

    # 3. The sample is that window of the whole print the canvas captures.
    header, payload = print_of(host, session, first)
    assert header["print_cached"], "the eyedropper did not populate the viewport's print"
    expected, values = patch_mean(payload, first["width"], first["height"], 0.5, 0.5, 2)
    agrees(first, expected, "centre 5x5")

    # 4. radius 0 is the single nearest print pixel; radius 8 the ceiling.
    point = sample(host, centre, 0)
    assert point["radius"] == 0, point
    agrees(point, patch_centre_pixel(values, first), "centre pixel")
    assert abs(point["rgb"][0] - first["rgb"][0]) < 0.02, (point, first)
    wide = sample(host, centre, 8)
    assert wide["radius"] == 8, wide
    expected, _ = patch_mean(payload, first["width"], first["height"], 0.5, 0.5, 8)
    agrees(wide, expected, "centre 17x17")

    # 5. Known frame: the chart's red rises with x and green with y, so a sample
    #    has to follow its neighbours instead of returning a constant.
    left = sample(host, {"session": session, "x": 0.25, "y": 0.5})
    right = sample(host, {"session": session, "x": 0.75, "y": 0.5})
    top = sample(host, {"session": session, "x": 0.5, "y": 0.25})
    bottom = sample(host, {"session": session, "x": 0.5, "y": 0.75})
    assert left["rgb"][0] < right["rgb"][0], (left, right)
    assert top["rgb"][1] < bottom["rgb"][1], (top, bottom)
    for reply, x, y in ((left, 0.25, 0.5), (right, 0.75, 0.5), (top, 0.5, 0.25), (bottom, 0.5, 0.75)):
        expected, _ = patch_mean(payload, first["width"], first["height"], x, y, 2)
        agrees(reply, expected, f"patch {x},{y}")

    # 6. Corners clamp instead of refusing: (0,0) and (1,1) are inside the frame.
    for x, y in ((0.0, 0.0), (1.0, 1.0)):
        corner = sample(host, {"session": session, "x": x, "y": y})
        expected, _ = patch_mean(payload, first["width"], first["height"], x, y, 2)
        agrees(corner, expected, f"corner {x},{y}")

    # 7. A print-layer edit invalidates the cached print; the eyedropper must
    #    follow the recipe and may not answer with the previous pixel.
    #    `print_exposure` is the enlarger time scale (0.05..20), so 0.125 is
    #    three stops more light and lifts the print towards paper white.
    good(host, "set_params", {"session": session, "delta": {"print_exposure": 0.125}})
    brighter = sample(host, centre)
    assert brighter["rgb"] != first["rgb"], "a stale print survived a print-layer edit"
    header, payload = print_of(host, session, brighter)
    assert header["print_cached"], "re-sampling did not reuse the redeveloped print"
    expected, values = patch_mean(payload, brighter["width"], brighter["height"], 0.5, 0.5, 2)
    agrees(brighter, expected, "redeveloped centre")
    brightest = max(values)
    assert brighter["rgb"][0] > first["rgb"][0], (first, brighter)
    if brightest > 1:
        # A paper cannot be brighter than its own white, so this synthetic
        # chart never reaches the print's above-white headroom (max 0.77 here).
        # When a real extended-range frame does, the mean has to carry it out
        # instead of clamping at 1 -- the method returns the print's own floats.
        assert max(brighter["rgb"]) > 1, (brighter, brightest)

    # 8. Refusals: out-of-range coordinates, a bad radius, an unknown session.
    message = reject(host, {**centre, "x": -0.01}, "bad_request", "between 0 and 1")
    print(f"out-of-range x refused: {message}")
    for broken in ({"x": 1.01}, {"y": -1.0}, {"y": 1.5}, {"x": "0.5"}, {"x": True}, {"y": None}):
        reject(host, {**centre, **broken}, "bad_request", "between 0 and 1")
    reject(host, {"session": session, "y": 0.5}, "bad_request", "between 0 and 1")
    message = reject(host, {**centre, "radius": 9}, "bad_request", "between 0 and 8")
    print(f"radius 9 refused: {message}")
    for radius in (1.5, -1, 9.5, "2", True, [2]):
        reject(host, {**centre, "radius": radius}, "bad_request", "between 0 and 8")
    message = reject(host, {"session": "no-such-session", "x": 0.5, "y": 0.5}, "bad_request", "no session")
    print(f"unknown session refused: {message}")
    for bad in (None, False, "1", 0, 1.5, 99):
        reject(host, {**centre, "process_version": bad}, "bad_request", "process_version")
    reject(host, {**centre, "process_version": 1}, "unsupported", "process_version 2")

    # 9. The refusals above changed nothing: the edited print still samples.
    assert sample(host, centre) == brighter, "a refusal disturbed the session"

    # 10. A version 1 session is refused as unsupported, not as a crash.
    legacy, _ = good(host, "open", {"path": str(photo), "process_version": 1, "params": dict(CALM)})
    message = reject(host, {"session": legacy["session"], "x": 0.5, "y": 0.5}, "unsupported", "process_version 2")
    print(f"PV1 refused: {message}")
    legacy_pv2 = sample(host, {"session": legacy["session"], "x": 0.5, "y": 0.5}, process_version=2)
    assert (legacy_pv2["width"], legacy_pv2["height"]) == (first["width"], first["height"]), legacy_pv2
    agrees(legacy_pv2, first["rgb"], "PV1 session explicit PV2")
    good(host, "close", {"session": legacy["session"]})
    good(host, "close", {"session": session})
    print(f"PV2 eyedropper: {first['width']}x{first['height']} print, centre "
          f"{[round(v, 6) for v in first['rgb']]} -> print_exposure 0.125 "
          f"{[round(v, 6) for v in brighter['rgb']]} (print max {brightest:.3f})")
    return {"print": [first["width"], first["height"]], "centre": first["rgb"],
            "brighter": brighter["rgb"], "print_max": brightest}


def patch_centre_pixel(values, reply):
    base = ((reply["height"] // 2) * reply["width"] + reply["width"] // 2) * 3
    return [values[base], values[base + 1], values[base + 2]]


def write_gradient_png(path, width, height):
    """`host_smoke.write_png`'s chart, written without 45 M Python iterations."""
    red = bytes(int(255 * x / (width - 1)) for x in range(width))
    rows = bytearray()
    for y in range(height):
        row = bytearray(width * 3)
        row[0::3] = red
        row[1::3] = bytes([int(255 * y / (height - 1))]) * width
        row[2::3] = b"\x80" * width
        rows += b"\x00" + row

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" +
                           chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
                           chunk(b"IDAT", zlib.compress(bytes(rows), 1)) + chunk(b"IEND", b""))


def measure(host, directory, long_edge):
    """Cold and warm cost of one click on a 45 MP frame (8192 x 5504)."""
    width, height = long_edge, round(long_edge * 5504 / 8192)
    photo = directory / f"timing-{width}x{height}.png"
    print(f"writing {width}x{height} ({width * height / 1e6:.2f} MP) test frame ...", flush=True)
    write_gradient_png(photo, width, height)
    opened, _ = good(host, "open", {"path": str(photo), "process_version": 2, "params": dict(CALM)})
    session = opened["session"]
    params = {"session": session, "x": 0.5, "y": 0.5}
    started = time.perf_counter()
    first = sample(host, params)
    cold_ms = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    second = sample(host, params)
    warm_ms = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    sample(host, params)
    again_ms = (time.perf_counter() - started) * 1000
    assert first == second, "the large print did not settle"
    good(host, "close", {"session": session})
    photo.unlink()
    print(f"{width}x{height} frame: cold {cold_ms:.1f} ms, warm {warm_ms:.1f} ms, "
          f"warm again {again_ms:.1f} ms, print {first['width']}x{first['height']}")
    return {"pixels": width * height, "cold_ms": round(cold_ms, 1), "warm_ms": round(warm_ms, 1),
            "again_ms": round(again_ms, 1), "print": [first["width"], first["height"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--photo", type=Path, help="use a real frame instead of the synthetic chart")
    parser.add_argument("--timing-edge", type=int, default=0,
                        help="long edge of the generated frame for the click-cost measurement (0 skips it)")
    args = parser.parse_args()
    host = Host([str(args.host), "--resources", str(args.resources), "--log-level", "debug"])
    report, timing = {}, {}
    try:
        with TemporaryDirectory(prefix="clearroll-linear-sample-") as directory:
            root = Path(directory)
            photo = args.photo.resolve() if args.photo else root / "chart.png"
            if args.photo is None:
                write_png(str(photo), *PHOTO)
            report = exercise(host, photo)
            if args.timing_edge:
                timing = measure(host, root, args.timing_edge)
        good(host, "shutdown")
        assert host.p.wait(timeout=15) == 0
        host_ms = [line for line in host.stderr if "sample_linear_print at " in line]
        print("timing " + json.dumps(timing) + (f"; host says {host_ms[-1]}" if host_ms else ""))
        print("sample " + json.dumps(report))
    finally:
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
