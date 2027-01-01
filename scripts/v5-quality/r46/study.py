"""R-46. CPU binding controls, one bounded Windows GPU batch, or offline replay."""
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from print_head import BLOB, CELLS, VALID, check_lights, require, sensitivity
from print_study import ROOT, SHA, FILTERS, FILM, catalog

sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/raw01_monitor"))
from quality_watch import QualityWatch
from resource_watch import owns_gate
from cpu_sensor import sensor
sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/raw01d_probe"))
from memory_guard import with_memory

Monitor = with_memory(QualityWatch)

PADS = [(v, v, v) for v in (.005, .02, .06, .184, .4, .75, 1.)] + [
    (.09, .05, .035), (.36, .21, .15), (.8, .54, .39)]
SCENE = b"".join(struct.pack("<3f", *rgb)*64 for rgb in PADS)
ARMS = "FDXE"
BATCH = "FDEXFFXEDF" + ARMS
NODES = ["spk_print_expose_develop", "spk_spectral_epilogue",
         "spk_xyz_to_rgb_cam16", "spk_cctf_encode_matrix"]
BIND = "film_chd film_base ixs ep x inverse y scan_chd scan_base scan_ixs scan_ep".split()
STAGES = "negative cmy xyz linear encoded rgba".split()
ASSETS = {**SHA, "spektrafilm_constants.bin": BLOB}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def take(path, fmt):
    data = path.read_bytes()
    a = [x[0] for x in struct.iter_unpack("<"+fmt, data)]
    require(a and all(map(math.isfinite, a)), path.name)
    return a


def put(path, data):
    with path.open("x", encoding="ascii") as f:
        json.dump(data, f, allow_nan=False, separators=(",", ":"))
        f.write("\n")


def identity(build):
    catalog()
    res = build / "engine/resources"
    for name, pin in ASSETS.items():
        require(digest((res/name).read_bytes()) == pin, name)
    shaders = sorted((res/"vulkan").glob("*.spv"))
    require(shaders, "no shaders")
    return dict(exe=digest((build/"r46.exe").read_bytes()),
                shaders=digest("".join(f"{p.name}:{digest(p.read_bytes())}" for p in shaders).encode()),
                scene=digest(SCENE))


def prepare(build, out, key, mode):
    out.mkdir()
    (out/"scene").write_bytes(SCENE)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPK_", "SPEKTRAFILM_"))}
    env.update(SPK_V2_REFERENCE_OPTICAL="1", SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off")
    return dict(args=[build/"r46.exe", build/"engine/resources", *CELLS[key], mode],
                cwd=out, env=env, stdin=subprocess.DEVNULL)


def binding(folder):
    return {k: digest((folder/k).read_bytes()) for k in BIND}


def refs(build, root):
    root.mkdir()
    data = {"build": identity(build), "refs": {}}
    rows = data["refs"]
    db = json.loads((build/"engine/resources"/FILTERS).read_bytes())
    for key in ARMS:
        d = root/key
        paper, head = CELLS[key]
        row = json.loads(subprocess.check_output(**prepare(build, d, key, "ref"), timeout=30))
        require(row == dict(paper=paper, cc=db[head]["TH-KG3"][FILM]), "material or CC")
        row["light"] = take(d/"light", "d")
        require(len(row["light"]) == 81 and max(row["light"]) > 0, "light")
        for name in BIND:
            take(d/name, "f")
        ixs = take(d/"ixs", "f")
        response = sensitivity(paper)
        require(len(ixs) == 243, "ixs")
        for i, x in enumerate(ixs):
            target = row["light"][i//3] * response[i] if i//3 in VALID else 0
            require(math.isclose(x, target, rel_tol=1e-7), "spectral product")
        row.update(bind=binding(d), ep=take(d/"ep", "f"))
        rows[key] = row
    check_lights(rows["F"], rows["E"])
    require(rows["F"]["light"] == rows["D"]["light"] and
            rows["X"]["light"] == rows["E"]["light"], "same filters")
    for k in ("y", "scan_chd"):
        seq = [rows[c]["bind"][k] for c in ARMS]
        require(seq[0] == seq[2] != seq[1] == seq[3], k)
    require(len({r["bind"]["ixs"] for r in rows.values()}) == 4, "spectral collision")
    put(root/"ref.json", data)
    return data

def plane(path, fmt, channels):
    data = path.read_bytes()
    size = struct.calcsize("<"+fmt)*channels
    require(len(data) == size*640, "plane size")
    pads = []
    for i in range(10):
        row = data[i*64*size:(i+1)*64*size]
        require(row == row[:size]*64, "spatial drift")
        p = list(struct.unpack("<"+fmt*channels, row[:size]))
        require(all(map(math.isfinite, p)), "non-finite")
        if channels == 4:
            require(p.pop() == 65535, "alpha")
        pads.append(p)
    return pads


def extract(folder, watch):
    frame = json.loads((folder/"record").read_bytes())
    require((folder/"scene").read_bytes() == SCENE, "input changed")
    if watch:
        require((folder/"cmy").read_bytes() == (folder/"scan_input").read_bytes(), "scan input")
        frame["bind"] = binding(folder)
    for k in STAGES if watch else ("encoded", "rgba"):
        frame[k] = plane(folder/k, "H", 4) if k == "rgba" else plane(folder/k, "f", 3)
    return frame


def exact(a, b):
    return struct.pack("<30f", *(x for v in a for x in v)) == struct.pack(
        "<30f", *(x for v in b for x in v))


def verify(data, *, complete=True):
    rows = data["frames"]
    require(0 < len(rows) <= len(BATCH) and (not complete or len(rows) == len(BATCH)), "count")
    refs = data["refs"]
    for i, r in enumerate(rows):
        arm = BATCH[i]
        ref = refs[arm]
        watch = i < 10
        require(r["paper"] == ref["paper"] and r["cc"] == ref["cc"], "paper or filter")
        require(r["nodes"] == (NODES if watch else []), "dispatch")
        require(r["gpu"] == rows[0]["gpu"] and r["api"] == rows[0]["api"], "device")
        if watch:
            require(r["bind"] == ref["bind"], "argument binding")
        for k in STAGES if watch else ("encoded", "rgba"):
            p = r[k]
            require(len(p) == 10 and all(len(v) == 3 and all(
                type(x) in (float, int) and math.isfinite(x) for x in v) for v in p), "plane")
            if k == "rgba":
                require(all(type(x) is int and 0 <= x <= 65535 for v in p for x in v), "code")
            require(exact(p, rows[BATCH.index(arm)][k]), "repeat or observer drift")
        if watch:
            require(exact(r["negative"], rows[0]["negative"]), "negative drift")
    return {c: rows[BATCH.index(c)] for c in ARMS if c in BATCH[:len(rows)]}


def available():
    import ctypes
    state = (ctypes.c_ulonglong * 8)()
    ctypes.cast(state, ctypes.POINTER(ctypes.c_ulong))[0] = 64
    require(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)) and
            state[2] >= 4 * (1 << 30), "system memory")
    task = subprocess.check_output(["tasklist", "/FO", "CSV", "/NH"], timeout=5).lower()
    return not any(b'"'+name in task for name in (
        b"clearroll", b"spektralab", b"r46.exe", b"cc1plus.exe", b"ninja.exe"))


def measure(build, root, ctl, gate):
    require(owns_gate(gate) and available(), "exclusive slot")
    started = time.monotonic()
    root.mkdir()
    data = json.loads((ctl/"ref.json").read_bytes())
    require(identity(build) == data["build"], "build")
    data["frames"] = []
    for i, key in enumerate(BATCH):
        mode = "watch" if i < 10 else "plain"
        d = root/f"{i:02d}-{key}"
        command = prepare(build, d, key, mode)
        require(time.monotonic()-started < 540 and owns_gate(gate), "budget/lock")
        clear = available()
        with sensor() as read, Monitor(d/"monitor", "host", read=read) as watch:
            watch.admit(1024, exclusive=True, clear=clear)
            with (d/"record").open("xb") as f, subprocess.Popen(**command, stdout=f) as child:
                try:
                    watch.follow(child, lambda: "preview", 30)
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=5)
                empty = lambda: child.poll() is not None
                watch.drain(empty)
                watch.finish(empty)
        data["frames"].append(extract(d, i < 10))
        verify(data, complete=False)
    require(time.monotonic()-started < 600 and owns_gate(gate) and
            identity(build) == data["build"], "budget or build changed")
    verify(data)
    put(root/"capture.json", data)

def verdict(a, b):
    if min(a, b) > 257:
        return "filter"
    if max(a, b) < -257:
        return "paper"
    if min(a, b) < -257 and max(a, b) > 257:
        return "reverse"
    return "weak"


def differences(planes):
    def sub(u, v):
        return [a-b for a, b in zip(u, v, strict=True)]

    f, d, x, e = planes
    a, b, c, t = sub(d, f), sub(e, d), sub(x, f), sub(e, x)
    total = sub(e, f)
    for u, v in ((a, b), (c, t)):
        require(all(abs(i+j-k) < 1e-12 for i, j, k in zip(u, v, total, strict=True)), "closure")
    return [a, b, c, t, total, sub(b, c)]


def result(data):
    cells = verify(data)
    for i in range(len(PADS)):
        raw = {k: [cells[c][k][i] for c in ARMS] for k in STAGES[1:]}
        delta = {k: differences(planes) for k, planes in raw.items()}
        a, b, c, t = [max(map(abs, v)) for v in delta["rgba"][:4]]
        g = b-a, c-t
        first = [next((k for k in delta if any(delta[k][j])), "equal") for j in range(5)]
        clipped = [arm for arm, v in zip(ARMS, raw["rgba"]) if min(v) == 0 or max(v) == 65535]
        print(json.dumps(dict(patch=i, delta=delta, first=first, clipped=clipped,
                              gaps=g, verdict=verdict(*g)), separators=(",", ":")))


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    paths = [Path(arg).resolve() for arg in args]
    if action == "refs":
        refs(*paths)
    elif action == "measure":
        measure(*paths)
    elif action == "replay":
        result(json.loads(paths[0].read_bytes()))
    else:
        raise SystemExit("refs BUILD NEW | measure BUILD NEW REFS GATE | replay CAPTURE")
