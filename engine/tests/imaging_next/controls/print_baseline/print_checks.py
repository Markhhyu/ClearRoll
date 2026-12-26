"""Pinned B1/B2 data contract. No process launch, GPU, or input discovery here."""

import json
import math
import re
import struct
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "baseline"))
import composition as old

require = old.require
W, H = old.W, old.H
METHOD = old.METHOD
PARAMS = dict(
    old.PARAMS, print_stock="kodak_2383", enlarger_lens_blur=0, lens_blur_um=0,
    exposure_baseline_ev=0, exposure_compensation_ev=0, digital_intermediate=False,
    striped=False, scanner_model="off", scanner_black_correction=False,
    scanner_white_correction=False, camera_ssf_profile="off", paper_surface="off",
    fuji_fourth_layer="auto", m_filter_shift=0, y_filter_shift=0,
)
ENCODING = dict(input_color_space="ProPhoto RGB", input_cctf_decoding=False)
EXPECTED = dict(PARAMS, **old.IDENTITY, **ENCODING,
                output_color_space="ProPhoto RGB", output_cctf_encoding=True,
                dir_couplers_active=True, halation_boost_ev=0, exposure_time_s=0,
                scene_latitude_active=False, scene_curve="", diffusion_filter_active=False,
                lens_aberrations_active=False, extended_dynamic_range=False)
# A is empty. Z retains the stroke. E retains nonzero EV, with no strokes.
STEPS = "AZECCCCCQEECAA"
STATES = (0, 0, 0, 0, 0, 1, 2, 3, 0, 0, 0, 0, 0, 0)
WARM = "000 001 001 110 101 100 100 100 110 010 001 110 010 001".split()
TABLE = {"printing.minilab"}
OPTICAL = {"printing.expose.enlarger_spectral", "printing.expose.print_exposure",
           "printing.expose.optical_dodge_burn", "printing.develop.print_curves"}
SCAN = {"scanning.scan_spectral", "scanning.xyz_to_rgb"}
# bf752a2a pipeline.cpp:3455-3485,3877-3885,3959-3980. The stock keeps DIR.
# Under normal pointwise fusion, exposure/log do not get separate timer keys.
FILM = {"preprocess.input_cast", "preprocess.crop_rescale", "filming.expose.upsample",
        "filming.develop.curves", "filming.develop.dir_couplers"}
NUMBERS = tuple(range(1, 15))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def equal(value, expected, what):
    # JSON true/false must never stand in for 1/0, including nested fields.
    require(canonical(value) == canonical(expected), what)


def fields(value, expected, what):
    for key, wanted in expected.items():
        require(key in value, f"{what}.{key} missing")
        equal(value[key], wanted, f"{what}.{key}")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def decode(data):
    obj = json.loads(data.decode("utf8"), object_pairs_hook=unique)
    canonical(obj)  # reject non-finite values, including decimal overflow
    return obj


def steps():
    yield "warm", NUMBERS
    for number in NUMBERS:
        yield f"cold{number:02d}", (number,)


def layers(arm):
    result = old.layers({"A": "blank", "Q": "mirror"}.get(arm, "brush"))
    if arm == "Z":
        result[0]["ev"] = 0
    if arm == "E":
        result[0]["strokes"] = []
    return result


def request(surface, number, sid, output):
    i = number - 1
    args = old.request(surface, "blank", STATES[i])
    args.update(session=sid, generation=number, params=PARAMS,
                adjustments=dict(opticalDodgeBurn=layers(STEPS[i])))
    if surface == "tiff16":
        args["path"] = output
    return args


def grid_request(arm):
    return dict(width=W, height=H, adjustments=dict(opticalDodgeBurn=layers(arm)),
                with_coverage=True)


def reference_grid(arm):
    """One segment. Compute distance in units of image width. Include BrushMask.sample."""
    a, b = layers(arm)[0]["strokes"][0]["points"]
    yy, xx = np.indices((H, W), dtype=np.float64)
    x, y = (xx + 0.5) / W, (yy + 0.5) / H
    vx, vy = b[0] - a[0], (b[1] - a[1]) * (H / W)
    dx, dy = x - a[0], (y - a[1]) * (H / W)
    t = np.clip((dx * vx + dy * vy) / (vx * vx + vy * vy), 0, 1)
    distance = np.hypot(dx - t * vx, dy - t * vy)
    f = np.clip((0.08 - distance) / (0.35 * 0.08), 0, 1)
    plane = (f * f * (3 - 2 * f)).astype("<f4").astype(float)
    # The host interpolates this plane at the original pixel centres. Roundoff
    # in (pixel+0.5)/side*side occasionally samples a tiny part of a neighbour.
    for axis, coord in ((1, x * W - 0.5), (0, y * H - 0.5)):
        lo = np.floor(coord).astype(int)
        w = coord - lo
        def at(index):
            return np.take_along_axis(plane, index.clip(0, plane.shape[axis] - 1), axis=axis)
        plane = at(lo) * (1 - w) + at(lo + 1) * w
    weight = plane.astype("<f4").astype(float)
    return (weight * 1.5).astype("<f4"), np.floor(weight * 255 + 0.5).astype("u1")


def check_grid(data, arm):
    require(len(data) == W * H * 5, "grid length")
    plane = np.frombuffer(data, "<f4", W * H).reshape(H, W)
    coverage = np.frombuffer(data, "u1", offset=W * H * 4).reshape(H, W)
    expected, mask = reference_grid(arm)
    require(plane.tobytes() == expected.tobytes() and coverage.tobytes() == mask.tobytes(),
            f"{arm} independent CPU brush")
    return old.grid_check(plane, coverage, "mirror" if arm == "Q" else "brush")


def device(hello, resources, surface):
    fields(hello, dict(protocol=1, resources_dir=resources), "hello")
    require(2 in hello["process_versions"] and "optical_dodge_burn" in hello["view_options"]
            and METHOD[surface] in hello["methods"], "host contract")
    b = hello["backend"]
    fields(b, dict(api="vulkan", available=True, render_core="native-vulkan"), "backend")
    gpu = b["device_name"]
    require(type(gpu) is str and gpu.strip().lower() not in ("", "none")
            and b["math_mode"].startswith("Vulkan probe passed"), "device/probe")
    cap = hello["capabilities"]["backend"]
    fields(cap, dict(gpu=gpu, gpu_available=True, math_mode=b["math_mode"],
                     render_core=b["render_core"], working_precision="float32",
                     vulkan_api_version="1.2", host="native", spectral="native"), "capabilities")
    require(hello["host_version"] and hello["build_info"], "build")
    return dict(backend=cap, version=hello["host_version"], build=hello["build_info"])


def opened(info):
    fields(info, dict(process_version=2, width=W, height=H, kind="png", full_resolution=True,
                      output_color_space="ProPhoto RGB",
                      input_profile=dict(source="assumed-linear-prophoto",
                                         profile_name="Linear ProPhoto RGB")), "open")
    require(re.fullmatch(r"s[0-9]+", info["session"]), "session")
    fields(info["timings_ms"], dict(prefetch_hit=False), "open timing")
    require("raw" not in info["timings_ms"], "unexpected RAW")
    fields(info["detected_input"], dict(ENCODING, input_color_space_source="caller"), "input")
    fields(info["params"], EXPECTED, "effective")
    return info["params"]


def resident(memory, active=None):
    fields(memory["pressure"], dict(critical_pending=False, critical_events=0, warn_events=0),
           "memory pressure")
    persistent = memory["persistent"]
    sessions = persistent["sessions"]
    total = persistent["print_exposure_map_bytes"]
    require(type(total) is int and total >= 0, "map allocation")
    if active is None:
        require(sessions == [] and total == 0, "close did not drain")
        return None
    require(len(sessions) == 1, "exclusive engine session")
    s = sessions[0]
    fields(s, dict(print_exposure_map_bytes=total, residency_suspended=False), "held map")
    require((total > 0) == active and re.fullmatch(r"s[0-9]+", s["session_id"]), "map residency")
    return s["session_id"]


def status(number, warm):
    return WARM[number - 1] if warm else ("110" if STEPS[number - 1] in "CQ" else "000")


def check_step(record, surface, number, warm, session, output, params):
    active, upload, hit = (int(v) == 1 for v in status(number, warm))
    equal(record["args"], request(surface, number, session, output), "render request")
    equal(record["params"], params, "readback drift")
    reply = record["result"]
    fields(reply, dict(generation=number, print_cached=hit), "render")
    optical = reply["optical_dodge_burn"]
    fields(optical, dict(active=active, uploaded=upload, width=W if active else 0,
                         height=H if active else 0, bytes=W * H * 4 if active else 0), "optical")
    ms = optical["ms"]
    require(type(ms) in (int, float) and math.isfinite(ms) and ms >= 0, "grid time")
    if not upload and not (STEPS[number - 1] == "E" and (not warm or number == 3)):
        require(ms == 0, "unexpected raster")
    p = record["progress"]
    fields(p, dict(done=True, cancelled=False, pct=100, auto_exposure_ev=None,
                   memory_pressure_critical=False), "progress")
    pid = p["progress_id"]
    require("strip_segments" not in p and type(pid) is str and re.fullmatch(r"p[1-9][0-9]{0,9}", pid)
            and int(pid[1:]) <= 0xffffffff, "progress id")
    nodes = p["node_times"]
    require(type(nodes) is dict and all(type(v) in (int, float) and math.isfinite(v) and v >= 0
                                       for v in nodes.values()), "node times")
    expected = set() if hit else SCAN | (OPTICAL if active else TABLE)
    if not warm or number == 1:
        expected = expected | FILM
    require(set(nodes) == expected, ("stage set", sorted(nodes), sorted(expected)))
    return p["progress_id"], resident(record["memory"], active)


def response(c, q):
    delta = c[:, :, :3].astype(np.int32) - q[:, :, :3].astype(np.int32)
    weight = np.max(np.abs(delta), axis=2)
    y, x = np.indices(weight.shape)
    far = np.ones(weight.shape, bool)
    centres = []
    for cx, sign in ((0.24, -1), (0.76, 1)):
        radius = np.hypot((x + 0.5) / weight.shape[1] - cx, (y + 0.5) / weight.shape[0] - 0.29)
        far &= radius > 0.20
        central = delta[:, :, 1][radius <= 0.02]
        require(sign * central.mean() > 0, "burn direction")
        point = old.location(weight * (radius <= 0.20))
        require(old.on_target(point, cx), "brush centre")
        centres.append(dict(xy=point, mean_delta_green=central.mean().item(), samples=central.size))
    require(not weight[far].any(), "C/Q far field")
    return dict(centres=centres, far_pixels=int(far.sum()), far_max=0)


ICC = "f869f25625302eef46cd74fe56ec11adbfa7cf20db6f70b8efdddcbeec4323a0"


def tiff16(raw):
    """Additional constraints on the uncompressed single-strip B0 export."""
    require(raw[:8] == b"II*\0\x08\0\0\0", "TIFF root")
    count = struct.unpack_from("<H", raw, 8)[0]
    end = 10 + 12 * count
    require(raw[end:end + 4] == bytes(4), "TIFF extra page")
    tags = {}
    for i in range(10, end, 12):
        tag, kind, size, pos = struct.unpack_from("<HHII", raw, i)
        require(tag not in tags, "duplicate TIFF tag")
        tags[tag] = kind, size, pos
    require(not {254, 317, 322, 323, 324, 325, 330, 338, 339}.intersection(tags),
            "unexpected TIFF encoding")
    for tag, value in {256: 192, 257: 144, 278: 144, 279: 192 * 144 * 6}.items():
        require(tags[tag] == (4, 1, value), "TIFF LONG")
    for tag, value in {259: 1, 262: 2, 274: 1, 277: 3, 284: 1}.items():
        require(tags[tag] == (3, 1, value), "TIFF SHORT")
    kind, length, start = tags[273]
    require((kind, length) == (4, 1) and start % 16 == 0 and start + tags[279][2] == len(raw),
            "TIFF strip extent")
    bits = tags[258][2]
    _, size, icc = tags[34675]
    require(end + 4 <= bits and bits + 6 <= icc and icc + size <= start, "TIFF overlap")
    rgb, profile = old.tiff16(raw)
    require(profile == ICC, "ICC identity")
    return rgb


def pixels(data, surface, number, reply, path):
    if surface == "tiff16":
        fields(reply, dict(width=192, height=144, bytes=len(data), color_space="sRGB",
                           path=path), "TIFF")
        return tiff16(data)
    preview = surface == "preview"
    stride = 192 * (8 if preview else 4)
    fields(reply["image"], dict(width=192, height=144, row_bytes=stride, color_space="sRGB",
                                format="rgba16" if preview else "rgba8"), "display")
    if preview:
        fields(reply, dict(tier="live", process_version=2), "preview")
        fields(reply["image"], dict(geometry=old.STATES[STATES[number - 1]], processed=True,
                                    source_width=W, source_height=H),
               "view geometry")
    else:
        fields(reply, dict(file_width=192, file_height=144, bit_depth=16, color_space="sRGB",
                           compression_simulated=False), "proof")
    require(len(data) == 144 * stride, "display byte count")
    arr = np.frombuffer(data, "<u2" if preview else "u1").reshape(144, 192, 4)
    require(np.all(arr[:, :, 3] == np.iinfo(arr.dtype).max), "alpha")
    return arr[:, :, :3]


def identical(left, right, label):
    diff = old.difference(left, right)
    require(diff["count"] == 0, (label, diff))
    return diff


def warm_controls(frames):
    for first, others in ((1, (2, 3, 10, 11, 13, 14)), (4, (5, 8, 12))):
        for i in others:
            identical(frames[first], frames[i], f"restore {first}/{i}")
    for a, b in ((4, 6), (4, 7), (6, 7)):
        require(not np.array_equal(frames[a], frames[b]), f"no geometry contrast {a}/{b}")
    require(not np.array_equal(frames[1], frames[4]), "ineffective stroke")
    return response(frames[4], frames[9])
