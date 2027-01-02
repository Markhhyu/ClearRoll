"""R-47. Admission, direct cold-process capture and byte identity checks."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
from pattern import BLACK, WHITE, H, W, chart

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TEST = ROOT/"engine/tests/imaging_next"
sys.path[:0] = [str(TEST/"raw01_monitor"), str(TEST/"raw01d_probe"),
                str(HERE.parent), str(HERE.parent/"r46")]
from print_study import SHA, catalog
from print_head import BLOB, require
from guard import clear_of_known_jobs
from memory_guard import with_memory
from quality_watch import QualityWatch
from resource_watch import owns_gate
from cpu_sensor import sensor

Monitor = with_memory(QualityWatch)
ARMS = ("N0", "N20", "P0", "P20")
ORDER = ("N0","N20","P20","P0","N0", "N0","P0","P20","N20","N0") + ARMS
BAYER = ["spk_bayer_highlights"] + ["spk_bayer_rcd_"+k for k in
                                    ("direction", "green", "opposite", "finish")]
PRINT = ["spk_print_expose_develop", "spk_spectral_epilogue", "spk_negative_hue"]
VIEW = ["spk_view_grade_linear", "spk_matmul3", "spk_cam16ucs_compress", "spk_view_pack"]
RAW = ["recovered", "scene"]
FILM = ["negative","paper","xyz","hue"]
OUT = ["base","grade","matrix","target","rgba"]
CFA = 0x02010100
E = json.loads((HERE.parent/"r46/capture.json").read_bytes())["refs"]["E"]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity(build, source=chart):
    catalog()
    root = build/"engine/resources"
    for key, pin in {**SHA, "spektrafilm_constants.bin": BLOB}.items():
        require(sha((root/key).read_bytes()) == pin, key)
    files = sorted((root/"vulkan").glob("*.spv"))
    require(files, "shader manifest")
    return dict(exe=sha((build/"r47.exe").read_bytes()),
                shaders=sha("".join(f"{p.name}:{sha(p.read_bytes())}" for p in files).encode()),
                input=sha(source()[1].tobytes()))


def plane(d, name):
    shape = (H,W) if name == "recovered" else (H,W,4 if name == "rgba" else 3)
    a = np.fromfile(d/name, "<u2" if name == "rgba" else "<f4").reshape(shape)
    require(np.isfinite(a).all(), name)
    if name == "rgba":
        require((a[:,:,3] == 65535).all(), "alpha")
        return a[:,:,:3]
    return a


def inspect(d, i, source=chart):
    rec = json.loads((d/"record").read_bytes())
    arm, watch = ORDER[i], i < 10
    require(rec["film"] == "kodak_vision3_50d" and rec["paper"] == E["paper"] and
            [0,rec["m"],rec["y"]] == E["cc"], "stock")
    require((d/"input").read_bytes() == source()[1].tobytes(), "chart")
    keys = ["rgba"]
    if watch:
        film = arm.startswith("P")
        def words(name):
            return np.fromfile(d/name, "<u4").tolist()
        require((d/"bound").read_bytes() == (d/"input").read_bytes(), "Bayer binding")
        require(words("mosaic_meta") == [W,H,CFA,0,0,H] and
                words("finish_meta") == [W,H,W,0,CFA,0,0,0,H,1], "RCD coverage")
        expected = [BLACK]*4 + [1/(WHITE-BLACK)]*4 + [1,0,0,0,1,0,0,0,1,1] + [WHITE]*4
        require((d/"parameters").read_bytes() == np.array(expected,"<f4").tobytes(), "matrix")
        require((d/"rcd_input").read_bytes() == (d/"recovered").read_bytes(), "RCD input")
        u = np.fromfile(d/"uniform","<f4")
        require(len(u) >= 58 and u[0] == 1 and np.isfinite(u).all(), "grade")
        rec["shadow"] = float(u[9])
        u[9] = 0
        rec["other"] = sha(u.tobytes())
        require(words("pack") == [W*H,0,16,4,0], "sRGB16")
        if film:
            for name in ("ixs","ep"):
                require(sha((d/name).read_bytes()) == E["bind"][name], name)
        keys = RAW + (FILM if film else []) + OUT
        require((d/"target").read_bytes() == (d/"compressed").read_bytes(), "output path")
    for key in keys:
        plane(d, key)
    rec["hashes"] = {k: sha((d/k).read_bytes()) for k in keys}
    return rec


def verify(rows, complete=True):
    require(0 < len(rows) <= 14 and (not complete or len(rows) == 14), "count")
    for i, row in enumerate(rows):
        arm, watch = ORDER[i], i < 10
        film = arm[0] == "P"
        for k in ("device","api","film","paper","m","y"):
            require(row[k] == rows[0][k], k)
        keys = RAW + (FILM if film else []) + OUT if watch else ["rgba"]
        require(set(row["hashes"]) == set(keys), "planes")
        hashes = row["hashes"]
        require(hashes["rgba"] == rows[ORDER.index(arm)]["hashes"]["rgba"], "output")
        if not watch:
            require(not row["nodes"], "unobserved")
            continue
        require(row["shadow"] == float(np.float32(.2 if arm.endswith("20") else 0)) and
                row["other"] == rows[0]["other"], "shadow binding")
        nodes = row["nodes"]
        require(nodes[:5] == BAYER and nodes[-4:] == VIEW, "Bayer or delivery")
        if film:
            require([k for k in nodes if k in PRINT] == PRINT and
                    not any("minilab" in k or "glare" in k or "grain" in k for k in nodes),
                    "print path")
        else:
            require(nodes == BAYER + VIEW and hashes["scene"] == hashes["base"], "bypass")
        for k in keys:
            j = i
            if k in RAW:
                j = 0
            elif k in FILM or k == "base":
                j = ORDER.index("P20" if film else "N0")
            require(hashes[k] == rows[j]["hashes"][k], "upstream " + k)
        require(row == rows[ORDER.index(arm)], "repeat")
        if arm == "N20" or arm == "P0":
            require(hashes["grade"] != rows[2 if film else 0]["hashes"]["grade"], "no effect")


def folder(root, i):
    return root/f"{i:02d}-{ORDER[i]}"


def measure(build, root, gate, *, shadow=False, separate=False):
    require(not (shadow and separate), "ambiguous chart")
    source, active = chart, owns_gate
    if shadow or separate:
        if separate:
            from base_chart import chart as source
        else:
            from shadow_chart import chart as source
        from paths import owned  # R-46P's independent launcher receipt and both mutexes

        def active(path):
            owned(path)
            return True

    require(active(gate) and clear_of_known_jobs(), "ownership")
    root.mkdir()
    start = time.monotonic()
    build_id = identity(build, source)
    rows = []
    env = {k:v for k,v in os.environ.items() if not k.startswith(("SPK_", "SPEKTRAFILM_"))}
    env["SPEKTRAFILM_VULKAN_PIPELINE_CACHE"] = "off"
    for i, arm in enumerate(ORDER):
        require(time.monotonic()-start < 130 and active(gate), "budget")
        d = folder(root,i)
        d.mkdir()
        (d/"input").write_bytes(source()[1].tobytes())
        cmd = [build/"r47.exe",build/"engine/resources",arm,"watch" if i < 10 else "plain"]
        clear = clear_of_known_jobs()
        with sensor() as read, Monitor(d/"monitor", "host", read=read) as mon:
            mon.admit(1024, exclusive=active(gate), clear=clear)
            with (d/"record").open("xb") as f, subprocess.Popen(
                    cmd, cwd=d, env=env, stdout=f, stdin=subprocess.DEVNULL) as child:
                try:
                    mon.follow(child, lambda: "export", 30)
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=5)
                empty = lambda: child.poll() is not None and active(gate)
                mon.drain(empty)
                mon.finish(empty)
        rows.append(inspect(d,i,source))
        verify(rows, complete=False)
    verify(rows)
    require(identity(build, source) == build_id and active(gate) and time.monotonic()-start < 180,
            "identity or duration")
    (root/"capture.json").write_text(json.dumps(dict(build=build_id,frames=rows),
                                               allow_nan=False), encoding="ascii")


if __name__ == "__main__":
    measure(*(Path(a).resolve() for a in sys.argv[1:]))
