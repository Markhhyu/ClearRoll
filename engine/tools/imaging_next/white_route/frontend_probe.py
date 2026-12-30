"""CR396-STAGE2 #404 WHITE-CACHE: real mainline frontend over real installed packs.

Portable entry (only `verify`, always a brand-new empty output root):
  verify --out <dir> [--repo <repo-root>]

The verifier:
  1. refuses output inside the repository, link-like targets or any non-empty
     directory (old batches are never reused, deleted or overwritten);
  2. exports fixed mainline 824f5f5e desktop/assets/scripts/schema/fonts via
     git archive into the new root;
  3. copies only the npm cache entries required by the exported package-lock
     (no whole-cache copy, no symlink following, private cache/log/tmp);
  4. runs offline npm ci and the committed real-frontend integration test;
  5. independently asserts the recorded event stream event by event.

Only platform, host and pack ports are simulated in the frontend test; business
modules are verbatim mainline 824f5f5e sources.  The pack port calls the
compiled mainline pack harness against the real installed Packs root.
No real desktop window, host process, GPU, user profile, network or private
material is used.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import mainline_audit as audit_mod  # noqa: E402
import white_route as wr  # noqa: E402

FORMAT = "cr396-stage2-white-route-frontend-v1"
EXPORT_PATHS = (
    "desktop",
    "assets",
    "scripts",
    "schema",
    "engine/resources_product/fonts",
)
KEY_EXPORT_FILES = (
    "desktop/package.json",
    "desktop/package-lock.json",
    "desktop/vitest.config.ts",
    "desktop/src/state/session.ts",
    "desktop/src/state/sessionRuntime.ts",
    "desktop/src/state/filmActions.ts",
    "desktop/src/state/hostLifecycle.ts",
    "desktop/src/state/settings.ts",
    "desktop/src/state/displayCache.ts",
    "desktop/src/shared/packRefs.ts",
    "desktop/src/shared/stocks.ts",
    "desktop/src/shared/filmLook.ts",
    "desktop/src/shared/params.ts",
    "desktop/src/shared/sidecar.ts",
    "desktop/src/ports/host.ts",
    "desktop/src/ports/packs.ts",
    "desktop/src/platform/index.ts",
    "assets/FilmStocks/StockCatalog.json",
)


class ProbeGap(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def is_link_like(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _inside(path: Path, root: Path) -> bool:
    left = os.path.normcase(os.path.abspath(str(path)))
    right = os.path.normcase(os.path.abspath(str(root)))
    return left == right or left.startswith(right + os.sep)


def check_out_dir(out: Path, repo: Path) -> Path:
    raw = Path(os.path.abspath(str(out)))
    repo = Path(os.path.abspath(str(repo)))
    # Check the original path before any symlink resolution.
    if is_link_like(raw):
        raise ProbeGap(f"output path is link-like: {raw}")
    cursor = raw
    while True:
        if cursor.exists() and is_link_like(cursor):
            raise ProbeGap(f"output path parent is link-like: {cursor}")
        if cursor.parent == cursor:
            break
        cursor = cursor.parent
    if _inside(raw, repo):
        raise ProbeGap("output directory must stay outside the repository worktree")
    try:
        resolved_candidate = raw.parent.resolve() / raw.name
    except OSError as exc:
        raise ProbeGap(f"cannot resolve output parent: {exc}")
    if _inside(resolved_candidate, repo.resolve()):
        raise ProbeGap("output directory resolves inside the repository worktree")
    if raw.exists():
        if is_link_like(raw) or not raw.is_dir():
            raise ProbeGap(f"output path is not a plain directory: {raw}")
        if any(raw.iterdir()):
            raise ProbeGap(f"output directory is not empty (old batch or sentinel present): {raw}")
    else:
        raw.mkdir(parents=True)
    if is_link_like(raw) or any(raw.iterdir()):
        raise ProbeGap(f"output directory is not a fresh plain empty directory: {raw}")
    return raw


def system_npm_cache() -> Path:
    override = os.environ.get("WHITE_ROUTE_NPM_CACHE")
    if override:
        return Path(override)
    try:
        value = subprocess.check_output([npm_exe(), "config", "get", "cache"], text=True, timeout=60).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProbeGap(f"cannot locate npm cache: {exc}")
    return Path(value)


def npm_exe() -> str:
    if os.name == "nt":
        for name in ("npm.cmd", "npm.exe", "npm"):
            found = shutil.which(name)
            if found:
                return found
    found = shutil.which("npm")
    if not found:
        raise ProbeGap("npm executable not found")
    return found


def export_tree(repo: Path, out: Path) -> dict:
    commit = audit_mod.git(repo, "rev-parse", "--verify", f"{audit_mod.MAINLINE}^{{commit}}").decode().strip()
    if commit != audit_mod.MAINLINE:
        raise ProbeGap(f"mainline commit mismatch: {commit}")
    tree = out / "tree"
    if tree.exists():
        raise ProbeGap(f"export tree already exists: {tree}")
    tree.mkdir(parents=True)
    archive = audit_mod.git(repo, "archive", "--format=tar", audit_mod.MAINLINE, *EXPORT_PATHS)
    tar_path = out / "mainline-export.tar"
    tar_path.write_bytes(archive)
    with tarfile.open(tar_path, "r:") as tf:
        for member in tf.getmembers():
            name = member.name.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts:
                raise ProbeGap(f"unsafe archive member {member.name}")
            if not (member.isfile() or member.isdir()):
                raise ProbeGap(f"unsupported archive member {member.name}")
        try:
            tf.extractall(tree, filter="data")
        except TypeError:
            tf.extractall(tree)
    manifest = {}
    for rel in KEY_EXPORT_FILES:
        path = tree / rel
        if not path.is_file() or is_link_like(path):
            raise ProbeGap(f"exported mainline file missing or link-like: {rel}")
        manifest[rel] = {"sha256": sha256_file(path), "size": path.stat().st_size}
    export_info = {
        "format": FORMAT,
        "mainline": audit_mod.MAINLINE,
        "export_paths": list(EXPORT_PATHS),
        "archive_sha256": sha256_bytes(archive),
        "key_files": manifest,
        "tree": str(tree),
    }
    (out / "export-manifest.json").write_text(json.dumps(export_info, indent=2, sort_keys=True), encoding="utf-8")
    return export_info


def _required_public_tarballs(tree: Path) -> list[tuple[str, str]]:
    lock_path = tree / "desktop" / "package-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    packages = lock.get("packages", {})
    if not isinstance(packages, dict) or not packages:
        raise ProbeGap("package-lock.json has no packages")
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for name, entry in packages.items():
        if not isinstance(entry, dict) or not entry.get("resolved"):
            continue
        resolved = str(entry["resolved"])
        if not resolved.startswith("https://registry.npmjs.org/"):
            raise ProbeGap(f"non-public resolved URL in lockfile for {name}: {resolved}")
        integrity = entry.get("integrity")
        if not isinstance(integrity, str) or not integrity.startswith("sha512-"):
            raise ProbeGap(f"missing sha512 integrity in lockfile for {name}")
        pair = (resolved, integrity)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    if not pairs:
        raise ProbeGap("package-lock.json has no resolved entries")
    return pairs


def _require_plain_dir(path: Path, label: str) -> None:
    if is_link_like(path):
        raise ProbeGap(f"{label} is link-like: {path}")
    if not path.is_dir():
        raise ProbeGap(f"{label} is not a plain directory: {path}")


def copy_npm_cache(out: Path, tree: Path) -> dict:
    """Copy only content blobs located directly by lockfile integrity.

    npm/pacote reads tarballs from cacache by digest, so no index traversal is
    needed.  Only public registry tarballs declared in package-lock.json are
    selected; no other cache entries or local request metadata are copied.
    """
    source = system_npm_cache()
    _require_plain_dir(source, "system npm cache root")
    source_cacache = source / "_cacache"
    _require_plain_dir(source_cacache, "system npm cache _cacache")
    source_content = source_cacache / "content-v2"
    _require_plain_dir(source_content, "system npm cache content-v2")
    required = _required_public_tarballs(tree)
    target = out / "npm-cache"
    if target.exists():
        raise ProbeGap(f"private npm cache already exists: {target}")
    target_cacache = target / "_cacache"
    target_content = target_cacache / "content-v2"
    target_content.mkdir(parents=True)
    by_integrity: dict[str, list[str]] = {}
    for url, integrity in required:
        by_integrity.setdefault(integrity, []).append(url)
    copied_content = 0
    copied_bytes = 0
    missing_content = 0
    verified_integrities = 0
    copied_urls = 0
    for integrity, urls in sorted(by_integrity.items()):
        try:
            algo, encoded = integrity.split("-", 1)
            if algo != "sha512":
                raise ValueError("algorithm")
            digest_hex = base64.b64decode(encoded).hex()
        except (ValueError, TypeError):
            raise ProbeGap(f"invalid lockfile integrity: {integrity}")
        rel = Path("content-v2") / algo / digest_hex[:2] / digest_hex[2:4] / digest_hex[4:]
        for layer in (
            source_content / algo,
            source_content / algo / digest_hex[:2],
            source_content / algo / digest_hex[:2] / digest_hex[2:4],
        ):
            if layer.exists():
                _require_plain_dir(layer, "npm cache content directory")
        src = source_cacache / rel
        if not src.exists():
            missing_content += 1
            continue
        if is_link_like(src):
            raise ProbeGap(f"npm cache content file is link-like: {src}")
        if not src.is_file():
            raise ProbeGap(f"npm cache content path is not a file: {src}")
        raw = src.read_bytes()
        actual = "sha512-" + base64.b64encode(hashlib.sha512(raw).digest()).decode()
        if actual != integrity:
            raise ProbeGap(f"npm cache content integrity mismatch for {urls[0]}")
        verified_integrities += 1
        dst = target_cacache / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if is_link_like(dst.parent):
            raise ProbeGap(f"private npm cache directory is link-like: {dst.parent}")
        shutil.copyfile(src, dst)
        copied_content += 1
        copied_bytes += dst.stat().st_size
        copied_urls += len(urls)

    return {
        "source_cache_read_only": str(source),
        "private_cache": str(target),
        "lock_required_urls": len(required),
        "matched_urls": copied_urls,
        "unique_integrities": len(by_integrity),
        "verified_integrities": verified_integrities,
        "index_read": False,
        "index_files_copied": 0,
        "content_files": copied_content,
        "content_bytes": copied_bytes,
        "missing_content": missing_content,
        "whole_cache_copied": False,
    }


def npm_install(out: Path) -> dict:
    desktop = out / "tree" / "desktop"
    if not (desktop / "package.json").is_file():
        raise ProbeGap("exported desktop tree missing")
    npm_cache = out / "npm-cache"
    if not npm_cache.is_dir():
        raise ProbeGap("private npm cache missing")
    logs = out / "npm-logs"
    logs.mkdir(parents=True, exist_ok=True)
    tmp = out / "tmp"
    tmp.mkdir(exist_ok=True)
    userconfig = out / "npm-userconfig"
    if not userconfig.exists():
        userconfig.write_text("", encoding="utf-8")
    env = dict(os.environ)
    env.update({
        "npm_config_cache": str(npm_cache),
        "npm_config_logs_dir": str(logs),
        "npm_config_userconfig": str(userconfig),
        "npm_config_update_notifier": "false",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_ignore_scripts": "true",
        "NO_COLOR": "1",
        "TEMP": str(tmp),
        "TMP": str(tmp),
        "TMPDIR": str(tmp),
    })
    cmd = [npm_exe(), "ci", "--offline", "--no-audit", "--ignore-scripts", "--no-fund"]
    started = time.time()
    proc = subprocess.run(cmd, cwd=desktop, env=env, capture_output=True, text=True, timeout=1800)
    (logs / "npm-ci.stdout.txt").write_text(proc.stdout, encoding="utf-8")
    (logs / "npm-ci.stderr.txt").write_text(proc.stderr, encoding="utf-8")
    vitest = desktop / "node_modules" / "vitest" / "vitest.mjs"
    info = {
        "cmd": cmd,
        "returncode": proc.returncode,
        "seconds": round(time.time() - started, 2),
        "vitest_present": vitest.is_file(),
        "node_modules_present": (desktop / "node_modules").is_dir(),
    }
    if proc.returncode != 0 or not vitest.is_file():
        info["stderr_tail"] = proc.stderr[-4000:]
        raise ProbeGap(f"npm ci offline failed: {info}")
    return info


def build_backend(repo: Path, out: Path) -> dict:
    backend = out / "backend"
    if backend.exists():
        raise ProbeGap(f"backend directory already exists: {backend}")
    backend.mkdir()
    audit = audit_mod.audit(repo)
    if not audit["all_found"]:
        raise ProbeGap(f"static audit failed: {audit['missing']} {audit['hash_errors']}")
    builtins = wr.build_builtins(repo, backend)
    fixtures = wr.build_fixtures(repo, backend)
    fixtures["builtins"] = builtins
    sources = wr.extract_mainline_sources(repo, backend)
    crate = wr.write_rust_crate(repo, backend, sources)
    build = wr.build_rust(backend, crate)
    return {
        "dir": str(backend),
        "harness": build["binary"],
        "fixtures": fixtures,
        "builtins": builtins,
        "audit": {"all_found": audit["all_found"], "anchor_count": len(audit["anchors"])},
    }


def run_harness(harness: str, packs_root: Path, *args: str) -> dict:
    env = dict(os.environ)
    env.pop("SPK_V2_REFERENCE_OPTICAL", None)
    proc = subprocess.run([harness, str(packs_root), *args], env=env, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise ProbeGap(f"harness exited {proc.returncode}: {proc.stderr[-500:]}")
    return json.loads(proc.stdout)


def run_frontend(out: Path, backend: dict) -> dict:
    tree = out / "tree"
    desktop = tree / "desktop"
    harness = backend["harness"]
    fixtures = backend["fixtures"]
    packs_root = out / "packs-root"
    if packs_root.exists():
        raise ProbeGap(f"packs root already exists in a new batch: {packs_root}")
    packs_root.mkdir(parents=True)
    installed_a = run_harness(harness, packs_root, "install", fixtures["zips"]["A"]["path"],
                              fixtures["builtins"]["path"])
    if not installed_a.get("ok"):
        raise ProbeGap(f"install A failed: {installed_a}")

    test_src = TOOLS / "frontend_integration.test.ts"
    test_dst = desktop / "src" / "state" / "whiteRoute.frontend.test.ts"
    if test_dst.exists():
        raise ProbeGap(f"exported tree unexpectedly already contains the frontend probe test: {test_dst}")
    shutil.copyfile(test_src, test_dst)
    test_hash = sha256_file(test_dst)

    config_path = out / "frontend-config.json"
    observations_path = out / "frontend-observations.json"
    config = {
        "packId": wr.PACK_ID,
        "stock": wr.STOCK,
        "printStock": fixtures.get("print_stock", wr.PRINT_STOCK),
        "harness": harness,
        "packsRoot": str(packs_root),
        "builtins": fixtures["builtins"]["path"],
        "zipB": fixtures["zips"]["B"]["path"],
        "catalogPath": str(tree / "assets" / "FilmStocks" / "StockCatalog.json"),
        "outPath": str(observations_path),
        "versions": wr.VERSIONS,
        "references": wr.REFERENCES,
    }
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    tmp = out / "tmp"
    tmp.mkdir(exist_ok=True)
    env = dict(os.environ)
    env.pop("SPK_V2_REFERENCE_OPTICAL", None)
    env.update({
        "WHITE_ROUTE_FRONTEND_CONFIG": str(config_path),
        "TEMP": str(tmp),
        "TMP": str(tmp),
        "TMPDIR": str(tmp),
        "NO_COLOR": "1",
    })
    cmd = [shutil.which("node") or "node", "node_modules/vitest/vitest.mjs", "run",
           "src/state/whiteRoute.frontend.test.ts"]
    started = time.time()
    proc = subprocess.run(cmd, cwd=desktop, env=env, capture_output=True, text=True, timeout=900)
    (logs / "vitest.stdout.txt").write_text(proc.stdout, encoding="utf-8")
    (logs / "vitest.stderr.txt").write_text(proc.stderr, encoding="utf-8")
    info = {
        "cmd": cmd,
        "returncode": proc.returncode,
        "seconds": round(time.time() - started, 2),
        "test_file_sha256": test_hash,
        "observations_exists": observations_path.is_file(),
    }
    if proc.returncode != 0 or not observations_path.is_file():
        info["stdout_tail"] = proc.stdout[-4000:]
        info["stderr_tail"] = proc.stderr[-4000:]
        raise ProbeGap(f"frontend vitest failed: {info}")
    observations = json.loads(observations_path.read_text(encoding="utf-8"))
    return {"run": info, "observations": observations, "config": config}


def _expected_root(packs_root: str, version: str) -> str:
    return os.path.abspath(os.path.join(packs_root, wr.PACK_ID, version, "files"))


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def _roots_eq(roots, expected: str) -> bool:
    return isinstance(roots, list) and len(roots) == 1 and _same_path(roots[0], expected)


def _roots_any(roots, root_a: str, root_b: str) -> bool:
    return isinstance(roots, list) and len(roots) == 1 and (
        _same_path(roots[0], root_a) or _same_path(roots[0], root_b))


def _events(dispatched, kind):
    return [e for e in dispatched if e.get("kind") == kind]


def verify_observations(observations: dict, packs_root: str, fixtures: dict) -> dict:
    """Independent event-by-event assertions over the recorded frontend run."""
    failures: list[str] = []

    def require(condition, message):
        if not condition:
            failures.append(message)

    a, b = wr.VERSIONS["A"], wr.VERSIONS["B"]
    stock = wr.STOCK
    expected_print = fixtures.get("print_stock", wr.PRINT_STOCK)
    root_a = _expected_root(packs_root, a)
    root_b = _expected_root(packs_root, b)
    payload_a = fixtures["variants"]["A"]["sha256"]
    payload_b = fixtures["variants"]["B"]["sha256"]
    ref_a = wr.REFERENCES["A"]
    ref_b = wr.REFERENCES["B"]

    sim = observations.get("simulated", {})
    require("simulated" in str(sim.get("platform", "")).lower(), "platform port not marked simulated")
    require("simulated" in str(sim.get("host", "")).lower(), "host port not marked simulated")
    require("harness" in str(sim.get("pack", "")).lower(), "pack port not backed by harness")

    pre = observations.get("preconditions", {})
    pre_row = pre.get("list_before_A", {})
    require(pre_row.get("active") == a, "precondition active != A")
    require([r.get("version") for r in pre_row.get("installed", [])] == [a], "precondition installed != [A]")
    require(_same_path(pre.get("root_A", ""), root_a), "precondition root_A mismatch")
    prof_a = pre.get("profile_A", {})
    require(prof_a.get("stock") == stock, "profile A stock mismatch")
    require(prof_a.get("reference_illuminant") == ref_a, "profile A reference mismatch")
    require(prof_a.get("sha256") == payload_a, "profile A installed bytes != fixture A")

    def check_pin(obj, version, label):
        pin = obj.get("sidecar_pin")
        require(pin == {"id": wr.PACK_ID, "version": version}, f"{label}: sidecar pin {pin} != {version}")
        saved = obj.get("saved_sidecar_pin")
        if saved is not None:
            require(saved == {"id": wr.PACK_ID, "version": version}, f"{label}: saved pin {saved} != {version}")

    def check_profile(obj, ref, sha, label):
        prof = obj.get("profile_at_root", {})
        require(prof.get("reference_illuminant") == ref, f"{label}: profile reference {prof.get('reference_illuminant')} != {ref}")
        require(prof.get("sha256") == sha, f"{label}: profile hash mismatch")
        require(prof.get("stock") == stock, f"{label}: profile stock mismatch")

    def check_print(value, label):
        require(value == expected_print, f"{label}: print_stock {value!r} != {expected_print!r}")

    def check_roots_order(events, expected, label):
        seen = [e for e in events if e.get("kind") == "setProfileRoots" and e.get("roots")]
        require(bool(seen), f"{label}: no setProfileRoots with non-empty roots")
        if seen:
            require(_roots_eq(seen[-1].get("roots"), expected),
                    f"{label}: roots {seen[-1].get('roots')} != {[expected]}")
        for e in events:
            roots = e.get("roots")
            if isinstance(roots, list) and roots:
                require(_roots_eq(roots, expected), f"{label}: unexpected roots {roots}")

    def check_reload(name, version, root, ref, sha):
        obj = observations.get(name, {})
        check_pin(obj, version, name)
        check_profile(obj, ref, sha, name)
        ev = obj.get("dispatched", [])
        require(not _events(ev, "open"), f"{name}: open must not be used")
        check_roots_order(ev, root, name)
        roots_idx = [i for i, e in enumerate(ev)
                     if e.get("kind") == "setProfileRoots" and _roots_eq(e.get("roots"), root)]
        params_idx = [i for i, e in enumerate(ev) if e.get("kind") == "setParams"]
        require(bool(roots_idx) and bool(params_idx), f"{name}: missing setProfileRoots/setParams")
        if roots_idx and params_idx:
            require(roots_idx[0] < params_idx[0], f"{name}: roots not set before setParams")
            params = ev[params_idx[0]]
            require(params.get("session") == obj.get("session_before"), f"{name}: session changed")
            delta = params.get("delta") or {}
            require(delta.get("film_stock") == stock, f"{name}: film_stock mismatch")
            check_print(delta.get("print_stock"), f"{name}: delta print_stock")
            require(_roots_eq(params.get("roots"), root), f"{name}: params roots mismatch")
        require(obj.get("session_after") == obj.get("session_before"), f"{name}: session_after != session_before")

    def check_choose(name, root, version, ref, sha):
        obj = observations.get(name, {})
        check_pin(obj, version, name)
        check_profile(obj, ref, sha, name)
        ev = obj.get("dispatched", [])
        check_roots_order(ev, root, name)
        roots_idx = [i for i, e in enumerate(ev)
                     if e.get("kind") == "setProfileRoots" and _roots_eq(e.get("roots"), root)]
        params_idx = [i for i, e in enumerate(ev) if e.get("kind") == "setParams"]
        require(bool(roots_idx) and bool(params_idx), f"{name}: missing setProfileRoots/setParams")
        if roots_idx and params_idx:
            require(roots_idx[0] < params_idx[0], f"{name}: roots not set before setParams")
            params = ev[params_idx[0]]
            require(params.get("session") == obj.get("session_before"), f"{name}: session changed")
            delta = params.get("delta") or {}
            require(delta.get("film_stock") == stock, f"{name}: film_stock mismatch")
            check_print(delta.get("print_stock"), f"{name}: delta print_stock")
            require(_roots_eq(params.get("roots"), root), f"{name}: params roots mismatch")
        require(obj.get("session_after") == obj.get("session_before"), f"{name}: session_after != session_before")

    def check_open(name, photo, version, root, ref, sha):
        obj = observations.get(name, {})
        check_pin(obj, version, name)
        check_profile(obj, ref, sha, name)
        ev = obj.get("dispatched", [])
        opens = _events(ev, "open")
        require(len(opens) == 1, f"{name}: expected one open, got {len(opens)}")
        require(not _events(ev, "setParams"), f"{name}: open path must not use setParams")
        check_roots_order(ev, root, name)
        roots_idx = [i for i, e in enumerate(ev)
                     if e.get("kind") == "setProfileRoots" and _roots_eq(e.get("roots"), root)]
        open_idx = [i for i, e in enumerate(ev) if e.get("kind") == "open"]
        require(bool(roots_idx), f"{name}: no setProfileRoots with expected root")
        if roots_idx and open_idx:
            require(roots_idx[0] < open_idx[0], f"{name}: roots not set before open")
        if opens:
            require(opens[0].get("path") == photo, f"{name}: wrong open path")
            require(_roots_eq(opens[0].get("roots"), root), f"{name}: open roots mismatch")
            params = opens[0].get("params") or {}
            require(params.get("film_stock") == stock, f"{name}: open film_stock mismatch")
            check_print(params.get("print_stock"), f"{name}: open print_stock")

    check_choose("photo1_choose_A", root_a, a, ref_a, payload_a)
    check_reload("photo1_same_session_reload_A", a, root_a, ref_a, payload_a)
    check_choose("photo2_choose_B", root_b, b, ref_b, payload_b)
    check_open("open_photo1_A", "/owned/photo1.dng", a, root_a, ref_a, payload_a)
    check_open("open_photo2_B", "/owned/photo2.dng", b, root_b, ref_b, payload_b)
    check_open("reopen_photo1_A", "/owned/photo1.dng", a, root_a, ref_a, payload_a)
    check_open("reopen_photo2_B", "/owned/photo2.dng", b, root_b, ref_b, payload_b)
    check_reload("photo2_same_session_reload_B", b, root_b, ref_b, payload_b)

    reselect = observations.get("same_name_reselect_photo1", {})
    check_pin(reselect, a, "same_name_reselect_photo1")
    ev = reselect.get("dispatched", [])
    for e in ev:
        roots = e.get("roots")
        if isinstance(roots, list) and roots:
            require(_roots_eq(roots, root_a), f"same_name_reselect_photo1: unexpected roots {roots}")
    require(not any(e.get("kind") == "open" and _roots_eq(e.get("roots"), root_b) for e in ev),
            "same_name_reselect_photo1: opened B")

    adjust = observations.get("adjust_photo1", {})
    check_pin(adjust, a, "adjust_photo1")
    ev = adjust.get("dispatched", [])
    require(bool(_events(ev, "renderView") or _events(ev, "render")), "adjust_photo1: no render dispatched")
    for e in ev:
        roots = e.get("roots")
        if isinstance(roots, list) and roots:
            require(_roots_eq(roots, root_a), f"adjust_photo1: unexpected roots {roots}")

    final_row = (observations.get("final_list") or {}).get("packs", [])
    final_row = next((p for p in final_row if p.get("id") == wr.PACK_ID), None)
    require(final_row is not None and final_row.get("active") == b, "final list active != B")
    require([r.get("version") for r in (final_row or {}).get("installed", [])] == [b, a],
            "final list installed != [B, A]")
    saved1 = observations.get("saved_photo1") or {}
    saved2 = observations.get("saved_photo2") or {}
    require((saved1.get("packs") or {}).get("film") == {"id": wr.PACK_ID, "version": a}, "saved photo1 pin != A")
    require((saved2.get("packs") or {}).get("film") == {"id": wr.PACK_ID, "version": b}, "saved photo2 pin != B")
    reopen_after = observations.get("reopen_after_restart", {})
    require((reopen_after.get("catalog_pack_after_restart") or {}).get("version") == b,
            "restart catalog pack != B")
    require(reopen_after.get("saved_photo1_pin") == {"id": wr.PACK_ID, "version": a},
            "restart saved photo1 pin != A")

    for label in ("host_events_initial", "host_events_restarted"):
        for e in observations.get(label, []):
            roots = e.get("roots")
            if e.get("kind") in ("open", "setParams"):
                params = e.get("params") or e.get("delta") or {}
                if params.get("film_stock") == stock:
                    require(_roots_any(roots, root_a, root_b),
                            f"{label}: pack-stock {e.get('kind')} roots {roots}")
                    check_print(params.get("print_stock"), f"{label}: pack-stock print_stock")
            if isinstance(roots, list) and roots:
                require(_roots_any(roots, root_a, root_b), f"{label}: unexpected roots {roots}")

    if failures:
        raise AssertionError("frontend observation assertions failed:\n" + "\n".join(failures))
    return {
        "all_assertions_passed": True,
        "checks": [
            "simulated_ports_labeled",
            "installed_roots_and_profiles_match_fixture_bytes",
            "photo1_choose_A_roots_before_params_both_stocks_fixed_paper",
            "photo1_same_session_reload_A_no_open_session_and_order",
            "photo2_choose_B_roots_before_params_both_stocks_fixed_paper",
            "open_photo1_A_and_photo2_B_distinct_roots_before_open_fixed_paper",
            "reopen_after_restart_A_and_B_fixed_paper",
            "same_name_reselect_keeps_old_pin_A",
            "adjust_photo1_keeps_pin_A",
            "photo2_same_session_reload_B_no_open_session_and_order",
            "final_registry_state_B_and_A_retained",
            "host_events_root_and_paper_consistency",
        ],
    }


def run_checks(out: Path, repo: Path) -> dict:
    export_info = export_tree(repo, out)
    cache_info = copy_npm_cache(out, out / "tree")
    install_info = npm_install(out)
    backend = build_backend(repo, out)
    frontend = run_frontend(out, backend)
    checks = verify_observations(frontend["observations"], str(out / "packs-root"),
                                 backend["fixtures"])
    evidence = {
        "format": FORMAT,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo_head": audit_mod.git(repo, "rev-parse", "HEAD").decode().strip(),
        "mainline": audit_mod.MAINLINE,
        "export": export_info,
        "npm_cache": cache_info,
        "npm_install": install_info,
        "backend": {
            "harness": backend["harness"],
            "audit": backend["audit"],
            "fixtures": backend["fixtures"],
        },
        "frontend_run": frontend["run"],
        "config": frontend["config"],
        "observations": frontend["observations"],
        "observation_assertions": checks,
        "unproven": [
            "real desktop or Tauri window",
            "real clearroll-host process or Vulkan/GPU",
            "live same-process engine setup_cache residency and eviction",
            "cold/hot table build, preview or export",
            "user-profile installation, real user incidence or official pack signing",
        ],
        "verdict": "frontend_dispatch_observed_with_simulated_ports_live_host_residency_unproven",
        "supported_path_fully_established": False,
    }
    evidence_path = out / "frontend-evidence.json"
    raw = json.dumps(evidence, ensure_ascii=True, indent=2, sort_keys=True).encode("utf-8")
    evidence_path.write_bytes(raw)
    receipt = {
        "format": FORMAT,
        "evidence": str(evidence_path),
        "evidence_sha256": sha256_bytes(raw),
        "checks_passed": True,
        "verdict": evidence["verdict"],
        "supported_path_fully_established": False,
        "unproven": evidence["unproven"],
    }
    receipt_path = out / "frontend-receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=True, indent=2, sort_keys=True), encoding="utf-8")
    return receipt


def verify(out: Path, repo: Path) -> int:
    out = check_out_dir(out, repo)
    receipt = run_checks(out, repo)
    print(json.dumps(receipt, ensure_ascii=True, sort_keys=True))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(audit_mod.ROOT))
    sub = parser.add_subparsers(dest="command", required=True)
    p_verify = sub.add_parser("verify", help="verify a brand-new empty output root")
    p_verify.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    raw_out = Path(args.out)
    try:
        return verify(raw_out, repo)
    except (ProbeGap, AssertionError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
