"""R-46P: native route, equivalent optical contrast and exact output controls."""
import ctypes
from functools import cache
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

import study as s
from print_study import LEFT, RIGHT, LUT

require = s.require
ARMS = "AFEH"
WATCH = "AFEHAAHEFA"
BATCH = WATCH + ARMS
VIEW = "cam m2x m2r cmax constants xyz_matrix matrix".split()
HUE = "layers gamut map".split()
PLANES = "negative cmy xyz view_input linear encoded rgba".split()
OUTPUT = PLANES[-2:]
TABLE = ("spk_minilab", "spk_minilab_image")
BASE = {"A": "F", "F": "F", "E": "E", "H": "E"}


def bindings(d, keys):
    return {k: s.digest((d/k).read_bytes()) for k in keys}


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


@cache
def table():
    """Independent FP16 expansion of the pinned table, including its axes."""
    raw = (s.ROOT/"engine/resources"/LUT).read_bytes()
    require(s.digest(raw) == s.ASSETS[LUT] and len(raw) == 28+65**3*6, "table bytes")
    side, *axis = struct.unpack_from("<I6f", raw)
    require(side == 65, "table side")
    step = [f32(1/f32(y-x)) for x, y in zip(axis[:3], axis[3:])]
    data = b"".join(struct.pack("<3f", *p) for p in struct.iter_unpack("<3e", raw[28:]))
    return dict(table=s.digest(data), lo=axis[:3], inv_span=step, rest=[1, 1, 1, 0, 0, 0])


def nodes(arm, kernel=TABLE[0]):
    optical, scan, *view = s.NODES
    return [kernel if arm == "A" else optical, scan] + (
        ["spk_negative_hue"] if arm == "H" else []) + view


def extract(d, arm, observed):
    r = json.loads((d/"record").read_bytes())
    require((d/"scene").read_bytes() == s.SCENE, "source")
    for k in PLANES if observed else OUTPUT:
        r[k] = s.plane(d/k, "H", 4) if k == "rgba" else s.plane(d/k, "f", 3)
    if not observed:
        return r

    def same(a, b):
        require((d/a).read_bytes() == (d/b).read_bytes(), a+" to "+b)

    same("cmy", "scan_input")
    same("hue_output" if arm == "H" else "xyz", "view_input")
    keys = s.BIND[-4:] if arm == "A" else s.BIND
    r["bind"] = bindings(d, keys)
    r["view"] = bindings(d, VIEW)
    extra = []
    if arm in "AF":
        r.update(bindings(d, ["table"]))
        if arm == "A":
            for k in ("lo", "inv_span", "rest"):
                r[k] = s.take(d/k, "f")
    else:
        extra = HUE + (["hue_params"] if arm == "H" else [])
        r["hue"] = bindings(d, extra)
        if arm == "H":
            same("negative", "hue_negative")
            same("xyz", "hue_input")
    for k in VIEW[1:] + extra:
        s.take(d/k, "f")
    return r


def verify(data, complete=True):
    rows = data["frames"]
    require(0 < len(rows) <= len(BATCH) and (not complete or len(rows) == len(BATCH)), "count")
    pinned = json.loads((s.HERE/"capture.json").read_bytes())["refs"]
    require(data["refs"] == {k: pinned[k] for k in "FE"}, "CPU controls")
    require(data["build"]["scene"] == s.digest(s.SCENE), "scene identity")
    groups = {}
    for i, r in enumerate(rows):
        arm = BATCH[i]
        observed = i < len(WATCH)
        ref = data["refs"][BASE[arm]]
        require(r["paper"] == ref["paper"] and r["cc"] == ref["cc"], "stock/filter")
        require(r["gpu"] == rows[0]["gpu"] and r["api"] == rows[0]["api"], "device")
        require(r["binary"] == ("route" if observed or arm in "FE" else "r46"), "binary")
        expected = "table" if arm in "AF" else "hue"
        require(r.get("ready") == (expected if r["binary"] == "route" else None), "initialization")
        if observed:
            require(any(r["nodes"] == nodes(arm, name) for name in TABLE), "node order")
            keys = s.BIND[-4:] if arm == "A" else s.BIND
            require(r["bind"] == {k: ref["bind"][k] for k in keys}, "print/scan binding")
            require(set(r["view"]) == set(VIEW) and r["view"] == rows[0]["view"], "output binding")
            if arm in "AF":
                for k, v in table().items():
                    if arm == "A" or k == "table":
                        require(r.get(k) == v, "LUT "+k)
            else:
                require(set(r["hue"]) == set(HUE + (["hue_params"] if arm == "H" else [])),
                        "hue resources")
                if arm == "H":
                    require(all(r["hue"][k] == groups["E"]["hue"][k] for k in HUE), "hue setup")
                    for k in ("cmy", "xyz"):
                        require(s.exact(r[k], groups["E"][k]), "pre-hue drift")
            require(s.exact(r["negative"], rows[0]["negative"]), "negative drift")
            if arm != "H":
                require(s.exact(r["xyz"], r["view_input"]), "unexpected post-scan change")
        else:
            require(not r["nodes"], "observer still on")
        original = groups.setdefault(arm, r)
        for k in PLANES if observed else OUTPUT:
            p = r[k]
            require(len(p) == 10 and all(len(v) == 3 and all(
                type(x) in (float, int) and math.isfinite(x) for x in v) for v in p), k)
            if k == "rgba":
                require(all(type(x) is int and 0 <= x <= 65535 for v in p for x in v), "RGB16")
            require(s.exact(p, original[k]), "observer or repeat drift")
        if observed:
            require(r == original, "discontinuous repeat")
    return groups


def contrast(a, f, e, h):
    t, u, o, n = a-f, h-e, e-f, h-a
    p = n-o
    require(n == o+u-t, "closure")
    clip = min(a, f, e, h) == 0 or max(a, f, e, h) == 65535
    cancel = min(abs(t), abs(u)) if t*u > 0 else 0
    return dict(T=t, U=u, O=o, N=n, P=p, clip=clip, cancel=cancel,
                masked=cancel > 257 and abs(p) <= 257,
                reject=not clip and abs(p) > 257)


def report(data):
    cells = verify(data)
    for i in range(10):
        def first(a, b):
            return next((k for k in PLANES if cells[a][k][i] != cells[b][k][i]), "equal")
        yield dict(patch=i, table_first=first("A", "F"), hue_first=first("H", "E"),
                   rgb=[contrast(*(cells[k]["rgba"][i][j] for k in ARMS)) for j in range(3)])


def identity(build):
    return dict(s.identity(build), route=s.digest((build/"route.exe").read_bytes()),
                switch=s.digest((build/"r46_switch.cpp").read_bytes()))


def owned(record):
    """Require the live launcher receipt and both busy Windows mutexes."""
    gate = json.loads(record.read_text(encoding="ascii"))
    require(os.name == "nt" and gate["pid"] == os.getppid() and gate["kind"] == "measure"
            and gate["run"] and gate["run"] == os.environ.get("CLEARROLL_STUDY_RUN"), "gate")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    for name in (r"Local\ClearRollImagingStudy", r"Local\ClearRollR46Print"):
        lock = kernel.OpenMutexW(0x100001, 0, name)
        require(lock, "missing lock")
        handle = ctypes.c_void_p(lock)
        try:
            status = kernel.WaitForSingleObject(handle, 0)
            if status in (0, 128):
                kernel.ReleaseMutex(handle)
            require(status == 258, "unheld lock")
        finally:
            kernel.CloseHandle(handle)


def prepare(build, d, arm, observed):
    cmd = s.prepare(build, d, BASE[arm], "watch" if observed else "plain")
    env = cmd["env"]
    del env["SPK_V2_REFERENCE_OPTICAL"]
    env.pop("R46_ARM", None)
    if observed or arm in "FE":
        cmd["args"][0] = build/"route.exe"
        env["R46_ARM"] = arm
    require(not any(k.startswith("SPK_") for k in env), "inherited override")
    return cmd


def measure(build, root, refs, record):
    owned(record)
    start = time.monotonic()
    control = json.loads((refs/"ref.json").read_bytes())
    ident = identity(build)
    require(s.identity(build) == control["build"], "build changed")
    data = dict(build=ident, refs={k: control["refs"][k] for k in "FE"}, frames=[])
    table()
    root.mkdir()
    for i, arm in enumerate(BATCH):
        owned(record)
        require(time.monotonic()-start < 135, "reserve last process and drain")
        observed = i < len(WATCH)
        d = root/f"{i:02d}-{arm}"
        command = prepare(build, d, arm, observed)
        clear = s.available() and b'"route.exe"' not in subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"], timeout=5).lower()
        with s.sensor() as read, s.Monitor(d/"monitor", "host", read=read) as watch:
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
        row = extract(d, arm, observed)
        row["binary"] = command["args"][0].stem
        data["frames"].append(row)
        verify(data, complete=False)
    owned(record)
    require(identity(build) == ident and time.monotonic()-start < 180, "batch")
    verify(data)
    s.put(root/"capture.json", data)


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    files = [Path(arg).resolve() for arg in args]
    if action == "measure":
        measure(*files)
    elif action == "replay":
        for row in report(json.loads(files[0].read_bytes())):
            print(json.dumps(row, separators=(",", ":")))
    else:
        raise SystemExit("measure BUILD NEW REFS GATE | replay CAPTURE")
