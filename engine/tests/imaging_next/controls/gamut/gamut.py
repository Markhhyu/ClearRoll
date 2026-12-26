"""G/B synthetic input, fail-closed view probe generation and offline evidence checks."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "raw03a"))
from raw03a_instrument import _reject_git_worktree, _reject_reparse_ancestors, once


VIEW = HERE.parents[3] / "src/pipeline/view_process.cpp"
VIEW_SHA = "2fb6782052a5c1a0bb5f3699e11fe5c8fe2ef32b29f33003e01ac0f81888970f"
INPUT_SHA = "fb62d8e298603d54e677af6ea7cb839145264894bd86c0d59d406dbfe8b88044"
W, H = 4097, 10
N = W*H
COMMON = ("request.json", "caps.json", "transform.json", "table.f32", "pixels.u16",
          "memory.json", "engine_lost")
TRACE = ("trace.json", "grade_input.f32", "settings.f32", "grade.f32", "matrix_input.f32",
         "transpose.f32", "matrix.f32", "pack_input.f32", "pack.u16")
EXTRA = {"X": ("open.json",), "M": TRACE,
         "C": TRACE + ("cam16_input.f32", "m2x.f32", "m2r.f32", "k.f32", "bound.f32", "cam16.f32")}
FILES = {"input.f32", "anchor.f32", "complete"} | {
    arm+"/"+name for arm in "XMC" for name in COMMON+EXTRA[arm]}
REQUEST = dict(pv=2, no_film=True, tier="full", long_edge=0, target="sRGB", channels=4,
               rgba16=True, linear_output=False, export_intent=False, proof_long_edge=0,
               geometry={}, adjustments={"enabled": False}, local_layers=0, look=False,
               pair=False, cineon=False, width=W, height=H, stride=W, print_cached=False)
PARAMS = dict(input_color_space="ProPhoto RGB", input_cctf_decoding=False,
              output_color_space="ProPhoto RGB", output_cctf_encoding=True,
              camera_ssf_profile="off", auto_exposure=False, exposure_baseline_ev=0)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def samples():
    centers = np.array([[1860249, -1507514, 11889578],
                        [1859671, -1508078, 11889023]], dtype="f8") / 10**8
    directions = np.array([[1, 1, 1], [1, 0, 0], [0, 1, 0], [0, 0, 1],
                           [1, 564/578, 555/578]], dtype="f8")
    steps = np.arange(-2048, 2049, dtype="f8") / 2048000
    offsets = steps[None, :, None] * directions[:, None, :]
    a = (centers[:, None, None, :] + offsets).astype("<f4").reshape(H, W, 3)
    require(np.isfinite(a).all() and (a[:, 1:] != a[:, :-1]).any(axis=-1).all(), "collapsed scan")
    raw = a.tobytes()
    require(digest(raw) == INPUT_SHA, "input differs from independent scan")
    return raw


def _new(folder):
    _reject_reparse_ancestors(folder)
    _reject_git_worktree(folder)
    folder.mkdir(parents=True)


def fixture(folder):
    raw = samples()
    _new(folder)
    path = folder/"input.f32"
    with path.open("xb") as f:
        f.write(raw)
    require(path.read_bytes() == raw, "input write")
    return dict(positions=N, width=W, height=H, sha256=digest(raw))


def instrument(raw):
    require(digest(raw) == VIEW_SHA, "view source changed")
    text = raw.decode("utf8")
    for anchor in ("GeometryPlan prepare_geometry(", "const auto geometry = prepare_geometry(",
                   "PackedLocalLayers pack_local_layers(", "const auto packed = pack_local_layers(",
                   "bool process("):
        before, name = anchor.rsplit(" ", 1)
        text = once(text, anchor, before+" gamut_"+name)
    require(text.count("gpu->dispatch(") == 12, "unexpected dispatch inventory")
    return text.replace("gpu->dispatch(", "::gb::observe(gpu,").encode("utf8")


def shadow(folder):
    content = instrument(VIEW.read_bytes())
    _new(folder)
    path = folder/"gamut_view.inc"
    with path.open("xb") as f:
        f.write(content)
    require(path.read_bytes() == content, "probe write")
    return dict(source=VIEW_SHA, shadow=digest(content))


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate JSON key")
    return data


def document(blob):
    data = json.loads(blob.decode("utf8"), object_pairs_hook=_unique)
    require(type(data) is dict, "object expected")
    canonical(data)
    return data


def expect(value, expected, label):
    require(type(value) is dict and expected.keys() <= value.keys()
            and canonical({k: value[k] for k in expected}) == canonical(expected), label)


def floats(raw, count, label):
    require(len(raw) == count*4, label+" length")
    v = np.frombuffer(raw, "<f4")
    require(np.isfinite(v).all(), label+" nonfinite")
    return v


def srgb(linear):
    """Use the shader's FP32 branch boundary, with FP64 transfer arithmetic."""
    x = np.asarray(linear, dtype="f8")
    return np.where(x <= float(np.float32(.0031308)), x*12.92, 1.055*np.maximum(x, 0)**(1/2.4)-.055)


def codes(linear):
    """Independent scalar transfer check. Never used as the product baseline."""
    y = srgb(linear)
    return np.floor(np.clip(y, 0, 1)*65535+.5).astype("<u2")


def _anchor(raw):
    v = floats(raw, 49+64*720, "setup")
    m, mx, mr = (v[i:i+9].reshape(3, 3) for i in (0, 9, 18))
    k, table = v[27:49], v[49:]
    for matrix in (m, mx, mr):
        require(not np.array_equal(matrix, np.eye(3))
                and abs(np.linalg.det(matrix.astype("f8"))) > 1e-6, "degenerate matrix")
    require(np.array_equal(k[8:18], np.asarray([1, 110, -math.pi, math.pi/360, 0, 1, 6, .7, 1, 2.2],
                                              dtype="<f4")), "wrong grid or knee")
    require((k[:8] > 0).all() and (k[18:] > 0).all(), "invalid adaptation")
    # Check the lower endpoint of 18 bisections, narrowed once for upload.
    ticks = np.rint(table.astype("f8") * (2**18)/150)
    require((ticks >= 0).all() and (ticks < 2**18).all() and np.ptp(ticks) > 0
            and (ticks*(150/2**18)).astype("<f4").tobytes() == table.tobytes(), "invalid Cmax")
    return m, mx, mr, k, table


def _config(data, arm, setup):
    require(data[arm+"/engine_lost"] == b"0", arm+" engine lost")
    mem = document(data[arm+"/memory.json"])
    expect(mem.get("pool"), dict(pending_bytes=0, pending_buffers=0), arm+" pending")
    expect(mem.get("persistent"), dict(sessions=[]), arm+" session")
    expect(mem.get("pressure"), dict(critical_pending=False, critical_events=0, warn_events=0),
           arm+" pressure")
    caps = document(data[arm+"/caps.json"])
    expect(caps, dict(engine="spektrafilm.native"), "engine")
    backend = caps.get("backend")
    expect(backend, dict(render_core="native-vulkan", gpu_available=True, working_precision="float32"),
           "backend")
    require(backend.get("vulkan_api_version") in ("1.0", "1.2"), "API")
    for name in (caps.get("version"), backend.get("gpu"), backend.get("math_mode")):
        require(type(name) is str and name.strip() and name != "none", "device identity")
    req = document(data[arm+"/request.json"])
    require(canonical(req) == canonical(REQUEST), arm+" request")
    transform = document(data[arm+"/transform.json"])
    expect(transform, dict(source_color_space="ProPhoto RGB", target_color_space="sRGB",
                           source_cctf_mode=1, target_cctf_mode=0), arm+" domain")
    gc = transform.get("gamut_compress")
    expect(gc, dict(algorithm="off" if arm == "M" else "cam16ucs", cmax_rows=64, cmax_cols=720,
                    lightness_compression_active=True), arm+" compression")
    for obj, key, values in zip((transform, gc, gc, gc), ("matrix", "m_to_xyz", "m_to_rgb", "k"),
                                setup[:4], strict=True):
        a = obj.get(key)
        require(type(a) is list and len(a) == values.size
                and all(type(x) in (float, int) and math.isfinite(x) for x in a)
                and np.asarray(a, dtype="<f4").tobytes() == values.tobytes(), arm+" "+key)
    require(data[arm+"/table.f32"] == setup[4].tobytes(), arm+" table")
    gc.pop("algorithm")
    return canonical((caps["version"], backend, transform)), backend


def _trace(data, arm, gpu, setup):
    m, mx, mr, k, table = setup
    def get(name):
        return data[arm+"/"+name]

    calls = [["spk_view_grade_linear", N, [N, W, H]], ["spk_matmul3", N, [N]]]
    if arm == "C":
        calls.append(["spk_cam16ucs_compress", N, [N, 64, 720, 1]])
    calls.append(["spk_view_pack", N, [N, 0, 16, 4, 0]])
    expected = dict(calls=calls, gpu=gpu["gpu"], api=gpu["vulkan_api_version"],
                    math_mode=gpu["math_mode"], device_lost=False, pending_bytes=0, pending_buffers=0,
                    warn_events=0, critical_events=0, critical_pending=False)
    require(canonical(document(get("trace.json"))) == canonical(expected), arm+" trace")
    u = floats(get("settings.f32"), 64, "grade settings")
    require(u[0] == u[57] == 0, "grade enabled")
    require(get("grade_input.f32") == get("grade.f32") == get("matrix_input.f32")
            == data["input.f32"], "grade or input drift")
    require(get("transpose.f32") == m.T.tobytes(), "matmul3 binding")
    src = floats(get("grade.f32"), 3*N, "grade").reshape(-1, 3).astype("f8")
    mat = floats(get("matrix.f32"), 3*N, "matrix").reshape(-1, 3)
    residual = np.abs(src @ m.T - mat)
    require((residual <= 8*2**-24*(np.abs(src) @ np.abs(m.T))).all(), "matrix check")
    pre = mat
    if arm == "C":
        for name, values in (("m2x", mx), ("m2r", mr), ("k", k), ("bound", table),
                             ("cam16_input", mat)):
            require(get(name+".f32") == values.tobytes(), name+" binding")
        pre = floats(get("cam16.f32"), 3*N, "cam16").reshape(-1, 3)
    require(get("pack_input.f32") == pre.tobytes(), "pack input")
    packed = get("pack.u16")
    require(len(packed) == N*8 and packed == get("pixels.u16"), "pack output")
    rgba = np.frombuffer(packed, "<u2").reshape(-1, 4)
    require((rgba[:, 3] == 65535).all(), "alpha")
    error = np.abs(rgba[:, :3].astype("i4") - codes(pre))
    require(error.max() <= 1, "sRGB transfer check")
    return dict(max_matrix_error=float(residual.max()), max_pack_error=int(error.max()),
                pack_differing_components=int(np.count_nonzero(error)))


def check(data):
    require(set(data) == FILES and data["complete"] == b"XMC", "incomplete batch")
    require(data["input.f32"] == samples(), "wrong input")
    setup = _anchor(data["anchor.f32"])
    source = document(data["X/open.json"])
    caps, opened = document(data["X/caps.json"]), source.get("capabilities")
    for view in (caps, opened):
        require(type(view) is dict and type(view.get("backend")) is dict, "open capabilities missing")
        # spk_open builds setup tables after the cold engine snapshot.
        view["backend"].pop("session_cache", None)
    require(canonical(opened) == canonical(caps), "open capabilities drift")
    expect(source.get("meta"), dict(width=W, height=H, source="<in-process>"), "source")
    expect(source.get("params"), PARAMS, "effective configuration")
    expect(source.get("detected_input"), dict(input_color_space="ProPhoto RGB",
           input_cctf_decoding=False, input_color_space_source="caller"), "input domain")
    reference, gpu = _config(data, "X", setup)
    checks = {}
    for arm in "MC":
        current, _ = _config(data, arm, setup)
        require(current == reference, "reference transform or device drift")
        checks[arm] = _trace(data, arm, gpu, setup)
    for file in ("settings.f32", "matrix.f32"):
        require(data["M/"+file] == data["C/"+file], file+" mismatch")
    require(data["C/pixels.u16"] == data["X/pixels.u16"] != data["M/pixels.u16"],
            "original mismatch or ineffective control")
    # The same kernel packs channels independently. The scalar tolerance is
    # irrelevant to equal GPU inputs and must never stand in for activation.
    left, right = (np.frombuffer(data[a+"/pack_input.f32"], "<f4").reshape(-1, 3) for a in "MC")
    m, c = (np.frombuffer(data[a+"/pixels.u16"], "<u2").reshape(-1, 4)[:, :3] for a in "MC")
    moved = left != right
    require(np.any(moved & (m != c)) and not np.any(~moved & (m != c)), "invalid CAM16 activation")
    for pixels in (left, right, m, c):
        if pixels.dtype.kind == "f":
            pixels = pixels.view("<u4")  # even the sign of a zero must replay
        centers = pixels.reshape(2, 5, W, 3)[:, :, W//2, :]
        require((centers == centers[:, :1, :]).all(), "inconsistent repeated centers")
    return dict(positions=N, checks=checks, x_c_mismatches=0, conditional_input=True,
                changed_prepack_components=int(np.count_nonzero(moved)),
                changed_output_components=int(np.count_nonzero(m != c)),
                g1_executed=False, external_checks_required=True,
                sha256={k: digest(data[k]) for k in ("input.f32", "X/table.f32", "X/pixels.u16",
                                                    "M/pixels.u16", "C/pixels.u16")})


def _files(folder, expected):
    _reject_reparse_ancestors(folder)
    require(folder.is_dir(), "missing folder")
    out = {}
    for path in folder.iterdir():
        _reject_reparse_ancestors(path)
        children = {k.split("/", 1)[1] for k in expected if k.startswith(path.name+"/")}
        if children:
            out.update({path.name+"/"+k: v for k, v in _files(path, children).items()})
        else:
            require(path.name in expected and path.is_file() and path.stat().st_nlink == 1
                    and path.stat().st_size <= 2**20, "invalid file "+path.name)
            out[path.name] = path.read_bytes()
    require(set(out) == expected, "missing evidence")
    return out


def read_run(inputs, folder):
    src = _files(inputs, {"input.f32"})["input.f32"]
    data = _files(folder, FILES)
    require(src == data["input.f32"], "wrong fixture")
    report = check(data)
    # Open replies include a session id, and memory observations are per run.
    # Check these separately but compare all deterministic data, including parameters.
    for arm in "XMC":
        del data[arm+"/memory.json"]
    data["X/open.json"] = canonical(document(data["X/open.json"])["params"]).encode()
    return data, report


def verify(inputs, first, second):
    require(first.resolve() != second.resolve(), "reused cold process output")
    a, report = read_run(inputs, first)
    b, other = read_run(inputs, second)
    require(a == b and report == other, "cold replay drift")
    return dict(report, cold_runs=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for mode in ("fixture", "shadow"):
        sub.add_parser(mode).add_argument("folder", type=Path)
    for mode in ("check", "verify"):
        cmd = sub.add_parser(mode)
        cmd.add_argument("inputs", type=Path)
        cmd.add_argument("first", type=Path)
        if mode == "verify":
            cmd.add_argument("second", type=Path)
    args = parser.parse_args()
    if args.action == "verify":
        answer = verify(args.inputs, args.first, args.second)
    elif args.action == "check":
        answer = read_run(args.inputs, args.first)[1]
    else:
        answer = (fixture if args.action == "fixture" else shadow)(args.folder)
    print(canonical(answer))
