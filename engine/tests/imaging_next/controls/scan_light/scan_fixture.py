"""Synthetic controls for B2. No user files, device metadata or process launch."""

import ast
import hashlib
import itertools
import json
import math
import struct
import zlib

import numpy as np

if __package__:
    pass
else:
    pass


ASSESS = "2986401548142fa28d46ecc6b780d323fe176d8f379a4ac1ee5dbdc802d65fcc"
WORKER = "70b8af94a56f6501fe0e0b8b65dee97bc085710092adc97dcb1105779ee33371"
F, P = "kodak_portra_400", "kodak_portra_endura"
NODES = ("paper", "xyz", "hue", "bw", "surface", "pre", "post", "linear")
CASES = ("B", "S", "D", "A")
LIGHTS = {"B": ("D50", "D50"), "S": ("D65", "D65"), "D": ("D65", "D65"), "A": ("D50", "A")}
WHICH = {"B": ("", ""), "S": ("D65", ""), "D": ("D65", "D65"), "A": ("", "A")}
CODES = {"D50": 50, "D65": 65, "A": 1}
MODES = tuple((p, t) for p in (1, 2) for t in ("live", "full"))
ROLES = tuple(k + r for k in "LGT" for r in "XUW")
GRAY = (24, 60, 95, 118, 160, 196, 223, 247)
CHART = (
    (205, 155, 134),
    (171, 112, 90),
    (241, 202, 176),
    (108, 70, 55),
    (211, 120, 110),
    (192, 89, 76),
    (143, 57, 57),
    (228, 171, 97),
    (75, 132, 89),
    (50, 85, 65),
    (168, 192, 118),
    (187, 215, 230),
    (97, 162, 211),
    (48, 83, 165),
    (134, 88, 159),
    (66, 176, 175),
) + tuple((g, g, g) for g in GRAY)


def must(ok, reason):
    if not ok:
        raise ValueError(reason)


def primary(kind):
    if kind == "L":
        return tuple((1, "live", c) for c in "BASD")
    must(kind in ("T", "G"), "fixture")
    return tuple((p, t, c) for p, t in MODES for c in CASES)


def schema(engine):
    """Extract literal controls only. Importing the old harness creates files."""
    src = (engine / "tools/film_assessment/assess_film.py").read_bytes()
    worker = (engine / "tests/imaging_next/controls/worker.py").read_bytes()
    must(
        hashlib.sha256(src).hexdigest() == ASSESS and hashlib.sha256(worker).hexdigest() == WORKER,
        "legacy experiment changed",
    )
    expected = {"ADJ", "DECODE", "GEOM", "EFFECTS_OFF"}
    doc = ast.parse(src)
    values = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in doc.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in expected
    }
    must(
        values.keys() == expected
        and len(values["EFFECTS_OFF"]) == 6
        and all(v is False for v in values["EFFECTS_OFF"].values()),
        "control set",
    )
    return values


def image(kind):
    if kind in ("L", "G"):
        return np.full((128, 128, 3), 160, np.uint8)
    must(kind == "T", "scene")
    block = np.full((10, 8, 3), 160, np.uint8)
    block[:3] = block[7:] = np.asarray(CHART, np.uint8).reshape(3, 8, 3)
    return block.repeat(48, 0).repeat(64, 1)


def points(kind):
    if kind in ("L", "G"):
        return np.array([[64, 64]], dtype="<u4")
    must(kind == "T", "coordinates")
    xy = [(32 + 64 * (i % 8), 24 + 48 * (i // 8) + dy) for dy in (0, 336) for i in range(24)]
    return np.asarray([*xy, (256, 240)], dtype="<u4")


def png(kind):
    pixels = image(kind)
    h, w, _ = pixels.shape
    raw = b"".join(b"\x00" + row.tobytes() for row in pixels)

    def chunk(key, payload):
        return (
            struct.pack(">I", len(payload)) + key + payload + struct.pack(">I", zlib.crc32(key + payload))
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def parameters(defaults, controls, case):
    must(defaults["film_stock"] == F and defaults["print_stock"] == P, "stock")
    must(defaults["scan_illuminant"] == defaults["viewing_illuminant"] == "", "empty lights")
    changes = {
        k: v for k, v in zip(("scan_illuminant", "viewing_illuminant"), WHICH[case], strict=True) if v
    }
    return {**defaults, **controls["EFFECTS_OFF"], **changes}


def endpoint(kind, i, defaults, controls):
    pv, tier, light = primary(kind)[i]
    params = parameters(defaults, controls, light)
    wire = {} if kind == "L" else {"process_version": pv}
    return (
        {"params": params, "decode": controls["DECODE"], **wire},
        {
            "params": params,
            "adjustments": controls["ADJ"],
            "geometry": controls["GEOM"],
            "tier": tier,
            "display": "srgb",
            "long_edge": 512,
            "format": "rgba16",
            **wire,
        },
    )


def bind(data, kind, i, params, controls):
    pv, tier, light = primary(kind)[i]
    h, w = image(kind).shape[:2]
    opened, result = data["open"], data["view"]
    must(
        opened["process_version"] == result["process_version"] == pv and result["tier"] == tier,
        "version/tier",
    )
    must(
        opened["width"] == w and opened["height"] == h and opened["output_color_space"] == "ProPhoto RGB",
        "open",
    )
    got = opened["params"]
    for k in (
        "film_stock",
        "print_stock",
        "scan_illuminant",
        "viewing_illuminant",
        *controls["EFFECTS_OFF"],
    ):
        must(got[k] == params[k] and type(got[k]) is type(params[k]), "readback " + k)
    must((got["scan_illuminant"], got["viewing_illuminant"]) == WHICH[light], "lights")
    detail = result["image"]
    must(
        detail["width"] == detail["source_width"] == w
        and detail["height"] == detail["source_height"] == h
        and detail["row_bytes"] == 8 * w
        and detail["processed"] is True
        and detail["format"] == "rgba16"
        and detail["color_space"] == "sRGB"
        and result["print_cached"] is False,
        "output path",
    )


def trace(buffer, kind, i, stage):
    pv, _, case = primary(kind)[i]
    xy = points(kind)
    h, w = (480, 512) if kind == "T" else (128, 128)
    num = len(xy)
    must(len(buffer) == 104 + 20 * num, "trace size")
    nth, tag, width, height, flag, scan, view, n = struct.unpack_from("<8I", buffer)
    must(
        (nth, tag, width, height, n) == (i, stage, w, h, num)
        and (scan, view) == tuple(CODES[v] for v in LIGHTS[case]),
        "frame or lamp",
    )
    if stage == 0:
        must(flag in (1, 9), "unexpected paper path")
    elif stage == 5:
        must(flag == (3 if pv == 1 else 0), "actual compression")
    else:
        must(flag == 0, "unexpected flag")
    coords = np.frombuffer(buffer, "<u4", 2 * num, 104).reshape(num, 2)
    must(np.array_equal(xy, coords), "coordinates")
    m = np.frombuffer(buffer, "<f8", 9, 32).reshape(3, 3)
    values = np.frombuffer(buffer, "<f4", 3 * num, 104 + 8 * num).reshape(num, 3)
    must(np.isfinite(m).all() and np.isfinite(values).all(), "nonfinite")
    return m, values, flag


def read_trace(folder, kind):
    files = {p.name for p in folder.glob("scan-*.dat")}
    expected = {f"scan-{i:03d}-{tag}.dat" for i in range(len(primary(kind))) for tag in range(8)}
    must(files == expected, "trace coverage")
    series = {key: [] for key in (*NODES, "matrix", "compressed")}
    flags = []
    for i in range(len(primary(kind))):
        for j, key in enumerate(NODES):
            m, values, flag = trace((folder / f"scan-{i:03d}-{j}.dat").read_bytes(), kind, i, j)
            if j == 0:
                series["matrix"].append(m)
                flags.append(flag)
            if j == 5:
                series["compressed"].append(bool(flag & 2))
            must(np.array_equal(m, series["matrix"][-1]), "matrix drift")
            series[key].append(values)
    must(len(set(flags)) == 1, "activation")
    return {k: np.stack(v) for k, v in series.items()}, flags[0]


def unpack(blob):
    magic, version, count = struct.unpack_from("<4s2I", blob)
    entry = struct.Struct("<64s6I2Q")
    total = 16 + count * entry.size
    must(magic == b"SPKR" and version == 1 and 0 < count and total < len(blob), "index")
    arrays = {}
    regions = []
    for row in range(count):
        key, dtype, ndim, *items = entry.unpack_from(blob, 16 + row * entry.size)
        name = key.split(b"\0", 1)[0].decode("ascii")
        must(name and name not in arrays and 0 < ndim <= 4 and dtype < 5, "key")
        dims, offset, size = items[:ndim], items[4], items[5]
        encoding = np.dtype(("<f8", "<f4", "<f2", "<i4", "u1")[dtype])
        must(
            min(dims) > 0
            and size == math.prod(dims) * encoding.itemsize
            and total <= offset <= len(blob) - size,
            "payload",
        )
        regions.append((offset, offset + size))
        arrays[name] = np.frombuffer(blob, encoding, math.prod(dims), offset).reshape(dims)
    regions.sort()
    must(all(b <= c for (_, b), (c, _) in itertools.pairwise(regions)), "overlap")
    return arrays


def material(resources):
    """Use the source tables directly, never the engine's uploaded spectral weights."""
    t = unpack((resources / "spektrafilm_constants.bin").read_bytes())
    p = json.loads((resources / "profiles" / (P + ".json")).read_bytes())
    grid = np.arange(380, 781, 5)
    must(
        p["info"]["stock"] == P
        and p["info"]["viewing_illuminant"] == "D50"
        and p["data"]["wavelengths"] == grid.tolist()
        and np.array_equal(t["spectral/wavelengths"], grid),
        "paper",
    )
    cs = "colour/cs/ProPhoto RGB/"
    x, y = t[cs + "whitepoint"]
    result = {
        "base": np.asarray(p["data"]["base_density"], np.float64),
        "dyes": np.asarray(p["data"]["channel_density"], np.float64),
        "cmf": t["colour/cmfs_1931_2deg"],
        "cat": t["colour/cat/CAT02"],
        "rgb": t[cs + "matrix_XYZ_to_RGB"],
        "white": np.array([x / y, 1.0, (1.0 - x - y) / y]),
        **{k: t["colour/sd_illuminant/" + k] for k in ("D50", "D65", "A")},
    }
    missing = np.broadcast_to(((grid < 405) | (grid > 695))[:, None], (81, 3)).copy()
    missing[64] = [False, True, False]
    must(np.array_equal(np.isnan(result["dyes"]), missing), "partial row")
    for k, v in result.items():
        must(v.dtype == np.float64 and (np.isfinite(v).all() if k != "dyes" else not np.isinf(v).any()), k)
    return result


def combined(root, kind):
    """Return only numerical evidence and paths. The execution ledgers are verified separately."""
    case_primary = primary(kind)
    h, w = image(kind).shape[:2]
    data, flags = read_trace(root / (kind + "W"), kind)
    for arm in "XUW":
        d = root / (kind + arm)
        if arm != "W":
            must(not list(d.glob("scan-*.dat")) and not (d / "scan.active").exists(), "trace leakage")
        else:
            must((d / "scan.active").read_bytes() == b"B2-READ", "missing marker")
        expected = {f"rgba-{i:03d}.u16" for i in range(len(case_primary))}
        must({p.name for p in d.glob("rgba-*.u16")} == expected, "frame coverage")
        seq = []
        for name in sorted(expected):
            raw = (d / name).read_bytes()
            must(len(raw) == 8 * w * h, "bytes")
            frame = np.frombuffer(raw, "<u2").reshape(h, w, 4)
            must((frame[:, :, 3] == 65535).all(), "alpha")
            seq.append(frame)
        data[arm] = np.stack(seq)
        must(np.array_equal(data["X"], data[arm]), "instrumentation mismatch")
    return data, flags
