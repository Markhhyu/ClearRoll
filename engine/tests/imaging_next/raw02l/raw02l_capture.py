"""RAW-02L. Validate a fixed sampler replay. No decoding or writing to the original resources."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "raw02k"))
import raw02k_gpu as device
from raw02k_table import require, digest, scope
from raw02k_verify import DIGEST, published

ID = device.ID
N = device.h.COUNT
TRACE = ID["trace"]["name"]
SPV = TRACE+".spv"
# In each process the primary and scanner use the unmodified, signed K-stage SPIR-V.
ARMS = ("H_control", "H_legacy", "H_trace", "K_control", "K_legacy", "K_trace", "R_trace")
REGS = ("a", "v", "positive", "raw", "q")


def diagnostic(text):
    """Modify the final axis of the independent observation kernel only."""
    before = """        output_data.value[3u * i + ch] = (c00 * vv0 + c01 * vv1) * w0
                                       + (c10 * vv0 + c11 * vv1) * w1;"""
    after = """        float low = c00 * vv0 + c01 * vv1;
        float high = c10 * vv0 + c11 * vv1;
        output_data.value[3u * i + ch] = fma(high - low, w1, low);"""
    require(text.count(before) == 1 and "output_data.value[15u*n + at]" in text,
            "expected H diagnostic source")
    return text.replace(before, after)


def build_probe(compiler, generated, original, destination):
    """Prove the input generates D0 before deriving D. Only creates a new external directory."""
    dest = destination.resolve()
    require(not dest.exists() and not dest.is_relative_to(HERE.parents[3]), "new external folder")
    src = generated / (TRACE+".comp")
    text = src.read_text(encoding="utf8")
    copy = diagnostic(text)
    dest.mkdir()
    shutil.copytree(original, dest / "vulkan")
    for key, source in (("old", text), ("new", copy)):
        file = dest / (key+".comp")
        file.write_text(source, encoding="utf8", newline="\n")
        out = dest / "historical.spv" if key == "old" else dest / "vulkan" / SPV
        subprocess.run([str(compiler), "-V", "--target-env", "vulkan1.2", "-DSPK_LUT_IMAGE=1",
                        "-o", str(out), str(file)], check=True, timeout=90)
        if key == "old":
            require(out.read_bytes() == (original/SPV).read_bytes() and
                    digest(out.read_bytes()) == ID["trace"]["sha256"], "historical build")
    pin = digest(out.read_bytes())
    require(pin != ID["trace"]["sha256"], "unchanged diagnostic")
    audit_shader_dir(original, dest / "vulkan", pin)
    print("D0", ID["trace"]["sha256"], "D", pin)


def audit_shader_dir(original, probe, expected):
    def inventory(path):
        return {p.relative_to(path): digest(p.read_bytes()) for p in path.rglob("*") if p.is_file()}

    a, b = inventory(original), inventory(probe)
    require(a.keys() == b.keys() and {key for key in a if a[key] != b[key]} == {Path(SPV)} and
            b[Path(SPV)] == expected, "shader isolation")
    for key in ("trace", "sampler", "scanner"):
        require(a[Path(ID[key]["name"]+".spv")] == ID[key]["sha256"], "original shader pin")


def pair():
    e, _, payload, _ = published()
    return e["constants"], {"H": e["old"], "K": scope.d.volume(payload)}


def pack(grid):
    """Pack the original observations in order, explicitly excluding trailing padding from counts."""
    require(0 < len(grid) <= N and grid.shape == (len(grid), 3) and
            grid.dtype == np.dtype("<f4") and np.isfinite(grid).all(), "grid")
    result = np.repeat(grid[:1], N, axis=0)
    result[:len(grid)] = grid
    return result


def inputs(negative, k, volume):
    data = {("base_di" if key == "base" else key): value.tobytes() for key, value in k.items()}
    require({key: digest(v) for key, v in data.items()} == ID["constants"], "constant pin")
    data.update(lut=volume.tobytes(), negative=pack(negative).tobytes())
    return data


def prepare(root, grid):
    constants, tables = pair()
    for name, vol in tables.items():
        folder = root / name
        folder.mkdir()
        for key, value in inputs(grid, constants, vol).items():
            (folder / key).write_bytes(value)


def same(a, b):
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


def grid_from(folder, name, count):
    require(0 < count <= N, "count")
    return device.h.array(folder/name, N*3).reshape(N, 3)[:count].copy()


def check_arm(folder, source, name, actual, target, pin):
    """Read a newly captured arm, excluding padding only after checking output size."""
    arm, mode = name.split("_")
    path = folder / name / "values"
    count = len(actual["negative"])
    for key, value in source.items():
        require((target/key).read_bytes() == value, "changed input "+key)
    for key, ref in (("upload", "lut"), ("arg_ep", "ep"), ("arg_lo", "lo"), ("arg_inv", "inv_span")):
        require((path/key).read_bytes() == source[ref], "changed argument "+key)
    for file, expected in (("scan_meta", [N, 81, 1]), ("h_meta", [N, 81, 561, 65])):
        require((path/file).read_bytes() == np.array(expected, "<u4").tobytes(), "dispatch size")
    proof = {}
    for key, label in (("variant", "sampler"), ("scan_variant", "scanner"), ("trace_variant", "trace")):
        if label == "trace" and mode == "control":
            require(not any((path/p).exists() for p in (key, "registers", "device", "trace_paper", SPV)),
                    "unexpected diagnostic")
            continue
        spec = ID[label]
        variant = (path / key).read_text(encoding="ascii")
        expected = pin if label == "trace" and mode == "trace" else spec["sha256"]
        require(variant == spec["name"] and digest((path/(variant+".spv")).read_bytes()) == expected,
                "dispatched shader "+label)
        proof[label] = expected
    header = scope.d.SOURCE.read_bytes()[:28]
    require(digest(header+source["lut"]) == (DIGEST if arm == "K" else ID["file_sha256"]),
            "wrong LUT")
    rgba = np.zeros((65**3, 4), "<f4")
    rgba[:, :3] = np.frombuffer(source["lut"], "<f4").reshape(-1, 3)
    require((path/"rgba").read_bytes() == rgba.tobytes(), "staging bytes")
    data = dict(negative=actual["negative"])
    for key in ("paper", "xyz"):
        data[key] = grid_from(path, key, count)
        require(same(data[key], actual[key]), "primary vs original "+key)
    if mode != "control":
        require((path/"device").read_bytes() == rgba.tobytes(), "binding 9")
        data["trace_paper"] = grid_from(path, "trace_paper", count)
        values = device.h.array(path/"registers", 5*N*3).reshape(5, N, 3)
        data.update({k: v[:count].copy() for k, v in zip(REGS, values, strict=True)})
        if mode == "trace":
            require(same(data["trace_paper"], data["paper"]), "diagnostic perturbed the result")
    return data, proof


def crosscheck(arms):
    """Controls, restoration, original H trace, calibrated trace, H/K upstream."""
    require(set(arms) == set(ARMS), "arm inventory")
    for key in "HK":
        ctrl, legacy, obs = [arms[key+"_"+kind] for kind in ("control", "legacy", "trace")]
        for stage in ("negative", "paper", "xyz"):
            require(same(ctrl[stage], legacy[stage]) and same(ctrl[stage], obs[stage]), "control "+stage)
        for stage in REGS:
            require(same(legacy[stage], obs[stage]), "diagnostic drift "+stage)
        require(same(obs["trace_paper"], ctrl["paper"]), "trace paper")
    for stage in ("negative", *REGS):
        require(same(arms["H_trace"][stage], arms["K_trace"][stage]), "upstream "+stage)
    for stage in ("negative", *REGS, "trace_paper", "paper", "xyz"):
        require(same(arms["H_trace"][stage], arms["R_trace"][stage]), "restoration "+stage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("glslang", "generated", "original", "destination"):
        parser.add_argument(arg, type=Path)
    opts = parser.parse_args()
    build_probe(opts.glslang, opts.generated, opts.original, opts.destination)
