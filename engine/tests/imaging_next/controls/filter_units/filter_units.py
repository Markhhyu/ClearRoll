"""B2: distinguish CC units, offsets and signed response. Input is synthetic only."""

import hashlib
import json
import math
import re
import struct
from pathlib import Path

import numpy as np

if __package__:
    from . import filter_witness as witness
else:
    import filter_witness as witness

HEADS = witness.HEADS
WAVE = np.arange(380, 781, 5, dtype=np.float64)
LIVE = (WAVE >= 405) & (WAVE <= 755)
F, P = "kodak_vision3_50d", "kodak_2383"
WARM = (0.35, 0.18, 0.08)
SCENES = (WARM, (0.046,) * 3, (0.184,) * 3, (0.736,) * 3, (0.08, 0.18, 0.35), WARM)
ROLES = tuple(f"U{s}{p}" for s in range(6) for p in "MO") + ("WM", "WO")
# Each triple specifies (scale or omitted, Magenta, Yellow).
SHIFTS = (
    (None, 0.0, 0.0),
    (None, 0.4, 0.4),
    (None, 0.05, 0.0),
    (None, -0.05, 0.0),
    (None, 0.0, 0.05),
    (None, 0.0, -0.05),
    (1.0, 0.4, 0.4),
    (40.0, 0.0, 0.0),
    (40.0, 0.01, 0.01),
    (40.0, 0.4, 0.4),
    (40.0, 0.05, 0.0),
    (40.0, 0.0, 0.05),
)
BASE = {
    "film_stock": F,
    "print_stock": P,
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "auto_exposure": False,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}
FIELDS = {
    "white": 81,
    "head": 243,
    "neutral": 3,
    "light": 81,
    "density": 81,
    "comp": 81,
    "paper": 243,
    "ixs": 243,
    "gain": 3,
    "offset": 3,
}
ZERO, JOINT = (0, 7), (1, 6, 8)
DICHROIC = "4ed2d6112c49b893be36b4e46353ed0ca634f14dea1ddaaa9875f6b2f25017f6"


def require(condition, what):
    if not condition:
        raise ValueError(what)


def distinct(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "repeated key")
    return data


def reject(value):
    raise ValueError("non-finite literal")


def record(p):
    data = json.loads(Path(p).read_bytes(), object_pairs_hook=distinct, parse_constant=reject)
    require(type(data) is dict, "object")
    return data


def array(p, code, shape, finite=True):
    size = math.prod(shape) * np.dtype(code).itemsize
    require(p.stat().st_size == size, p.name + " length")
    a = np.frombuffer(p.read_bytes(), dtype=code).reshape(shape)
    if finite:
        require(np.isfinite(a).all(), p.name + " finite")
    return a


def identity(a, b, name):
    require(a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes(), name)


def close(actual, expected, name):
    require(
        actual.shape == expected.shape
        and np.all(np.isfinite(actual))
        and np.all(np.isfinite(expected))
        and np.all(np.abs(actual - expected) <= 2e-12 + 2e-12 * np.abs(expected)),
        name,
    )
    return float(np.max(np.abs(actual - expected)))


def order(role):
    if role == "C":
        return tuple(range(112))
    require(role in ROLES, "role")
    if role.startswith("U5"):
        return tuple(reversed(range(48)))
    if role.startswith(("U0", "W")):
        return tuple(range(48))
    return (*range(8), *range(28, 40))


def control(index):
    require(type(index) is int and 0 <= index < 112, "setting")
    if index < 48:
        return (index % 4, *SHIFTS[index // 4])
    head, k = divmod(index - 48, 16)
    axis, r = divmod(k, 8)
    which, point = divmod(r, 4)
    shift = (-0.4, 0.0, 0.4, 0.8)[point]
    return (head, (1.0, 40.0)[which], shift if axis == 0 else 0.0, shift if axis == 1 else 0.0)


def recipe(index):
    head, scale, m, y = control(index)
    data = dict(BASE, enlarger_dichroics=HEADS[head], m_filter_shift=m, y_filter_shift=y)
    if scale is not None:
        data["filter_shift_scale"] = scale
    return data


def encode(index):
    return json.dumps(recipe(index), sort_keys=True, separators=(",", ":")).encode("ascii")


def scene(role):
    require(role in ROLES, "role")
    return np.broadcast_to(
        np.asarray(SCENES[int(role[1]) if role[0] == "U" else 0], "<f4"), (64, 64, 3)
    ).tobytes()


def prepare(folder, role):
    """Write fixed inputs before running filter_device once in this new folder."""
    for i in order(role):
        d = folder / f"{i:03d}"
        d.mkdir()
        with (d / "in.json").open("xb") as f:
            f.write(encode(i))
    if role != "C":
        with (folder / "scene.f32").open("xb") as f:
            f.write(scene(role))


def validate_bindings(folder, role):
    numbers = order(role)
    require(
        (folder / "sequence").read_bytes() == "".join(f"{i:03d}/\n" for i in numbers).encode(), "sequence"
    )
    require(
        {x.name for x in folder.iterdir() if x.name.isdecimal()} == {f"{i:03d}" for i in numbers}, "folders"
    )
    if role != "C":
        require((folder / "scene.f32").read_bytes() == scene(role), "scene")
    return numbers


def settings(d, i, neutral, needed):
    require({f.name for f in d.iterdir()} == set(needed) | {"in.json", "params.json"}, "case files")
    require((d / "in.json").read_bytes() == encode(i), "input")
    params = record(d / "params.json")
    expected = {
        "filter_shift_scale": 1.0,
        **recipe(i),
        "enlarger_illuminant": "TH-KG3",
        "print_exposure": 1.0,
        "preflash_exposure": 0.0,
        "camera_ssf_profile": "off",
        "exposure_compensation_ev": 0.0,
        **dict(zip(("c_filter_neutral", "m_filter_neutral", "y_filter_neutral"), neutral, strict=True)),
    }
    for k, v in expected.items():
        got = params[k]
        if type(v) in (str, bool):
            require(type(v) is type(got) and v == got, k)
        else:
            require(type(got) in (float, int) and got == v, k)
    return params


def kg3(blob):
    magic, version, count = struct.unpack_from("<4s2I", blob)
    entry = struct.Struct("<64s6I2Q")
    end = 16 + count * entry.size
    require(magic == b"SPKR" and version == 1 and 16 < end < len(blob), "header")
    keys = set()
    response = None
    for i in range(count):
        key, dtype, ndim, *slots = entry.unpack_from(blob, 16 + entry.size * i)
        name = key.split(b"\0", 1)[0]
        require(name and name not in keys, "constants index")
        keys.add(name)
        if name == b"filters/kg3":
            start, size = slots[-2:]
            require(
                ndim == 1 and slots[0] == 81 and dtype in (0, 1) and end <= start <= len(blob) - size,
                "KG3 entry",
            )
            fmt = ("<f8", "<f4")[dtype]
            require(size == 81 * np.dtype(fmt).itemsize, "KG3 extent")
            response = np.frombuffer(blob, fmt, 81, start).astype(np.float64)
    require(response is not None and np.isfinite(response).all() and (response >= 0).all(), "KG3")
    return response


def spectra(resource, header):
    """Read actual stock, dye mask, neutral row, lamp glass and the three measured filter tables."""
    paper, film = (record(resource / "profiles" / (k + ".json")) for k in (P, F))
    for item, key in ((paper, P), (film, F)):
        require(item["info"]["stock"] == key and item["data"]["wavelengths"] == WAVE.tolist(), "profile")
    neutral = np.asarray(record(resource / "neutral_print_filters.json")[P]["TH-KG3"][F], np.float64)
    require(neutral.shape == (3,) and np.isfinite(neutral).all(), "stock row")
    density = np.column_stack(
        (
            np.asarray(film["data"]["base_density"], np.float64),
            np.asarray(film["data"]["channel_density"], np.float64),
        )
    )
    require(
        density.shape == (81, 4)
        and not np.any(np.isinf(density))
        and np.array_equal(np.isfinite(density).all(axis=1), LIVE),
        "50D unmeasured",
    )
    logs = np.asarray(paper["data"]["log_sensitivity"], np.float64)
    require(logs.shape == (81, 3) and np.isfinite(logs).all(), "2383")
    sensitivity = np.power(10.0, logs)
    lm = WAVE * 1e-9
    lamp = (
        lm**-5
        / np.expm1(1.4388e-2 / (3400 * lm))
        * kg3((resource / "spektrafilm_constants.bin").read_bytes())
    )
    lamp /= math.fsum(lamp) / 81
    source = header.read_bytes()
    require(hashlib.sha256(source).hexdigest() == DICHROIC, "table identity")
    heads = [
        [
            (0.5 * math.erfc((w - 607) / 8)),
            (0.5 * math.erfc((w - 500) / 8) if w <= 550 else 0.5 * math.erfc((610 - w) / 8)),
            0.5 * math.erfc((516 - w) / 12),
        ]
        for w in WAVE
    ]
    tables = [np.asarray(heads)]
    for name in ("DurstDigitalLight", "EdmundOptics", "Thorlabs"):
        body = source.decode().split("kDichroic" + name + " = {")[1].split("};")[0]
        require(re.fullmatch(r"[0-9.,\s]+", body) is not None, "table shape")
        tables.append(np.asarray([float(v) for v in body.split(",") if v.strip()]).reshape(81, 3))
    data = np.stack(tables)
    require((data >= 0).all() and (data <= 1).all(), "tables")
    return {"white": lamp, "head": data, "paper": sensitivity, "neutral": neutral}


def optical(raw_density, lamp, table, paper, neutral, shift):
    require(
        raw_density.shape == (81,)
        and np.array_equal(np.isnan(raw_density), ~LIVE)
        and np.isfinite(raw_density[LIVE]).all(),
        "density mask",
    )
    require(np.isfinite(shift).all() and shift.shape == (3,) and shift[0] == 0, "CC axes")
    trans = 10.0 ** (-0.01 * (neutral + shift))
    # Rearranged mixture of the clear and coloured paths.
    light = lamp * np.prod(table + (1.0 - table) * trans, axis=1)
    ixs = light[:, None] * paper
    ixs[~LIVE] = 0.0
    raw = np.asarray([math.fsum(10.0 ** (-raw_density[LIVE]) * ixs[LIVE, c]) for c in range(3)])
    require((raw > 1.0e-10).all() and np.isfinite(raw).all(), "exposure floor")
    gain = math.prod(raw) ** (-1.0 / 3.0)
    return light, ixs, raw, np.full(3, gain)


def native_mid(data):
    # Preserve the native order of binary64 operations for a bit-level
    # check of the cast at the dispatch boundary. The independent
    # factorisation in optical() is used separately.
    out = np.zeros(3)
    for k in np.flatnonzero(LIVE):
        t = math.pow(10.0, -float(data["density"][k])) * data["light"][k]
        out += t * data["paper"][k]
    return out * data["gain"]


def sweep(frames, cc):
    obs = witness.single_axis(np.asarray(frames))
    require(obs["status"] == "PASS", "unresolved or inconsistent sweep")
    a, b = obs["step_cc_interval"]
    require(a <= cc <= b, "wrong scale or direction")
    return {"n": obs["resolved_columns"], "step": obs["step_cc"], "interval": [a, b]}


def constants(folder, source):
    rows = []
    shifts = {}
    errors = {}

    def compare(x, y, k):
        errors[k] = max(close(x, y, k), errors.get(k, 0.0))

    for i in validate_bindings(folder, "C"):
        head, scale, m, y = control(i)
        d = folder / f"{i:03d}"
        files = [k + ".f64" for k in FIELDS]
        params = settings(d, i, source["neutral"], files)
        values = {
            k: array(d / (k + ".f64"), "<f8", (81, 3) if n == 243 else (n,), k not in ("density", "comp"))
            for k, n in FIELDS.items()
        }
        identity(values["density"], values["comp"], "compensation")
        identity(values["neutral"], source["neutral"], "neutral")
        if i:
            for k in ("white", "paper", "density"):
                identity(values[k], rows[0]["inputs"][k], "common " + k)
        for k in ("white", "paper"):
            compare(values[k], source[k], k)
        compare(values["head"], source["head"][head], "head")
        identity(values["offset"], np.zeros(3), "preflash")
        delta = np.array([0.0, m, y]) * (scale or 1.0)
        key = (head, *delta)
        if key in shifts:
            for k in FIELDS:
                identity(values[k], shifts[key][k], "same CC " + k)
        shifts[key] = values
        light, ixs, raw, gain = optical(
            values["density"],
            source["white"],
            source["head"][head],
            source["paper"],
            source["neutral"],
            delta,
        )
        compare(values["light"], light, "light")
        compare(values["ixs"], ixs, "ixs")
        identity(values["ixs"][~LIVE], np.zeros((10, 3)), "dead rows")
        compare(values["gain"], gain, "gain")
        mid = raw * gain
        reference = native_mid(values)
        rest = rows[head]["mid"] if i >= 4 else mid
        native_rest = rows[head]["native"] if i >= 4 else reference
        require(min(*rest, *native_rest) > 1.0e-12, "ratio floor")
        ratio = mid / rest
        observed = reference / native_rest
        compare(reference, mid, "mid")
        compare(observed, ratio, "ratio")
        drift = max(abs(math.prod(v) - 1.0) for v in (ratio, observed))
        require(drift <= 2e-12, "product")
        errors["product"] = max(drift, errors.get("product", 0.0))
        rows.append(
            {
                "inputs": values,
                "params": params,
                "light": light,
                "ixs": ixs,
                "raw": raw,
                "gain": gain,
                "mid": mid,
                "native": reference,
                "ratio": ratio,
                "observed": observed,
            }
        )
    bands = [
        sweep([r["inputs"]["light"] for r in rows[k : k + 4]], (0.4, 16.0)[(k - 48) // 4 % 2])
        for k in range(48, 112, 4)
    ]
    return rows, {
        "n": len(rows),
        "live": int(LIVE.sum()),
        "errors": errors,
        "bands": bands,
        "min_raw": float(min(np.min(x["raw"]) for x in rows)),
        "min_rest": float(min(np.min(x["mid"]) for x in rows[:4])),
        "ratios": {str(j): [rows[4 * j + h]["ratio"].tolist() for h in range(4)] for j in (1, 9, 10, 11)},
    }
