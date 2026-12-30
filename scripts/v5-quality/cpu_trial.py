"""One cold PV1 session, one synthetic Bayer source, two reads of three outputs."""
import argparse
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import numpy as np
import tifffile

from cell import (DECODE, SIZE, Stop, check, compare, digest, isolated, pixels,
                  recipe, stage, tiff)
from cpu_pulse import Meter, ORDER, Pulse, exposure
from cross_cell import load, save, signature
from guarded import HERE

sys.path.insert(0, str(HERE.parents[1] / "engine/tests"))
from wp3i_fixtures import write_dng


def fixture(path):
    """A ramp with fixed chromatic steps and short spatial edges. No camera inputs."""
    w, h = SIZE
    x = np.arange(w, dtype=np.uint32)[None, :]
    y = np.arange(h, dtype=np.uint32)[:, None]
    field = 128 + x * 49000 // (w - 1) + ((x // 7 + y // 5) % 2) * 3500
    rgb = np.empty((2 * h, 2 * w), dtype="<u2")
    rgb[0::2, 0::2] = field * ((y * 5 // h) + 2) // 5
    rgb[0::2, 1::2] = rgb[1::2, 0::2] = field
    rgb[1::2, 1::2] = field * (6 - (y * 5 // h)) // 5
    check(not path.exists(), "fixture_exists")
    write_dng(path, width=2*w, height=2*h, rggb16=rgb.tobytes())


def opened(call, source):
    wanted = recipe("2383")
    stage("open")
    r, _ = call("open", path=str(source), decode=DECODE, process_version=1, params=wanted)
    check(r["kind"] == "raw" and r["full_resolution"] is False and r["process_version"] == 1
          and (r["width"], r["height"]) == SIZE and r["timings_ms"]["prefetch_hit"] is False
          and r["metadata"]["orientation"] == 1, "open_mode")
    params = r["params"]
    for k, v in wanted.items():
        actual = params[k]
        if type(v) in (float, int):
            check(type(actual) in (float, int) and math.isclose(actual, v, abs_tol=1e-5, rel_tol=0),
                  "parameter")
        else:
            check(type(v) is type(actual) and v == actual, "parameter")
    return r["session"], params


def read_three(call, source, sid, params, temp, icc, gen):
    base = dict(session=sid, process_version=1, no_film=False, adjustments={}, geometry={},
                display="srgb", generation=gen, long_edge=0)
    export = dict(base, format="tiff16", color_space="sRGB", tiff_compression="none",
                  decode=DECODE, source_path=str(source))
    cache = []

    def request(method, **kwargs):
        r, data = call(method, **kwargs)
        check(type(r["generation"]) is int and r["generation"] == gen
              and type(r["print_cached"]) is bool and "source" not in r["timings_ms"]
              and call("get_params", session=sid)[0]["params"] == params, "request")
        cache.append(r["print_cached"])
        return r, data

    stage("preview")
    r, data = request("render_view", **base, tier="full", format="rgba16", export_intent=False)
    check(r["process_version"] == 1, "preview_version")
    view = pixels(r, data, False)
    r, data = request("render_proof", **export, proof_long_edge=max(SIZE))
    proof = pixels(r, data, True)
    stage("export")
    path = temp / "sample.tif"
    check(not path.exists(), "output_exists")
    r, _ = request("export_frame", **export, path=str(path), overwrite=False)
    with tifffile.TiffFile(path) as image:
        embedded = image.pages[0].tags[34675].value
    file = tiff(r, path, icc)
    check(compare(proof, file)["changed"] == 0, "proof_quantization")
    return cache, [np.ascontiguousarray(a) for a in (view, proof, file)], embedded


def run(lab, out, i, temp, host_type):
    session(lab, out, i, temp, host_type, ORDER[i])


def session(lab, out, i, temp, host_type, arm):
    folder = out / str(i)
    source, assets = lab / "synthetic.dng", lab / "resources"
    manifest = load(out / "manifest.json")
    icc = (assets / "io/sRGB.icc").read_bytes()
    check(icc[36:40] == b"acsp" and digest(source) == manifest["files"]["input"], "inputs")
    env = {k: v for k, v in isolated(temp).items()
           if not k.upper().startswith(("RAW01", "RAW02", "R05_", "ORCA_"))}
    pulse = Pulse() if arm == "C" else None
    record = dict(index=i, arm=arm, manifest=signature(manifest), frames=[])
    started = time.monotonic()
    host = host_type([str(lab / "bin/clearroll-host.exe"), "--resources", str(assets)], env=env)
    timer = threading.Timer(max(0, started + 88 - time.monotonic()), host.p.kill)
    timer.start()

    def call(method, **kwargs):
        if method == "render_view" and "request" not in record:
            with Meter() as meter:
                rid = host.send(method, kwargs)
                sent = time.monotonic()
                if pulse:
                    pulse.fire()
                header, data = host.wait(rid)
                received = time.monotonic()
                work = pulse.finish() if pulse else []
                time.sleep(.06)  # close the counter interval before the next request
            record.update(request=[sent, received], work=work, meter=meter.rows)
            if pulse:
                record["exposure"] = exposure(work, meter.rows, record["request"])
        else:
            header, data = host.call(method, kwargs)
        check(header["ok"] is True and bool(data) == (method in ("render_view", "render_proof")),
              "rpc_" + method)
        return header["result"], data

    try:
        hello, _ = call("hello")
        gpu = hello["backend"]
        check(gpu["available"] is True and gpu["api"] == "vulkan"
              and gpu["render_core"] == "native-vulkan" and gpu["math_mode"]
              and gpu["device_name"] == manifest["device"].split(",")[0]
              and Path(hello["resources_dir"]).resolve() == assets
              and {"render_view", "render_proof", "export_frame", "get_params"} <= set(hello["methods"]),
              "host")
        sid, params = opened(call, source)
        record.update(math=gpu["math_mode"], device=gpu["device_name"], params=signature(params),
                      pid=host.p.pid, started=started)
        check(call("get_params", session=sid)[0]["params"] == params, "readback")
        for seq in (1, 2):
            gen = 2*i + seq
            cache, arrays, profile = read_three(call, source, sid, params, temp, icc, gen)
            with (folder / f"{seq}.icc").open("xb") as stream:
                stream.write(profile)
            check(cache == [seq == 2, True, True], "print_cache")
            pins = []
            for name, image in zip(("view", "proof", "file"), arrays, strict=True):
                target = folder / f"{seq}-{name}.bin"
                with target.open("xb") as f:
                    f.write(memoryview(image).cast("B"))
                pins.append(digest(target))
                if i or seq == 2:
                    baseline = np.fromfile(out / "0" / f"1-{name}.bin", image.dtype)
                    check(np.array_equal(image.ravel(), baseline), "pixel_" + name)
            record["frames"].append(dict(generation=gen, cache=cache, pins=pins))
        stage("close")
        call("close", session=sid)
        call("shutdown")
        check(host.p.wait(timeout=8) == 0 and not host.early and not host.p.stdout.read(1), "shutdown")
        record["ended"] = time.monotonic()
        check(record["ended"] - started < 88, "host_time")
        stage("drain")
        check(sum("open " + sid + " " in line and "3514x2344 gpu-bayer unpack " in line
                  for line in host.stderr) == 1, "bayer")
        save(folder / "result.json", record)
    finally:
        timer.cancel()
        if host.p.poll() is None:
            host.p.kill()
            host.p.wait(timeout=8)
        timer.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    parser.add_argument("index", type=int, choices=range(len(ORDER)))
    args = parser.parse_args()
    lab = args.lab.resolve(strict=True)
    out = lab / "batch"
    check(os.getenv("ORCA_EXPERIMENT_ACTIVE") == load(out / "manifest.json")["run"]
          and os.getenv("RAW01_STAGE") == str(out / str(args.index) / "stage"), "worker")
    sys.path.insert(0, str(lab / "driver"))
    from host_smoke import Host

    with tempfile.TemporaryDirectory(dir=out / str(args.index)) as directory:
        run(lab, out, args.index, Path(directory), Host)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
