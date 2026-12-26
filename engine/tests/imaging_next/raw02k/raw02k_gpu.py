"""Local RAW-02K synthetic Vulkan batch. Requires signed-off offline evidence.

Run prepare once, measure in a separate measure gate, then check Windows health
in a test gate. All files are private to new experiment directories. No product
files are opened for writing and no production validator is bypassed.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

import numpy as np

import raw02k_verify as verified
from raw02k_table import HERE, require, scope, digest
import raw02h_evidence as h
import collect as baseline

sys.path.insert(0, str(HERE.parent/"raw03d"))
import raw03d_run as driver

ID = scope.d.IDENTITY
NAME = ID["name"]
PHASES = ("A", "K", "R")
ROLES = ("X", "U", "H")
UPSTREAM = ("negative", "minilab_input", "registers", "arg_lo", "arg_inv", "effective_config")


def fnv64(data):
    value = 14695981039346656037
    for b in data:
        value = ((value ^ b)*1099511628211) & 0xffffffffffffffff
    return f"{value:016x}"


def catalog(original, derived):
    """Only replace the one catalog pin in a standalone experiment copy."""
    old = ID["catalog_pin"].encode("ascii")
    require(original.count(old) == 1 and digest(derived) == verified.DIGEST, "catalog precondition")
    original_entry = json.loads(original)["pairs"][h.FILM+"|"+h.PAPER][h.SPACE]
    require(original_entry["hash"] == old.decode("ascii") and original_entry["file"] == NAME, "pair")
    return original.replace(old, fnv64(derived).encode("ascii"))


def config(root, phase, role):
    engine = root/phase/role/"engine"
    return dict(name=role, exe=str(engine/"host/clearroll-host.exe"),
                resources=str(engine/"resources"), binding=str(engine.parent/"binding.json"))


def trust(root):
    """Rebuild identity from checked-in H, original host pins and the fixed K delta."""
    e, _, data, _ = verified.published()
    raw = (scope.d.SOURCE.parent/"index.json").read_bytes()
    expected = {False: (raw, e["source"]), True: (catalog(raw, data), data)}
    bindings = {}
    for phase in PHASES:
        ref = root/phase/"reference"
        reference = expected[phase == "K"]
        require(tuple((ref/key).read_bytes() for key in ("index.json", NAME)) == reference, "reference")
        for role in ("X", "H"):
            cfg = config(root, phase, role)
            bind = driver.verify_binding(cfg)
            resources = Path(cfg["resources"])
            base = ID["builds"][role]
            require(bind["exe_sha256"] == base["exe_sha256"] and
                    bind["resources_files"] == base["resources_files"], "executable or manifest count")
            require(tuple((resources/"minilab"/key).read_bytes() for key in ("index.json", NAME))
                    == reference, "resource LUT mismatch")
            if phase != "K":
                require(bind["resources_manifest_sha256"] == base["resources_manifest_sha256"],
                        "original manifest")
            else:
                a = Path(config(root, "A", role)["resources"])
                changed = {p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file()
                           and driver.sha256_file(p) != driver.sha256_file(resources/p.relative_to(a))}
                require(changed == {"minilab/index.json", "minilab/"+NAME}, "unexpected resource drift")
            bindings[phase+role] = {k: bind[k] for k in base}
    return bindings


def prepare(origin, root):
    require(not root.is_relative_to(HERE.parents[3]) and not root.exists(), "new external directory")
    e, _, payload, _ = verified.published()
    index = (scope.d.SOURCE.parent/"index.json").read_bytes()
    changed = catalog(index, payload)
    require(fnv64(e["source"]) == ID["catalog_pin"], "H catalog pin")
    root.mkdir()
    gen = h.sibling("k_fixture", "raw02g/fixture.py")
    gen.write_cases(root/"fixtures")
    for phase in PHASES:
        ref = root/phase/"reference"
        ref.mkdir(parents=True)
        (ref/"index.json").write_bytes(changed if phase == "K" else index)
        (ref/NAME).write_bytes(payload if phase == "K" else e["source"])
        for role in ("X", "H"):
            source = origin/("build"+role)/"engine"
            cfg = config(root, phase, role)
            exe, resources = (Path(cfg[k]) for k in ("exe", "resources"))
            exe.parent.mkdir(parents=True)
            shutil.copyfile(source/"host"/exe.name, exe)
            shutil.copytree(source/"resources", resources)
            if phase == "K":
                for name in ("index.json", NAME):
                    shutil.copyfile(ref/name, resources/"minilab"/name)
            binding = driver.compute_binding(exe, resources, None)
            Path(cfg["binding"]).write_text(json.dumps(binding), encoding="utf8")
    pins = trust(root)
    (root/"prepared.json").write_text(json.dumps(pins, indent=2), encoding="utf8")
    print("prepared", len(pins), "isolated executables and resource manifests")


def read_capture(run, root, phase, mode, ev):
    resources = Path(config(root, phase, "H")["resources"])
    if phase != "K":
        lut, values, gpu, proof = h.load(run, resources, mode, ev)
        require(all(proof[k] == ID[k] for k in ("device_sha256", "file_sha256", "sampler",
                                                 "trace", "scanner", "constants")), "H capture")
        return lut, values, gpu, proof
    # Compare this dispatch with the independently pinned K reference, while
    # leaving H's original loader and its immutable product reference untouched.
    expected = root/phase/"reference"
    checks = {"sampler": "variant", "trace": "trace_variant", "scanner": "scan_variant"}
    proof = {k: h.shader(run, resources, filename, ID[k]["name"]) for k, filename in checks.items()}
    require(all(proof[k] == ID[k] for k in checks), "shader identity")
    lut, lut_id = h.identity(run, resources, expected, proof["sampler"]["name"])
    require(lut_id["file_sha256"] == verified.DIGEST, "K identity")
    proof.update(lut_id)
    values = h.constants(run)
    proof["constants"] = {k: digest(v.tobytes()) for k, v in values.items()}
    require(proof["constants"] == ID["constants"], "K constants")
    values["base"] = values.pop("base_di")
    for before, after in (("minilab_input", "negative"), ("minilab_output", "paper")):
        require((run/before).read_bytes() == (run/after).read_bytes(), "K stage")
    a = h.array(run/"registers", 5*h.COUNT*3).reshape(5, 512, 768, 3)
    gpu = dict(zip(("a", "v", "positive", "raw", "q"),
                   a[:, 8::16, 8::16].reshape(5, -1, 3), strict=True))
    gpu["clamped"] = np.clip(gpu["raw"], 0, 1)
    gpu["outside"] = (gpu["raw"] < 0) | (gpu["raw"] > 1)
    gpu["cell"] = np.floor(gpu["q"]).astype(np.int64)
    gpu["frac"] = gpu["q"] - gpu["cell"].astype(np.float32)
    gpu["trace_paper"] = h.array(run/"trace_paper", h.COUNT*3).reshape(
        512, 768, 3)[8::16, 8::16].reshape(-1, 3)
    response = h.sibling("k_response", "raw02g/response.py")
    for name in ("negative", "paper", "xyz"):
        gpu[name] = response.read_grid(run, name, 768, 512)
    h.check_trace(gpu["trace_paper"], gpu["paper"])
    require(all((run/k).read_bytes() == (run.parent/("A"+mode+"H")/k).read_bytes()
                for k in UPSTREAM), "K upstream or recipe changed")
    return lut, values, gpu, proof


def exact(out, left, right):
    pair = dict(control=left, probe=right, kind="checkpoint")
    result = driver.compare_plan_pairs({"exact_pairs": [pair]}, out)
    require(result["ok"] and baseline.exact_pair(result["pairs"][0]), f"pixel drift {left} {right}")
    require(driver.parse_tiff_rgb(out/left/"export_4.tif")["icc"] ==
            driver.parse_tiff_rgb(out/right/"export_4.tif")["icc"], "ICC drift")
    return [left, right]


def measure(root, out):
    active = Path.home()/".agents/orca-experiments/active.json"
    _, _, _, owns, guard = driver._monitor_modules()
    require(owns(active) and not out.exists() and not out.is_relative_to(HERE.parents[3]), "measure child")
    before = trust(root)
    require(before == json.loads((root/"prepared.json").read_text(encoding="utf8")), "prepared")
    out.mkdir()
    driver.preflight(out, {"min_free_gib": 6.0})
    job = guard.attach_private_job()
    pairs, rows = [], {}
    for phase in PHASES:
        hosts = {role: config(root, phase, role) for role in ("X", "H")}
        for mode, fixture, ev in baseline.CASES:
            path = root/"fixtures"/(fixture+".tif")
            baseline.check_fixture(path, fixture)
            for arm in ROLES:
                label = phase+mode+arm
                work = out/label
                role = "X" if arm == "X" else "H"
                env = {key: str(work/key) for key in ("USERPROFILE", "HOME", "WEBVIEW2_USER_DATA_FOLDER")}
                if role == "H":
                    env.update(RAW01D_HEAPS=str(work/"heaps"), RAW01D_STAGES=str(work/"events"),
                               SPEKTRAFILM_MEMORY_ESTIMATE="1")
                if arm == "H":
                    env["RAW02E_OUT"] = str(work)
                run = dict(label=label, host=role, dng=str(path), no_film=False, stage=False,
                           process_version=2, sequence=["view", "proof", "view", "export", "export"],
                           open_params=dict(baseline.PARAMS, exposure_compensation_ev=ev), extra_env=env)
                require(owns(active) and guard.clear_of_known_jobs(), "exclusive")
                rec = driver.run_one(run, hosts, out, os.environ["ORCA_EXPERIMENT_ACTIVE"], 60,
                                     exclusive=True, clear=True, job_handle=job, batch_idle=not rows)
                heaps = baseline.audit(driver, rec, work, role == "H")
                require(rec["hello"]["backend"]["api"] == "vulkan" and
                        Path(rec["hello"]["resources_dir"]).resolve() == Path(hosts[role]["resources"]),
                        "actual device and resources")
                rows[label] = dict(watch=rec["watch"], heaps=heaps)
                if arm == "H":
                    read_capture(work, root, phase, mode, ev)
                if arm != "X":
                    pairs.append(exact(out, phase+mode+"X", label))
                if phase == "R":
                    pairs.append(exact(out, "A"+mode+arm, label))
                print(label, "ok", len(rows), "of 36", flush=True)
    require(before == trust(root) and len(pairs) == 36, "binding or pair count")
    with (out/"completed.json").open("x", encoding="utf8") as stream:
        json.dump(dict(rows=rows, pairs=pairs, bindings=before), stream)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "measure"))
    parser.add_argument("source", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    (prepare if args.action == "prepare" else measure)(args.source.resolve(), args.new_directory.resolve())
