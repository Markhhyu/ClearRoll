"""Validate the synthetic minilab capture chain and scan paper densities to XYZ."""
import hashlib
import json
from pathlib import Path
import re
import struct

import numpy as np

from raw02h_capture import sibling
from collect import require

S = 65
COUNT = 768 * 512
FILM = "kodak_portra_400"
PAPER = "kodak_portra_endura"
SPACE = "ProPhoto RGB"
DENSITIES = ("chd", "base_di", "ixs", "x", "inv", "y", "scan_chd", "scan_base", "scan_ixs")
DI = ("chd", "base_di", "ixs", "x", "inv", "y", "ep", "lo", "inv_span")
SCAN = ("scan_chd", "scan_base", "scan_ixs", "scan_ep")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def array(path, n, dtype="<f4"):
    require(path.stat().st_size == n * np.dtype(dtype).itemsize, f"length {path.name}")
    a = np.fromfile(path, dtype=dtype)
    require(np.isfinite(a).all(), f"nonfinite {path.name}")
    return a


def shader(run, resources, key, pattern):
    variant = (run / key).read_text(encoding="ascii")
    require(re.fullmatch(pattern, variant), "variant")
    filename = variant + ".spv"
    code = (run / filename).read_bytes()
    require(code.startswith(b"\x03\x02\x23\x07") and code ==
            (resources / "vulkan" / filename).read_bytes(), "bound shader")
    return dict(name=variant, sha256=digest(code))


def identity(run, resources, public, variant):
    film, paper, space, name, dtype = (run / "identity").read_text(encoding="ascii").splitlines()
    require((film, paper, space, dtype) == (FILM, PAPER, SPACE, "float32"), "catalog selection")
    index = (public / "index.json").read_bytes()
    require(index == (resources / "minilab/index.json").read_bytes(), "catalog drift")
    entry = json.loads(index)["pairs"][film + "|" + paper][space]
    require(name == entry["file"] and Path(name).name == name and entry["side"] == S, "LUT name")
    data = (run / "loaded").read_bytes()
    require(data == (public / name).read_bytes() ==
            (resources / "minilab" / name).read_bytes(), "LUT file drift")
    require(len(data) == 28 + S**3 * 12 and struct.unpack_from("<I", data)[0] == S, "LUT shape")
    limits = np.frombuffer(data, "<f4", count=6, offset=4)
    lo, hi = limits[:3], limits[3:]
    require(np.isfinite(limits).all() and np.all(hi > lo), "domain")
    inv = np.float32(1) / (hi - lo)
    for field, arg, value in (("lo", "arg_lo", lo), ("inv_span", "arg_inv", inv)):
        require((run / field).read_bytes() == (run / arg).read_bytes() == value.tobytes(),
                "domain drift")
    lut = np.frombuffer(data, "<f4", offset=28).reshape(S, S, S, 3)
    require(np.isfinite(lut).all() and data[28:] == (run / "upload").read_bytes(), "CPU upload")
    if "_image" in variant:
        rgba = np.zeros((S, S, S, 4), "<f4")
        rgba[..., :3] = lut
        uploaded = (run / "rgba").read_bytes()
        require(uploaded == rgba.tobytes(), "staging image")
    else:
        require(not (run / "rgba").exists(), "unexpected image")
        uploaded = data[28:]
    require(uploaded == (run / "device").read_bytes(), "binding 9 voxel mismatch")
    return lut, dict(name=name, space=space, side=S, dtype=dtype, lo=lo.tolist(), hi=hi.tolist(),
                     inv_span=inv.tolist(), catalog_pin=entry["hash"], file_sha256=digest(data),
                     rgb_sha256=digest(data[28:]), device_sha256=digest(uploaded),
                     bytes_uploaded=len(uploaded))


def constants(run):
    n, nl, k, s = map(int, array(run / "h_meta", 4, "<u4"))
    require((n, nl, s) == (COUNT, 81, S) and 2 <= k <= 65536, "minilab dimensions")
    require(tuple(array(run / "scan_meta", 3, "<u4")) == (n, nl, 1), "scan dimensions")
    sizes = [3*nl, nl, 3*nl, 3*k, 3*(k-1), 3*k, 6, 3, 3, 3*nl, nl, 3*nl, 6]
    vals = {key: array(run / key, size) for key, size in zip(DI + SCAN, sizes, strict=True)}
    for key in DENSITIES:
        source = array(run / ("host_" + key), vals[key].size, "<f8")
        require(source.astype("<f4").tobytes() == vals[key].tobytes(), f"upload drift {key}")
    require((run / "arg_ep").read_bytes() == vals["ep"].tobytes(), "epilogue binding")
    require(not vals["base_di"].any() and np.all(vals["scan_ep"] == [1, 1, 1, 0, 0, 0]),
            "zero base / scan epilogue")
    return vals


def scan(cmy, values):
    """spk_spectral_epilogue, 81 sequential FP32 wavelength accumulations."""
    cmy = np.asarray(cmy, dtype=np.float32)
    require(cmy.ndim == 2 and cmy.shape[1] == 3 and np.isfinite(cmy).all(), "CMY")
    d = values["scan_chd"].reshape(81, 3)
    b = values["scan_base"]
    i = values["scan_ixs"].reshape(81, 3)
    ep = values["scan_ep"]
    with np.errstate(over="raise", invalid="raise"):
        total = np.zeros_like(cmy)
        for j in range(81):
            density = cmy[:, 0]*d[j, 0] + cmy[:, 1]*d[j, 1] + cmy[:, 2]*d[j, 2] + b[j]
            total += np.exp2(-density[:, None]*np.float32(3.321928094887362))*i[j]
        xyz = np.maximum(total*ep[:3] + ep[3:], 0) + np.float32(1e-10)
    require(np.isfinite(xyz).all(), "XYZ")
    return xyz


def match_trace(sampler, trace):
    require(trace["name"].replace("_trace", "") == sampler["name"] and
            "_trace" in trace["name"] and "_linear" not in sampler["name"], "trace path")


def check_trace(trace, paper):
    require(trace.shape == paper.shape and trace.size and
            np.max(np.abs(trace.astype(float) - paper)) <= 1e-5, "divergent trace paper")


def load(run, resources, mode, ev):
    effective = sibling("h_config", "raw02g/effective.py")
    conf = effective.read_effective(run / "effective_config")
    require(list(conf.values()) ==
            [1, False, ev, 0., False, True, 1., True, False, True, False, False, True],
            "unexpected effective arm")
    for key, stage in (("minilab_input", "negative"), ("minilab_output", "paper")):
        require((run / key).read_bytes() == (run / stage).read_bytes(), f"stage split {stage}")
    suffix = r"(?:_push|_compact|_minimal)?"
    sampler = shader(run, resources, "variant", r"spk_minilab(?:_image(?:_linear)?)?" + suffix)
    scanner = shader(run, resources, "scan_variant", "spk_spectral_epilogue" + suffix)
    public = Path(__file__).resolve().parents[3] / "resources/minilab"
    lut, proof = identity(run, resources, public, sampler["name"])
    values = constants(run)
    trace = shader(run, resources, "trace_variant", r"spk_minilab_trace(?:_image(?:_linear)?)?" + suffix)
    match_trace(sampler, trace)
    proof.update(sampler=sampler, scanner=scanner, trace=trace, mode=mode, config=conf,
                 constants={key: digest(v.tobytes()) for key, v in values.items()})
    registers = array(run / "registers", 5*COUNT*3).reshape(5, 512, 768, 3)
    gpu = dict(zip(("a", "v", "positive", "raw", "q"),
                   registers[:, 8::16, 8::16].reshape(5, -1, 3), strict=True))
    gpu["trace_paper"] = array(run / "trace_paper", COUNT*3).reshape(
        512, 768, 3)[8::16, 8::16].reshape(-1, 3)
    gpu["clamped"] = np.clip(gpu["raw"], 0, 1)
    gpu["outside"] = (gpu["raw"] < 0) | (gpu["raw"] > 1)
    gpu["cell"] = np.floor(gpu["q"]).astype(np.int64)
    gpu["frac"] = gpu["q"] - gpu["cell"].astype(np.float32)
    response = sibling("h_response", "raw02g/response.py")
    for key in ("negative", "paper", "xyz"):
        gpu[key] = response.read_grid(run, key, 768, 512)
    check_trace(gpu["trace_paper"], gpu["paper"])
    values["base"] = values.pop("base_di")
    return lut, values, gpu, proof
