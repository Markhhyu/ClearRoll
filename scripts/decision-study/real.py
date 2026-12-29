"""V863. Only pass private *copies*. No full-resolution images or logs in the repository."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

import numpy as np
from PIL import Image
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine/tests"))
from host_smoke import Host

LOOK = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2383", auto_exposure=False,
            exposure_compensation_ev=0., exposure_baseline_ev=0., preview_long_edge=2400,
            grain_active=False, halation_active=False, glare_active=False)
DECODE = dict(raw_mode="headroom", half_size=False, white_balance={"mode": "as_shot"})


def check(ok, why):
    if not ok:
        raise ValueError(why)


def create_private(folder, *protected):
    """All CLI paths have already been resolved. Never reuse a previous run."""
    check(not any(folder.is_relative_to(p) for p in protected), "protected directory")
    check(not any((p / ".git").exists() for p in folder.parents), "output in repository")
    folder.mkdir(parents=True, exist_ok=False)


def isolated(folder):
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("CLEARROLL_", "SPK_", "SPEKTRALAB_", "SPEKTRAFILM_", "WEBVIEW2_"))}
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "WEBVIEW2_USER_DATA_FOLDER",
                "CLEARROLL_TEST_DATA_DIR", "XDG_DATA_HOME"):
        p = folder / key
        p.mkdir(parents=True)
        env[key] = str(p)
    return env


@contextlib.contextmanager
def host(exe, resources, folder, mode, workers):
    env = isolated(folder)
    env["SPEKTRALAB_RAW_THREADS"] = str(workers)
    if mode == "F":
        env["CLEARROLL_J641_RAW"] = "parallel"
    adapter = Host([str(exe), "--resources", str(resources)], env=env)
    guard = threading.Timer(120, adapter.p.kill)
    guard.start()
    try:
        hello = call(adapter, "hello")[0]
        check(hello["host_version"] == "0.1.0+v4.1.0" and
              hello["backend"]["render_core"] == "native-vulkan" and
              Path(hello["resources_dir"]).resolve() == resources, "backend")
        yield adapter
        if adapter.p.poll() is None:
            call(adapter, "shutdown")
            check(adapter.p.wait(timeout=10) == 0, "exit")
    finally:
        guard.cancel()
        if adapter.p.poll() is None:
            adapter.p.kill()
            adapter.p.wait(timeout=10)


def call(h, method, **params):
    m, data = h.call(method, params)
    check(m.get("ok"), method)
    return m.get("result"), data


def request(path, look):
    return dict(path=str(path), params=look, process_version=2, decode=DECODE)


def develop(h, path, paper, mode, dest=None, save=None):
    look = dict(LOOK, print_stock="kodak_" + paper)
    start = time.perf_counter()
    result, _ = call(h, "open", **request(path, look))
    check(result["kind"] == "raw" and result["full_resolution"] and
          result["process_version"] == 2 and not result["timings_ms"]["prefetch_hit"], "open type")
    sid = result["session"]
    actual = call(h, "get_params", session=sid)[0]["params"]
    check(all(actual[k] == v for k, v in look.items()), "recipe")
    shape = (result["width"], result["height"])
    hashes = []
    row = dict(mode=mode, source=list(shape), decode=round(result["timings_ms"]["decode"], 2))
    for tier in ("live", "full"):
        r, data = call(h, "render_view", session=sid, tier=tier, long_edge=1536,
                       format="rgba8", display="srgb")
        if tier == "live":
            row["live_ms"] = round((time.perf_counter() - start) * 1000, 1)
        im = r["image"]
        w, height = im["width"], im["height"]
        check(im["color_space"] == "sRGB" and len(data) == w * height * 4, "frame")
        hashes.append((w, height, hashlib.sha256(data).digest()))
        if dest and tier == "full":
            rgb = np.frombuffer(data, np.uint8).reshape(height, w, 4)[:, :, :3]
            pixels = Image.fromarray(rgb)
            pixels.save(dest, quality=96, subsampling=0)
            y = np.asarray(pixels.convert("L"))
            check(y.std() > 1, "flat")
            row["size"] = [w, height]
            row["luma_percentiles"] = [int(x) for x in np.percentile(y, [1, 50, 99])]
            row["channel_clip_pct"] = round(float((rgb == 255).any(axis=2).mean()*100), 3)
    if save:
        call(h, "export_frame", session=sid, path=str(save), params=look, process_version=2,
             decode=DECODE, format="tiff16", color_space="sRGB", long_edge=0, overwrite=False)
        with tifffile.TiffFile(save) as t:
            page = t.pages[0]
            pix = np.ascontiguousarray(page.asarray())
            check(pix.dtype == np.uint16 and pix.shape[:2] == shape[::-1], "tiff shape")
            icc = page.tags[34675].value
            check(icc[36:40] == b"acsp", "ICC")
            hashes.append((pix.shape, hashlib.sha256(pix).digest(), icc))
        save.unlink()
    call(h, "close", session=sid)
    return row, hashes


def route(h):
    return [(int(c), int(r), int(w)) for c, r, w in re.findall(
        r"J641 tile code=(\d+) rows=(\d+) workers=(\d+)", "\n".join(h.stderr))]


def tile_fault(copy, out):
    # Truncate the last coded block internally. Keep its directory and file size.
    data = bytearray(copy.read_bytes())
    with tifffile.TiffFile(copy) as t:
        raw = t.pages[0].pages[0]
        check(len(raw.dataoffsets) == 140, "layout")
        p, n = raw.dataoffsets[-1], raw.databytecounts[-1]
    check(n > 4096 and data[p:p+2] == b"\xff\xd8" and p+n <= len(data), "tail")
    start = p + 3*n//4
    data[start:p+n] = (b"\xff\xd9"*n)[:p+n-start]
    with out.open("xb") as f:
        f.write(data)


def run(a):
    if a.mode == "trials":
        check(a.install and a.install.is_dir(), "installation")
        create_private(a.out, a.raw, a.install)
    else:
        check(a.study and a.resources and a.dng and a.study.is_file()
              and a.resources.is_dir() and a.dng.is_file(), "inputs")
        create_private(a.out, a.raw, a.study.parent, a.resources, a.dng.parent)
    rows = []
    def add(label, row):
        rows.append(dict(case=label, **row))
        (a.out/"summary.json").write_text(json.dumps(rows, indent=2))
        print(label, row, flush=True)
    if a.mode == "trials":
        with host(a.install/"clearroll-host.exe", a.install/"host/engine", a.out/"trial", "O", 8) as h:
            for k in "ABC":
                for paper in ("2383","2393"):
                    row, _ = develop(h, a.raw/(k+".arw"), paper, "O", a.out/(k.lower()+"-"+paper+".jpg"))
                    add(k+paper, row)
        return
    resources = a.resources
    bad = a.out/"bad.arw"
    tile_fault(a.raw/"E.arw", bad)
    try:
        for i, k in enumerate("DEFG"):
            path = a.raw/(k+".arw") if k != "G" else a.dng
            reference = None
            for mode, workers in ([("N",8),("F",8),("F",2)] if i%2==0 else
                                  [("F",2),("F",8),("N",8)]):
                label = k + mode + str(workers)
                with host(a.study, resources, a.out/label, mode, workers) as h:
                    row, result = develop(h, path, "2383", mode, save=a.out/(label+".tif"))
                marks = route(h)
                if reference is None:
                    reference = result
                row.update(workers=workers, marks=marks, matches=[x==y for x,y in zip(result,reference,strict=True)])
                add(label,row)
                check(all(row["matches"]), "different")
                if mode == "F" and k != "G":
                    check(marks == [(0,5120,workers)], "wrong path")
                else:
                    check(all(m[0] != 0 for m in marks), "unexpected route")
        for mode in ("N","F"):
            with host(a.study,resources,a.out/("bad"+mode),mode,8) as h:
                reply,_ = h.call("open",request(bad,LOOK))
                check(reply.get("ok") is False and reply.get("error"), "damage")
                _, again = develop(h,a.raw/"F.arw","2383",mode)
            add("bad"+mode, dict(rejected=True, marks=route(h), recovered=True))
            if mode == "N":
                original = again
            else:
                check(original == again, "post-error divergence")
    finally:
        bad.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("trials","decode"))
    for flag in ("out","install","raw","study","resources","dng"):
        parser.add_argument("--"+flag, type=lambda s:Path(s).resolve(), required=flag in ("out","raw"))
    try:
        run(parser.parse_args())
    except Exception as exc:
        tb = exc.__traceback__
        frames = []
        while tb:
            frames.append((tb.tb_frame.f_code.co_name, tb.tb_lineno))
            tb = tb.tb_next
        print("STOP",type(exc).__name__,frames[-6:])
        sys.exit(2)
