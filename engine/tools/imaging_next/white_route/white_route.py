"""CR396-STAGE2 #404 WHITE-CACHE: fixed-mainline backend reachability evidence.

Builds and runs the verbatim mainline 824f5f5e pack validation/install/registry
and profile_roots code over isolated synthetic profile packs, plus CPU probes
for the mainline profile loader and setup-cache key function.  It reports
separately what was directly executed, what is source-derived, and what stays
unproven (frontend dispatch is covered by frontend_probe.py; live host/GPU
cache residency is not executed here).

All writes go to --out (outside the repository).  No user profile, desktop
window, GPU, network, private pack or private material is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import mainline_audit as audit_mod  # noqa: E402

FORMAT = "cr396-stage2-white-route-v1"
PACK_ID = "org.example.white-route"
STOCK = "custom"
MISSING_ID = "org.example.white-route-missing"
MISSING_STOCK = "custom_missing"
UNKNOWN_ID = "org.example.white-route-unknown"
UNKNOWN_STOCK = "custom_unknown"
VERSIONS = {"A": "1.0.0", "B": "2.0.0"}
REFERENCES = {"A": "D55", "B": "D65"}
BASE_PROFILE = "engine/resources/profiles/kodak_vision3_50d.json"
BASE_STOCK = "kodak_vision3_50d"
PRINT_STOCK = "kodak_2383"
EXPECTED_DESKTOP_VERSION = "4.0.2"
UNPROVEN = [
    "real desktop or Tauri window",
    "real clearroll-host process or Vulkan/GPU",
    "live same-process engine setup_cache residency and eviction",
    "cold/hot table build, preview or export",
    "frontend selection dispatch over simulated ports (see frontend_probe.py)",
    "user-profile installation, real user incidence or official pack signing",
]


class ToolGap(RuntimeError):
    """A required production fact could not be established by this tool."""


def strict_json(raw: bytes):
    def reject(value):
        raise ValueError(f"non-finite JSON constant {value}")

    def unique(pairs):
        doc = dict(pairs)
        if len(doc) != len(pairs):
            raise ValueError("duplicate JSON key")
        return doc

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def change_field(raw: bytes, key: str, src: str, dst: str) -> bytes:
    before = ('"' + key + '": "' + src + '"').encode("utf-8")
    after = ('"' + key + '": "' + dst + '"').encode("utf-8")
    if raw.count(before) != 1:
        raise ToolGap(f"field {key} value {src} occurs {raw.count(before)} times")
    return raw.replace(before, after)


def remove_field_line(raw: bytes, key: str) -> bytes:
    lines = raw.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.lstrip().startswith(b'"' + key.encode() + b'":')]
    if len(hits) != 1:
        raise ToolGap(f"field {key} line count {len(hits)}")
    del lines[hits[0]]
    return b"".join(lines)


def write_bytes(path: Path, raw: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def git_head(repo: Path) -> str:
    return audit_mod.git(repo, "rev-parse", "HEAD").decode().strip()


def git_status(repo: Path) -> str:
    return audit_mod.git(repo, "status", "--porcelain=v1").decode()


def desktop_version(repo: Path) -> str:
    raw = audit_mod.git_show(repo, "desktop/src-tauri/Cargo.toml").decode("utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', raw, re.M)
    if not match:
        raise ToolGap("mainline Cargo.toml version missing")
    if match.group(1) != EXPECTED_DESKTOP_VERSION:
        raise ToolGap(f"mainline desktop version {match.group(1)} != {EXPECTED_DESKTOP_VERSION}")
    return match.group(1)


def make_pack_zip(path: Path, pack_id: str, version: str, payload_path: str,
                  payload: bytes, *, size_override: int | None = None,
                  sha_override: str | None = None) -> dict:
    manifest = {
        "schemaVersion": 1,
        "id": pack_id,
        "name": "CR396 synthetic white-route fixture",
        "version": version,
        "kind": "profile",
        "app": ">=4 <5",
        "license": "CC-BY-SA-4.0",
        "author": {"name": "CR396-STAGE2 synthetic fixture"},
        "description": "Synthetic profile fixture derived from mainline bundled "
                       "kodak_vision3_50d.json; only stock name and reference_illuminant differ.",
        "provenance": {
            "source": "synthetic fixture: mainline 824f5f5e bundled "
                      "engine/resources/profiles/kodak_vision3_50d.json",
            "status": "estimated",
            "method": "byte-identical copy with stock name and reference_illuminant changed only",
        },
        "files": [{
            "path": payload_path,
            "sha256": sha_override if sha_override is not None else sha256_bytes(payload),
            "size": size_override if size_override is not None else len(payload),
        }],
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in (("manifest.json", manifest_bytes), (payload_path, payload)):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return {
        "path": str(path),
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
        "manifest": manifest,
    }


def build_fixtures(repo: Path, out_dir: Path) -> dict:
    fixtures_dir = out_dir / "fixtures"
    payload_dir = fixtures_dir / "payloads"
    zip_dir = fixtures_dir / "zips"
    base_raw = audit_mod.git_show(repo, BASE_PROFILE)
    base = strict_json(base_raw)
    if base.get("info", {}).get("stock") != BASE_STOCK:
        raise ToolGap("base profile stock mismatch")
    if base.get("info", {}).get("reference_illuminant") != "D55":
        raise ToolGap("base profile reference_illuminant mismatch")
    if base.get("info", {}).get("target_print") != PRINT_STOCK:
        raise ToolGap("base profile target_print mismatch")
    if "derived_from" in base or "metadata" not in base or "data" not in base:
        raise ToolGap("base profile shape mismatch")

    a_raw = change_field(base_raw, "stock", BASE_STOCK, STOCK)
    b_raw = change_field(a_raw, "reference_illuminant", "D55", "D65")
    if change_field(b_raw, "reference_illuminant", "D65", "D55") != a_raw:
        raise ToolGap("A/B pair is not a single-field edit")
    if change_field(a_raw, "stock", STOCK, BASE_STOCK) != base_raw:
        raise ToolGap("A is not a single-field edit of the bundled profile")
    a_doc, b_doc = strict_json(a_raw), strict_json(b_raw)
    if a_doc["info"]["stock"] != STOCK or b_doc["info"]["stock"] != STOCK:
        raise ToolGap("stock rename failed")
    if a_doc["info"]["reference_illuminant"] != "D55" or b_doc["info"]["reference_illuminant"] != "D65":
        raise ToolGap("reference illuminant pair failed")
    if a_doc["data"] != b_doc["data"]:
        raise ToolGap("data blocks differ between A and B")
    if a_doc["metadata"] != b_doc["metadata"]:
        raise ToolGap("metadata blocks differ between A and B")

    missing_ref_raw = remove_field_line(change_field(a_raw, "stock", STOCK, MISSING_STOCK),
                                        "reference_illuminant")
    missing_doc = strict_json(missing_ref_raw)
    if "reference_illuminant" in missing_doc["info"] or missing_doc["info"]["stock"] != MISSING_STOCK:
        raise ToolGap("missing_ref fixture invalid")
    unknown_ref_raw = change_field(change_field(a_raw, "stock", STOCK, UNKNOWN_STOCK),
                                   "reference_illuminant", "D55", "D99")
    unknown_doc = strict_json(unknown_ref_raw)
    if unknown_doc["info"]["stock"] != UNKNOWN_STOCK or unknown_doc["info"]["reference_illuminant"] != "D99":
        raise ToolGap("unknown_ref fixture invalid")
    bad_grid_stock = "custom_grid"
    alias_stock = "custom_alias"
    bad_grid_doc = strict_json(change_field(a_raw, "stock", STOCK, bad_grid_stock))
    bad_grid_doc["data"]["wavelengths"][0] = float(bad_grid_doc["data"]["wavelengths"][0]) + 1.0
    bad_grid_raw = json.dumps(bad_grid_doc, ensure_ascii=True, separators=(",", ":"),
                              allow_nan=False).encode("utf-8")
    alias_raw = json.dumps({"derived_from": BASE_STOCK, "info": {"stock": alias_stock}},
                           ensure_ascii=True, separators=(",", ":")).encode("utf-8")

    payloads = {
        "A": write_bytes(payload_dir / "A.json", a_raw),
        "B": write_bytes(payload_dir / "B.json", b_raw),
        "missing_ref": write_bytes(payload_dir / "missing_ref.json", missing_ref_raw),
        "unknown_ref": write_bytes(payload_dir / "unknown_ref.json", unknown_ref_raw),
        "alias": write_bytes(payload_dir / "alias.json", alias_raw),
        "bad_grid": write_bytes(payload_dir / "bad_grid.json", bad_grid_raw),
        "builtin": write_bytes(payload_dir / "builtin.json", base_raw),
    }
    zips = {
        "A": make_pack_zip(zip_dir / "A-1.0.0.zip", PACK_ID, VERSIONS["A"],
                           f"files/{STOCK}.json", a_raw),
        "B": make_pack_zip(zip_dir / "B-2.0.0.zip", PACK_ID, VERSIONS["B"],
                           f"files/{STOCK}.json", b_raw),
        "A_changed": make_pack_zip(zip_dir / "A-changed-1.0.0.zip", PACK_ID, VERSIONS["A"],
                                   f"files/{STOCK}.json", b_raw),
        "other_id_same_stock": make_pack_zip(
            zip_dir / "other-id-same-stock.zip", "org.example.white-route-other", "1.0.0",
            f"files/{STOCK}.json", a_raw),
        "builtin_collision": make_pack_zip(
            zip_dir / "builtin-collision.zip", "org.example.white-route-builtin", "1.0.0",
            f"files/{BASE_STOCK}.json", base_raw),
        "wrong_size": make_pack_zip(
            zip_dir / "wrong-size.zip", PACK_ID, VERSIONS["B"],
            f"files/{STOCK}.json", a_raw, size_override=len(a_raw) + 1),
        "wrong_hash": make_pack_zip(
            zip_dir / "wrong-hash.zip", PACK_ID, VERSIONS["B"],
            f"files/{STOCK}.json", a_raw, sha_override="0" * 64),
        "bad_grid": make_pack_zip(
            zip_dir / "bad-grid.zip", "org.example.white-route-grid", "1.0.0",
            f"files/{bad_grid_stock}.json", bad_grid_raw),
        "alias": make_pack_zip(
            zip_dir / "alias.zip", "org.example.white-route-alias", "1.0.0",
            f"files/{alias_stock}.json", alias_raw),
        "missing_ref_pack": make_pack_zip(
            zip_dir / "missing-ref.zip", MISSING_ID, "1.0.0",
            f"files/{MISSING_STOCK}.json", missing_ref_raw),
        "unknown_ref_pack": make_pack_zip(
            zip_dir / "unknown-ref.zip", UNKNOWN_ID, "1.0.0",
            f"files/{UNKNOWN_STOCK}.json", unknown_ref_raw),
    }
    return {
        "dir": str(fixtures_dir),
        "print_stock": PRINT_STOCK,
        "payloads": {k: str(v) for k, v in payloads.items()},
        "zips": zips,
        "base": {
            "sha256": sha256_bytes(base_raw),
            "size": len(base_raw),
            "stock": BASE_STOCK,
            "reference_illuminant": "D55",
        },
        "variants": {
            "A": {"sha256": sha256_bytes(a_raw), "size": len(a_raw),
                  "stock": STOCK, "reference_illuminant": "D55"},
            "B": {"sha256": sha256_bytes(b_raw), "size": len(b_raw),
                  "stock": STOCK, "reference_illuminant": "D65"},
            "missing_ref": {"sha256": sha256_bytes(missing_ref_raw), "size": len(missing_ref_raw),
                            "stock": MISSING_STOCK, "reference_present": False},
            "unknown_ref": {"sha256": sha256_bytes(unknown_ref_raw), "size": len(unknown_ref_raw),
                            "stock": UNKNOWN_STOCK, "reference_illuminant": "D99"},
            "alias": {"sha256": sha256_bytes(alias_raw), "size": len(alias_raw)},
            "bad_grid": {"sha256": sha256_bytes(bad_grid_raw), "size": len(bad_grid_raw)},
        },
    }


def build_builtins(repo: Path, out_dir: Path) -> dict:
    names = audit_mod.builtin_stocks(repo)
    if STOCK in names:
        raise ToolGap(f"synthetic stock {STOCK} collides with a builtin")
    path = write_bytes(out_dir / "builtins.json",
                       json.dumps(names, ensure_ascii=True, indent=2).encode("utf-8"))
    return {"path": str(path), "count": len(names), "stock_absent": True}


def extract_mainline_sources(repo: Path, out_dir: Path) -> dict:
    core_dir = out_dir / "mainline-core"
    core_dir.mkdir(parents=True, exist_ok=False)
    listing = audit_mod.git(
        repo, "ls-tree", "-r", "--name-only", audit_mod.MAINLINE, "engine/src/core"
    ).decode().splitlines()
    hashes = {}
    for path in listing:
        rel = path[len("engine/src/core/"):]
        if "/" in rel:
            raise ToolGap(f"unexpected core subdirectory {path}")
        raw = audit_mod.git_show(repo, path)
        hashes[path] = sha256_bytes(raw)
        write_bytes(core_dir / rel, raw)
    expected_core = {k: v for k, v in audit_mod.SOURCE_SHA256.items()
                     if k.startswith("engine/src/core/")}
    for path, expected in expected_core.items():
        if hashes.get(path) != expected:
            raise ToolGap(f"mainline core hash mismatch {path}")

    rust_root = out_dir / "rust-harness"
    rust_src = rust_root / "src"
    packs_src = rust_src / "packs"
    packs_src.mkdir(parents=True, exist_ok=True)
    rust_files = {
        "pack_validate.rs": "desktop/src-tauri/src/packs/pack_validate.rs",
        "pack_install.rs": "desktop/src-tauri/src/packs/pack_install.rs",
        "pack_registry.rs": "desktop/src-tauri/src/packs/pack_registry.rs",
    }
    rust_hashes = {}
    for name, path in rust_files.items():
        raw = audit_mod.git_show(repo, path)
        rust_hashes[path] = sha256_bytes(raw)
        if rust_hashes[path] != audit_mod.SOURCE_SHA256[path]:
            raise ToolGap(f"mainline rust hash mismatch {path}")
        write_bytes(packs_src / name, raw)
    job_path = "desktop/src-tauri/src/pack_install_job.rs"
    job_raw = audit_mod.git_show(repo, job_path)
    rust_hashes[job_path] = sha256_bytes(job_raw)
    if rust_hashes[job_path] != audit_mod.SOURCE_SHA256[job_path]:
        raise ToolGap(f"mainline rust hash mismatch {job_path}")
    write_bytes(rust_src / "pack_install_job.rs", job_raw)
    packs_raw = audit_mod.git_show(repo, "desktop/src-tauri/src/packs.rs")
    rust_hashes["desktop/src-tauri/src/packs.rs"] = sha256_bytes(packs_raw)
    if rust_hashes["desktop/src-tauri/src/packs.rs"] != audit_mod.SOURCE_SHA256["desktop/src-tauri/src/packs.rs"]:
        raise ToolGap("mainline packs.rs hash mismatch")
    packs_text = packs_raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")

    start = packs_text.index("#[derive(serde::Deserialize)]\npub struct PackRefInput {")
    struct_end = packs_text.index("\n}\n", start) + len("\n}\n")
    pack_ref_input = packs_text[start:struct_end]
    fn_start = packs_text.index(
        "pub(crate) fn profile_roots(root: &Path, refs: &[PackRefInput]) -> Result<Vec<String>, String> {"
    )
    fn_end = packs_text.index("\n#[tauri::command]\npub fn pack_set_active", fn_start)
    profile_roots_fn = packs_text[fn_start:fn_end]
    for needle in (
        "installed_manifest_if_usable(root, packs, &r.id, &r.version)",
        'text(&manifest, "kind") != Some("profile")',
        'root.join(&r.id).join(&r.version).join("files")',
    ):
        if needle not in profile_roots_fn:
            raise ToolGap(f"profile_roots extraction missing {needle}")
    if not profile_roots_fn.rstrip().endswith("}"):
        raise ToolGap("profile_roots extraction truncated")

    bundled_dir = out_dir / "bundled-resources"
    bundled_profile = write_bytes(bundled_dir / "profiles" / f"{BASE_STOCK}.json",
                                  audit_mod.git_show(repo, BASE_PROFILE))
    empty_resources = out_dir / "empty-resources"
    empty_resources.mkdir(parents=True, exist_ok=True)

    return {
        "core_dir": str(core_dir),
        "rust_root": str(rust_root),
        "rust_src": str(rust_src),
        "packs_src": str(packs_src),
        "pack_ref_input": pack_ref_input,
        "profile_roots_fn": profile_roots_fn,
        "rust_hashes": rust_hashes,
        "core_hashes": hashes,
        "bundled_resources": str(bundled_dir),
        "bundled_profile": str(bundled_profile),
        "empty_resources": str(empty_resources),
    }


def write_rust_crate(repo: Path, out_dir: Path, sources: dict) -> dict:
    version = desktop_version(repo)
    rust_root = Path(sources["rust_root"])
    cargo_toml = f"""[package]
name = "white-route-harness"
version = "{version}"
edition = "2021"

[dependencies]
serde = {{ version = "=1.0.230", features = ["derive"] }}
serde_json = {{ version = "=1.0.157", features = ["preserve_order", "float_roundtrip"] }}
semver = "=1.0.28"
sha2 = "=0.11.3"
log = "=0.4.35"
zip = {{ version = "=9.9.0", default-features = false, features = ["deflate"] }}
tokio = {{ version = "=1.54.2", default-features = false, features = ["sync"] }}
"""
    write_bytes(rust_root / "Cargo.toml", cargo_toml.encode("utf-8"))

    main_rs = """mod pack_install_job;
mod packs;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() < 2 {
        eprintln!("usage: white-route-harness <packs_root> <command> [args...]");
        std::process::exit(2);
    }
    let root = std::path::PathBuf::from(&args[0]);
    match packs::harness::dispatch(&root, &args[1], &args[2..]) {
        Ok(value) => println!("{}", value),
        Err(error) => println!("{}", serde_json::json!({"ok": false, "error": error})),
    }
}
"""
    write_bytes(rust_root / "src" / "main.rs", main_rs.encode("utf-8"))

    packs_mod = """pub mod harness;
pub mod pack_install;
pub mod pack_registry;
pub mod pack_validate;

// Profile-only harness: LUT/model branches are compiled out of scope and are
// never reached by the synthetic profile fixtures.
pub mod pack_lut {
    #[derive(Default)]
    pub struct LutFiles;
    impl LutFiles {
        pub fn add(&mut self, _path: &str, _data: &[u8]) -> Result<(), String> {
            Err("LUT packs are outside this profile-only harness".into())
        }
        pub fn finish(&self) -> Result<(), String> {
            Err("LUT packs are outside this profile-only harness".into())
        }
    }
}

pub mod portrait {
    use serde_json::Value;
    pub fn descriptor(value: &Value) -> bool {
        value == &serde_json::json!({
            "task": "portrait", "backend": "web", "file": "yunet.onnx",
            "landmarker": "face_landmarker.task"
        })
    }
    pub fn validate(_id: &str, _files: &[Value], _license: Option<&str>, _desc: &Value) -> Result<(), String> {
        Err("model packs are outside this profile-only harness".into())
    }
}

use std::path::Path;
use self::pack_registry::{installed_manifest_if_usable, read_index};
use self::pack_validate::text;

"""
    packs_mod += sources["pack_ref_input"]
    packs_mod += "\n"
    packs_mod += sources["profile_roots_fn"]
    packs_mod += "\n"
    write_bytes(Path(sources["packs_src"]) / "mod.rs", packs_mod.encode("utf-8"))
    shutil.copyfile(TOOLS / "harness.rs", Path(sources["packs_src"]) / "harness.rs")
    return {"crate": str(rust_root), "version": version}


def build_rust(out_dir: Path, crate: dict) -> dict:
    target = out_dir / "cargo-target"
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(target)
    env["CARGO_NET_OFFLINE"] = "true"
    env["CARGO_INCREMENTAL"] = "0"
    cmd = ["cargo", "build", "--offline", "--release", "--manifest-path",
           str(Path(crate["crate"]) / "Cargo.toml")]
    started = time.time()
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=1200)
    log = out_dir / "logs"
    log.mkdir(parents=True, exist_ok=True)
    (log / "cargo-build.stdout.txt").write_text(proc.stdout, encoding="utf-8")
    (log / "cargo-build.stderr.txt").write_text(proc.stderr, encoding="utf-8")
    exe = target / "release" / ("white-route-harness.exe" if os.name == "nt" else "white-route-harness")
    result = {
        "cmd": cmd,
        "returncode": proc.returncode,
        "seconds": round(time.time() - started, 2),
        "binary": str(exe),
        "binary_exists": exe.is_file(),
    }
    if proc.returncode != 0 or not exe.is_file():
        result["stderr_tail"] = proc.stderr[-4000:]
        raise ToolGap(f"cargo build failed: {result}")
    return result


def build_cpp(out_dir: Path, sources: dict) -> dict:
    gxx = shutil.which("g++")
    if not gxx:
        raise ToolGap("g++ not found")
    core = sources["core_dir"]
    log = out_dir / "logs"
    log.mkdir(parents=True, exist_ok=True)
    probes = {}
    specs = {
        "probe_profile": [
            TOOLS / "probe_profile.cpp",
            Path(core) / "profile.cpp",
            Path(core) / "json.cpp",
            Path(core) / "numeric.cpp",
        ],
        "probe_setup_key": [
            TOOLS / "probe_setup_key.cpp",
            Path(core) / "profile.cpp",
            Path(core) / "json.cpp",
            Path(core) / "numeric.cpp",
            Path(core) / "fuji_fourth_layer.cpp",
        ],
    }
    for name, files in specs.items():
        exe = out_dir / "bin" / (name + (".exe" if os.name == "nt" else ""))
        exe.parent.mkdir(parents=True, exist_ok=True)
        cmd = [gxx, "-std=c++20", "-O2", "-DNDEBUG", "-I", core]
        if os.name == "nt":
            cmd += ["-static-libstdc++", "-static-libgcc"]
        cmd += [*map(str, files), "-o", str(exe)]
        started = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        (log / f"{name}-build.stdout.txt").write_text(proc.stdout, encoding="utf-8")
        (log / f"{name}-build.stderr.txt").write_text(proc.stderr, encoding="utf-8")
        info = {"cmd": cmd, "returncode": proc.returncode,
                "seconds": round(time.time() - started, 2),
                "binary": str(exe), "binary_exists": exe.is_file()}
        if proc.returncode != 0 or not exe.is_file():
            info["stderr_tail"] = proc.stderr[-4000:]
            raise ToolGap(f"{name} build failed: {info}")
        probes[name] = info
    return probes


def clean_env() -> dict:
    env = dict(os.environ)
    for key in ("SPK_V2_REFERENCE_OPTICAL", "SPK_V2_REFERENCE_OPTICAL",
                "SPEKTRATFILM_GPU_DEMOSAIC", "SPEKTRAFILM_GPU_DEMOSAIC", "SPK_DEBUG"):
        env.pop(key, None)
    return env


def run_probe(exe: str, args: list[str], out_dir: Path, label: str) -> dict:
    cmd = [exe, *args]
    proc = subprocess.run(cmd, env=clean_env(), capture_output=True, text=True, timeout=120)
    record = {"label": label, "cmd": cmd, "returncode": proc.returncode,
              "stdout": proc.stdout, "stderr": proc.stderr}
    if proc.returncode != 0:
        raise ToolGap(f"probe {label} exited {proc.returncode}: {proc.stderr[-500:]}")
    try:
        parsed = json.loads(proc.stdout)
    except ValueError as exc:
        raise ToolGap(f"probe {label} output is not JSON: {exc}: {proc.stdout[:500]}")
    record["json"] = parsed
    return record


class Harness:
    """CLI wrapper around the compiled verbatim-mainline pack harness."""

    def __init__(self, binary: str, root: Path, builtins_json: str):
        self.binary = binary
        self.root = root
        self.builtins_json = builtins_json
        self.calls: list[dict] = []
        self.root.mkdir(parents=True, exist_ok=True)

    def call(self, *args: str) -> dict:
        cmd = [self.binary, str(self.root), *map(str, args)]
        proc = subprocess.run(cmd, env=clean_env(), capture_output=True, text=True, timeout=180)
        record = {"cmd": cmd, "returncode": proc.returncode,
                  "stdout": proc.stdout, "stderr": proc.stderr}
        self.calls.append(record)
        if proc.returncode != 0:
            raise ToolGap(f"harness exited {proc.returncode}: {proc.stderr[-500:]}")
        try:
            data = json.loads(proc.stdout)
        except ValueError as exc:
            raise ToolGap(f"harness output is not JSON: {exc}: {proc.stdout[:500]}")
        return data

    def install(self, zip_path: str) -> dict:
        return self.call("install", zip_path, self.builtins_json)

    def row(self, pack_id: str = PACK_ID) -> dict | None:
        state = self.call("state")
        for row in state.get("packs", []):
            if row.get("id") == pack_id:
                return row
        return None

    def snapshot(self) -> dict:
        index = self.root / "index.json"
        return {
            "index_sha256": sha256_file(index) if index.is_file() else None,
            "row": self.row(),
            "files": {
                str(p.relative_to(self.root)).replace("\\", "/"): sha256_file(p)
                for p in sorted(self.root.rglob("*"))
                if p.is_file() and p.name != ".lock"
            },
        }


def expected_root(root: Path, version: str, pack_id: str = PACK_ID) -> str:
    return os.path.abspath(str(root / pack_id / version / "files"))


def same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def run_installed_checks(binary: str, out_dir: Path, fixtures: dict) -> dict:
    """Install A/B and the missing/unknown boundary packs, then verify that the
    registry, index, manifests, payloads and resolved roots agree."""
    root = out_dir / "installed-root"
    if root.exists() and any(root.iterdir()):
        raise ToolGap(f"installed root not empty: {root}")
    h = Harness(binary, root, fixtures["builtins"]["path"])
    checks = {}

    def install_ok(zip_key: str, label: str) -> dict:
        data = h.install(fixtures["zips"][zip_key]["path"])
        checks[f"install_{label}"] = bool(data.get("ok"))
        if not data.get("ok"):
            raise ToolGap(f"install {label} failed: {data}")
        return data

    install_ok("A", "A")
    before_b = h.snapshot()
    install_ok("B", "B")
    after_b = h.snapshot()
    row = h.row()
    checks["upgrade_active_B_installed_B_A"] = (
        row is not None and row.get("active") == VERSIONS["B"]
        and row.get("installed") == [VERSIONS["B"], VERSIONS["A"]])
    a_payload_rel = f"{PACK_ID}/{VERSIONS['A']}/files/{STOCK}.json"
    b_payload_rel = f"{PACK_ID}/{VERSIONS['B']}/files/{STOCK}.json"
    checks["upgrade_retains_A_bytes"] = (
        before_b["files"].get(a_payload_rel) == after_b["files"].get(a_payload_rel)
        and after_b["files"].get(a_payload_rel) == fixtures["variants"]["A"]["sha256"])
    checks["B_payload_bytes_match_fixture"] = (
        after_b["files"].get(b_payload_rel) == fixtures["variants"]["B"]["sha256"])
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    entry = index.get("packs", {}).get(PACK_ID, {})
    records = {r.get("version"): r for r in entry.get("installed", [])}
    checks["index_records_both_versions"] = sorted(records) == sorted(VERSIONS.values())
    for version in VERSIONS.values():
        manifest_path = root / PACK_ID / version / "manifest.json"
        record = records.get(version, {})
        checks[f"manifest_sha_index_{version}"] = (
            manifest_path.is_file()
            and sha256_file(manifest_path) == record.get("manifestSha256"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        payload = root / PACK_ID / version / "files" / f"{STOCK}.json"
        listed = manifest.get("files", [{}])[0]
        checks[f"payload_sha_manifest_{version}"] = (
            payload.is_file() and sha256_file(payload) == listed.get("sha256")
            and payload.stat().st_size == listed.get("size"))

    resolved = {}
    for tag in ("A", "B"):
        version = VERSIONS[tag]
        data = h.call("resolve_ref", PACK_ID, version, STOCK)
        root_path = data.get("root", "")
        resolved[tag] = {
            "version": version,
            "root": root_path,
            "expected_root": expected_root(root, version),
            "profile_path": data.get("profile_path"),
            "info_stock": data.get("info_stock"),
            "reference_illuminant": data.get("reference_illuminant"),
            "reference_present": data.get("reference_present"),
            "manifest_version": data.get("manifest_version"),
            "profile_sha256": sha256_file(Path(data["profile_path"])) if data.get("profile_path") else None,
        }
        checks[f"resolve_{tag}_actual_installed_root"] = (
            not data.get("blocked")
            and same_path(root_path, expected_root(root, version))
            and data.get("manifest_version") == version
            and data.get("info_stock") == STOCK
            and data.get("reference_illuminant") == REFERENCES[tag]
            and resolved[tag]["profile_sha256"] == fixtures["variants"][tag]["sha256"])

    missing_root = out_dir / "installed-missing"
    hm = Harness(binary, missing_root, fixtures["builtins"]["path"])
    data_m = hm.install(fixtures["zips"]["missing_ref_pack"]["path"])
    checks["install_missing_ref_pack"] = bool(data_m.get("ok"))
    if not data_m.get("ok"):
        raise ToolGap(f"install missing_ref pack failed: {data_m}")
    rm = hm.call("resolve_ref", MISSING_ID, "1.0.0", MISSING_STOCK)
    resolved["missing_ref"] = {
        "version": "1.0.0", "root": rm.get("root"),
        "expected_root": expected_root(missing_root, "1.0.0", MISSING_ID),
        "profile_path": rm.get("profile_path"),
        "info_stock": rm.get("info_stock"),
        "reference_illuminant": rm.get("reference_illuminant"),
        "reference_present": rm.get("reference_present"),
        "profile_sha256": sha256_file(Path(rm["profile_path"])) if rm.get("profile_path") else None,
    }
    checks["missing_ref_actual_installed_root"] = (
        not rm.get("blocked")
        and same_path(rm.get("root", ""), expected_root(missing_root, "1.0.0", MISSING_ID))
        and rm.get("info_stock") == MISSING_STOCK
        and rm.get("reference_present") is False
        and resolved["missing_ref"]["profile_sha256"] == fixtures["variants"]["missing_ref"]["sha256"])

    unknown_root = out_dir / "installed-unknown"
    hu = Harness(binary, unknown_root, fixtures["builtins"]["path"])
    data_u = hu.install(fixtures["zips"]["unknown_ref_pack"]["path"])
    checks["install_unknown_ref_pack"] = bool(data_u.get("ok"))
    if not data_u.get("ok"):
        raise ToolGap(f"install unknown_ref pack failed: {data_u}")
    ru = hu.call("resolve_ref", UNKNOWN_ID, "1.0.0", UNKNOWN_STOCK)
    resolved["unknown_ref"] = {
        "version": "1.0.0", "root": ru.get("root"),
        "expected_root": expected_root(unknown_root, "1.0.0", UNKNOWN_ID),
        "profile_path": ru.get("profile_path"),
        "info_stock": ru.get("info_stock"),
        "reference_illuminant": ru.get("reference_illuminant"),
        "reference_present": ru.get("reference_present"),
        "profile_sha256": sha256_file(Path(ru["profile_path"])) if ru.get("profile_path") else None,
    }
    checks["unknown_ref_actual_installed_root"] = (
        not ru.get("blocked")
        and same_path(ru.get("root", ""), expected_root(unknown_root, "1.0.0", UNKNOWN_ID))
        and ru.get("info_stock") == UNKNOWN_STOCK
        and ru.get("reference_illuminant") == "D99"
        and resolved["unknown_ref"]["profile_sha256"] == fixtures["variants"]["unknown_ref"]["sha256"])

    checks["all_ok"] = all(checks.values())
    return {
        "checks": checks,
        "resolved": resolved,
        "root": str(root),
        "missing_root": str(missing_root),
        "unknown_root": str(unknown_root),
        "calls": h.calls + hm.calls + hu.calls,
    }


def run_probes(out_dir: Path, probes: dict, fixtures: dict, sources: dict,
               installed: dict) -> dict:
    profile_exe = probes["probe_profile"]["binary"]
    key_exe = probes["probe_setup_key"]["binary"]
    empty = sources["empty_resources"]
    bundled = sources["bundled_resources"]
    resolved = installed["resolved"]
    root_a = resolved["A"]["root"]
    root_b = resolved["B"]["root"]
    root_missing = resolved["missing_ref"]["root"]
    root_unknown = resolved["unknown_ref"]["root"]
    # Manual non-registry boundary: the installer refuses a built-in shadow, so
    # this root cannot come from the supported pack registry.  It is kept only
    # to observe bundled-first priority and is labelled as such.
    manual_root = out_dir / "manual-nonregistry-boundary"
    manual_root.mkdir(parents=True, exist_ok=True)
    tampered = strict_json((Path(sources["bundled_profile"])).read_bytes())
    tampered["info"]["reference_illuminant"] = "D65"
    (manual_root / f"{BASE_STOCK}.json").write_text(
        json.dumps(tampered, ensure_ascii=True, separators=(",", ":")), encoding="utf-8")

    runs = {}
    cases = {
        "A_installed_root": [empty, STOCK, root_a],
        "B_installed_root": [empty, STOCK, root_b],
        "roots_A_then_B": [empty, STOCK, root_a, root_b],
        "roots_B_then_A": [empty, STOCK, root_b, root_a],
        "no_root": [empty, STOCK],
        "missing_ref_installed_root": [empty, MISSING_STOCK, root_missing],
        "unknown_ref_installed_root": [empty, UNKNOWN_STOCK, root_unknown],
        "builtin_bundled_first_manual_boundary": [bundled, BASE_STOCK, str(manual_root)],
        "builtin_root_only_manual_boundary": [empty, BASE_STOCK, str(manual_root)],
    }
    for label, args in cases.items():
        runs[label] = run_probe(profile_exe, args, out_dir, f"profile:{label}")
    key_run = run_probe(key_exe, [empty, root_a, root_b, STOCK], out_dir, "setup_key")
    runs["setup_key"] = key_run

    profile = {k: v["json"] for k, v in runs.items() if k != "setup_key"}
    key = key_run["json"]
    checks = {
        "A_loads_d55_from_installed_root": profile["A_installed_root"].get("ok")
            and profile["A_installed_root"].get("reference_illuminant") == "D55",
        "B_loads_d65_from_installed_root": profile["B_installed_root"].get("ok")
            and profile["B_installed_root"].get("reference_illuminant") == "D65",
        "A_B_same_data": profile["A_installed_root"].get("data_digest")
            == profile["B_installed_root"].get("data_digest"),
        "roots_first_wins": profile["roots_A_then_B"].get("reference_illuminant") == "D55"
            and profile["roots_B_then_A"].get("reference_illuminant") == "D65",
        "no_root_rejected": profile["no_root"].get("ok") is False,
        "missing_ref_defaults_d55_from_installed_root": profile["missing_ref_installed_root"].get("ok")
            and profile["missing_ref_installed_root"].get("reference_illuminant") == "D55",
        "unknown_ref_loads_string_d99_from_installed_root": profile["unknown_ref_installed_root"].get("ok")
            and profile["unknown_ref_installed_root"].get("reference_illuminant") == "D99",
        "bundled_first_wins_manual_boundary": profile["builtin_bundled_first_manual_boundary"].get("reference_illuminant") == "D55"
            and profile["builtin_root_only_manual_boundary"].get("reference_illuminant") == "D65",
        "key_same_when_only_reference_differs_on_installed_roots": key.get("ok") is True
            and key.get("same_key_when_only_reference_differs") is True
            and key.get("same_key_when_reference_changed_in_memory") is True,
        "key_differs_on_keyed_inputs": all(key.get(name) is True for name in (
            "key_differs_window_flag", "key_differs_surface_flag", "key_differs_blur",
            "key_differs_compress", "key_differs_sensitivity", "key_differs_window_params",
            "key_differs_surface_params", "key_differs_stock")),
        "only_reference_differs": key.get("only_reference_differs") is True
            and key.get("same_data") is True
            and key.get("same_sensitivity") is True,
    }
    return {
        "runs": runs,
        "profile": profile,
        "key": key,
        "checks": checks,
        "probe_roots": {
            "A": root_a, "B": root_b,
            "missing_ref": root_missing, "unknown_ref": root_unknown,
            "manual_nonregistry_boundary": str(manual_root),
        },
    }


def run_boundary_checks(binary: str, out_dir: Path, fixtures: dict) -> dict:
    root = out_dir / "boundary-packs"
    if root.exists() and any(root.iterdir()):
        raise ToolGap(f"boundary root not empty: {root}")
    h = Harness(binary, root, fixtures["builtins"]["path"])
    checks = {}

    data_a = h.install(fixtures["zips"]["A"]["path"])
    checks["install_A"] = bool(data_a.get("ok"))
    before = h.snapshot()
    bad_cases = [
        ("A_changed", "already installed with different bytes"),
        ("other_id_same_stock", "already provided by an installed pack"),
        ("builtin_collision", "built in"),
        ("wrong_size", "manifest says"),
        ("wrong_hash", "hash does not match the manifest"),
        ("bad_grid", "wavelengths"),
        ("alias", "metadata"),
    ]
    for zip_key, needle in bad_cases:
        data = h.install(fixtures["zips"][zip_key]["path"])
        after = h.snapshot()
        checks[f"reject_{zip_key}"] = (
            data.get("ok") is False and needle in str(data.get("error", "")) and after == before)
    validator_cases = [
        ("A", "A_valid", f"files/{STOCK}.json", True, None),
        ("B", "B_valid", f"files/{STOCK}.json", True, None),
        ("missing_ref", "missing_ref_valid", f"files/{MISSING_STOCK}.json", True, None),
        ("unknown_ref", "unknown_ref_valid", f"files/{UNKNOWN_STOCK}.json", True, None),
        ("bad_grid", "bad_grid_rejected", "files/custom_grid.json", False, "wavelengths"),
        ("alias", "alias_rejected", "files/custom_alias.json", False, "metadata"),
    ]
    for payload_key, label, relpath, expect_ok, needle in validator_cases:
        result = h.call("validate_profile", relpath, fixtures["payloads"][payload_key])
        ok = bool(result.get("ok"))
        checks[f"validator_{label}"] = (
            ok is expect_ok
            and (expect_ok or needle in str(result.get("error", ""))))
    data_b = h.install(fixtures["zips"]["B"]["path"])
    checks["install_B_upgrade"] = bool(data_b.get("ok")) and h.row()["active"] == VERSIONS["B"]
    before = h.snapshot()
    again = h.install(fixtures["zips"]["A"]["path"])
    after = h.snapshot()
    checks["reinstall_A_idempotent"] = (bool(again.get("ok"))
                                        and h.row()["active"] == VERSIONS["B"]
                                        and after["index_sha256"] == before["index_sha256"]
                                        and after["files"] == before["files"])
    removed = h.call("uninstall_version", PACK_ID, VERSIONS["A"])
    checks["uninstall_A_keeps_B_active"] = (bool(removed.get("ok"))
                                            and h.row()["active"] == VERSIONS["B"]
                                            and h.row()["installed"] == [VERSIONS["B"]])
    blocked = h.call("resolve_ref", PACK_ID, VERSIONS["A"], STOCK)
    checks["uninstalled_A_pin_blocked"] = bool(blocked.get("blocked"))
    still_b = h.call("resolve_ref", PACK_ID, VERSIONS["B"], STOCK)
    checks["B_still_resolves"] = (not still_b.get("blocked")
                                  and still_b.get("reference_illuminant") == "D65")
    removed_all = h.call("uninstall", PACK_ID)
    checks["uninstall_all"] = bool(removed_all.get("ok")) and h.row() is None
    gone = h.call("resolve_ref", PACK_ID, VERSIONS["B"], STOCK)
    checks["uninstalled_pack_blocked"] = bool(gone.get("blocked"))

    root2 = out_dir / "boundary-controls"
    if root2.exists() and any(root2.iterdir()):
        raise ToolGap(f"boundary controls root not empty: {root2}")
    h2 = Harness(binary, root2, fixtures["builtins"]["path"])
    h2.install(fixtures["zips"]["A"]["path"])
    h2.install(fixtures["zips"]["B"]["path"])
    h2.call("set_active", PACK_ID, "-")
    row = h2.row()
    checks["disable_marks_disabled"] = (
        row["disabled"] is True and row["active"] is None
        and row["installed"] == [VERSIONS["B"], VERSIONS["A"]])
    checks["disabled_A_resolve_blocked"] = bool(
        h2.call("resolve_ref", PACK_ID, VERSIONS["A"], STOCK).get("blocked"))
    checks["disabled_B_resolve_blocked"] = bool(
        h2.call("resolve_ref", PACK_ID, VERSIONS["B"], STOCK).get("blocked"))
    bad_enable = h2.call("set_active", PACK_ID, "9.9.9")
    checks["enable_unknown_version_rejected"] = (bad_enable.get("ok") is False
                                                 and "not installed" in str(bad_enable.get("error")))
    h2.call("set_active", PACK_ID, VERSIONS["B"])
    checks["enable_known_version_restores"] = h2.row()["active"] == VERSIONS["B"]

    root3 = out_dir / "boundary-builtin"
    if root3.exists() and any(root3.iterdir()):
        raise ToolGap(f"boundary builtin root not empty: {root3}")
    h3 = Harness(binary, root3, fixtures["builtins"]["path"])
    before3 = h3.snapshot()
    builtin_try = h3.install(fixtures["zips"]["builtin_collision"]["path"])
    after3 = h3.snapshot()
    checks["builtin_shadow_rejected_unchanged"] = (
        builtin_try.get("ok") is False
        and "built in" in str(builtin_try.get("error"))
        and before3 == after3
        and not (root3 / "org.example.white-route-builtin").exists())

    checks["all_ok"] = all(checks.values())
    return {"checks": checks, "calls": h.calls + h2.calls + h3.calls}


def verify(args) -> int:
    out_dir = Path(args.out).resolve()
    repo = Path(args.repo).resolve()
    if str(out_dir).lower().startswith(str(repo).lower() + os.sep.lower()):
        raise ToolGap("output directory must stay outside the repository worktree")
    out_dir.mkdir(parents=True, exist_ok=True)
    if any(out_dir.iterdir()):
        raise ToolGap(f"output directory is not empty: {out_dir}")

    audit = audit_mod.audit(repo)
    if not audit["all_found"]:
        raise ToolGap(f"static audit failed: missing={audit['missing']} hashes={audit['hash_errors']}")
    scope = audit_mod.scope_identity(repo)
    illum = audit_mod.baked_illuminants(repo)
    builtins = build_builtins(repo, out_dir)
    fixtures = build_fixtures(repo, out_dir)
    fixtures["builtins"] = builtins
    sources = extract_mainline_sources(repo, out_dir)
    crate = write_rust_crate(repo, out_dir, sources)
    rust_build = build_rust(out_dir, crate)
    cpp_build = build_cpp(out_dir, sources)
    installed = run_installed_checks(rust_build["binary"], out_dir, fixtures)
    probes = run_probes(out_dir, cpp_build, fixtures, sources, installed)
    boundary = run_boundary_checks(rust_build["binary"], out_dir, fixtures)

    executed_checks = {
        "static_audit": audit["all_found"],
        "scope_identical": scope["identical"],
        "baked_illuminants": bool(illum["has_d55"] and illum["has_d65"] and not illum["has_d99"]),
        "installed_association": installed["checks"]["all_ok"],
        "probes": all(probes["checks"].values()),
        "boundary": boundary["checks"]["all_ok"],
    }
    evidence = {
        "format": FORMAT,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo": str(repo),
        "repo_head": git_head(repo),
        "repo_clean": git_status(repo) == "",
        "mainline": audit_mod.MAINLINE,
        "research": audit_mod.RESEARCH,
        "desktop_version": crate["version"],
        "static_audit": {
            "all_found": audit["all_found"],
            "missing": audit["missing"],
            "hash_errors": audit["hash_errors"],
            "anchor_count": len(audit["anchors"]),
            "hashes": audit["hashes"],
        },
        "scope_identity": scope,
        "baked_illuminants": illum,
        "builtins": builtins,
        "fixtures": fixtures,
        "sources": {
            "rust_hashes": sources["rust_hashes"],
            "core_file_count": len(sources["core_hashes"]),
        },
        "builds": {"rust": rust_build, "cpp": cpp_build},
        "installed": installed,
        "probes": probes,
        "boundary": boundary,
        "evidence_levels": {
            "direct_cpu_execution": [
                "mainline pack_validate/pack_install/pack_registry/profile_roots over installed synthetic packs",
                "mainline load_profile on registry-resolved installed roots",
                "mainline tc_lut_key on registry-resolved installed roots",
            ],
            "static_source_derivation": [
                "single host per app, single engine per host, engine-level SetupCache lifetime",
                "desktop catalog/selection/open/reload dispatch shapes",
                "baked illuminant names and alias rules",
            ],
            "simulated_frontend_port": "separate frontend_probe.py evidence; not produced by this backend run",
            "unproven": UNPROVEN,
        },
        "executed_checks": executed_checks,
        "verdict": "backend_conditions_observed_frontend_and_residency_unproven",
        "supported_path_fully_established": False,
        "unproven": UNPROVEN,
    }
    evidence_path = out_dir / "evidence.json"
    evidence_bytes = json.dumps(evidence, ensure_ascii=True, indent=2, sort_keys=True).encode("utf-8")
    evidence_path.write_bytes(evidence_bytes)
    receipt = {
        "format": FORMAT,
        "evidence": str(evidence_path),
        "evidence_sha256": sha256_bytes(evidence_bytes),
        "checks_passed": all(executed_checks.values()),
        "executed_checks": executed_checks,
        "verdict": evidence["verdict"],
        "supported_path_fully_established": False,
        "unproven": UNPROVEN,
    }
    receipt_path = out_dir / "receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=True, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=True, sort_keys=True))
    return 0 if receipt["checks_passed"] else 1


def audit_only(args) -> int:
    repo = Path(args.repo).resolve()
    result = audit_mod.audit(repo)
    print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True))
    return 0 if result["all_found"] else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_audit = sub.add_parser("audit", help="static mainline audit only")
    p_audit.add_argument("--repo", default=str(audit_mod.ROOT))
    p_audit.set_defaults(func=audit_only)
    p_verify = sub.add_parser("verify", help="gated backend build, installed probes, boundary and evidence")
    p_verify.add_argument("--repo", default=str(audit_mod.ROOT))
    p_verify.add_argument("--out", required=True)
    p_verify.set_defaults(func=verify)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ToolGap as exc:
        print(json.dumps({"ok": False, "tool_gap": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
