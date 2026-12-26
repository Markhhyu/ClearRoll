"""G1 fixed-input shader copies and offline verification. Never creates a device."""

import argparse
import json
from pathlib import Path
import struct
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import g1

gb, require = g1.gb, g1.require
SHADERS = HERE.parents[3]/"src/shaders/vulkan"
BODY, ENTRY = "spk_cam16ucs_body.glsl", "spk_cam16ucs_compress.comp"
BODY_SHA = "cd9b7b26bfbc202f2235a7f14c2002a8bdbe8ea43454c10eeb4d536a34b47bda"
ENTRY_SHA = "c9abda60fbe3ceb899e13805699cd87ce2aa00858f7e7b09a469360dcfcdd7d6"
NAMES = """i variant r g b_input X Y Z R G B Rc Gc Bc Ra Ga Ba a bb hrad e_t A Aratio J den t sq
C Mp Jp_before Jp Lc Li l0 lf hue_index hue_floor h0 h1 hf c00 c01 c10 c11 Cmax safe_value d_before
d Mp_new M_new J_new C_new A2 sq2 t2 ca sa p2 branch p1 p45 a2 b2 Ra2 Ga2 Ba2 Rf Gf Bf Xn Yn Zn""".split()
VARIANTS = {"base": 1, "push": 2, "compact": 3, "minimal": 4}
N, K, FILL = 40970, 72, 0x7fc1a5a5
GUARD = 256*K
WORDS = N*(3+K)+GUARD
META = struct.pack("<4I", N, 64, 720, 1)
BINDINGS = ("cam16_input.f32", "m2x.f32", "m2r.f32", "bound.f32", "k.f32")
SOURCE = BINDINGS + ("cam16.f32",)
OUTPUTS = BINDINGS + ("meta.u32", "output.f32", "trace.json", "complete")
WITNESSES = [(0, 2034), (5, 2047), (5, 2054), (9, 2091), (9, 2092)]


def restore(shadow):
    return b"".join(line for line in shadow.splitlines(keepends=True) if b" // G1:" not in line)


def instrument(raw):
    require(gb.digest(raw) == BODY_SHA and len(set(NAMES)) == len(NAMES) == K, "source drift")
    # All insertions consume existing locals and never assign a production variable.
    # The zero-t2 arm does not compute p1 or p4/p5. Zero denotes unavailable there.
    after = {
        "float Jp = ": {"Jp_before": "Jp"},
        "float d = ": {"d_before": "d"},
        "float a2, b2;": {"branch": "0", "p1": "0", "p45": "0"},
        "float p1 = ": {"p1": "p1"},
        "float p4 = ": {"branch": "4", "p45": "p4"},
        "float p5 = ": {"branch": "5", "p45": "p5"},
    }
    seen = {key for values in after.values() for key in values}
    after["output_data.value[3u * i + 2u] = "] = {
        key: "G1_VARIANT" if key == "variant" else key for key in NAMES if key not in seen}
    lines, found = [], set()
    for line in raw.decode().splitlines(keepends=True):
        lines.append(line)
        for anchor, slots in after.items():
            if not line.lstrip().startswith(anchor):
                continue
            require(anchor not in found, "duplicate insertion point")
            found.add(anchor)
            for name, expr in slots.items():
                slot = NAMES.index(name)
                lines.append(f"    output_data.value[{3*N}u + {K}u*i + {slot}u] = "
                             f"float({expr}); // G1:{name}\n")
    shadow = "".join(lines).encode()
    require(found == after.keys() and restore(shadow) == raw, "observation drift")
    return shadow


def prepare(folder):
    entry = (SHADERS/ENTRY).read_bytes()
    require(gb.digest(entry) == ENTRY_SHA, "wrapper drift")
    shadow = instrument((SHADERS/BODY).read_bytes())
    gb._new(folder)
    for name, data in ((ENTRY, entry), (BODY, shadow), ("body.sha256", gb.digest(shadow).encode())):
        with (folder/name).open("xb") as stream:
            stream.write(data)
        require((folder/name).read_bytes() == data, "shadow write")
    return dict(body=gb.digest(shadow), original=BODY_SHA, fields=K, words=WORDS)


def read_files(folder, names):
    data = {}
    for name in names:
        path = folder/name
        gb._reject_reparse_ancestors(path)
        limit = WORDS*4 if name == "output.f32" else 2**20
        require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= limit,
                "missing or invalid "+name)
        data[name] = path.read_bytes()
    return data


def frozen(base):
    src = read_files(base, SOURCE)
    for key, blob in src.items():
        require(gb.digest(blob) == g1.MANIFEST["C/"+key], "frozen C drift "+key)
    return src


def output(src, raw, arm):
    require(arm in ("A", "B") and len(raw) == 4*WORDS, "output layout")
    require(raw[:12*N] == src["cam16.f32"], "original C mismatch")
    words = np.frombuffer(raw, "<u4")
    require((words[-GUARD:] == FILL).all(), "guard overwritten")
    tail = words[3*N:-GUARD]
    if arm == "A":
        require((tail == FILL).all(), "A tail overwritten")
        return {}
    values = tail.view("<f4").reshape(10, 4097, K)
    require(np.isfinite(values).all(), "observation missing or nonfinite")
    return dict(zip(NAMES, np.moveaxis(values, -1, 0), strict=True))


def arm_data(src, files, arm):
    require(set(files) == set(OUTPUTS) and files["complete"] == arm.encode(), "incomplete arm")
    require(files["meta.u32"] == META and all(src[k] == files[k] for k in BINDINGS),
            "actual binding drift")
    trace = gb.document(files["trace.json"])
    identity = tuple(trace.get(k) for k in ("gpu", "api", "math_mode"))
    require(all(type(v) is str and v.strip() and v != "none" for v in identity)
            and identity[1] in ("1.0", "1.2"), "missing device identity")
    expected = dict(gpu=identity[0], api=identity[1], math_mode=identity[2], arm=arm,
                    kernel="spk_cam16ucs_compress", jobs=N, fields=K,
                    pipeline_cache_off=True, reload_directory_set=False,
                    flush_complete=True, bindings_read=6, output_words=WORDS,
                    inline_bytes=[0, 36, 36, 0, 88, 16, 0], device_lost=False,
                    pending_bytes=0, pending_buffers=0, warn_events=0, critical_events=0,
                    critical_pending=False)
    require(gb.canonical(trace) == gb.canonical(expected), "dispatch or drain drift")
    return identity, output(src, files["output.f32"], arm)


def local(actual, expected, label):
    scale = np.maximum(np.abs(expected), float(np.finfo("f4").tiny))
    require((np.abs(actual-expected) <= (16*2**-24)*scale).all(), label+" arithmetic")


def matrix_check(x, raw, y, scaling):
    m = np.frombuffer(raw, "<f4").reshape(3, 3).astype("f8")
    ref = (x @ m.T)*scaling
    bound = (np.abs(x) @ np.abs(m.T))*(8*2**-24*scaling)
    require((np.abs(y-ref) <= bound).all(), "matrix arithmetic")


def check_fields(src, fields, variant):
    require(variant in VARIANTS and set(fields) == set(NAMES), "unknown variant or missing field")
    require((fields["variant"] == VARIANTS[variant]).all(), "variant mismatch")
    require(np.array_equal(fields["i"].ravel(), np.arange(N)), "record order")
    for name, column in fields.items():
        if name != "i":
            centers = column[:, 2048].view("<u4").reshape(2, 5)
            require((centers == centers[:, :1]).all(), "repeated center drift "+name)

    def rgb(*names):
        return np.stack([fields[key] for key in names], axis=2)

    incoming = rgb("r", "g", "b_input")
    require(incoming.tobytes() == src["cam16_input.f32"], "observed input drift")
    matrix_check(incoming.astype("f8"), src["m2x.f32"], rgb("X", "Y", "Z"), 100)
    linear = np.frombuffer(src["cam16.f32"], "<f4").reshape(10, 4097, 3)
    matrix_check(rgb("Xn", "Yn", "Zn").astype("f8"), src["m2r.f32"], linear, 1)
    v = {k: a.astype("f8") for k, a in fields.items()}
    k = np.frombuffer(src["k.f32"], "<f4").astype("f8")
    grid = np.frombuffer(src["bound.f32"], "<f4").reshape(64, 720)
    require((v["Lc"] == np.clip(v["Jp"], k[8], k[9])).all(), "lightness clamp")
    l = np.clip(np.floor(v["Li"]), 0, 62).astype("i4")
    h = np.floor(v["hue_index"]).astype("i4") % 720
    h1 = (h+1) % 720
    require((l == v["l0"]).all() and (h == v["h0"]).all() and (h1 == v["h1"]).all()
            and (v["hue_floor"] == np.floor(v["hue_index"])).all(), "grid index")
    lf, hf = v["lf"], v["hf"]
    require(((lf >= 0) & (lf <= 1) & (hf >= 0) & (hf < 1)).all()
            and np.array_equal(lf, (v["Li"]-l).astype("<f4"))
            and np.array_equal(hf, (v["hue_index"]-v["hue_floor"]).astype("<f4")), "grid weights")
    for key, i, j in (("c00", l, h), ("c01", l, h1), ("c10", l+1, h), ("c11", l+1, h1)):
        require(fields[key].tobytes() == grid[i, j].tobytes(), "Cmax corner drift "+key)
    expected = ((1-lf)*((1-hf)*v["c00"]+hf*v["c01"])+lf*((1-hf)*v["c10"]+hf*v["c11"]))
    local(v["Cmax"], expected, "Cmax")
    require((v["safe_value"] == np.maximum(v["Cmax"], float(np.float32(1e-9)))).all(),
            "Cmax floor")
    local(v["d_before"], v["Mp"]/v["safe_value"], "d")
    local(v["Mp_new"], v["d"]*v["safe_value"], "Mp_new")
    require(((v["A"]*v["J"] >= 0) & (v["den"]*v["t"] >= 0) & (v["t2"] >= 0)
             & (v["C"] >= 0) & (v["C_new"] >= 0) & (v["d"] >= 0) & (v["Mp"] >= 0)
             & (v["sq"] >= 0) & (v["sq2"] >= 0)).all(), "response signs")
    require((v["t"][v["den"] == 0] == 0).all(), "zero den")
    require((v["C"][(v["t"] <= 0) | (v["sq"] == 0)] == 0).all(), "zero chroma")
    require((v["Mp"][v["C"] == 0] == 0).all(), "zero Mp")
    entering = v["d_before"] > k[12]
    require(fields["d"][~entering].tobytes() == fields["d_before"][~entering].tobytes(),
            "inactive knee changed d")
    require(((v["d"][entering] >= k[12]) & (v["d"][entering] <= k[13])).all(),
            "active knee out of range")
    require((v["M_new"][v["Mp_new"] == 0] == 0).all()
            and (v["C_new"][v["M_new"] == 0] == 0).all(), "inverse chroma origin")
    return inverse_denominator(v)


def inverse_denominator(v):
    require((v["t2"][(v["sq2"] <= 0) | (v["C_new"] <= 0)] == 0).all(),
            "inactive t2 branch")
    active = v["t2"] != 0
    use_sin = np.abs(v["sa"]) >= np.abs(v["ca"])
    branch = np.where(active, np.where(use_sin, 4, 5), 0)
    require((v["branch"] == branch).all(), "inverse branch mismatch")
    for key in ("p1", "p45", "a2", "b2"):
        require((v[key][~active] == 0).all(), "inactive branch "+key)
    axis = np.where(use_sin, v["sa"], v["ca"])
    require((axis[active] != 0).all() and (v["p1"][active] > 0).all(), "inverse axis")
    local(v["p45"][active], v["p1"][active]/axis[active], "p4/p5")
    # The production source has no local for this subexpression. Preserve its status.
    ratio = np.divide(np.where(use_sin, v["ca"], v["sa"]), axis,
                      out=np.full_like(axis, np.nan), where=active)
    principal = np.where(use_sin, v["b2"], v["a2"])
    secondary = np.where(use_sin, v["a2"], v["b2"])
    local(secondary[active], principal[active]*ratio[active], "inverse axis ratio")
    p3 = 21/20
    denominator = v["p45"]+np.where(use_sin, (2+p3)*(220/1403)*ratio-27/1403+p3*(6300/1403),
                                    (2+p3)*(220/1403)-(27/1403-p3*(6300/1403))*ratio)
    return denominator


def read_arm(src, path, arm):
    gb._reject_reparse_ancestors(path)
    require(set(p.name for p in path.iterdir()) == set(OUTPUTS), "arm file inventory")
    return arm_data(src, read_files(path, OUTPUTS), arm)


def check(base, first):
    src = frozen(base)
    read_arm(src, first, "A")
    return dict(arm="A", original_equal=True, untouched_tail=True, variant_observed=False)


def inspect(base, second):
    src = frozen(base)
    _, fields = read_arm(src, second, "B")
    marker = np.unique(fields["variant"])
    require(len(marker) == 1 and marker[0] in VARIANTS.values(), "invalid variant marker")
    name = next(k for k, v in VARIANTS.items() if v == marker[0])
    return dict(arm="B", variant_observed=name, independently_verified=False)


def paired_values(fields, start, end):
    pair = {}
    for key, values in fields.items():
        left, right = values[start].astype("f8"), values[end].astype("f8")
        if key == "hrad":
            active = fields["C"][start] > 0 and fields["C"][end] > 0
            wrapped = (right-left+np.pi) % (2*np.pi)-np.pi
            pair[key] = [left.item(), right.item(), float(wrapped) if active else None]
        elif np.isfinite(left).all() and np.isfinite(right).all():
            pair[key] = [left.tolist(), right.tolist(), (right-left).tolist()]
        else:
            pair[key] = [left.item() if np.isfinite(left) else None,
                         right.item() if np.isfinite(right) else None, None]
    return pair


def verify(base, first, second, variant):
    src = frozen(base)
    identity, _ = read_arm(src, first, "A")
    other, fields = read_arm(src, second, "B")
    require(identity == other, "device, API or math mode drift")
    require((identity[1] == "1.0") == (variant == "base"), "API and variant mismatch")
    denom = check_fields(src, fields, variant)
    fields["inverse_den_hypothesis"] = denom
    fields["linear"] = np.frombuffer(src["cam16.f32"], "<f4").reshape(10, 4097, 3)
    witnesses = [dict(row=row, left=j, values=paired_values(fields, (row, j), (row, j+1)))
                 for row, j in WITNESSES]
    report = dict(positions=N, edges=10*4096, fields=K, variant_B=variant,
                  variant_A_inferred=True, original_prefix_equal=True, guard_intact=True,
                  same_identity=True, external_checks_required=True, g2_authorized=False,
                  inverse_den_directly_observed=False, inverse_inactive=int(np.isnan(denom).sum()),
                  witnesses=witnesses, center_A_to_B=paired_values(fields, (0, 2048), (5, 2048)))
    return report, fields


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("prepare").add_argument("shadow", type=Path)
    for mode in ("preflight", "check", "inspect", "verify"):
        cmd = sub.add_parser(mode)
        cmd.add_argument("base", type=Path)
        if mode in ("check", "verify"):
            cmd.add_argument("first", type=Path)
        if mode in ("inspect", "verify"):
            cmd.add_argument("second", type=Path)
        if mode == "verify":
            cmd.add_argument("--variant", required=True, choices=VARIANTS)
    args = parser.parse_args()
    if args.action == "prepare":
        answer = prepare(args.shadow)
    elif args.action == "preflight":
        answer = dict(oracle_files=len(frozen(args.base)), positions=N)
    elif args.action == "check":
        answer = check(args.base, args.first)
    elif args.action == "inspect":
        answer = inspect(args.base, args.second)
    else:
        answer, _ = verify(args.base, args.first, args.second, args.variant)
    print(json.dumps(answer, allow_nan=False, separators=(",", ":")))
