"""Single-PV2 transition and surface checks. A real +1.5 EV K, never an active zero grid."""

import math
import re

import numpy as np
from print_material import GRIDS, SPACES, H, W, brush, ck, fixture, old, png_codes, tiff16, wire

equal, fields, require = ck.equal, ck.fields, ck.require

TRACK = "AZKPUDKA"
WARM = ("000", "001", "110", "110", "110", "110", "110", "010")
NUMBERS = tuple(range(1, len(TRACK) + 1))
SOURCE = "render_linear_print"


def steps():
    yield "warm", NUMBERS
    for n in NUMBERS:
        yield f"cold{n:02d}", (n,)


def expected(n, warm):
    if not n:
        return "000"
    return WARM[n - 1] if warm else ("110" if TRACK[n - 1] in GRIDS else "000")


def request(surface, space, n, sid, target):
    if not n:
        return {
            "session": sid,
            "process_version": 2,
            "generation": 0,
            "tier": "live",
            "long_edge": 0,
            "display": "srgb",
            "no_film": True,
            "export_intent": False,
            "adjustments": {"enabled": False},
        }
    args = old.request(surface, "blank", 0)
    args.update(
        session=sid,
        generation=n,
        params=ck.PARAMS,
        display=space,
        geometry={},
        no_film=False,
        adjustments={"opticalDodgeBurn": brush(TRACK[n - 1])},
    )
    if surface != "preview":
        args.update(color_space=space)
    if surface == "proof":
        args.update(proof_long_edge=W)
    if surface == "tiff16":
        args["path"] = target
    return args


def stderr_trace(warm):
    # The first nine labels are session warm-up. The source read has no printing or filming.
    cold = wire.expected_stderr(False)
    image = [("view_stage", "tier_image"), ("view_stage", "print_total")]
    labels = cold[:9] + image + cold[9:]
    if warm:
        for status in WARM[1:]:
            labels += (
                image
                if status[2] == "1"
                else [
                    ("view_stage", name)
                    for name in ("tier_image", "negative", "print_run", "print_pack", "print_total")
                ]
            )
    return labels


def check_stderr(data, warm):
    lines = data.split(b"\n")
    require(lines[-1] == b"" and lines[0].removesuffix(b"\r") == wire.DISPATCH, "dispatch line")
    require([wire.timing_row(line) for line in lines[1:-1]] == stderr_trace(warm), "diagnostic sequence")
    return len(lines) - 1


def resident(memory, active=None, *, printed=False):
    wire.check_errors(memory)
    sid = ck.resident(memory, active)
    state = memory["persistent"]
    keys = ("source_bytes", "cached_negative_bytes", "cached_view_bytes", "print_exposure_map_bytes")
    for key, present in zip(keys, (active is not None, printed, printed, bool(active)), strict=True):
        value = state[key]
        require(type(value) is int and value >= 0 and (value > 0) == present, key)
    equal(state["negatives"], int(printed), "cached negative count")
    if sid is not None:
        fields(state["sessions"][0], {k: state[k] for k in (*keys, "negatives")}, "session contents")
    return sid


def status(record, n, warm, params):
    wire.check_errors(record)
    active, uploaded, hit = (c == "1" for c in expected(n, warm))
    equal(record["params"], params, "settings changed")
    reply = record["result"]
    fields(reply, {"generation": n, "print_cached": hit}, "frame")
    require(
        not {"encoding", "pair_info", "proof_stats", "proof_color_space", "subject_ai"} & reply.keys(),
        "different render path",
    )
    optical = reply["optical_dodge_burn"]
    fields(
        optical,
        {
            "active": active,
            "uploaded": uploaded,
            "width": W if active else 0,
            "height": H if active else 0,
            "bytes": W * H * 4 if active else 0,
        },
        "map",
    )
    ms = optical["ms"]
    require(type(ms) in (int, float) and 0 <= ms < math.inf and (uploaded or ms == 0), "map timing")
    p = record["progress"]
    fields(
        p,
        {
            "done": True,
            "cancelled": False,
            "pct": 100,
            "auto_exposure_ev": None,
            "memory_pressure_critical": False,
        },
        "progress",
    )
    pid = p["progress_id"]
    require(
        "strip_segments" not in p
        and type(pid) is str
        and re.fullmatch(r"p[1-9][0-9]{0,9}", pid)
        and int(pid[1:]) <= 0xFFFFFFFF,
        "progress id",
    )
    nodes = set()
    if n and not hit:
        nodes = ck.SCAN | (ck.OPTICAL if active else ck.TABLE)
        if n == 1 or not warm:
            nodes |= ck.FILM
    times = p["node_times"]
    require(
        type(times) is dict
        and times.keys() == nodes
        and all(type(v) in (int, float) and 0 <= v < math.inf for v in times.values()),
        "node set or time",
    )
    return int(pid[1:]), resident(record["memory"], active, printed=bool(n))


def source(data, reply, kind):
    fields(reply, {"process_version": 2}, "source")
    fields(
        reply["image"],
        {
            "width": W,
            "height": H,
            "source_width": W,
            "source_height": H,
            "row_bytes": W * 12,
            "format": "rgb32f",
            "linear": True,
            "color_space": "ProPhoto RGB",
        },
        "linear input",
    )
    require(len(data) == W * H * 12, "linear size")
    rgb = np.frombuffer(data, "<f4").reshape(H, W, 3)
    require(
        np.isfinite(rgb).all()
        and np.ptp(rgb[:, :, 1]) > 0
        and not np.array_equal(rgb[:, :, 0], rgb[:, :, 1]),
        "constant or invalid linear input",
    )
    if kind == "png":
        expected = (png_codes(fixture("png")).astype(float) / 65535).astype("<f4")
        require(data == expected.tobytes(), "PNG linear source")
    else:
        # Interior of the constant CFA plateau, grouped by Bayer parity.
        flat = rgb[64:92, 64:92]
        red = rgb[5:15, 296:312]
        # 60*x + 30*y is constant under (-32,+64), preserving sensor parity.
        gray1, gray2 = rgb[69:79, 264:280], rgb[133:143, 232:248]
        require(
            np.array_equal(flat[2:], flat[:-2])
            and np.array_equal(flat[:, 2:], flat[:, :-2])
            and np.any(red[:, :, 0] != red[:, :, 1])
            and np.abs(red - gray1).max() > np.abs(gray1 - gray2).max()
            and rgb[150:190, 264:280, 1].mean() > rgb[150:190, 40:56, 1].mean(),
            "DNG plateau, red patch or ramp",
        )
    return old.digest(data)


def pixels(data, surface, space, reply, target):
    color = SPACES[space]
    timing = reply["timings_ms"]
    require("source" not in timing, "private rendering session")
    if surface != "proof":
        equal(timing["optical_dodge_burn"], reply["optical_dodge_burn"]["ms"], "map timing mismatch")
    if surface == "tiff16":
        fields(
            reply,
            {
                "width": W,
                "height": H,
                "bytes": len(data),
                "color_space": color,
                "path": target,
                "exif_copied": True,
            },
            "export",
        )
        return tiff16(data, space)
    preview = surface == "preview"
    stride = W * (8 if preview else 4)
    image = reply["image"]
    fields(
        image,
        {
            "width": W,
            "height": H,
            "row_bytes": stride,
            "color_space": color,
            "format": "rgba16" if preview else "rgba8",
        },
        "display",
    )
    if preview:
        fields(reply, {"tier": "live", "process_version": 2}, "preview")
        fields(
            image, {"source_width": W, "source_height": H, "geometry": {}, "processed": True}, "uncropped"
        )
    else:
        fields(
            reply,
            {
                "file_width": W,
                "file_height": H,
                "bit_depth": 16,
                "color_space": color,
                "compression_simulated": False,
            },
            "proof",
        )
        fields(reply["stats"], {"pixels": W * H}, "proof statistics")
        for key in ("moved_fraction", "clipped_fraction", "outside_fraction"):
            v = reply["stats"][key]
            require(type(v) in (int, float) and 0 <= v <= 1, "proof fraction")
    require(len(data) == H * stride, "display extent")
    arr = np.frombuffer(data, "<u2" if preview else "u1").reshape(H, W, 4)
    require(np.all(arr[:, :, 3] == np.iinfo(arr.dtype).max), "alpha")
    return arr[:, :, :3]


def restore(n, frames):
    other = {2: 1, 7: 3, 8: 1}.get(n)
    if other:
        ck.identical(frames[n], frames[other], f"warm restoration {n}")


def controls(frames):
    """All comparisons of stroke position and direction stay on the active optical path."""
    yy, xx = np.indices((H, W))
    distance = np.hypot((xx + 0.5) / W - 0.24, (yy + 0.5) / H - 0.29)
    center, far = distance <= 0.02, distance > 0.20
    result = {"center_pixels": int(center.sum()), "far_pixels": int(far.sum()), "pairs": {}}
    for left, right in ((6, 4), (4, 5), (5, 3)):  # D < P < U < K in paper exposure
        diff = frames[right].astype(np.int32) - frames[left].astype(np.int32)
        green = float(diff[:, :, 1][center].mean())
        weight = np.abs(diff).max(axis=2)
        point = old.location(weight)
        require(
            green < 0 and old.on_target(point) and not weight[far].any(), "optical direction or locality"
        )
        result["pairs"][TRACK[right - 1] + "-" + TRACK[left - 1]] = {
            "xy": point,
            "center_green": green,
            "far_max": 0,
            "pixels": int(np.count_nonzero(weight)),
        }
    return result
