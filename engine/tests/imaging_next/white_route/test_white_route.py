"""Static, fixture and portable-entry tests for CR396-STAGE2 #404 WHITE-CACHE.

These tests do not compile, run npm or touch a device.  Gated dynamic evidence
is produced by white_route.py verify and frontend_probe.py verify.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "engine" / "tools" / "imaging_next" / "white_route"
TESTS = ROOT / "engine" / "tests" / "imaging_next" / "white_route"
sys.path.insert(0, str(TOOLS))
import mainline_audit as audit_mod  # noqa: E402
import white_route as wr  # noqa: E402
import frontend_probe as fp  # noqa: E402


def temp_root():
    base = os.environ.get("WHITE_ROUTE_TEST_ROOT")
    if base:
        Path(base).mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(dir=base)
    return tempfile.TemporaryDirectory()


class StaticAuditTests(unittest.TestCase):
    def test_mainline_anchors_hashes_and_scope(self):
        result = audit_mod.audit(ROOT)
        self.assertTrue(result["all_found"], (result["missing"], result["hash_errors"]))
        self.assertEqual(len(result["anchors"]), len(audit_mod.ANCHORS))
        self.assertEqual(len(result["hashes"]), len(audit_mod.SOURCE_SHA256))
        scope = audit_mod.scope_identity(ROOT)
        self.assertTrue(scope["identical"])
        self.assertEqual(scope["different_files"], [])
        self.assertIn("desktop/src/state/session.ts", scope["desktop_host_different"])
        self.assertIn("desktop/src/state/sessionRuntime.ts", scope["desktop_host_different"])
        self.assertIn("engine/host/main.cpp", scope["desktop_host_different"])
        illum = audit_mod.baked_illuminants(ROOT)
        self.assertTrue(illum["has_d55"] and illum["has_d65"])
        self.assertFalse(illum["has_d99"])
        self.assertTrue(illum["expected_present"] and illum["no_extra"])
        builtins = audit_mod.builtin_stocks(ROOT)
        self.assertNotIn(wr.STOCK, builtins)
        self.assertIn(wr.BASE_STOCK, builtins)
        self.assertGreaterEqual(len(builtins), 40)

    def test_mutated_sources_are_rejected(self):
        pv = audit_mod.git_show(ROOT, "desktop/src-tauri/src/packs/pack_validate.rs").decode()
        mutated_pv = pv.replace(
            'if text(info, "stock") != Some(stem)',
            'if text(info, "stock") != Some(stem) || info.get("reference_illuminant").is_some()',
            1,
        )
        result = audit_mod.audit(ROOT, overrides={
            "desktop/src-tauri/src/packs/pack_validate.rs": mutated_pv,
        })
        self.assertFalse(result["all_found"])
        self.assertIn("validate_profile_ignores_reference_illuminant", result["missing"])

        runtime = audit_mod.git_show(ROOT, "desktop/src/state/sessionRuntime.ts").decode()
        mutated_runtime = runtime.replace(
            "Object.assign(d.delta, { film_stock: want.filmStock, print_stock: want.printStock });",
            "Object.assign(d.delta, { film_stock: want.filmStock });",
            1,
        )
        result2 = audit_mod.audit(ROOT, overrides={
            "desktop/src/state/sessionRuntime.ts": mutated_runtime,
        })
        self.assertFalse(result2["all_found"])
        self.assertIn("desktop_reload_sends_both_stocks", result2["missing"])


class FixtureTests(unittest.TestCase):
    def test_fixture_pair_and_boundary_packs(self):
        with temp_root() as td:
            out = Path(td) / "run"
            out.mkdir()
            fixtures = wr.build_fixtures(ROOT, out)
            self.assertEqual(fixtures["print_stock"], wr.PRINT_STOCK)
            payloads = {k: Path(v).read_bytes() for k, v in fixtures["payloads"].items()}
            a_doc = wr.strict_json(payloads["A"])
            b_doc = wr.strict_json(payloads["B"])
            base_doc = wr.strict_json(payloads["builtin"])
            self.assertEqual(a_doc["info"]["stock"], wr.STOCK)
            self.assertEqual(b_doc["info"]["stock"], wr.STOCK)
            self.assertEqual(a_doc["info"]["reference_illuminant"], "D55")
            self.assertEqual(b_doc["info"]["reference_illuminant"], "D65")
            self.assertEqual(a_doc["data"], b_doc["data"])
            self.assertEqual(a_doc["metadata"], b_doc["metadata"])
            self.assertEqual(
                wr.change_field(payloads["B"], "reference_illuminant", "D65", "D55"),
                payloads["A"],
            )
            self.assertEqual(
                wr.change_field(payloads["A"], "stock", wr.STOCK, wr.BASE_STOCK),
                payloads["builtin"],
            )
            self.assertEqual(base_doc["info"]["stock"], wr.BASE_STOCK)
            missing = wr.strict_json(payloads["missing_ref"])
            self.assertNotIn("reference_illuminant", missing["info"])
            self.assertEqual(missing["info"]["stock"], wr.MISSING_STOCK)
            unknown = wr.strict_json(payloads["unknown_ref"])
            self.assertEqual(unknown["info"]["stock"], wr.UNKNOWN_STOCK)
            self.assertEqual(unknown["info"]["reference_illuminant"], "D99")
            self.assertIn("derived_from", wr.strict_json(payloads["alias"]))
            self.assertEqual(wr.strict_json(payloads["bad_grid"])["data"]["wavelengths"][0], 381.0)
            self.assertLess(len(payloads["A"]), 4 * 1024 * 1024)

            for name in ("A", "B", "missing_ref_pack", "unknown_ref_pack"):
                meta = fixtures["zips"][name]
                with zipfile.ZipFile(meta["path"]) as zf:
                    names = zf.namelist()
                    self.assertEqual(len(names), 2)
                    self.assertEqual(names[0], "manifest.json")
                    self.assertTrue(names[1].startswith("files/"))
                    self.assertEqual(zf.comment, b"")
                    for info in zf.infolist():
                        self.assertNotIn("\\", info.filename)
                        self.assertFalse(info.filename.startswith("/"))
                self.assertEqual(meta["sha256"], hashlib.sha256(Path(meta["path"]).read_bytes()).hexdigest())
            self.assertEqual(fixtures["zips"]["A"]["manifest"]["id"], wr.PACK_ID)
            self.assertEqual(fixtures["zips"]["missing_ref_pack"]["manifest"]["id"], wr.MISSING_ID)
            self.assertEqual(fixtures["zips"]["unknown_ref_pack"]["manifest"]["id"], wr.UNKNOWN_ID)
            self.assertEqual(fixtures["zips"]["A_changed"]["manifest"]["version"], wr.VERSIONS["A"])
            self.assertNotEqual(fixtures["zips"]["A_changed"]["sha256"], fixtures["zips"]["A"]["sha256"])
            self.assertEqual(fixtures["zips"]["wrong_size"]["manifest"]["files"][0]["size"],
                             len(payloads["A"]) + 1)
            self.assertEqual(fixtures["zips"]["wrong_hash"]["manifest"]["files"][0]["sha256"], "0" * 64)

    def test_builtins_exclude_synthetic_stock(self):
        with temp_root() as td:
            out = Path(td)
            info = wr.build_builtins(ROOT, out)
            names = json.loads(Path(info["path"]).read_text(encoding="utf-8"))
            self.assertNotIn(wr.STOCK, names)
            self.assertIn(wr.BASE_STOCK, names)
            self.assertEqual(info["count"], len(names))


class ExtractionTests(unittest.TestCase):
    def test_extraction_is_verbatim_and_crate_uses_mainline_blocks(self):
        with temp_root() as td:
            out = Path(td)
            sources = wr.extract_mainline_sources(ROOT, out)
            for path, expected in sources["rust_hashes"].items():
                self.assertEqual(expected, audit_mod.SOURCE_SHA256[path], path)
            self.assertIn("#[derive(serde::Deserialize)]\npub struct PackRefInput {",
                          sources["pack_ref_input"])
            self.assertIn("installed_manifest_if_usable(root, packs, &r.id, &r.version)",
                          sources["profile_roots_fn"])
            self.assertTrue(sources["profile_roots_fn"].rstrip().endswith("}"))
            crate = wr.write_rust_crate(ROOT, out, sources)
            cargo = (Path(crate["crate"]) / "Cargo.toml").read_text(encoding="utf-8")
            self.assertIn(f'version = "{wr.EXPECTED_DESKTOP_VERSION}"', cargo)
            for pin in ('serde = { version = "=1.0.230"',
                        'serde_json = { version = "=1.0.157"',
                        'semver = "=1.0.28"', 'sha2 = "=0.11.3"',
                        'log = "=0.4.35"', 'zip = { version = "=9.9.0"',
                        'tokio = { version = "=1.54.2"'):
                self.assertIn(pin, cargo)
            mod = (Path(sources["packs_src"]) / "mod.rs").read_text(encoding="utf-8")
            self.assertIn("use self::pack_registry::{installed_manifest_if_usable, read_index};", mod)
            self.assertIn("pub(crate) fn profile_roots(root: &Path", mod)
            self.assertIn("pub struct PackRefInput", mod)
            self.assertIn("pub mod pack_lut", mod)
            self.assertIn("pub mod portrait", mod)
            harness = (Path(sources["packs_src"]) / "harness.rs").read_text(encoding="utf-8")
            self.assertEqual(harness, (TOOLS / "harness.rs").read_text(encoding="utf-8"))
            for name, path in (
                ("pack_validate.rs", "desktop/src-tauri/src/packs/pack_validate.rs"),
                ("pack_install.rs", "desktop/src-tauri/src/packs/pack_install.rs"),
                ("pack_registry.rs", "desktop/src-tauri/src/packs/pack_registry.rs"),
            ):
                self.assertEqual((Path(sources["packs_src"]) / name).read_bytes(),
                                 audit_mod.git_show(ROOT, path))
            self.assertEqual((Path(sources["rust_src"]) / "pack_install_job.rs").read_bytes(),
                             audit_mod.git_show(ROOT, "desktop/src-tauri/src/pack_install_job.rs"))


class PortabilityTests(unittest.TestCase):
    def test_git_preserves_empty_values_after_environment_restoration(self):
        key = "WHITE_ROUTE_EMPTY_TEST"
        with mock.patch.dict(os.environ, {key: ""}):
            with mock.patch.dict(os.environ, {key: "temporary"}):
                pass
            with mock.patch.object(subprocess, "check_output", return_value=b"tree") as launch:
                self.assertEqual(audit_mod.git(ROOT, "rev-parse", "HEAD"), b"tree")
            # Inspect only the synthetic key. Never print a subprocess environment.
            snapshot = launch.call_args.kwargs.get("env", {})
            self.assertEqual(snapshot.get(key), "")

    COMMITTED = [
        TOOLS / "README.md",
        TOOLS / "mainline_audit.py",
        TOOLS / "white_route.py",
        TOOLS / "frontend_probe.py",
        TOOLS / "harness.rs",
        TOOLS / "probe_profile.cpp",
        TOOLS / "probe_setup_key.cpp",
        TOOLS / "frontend_integration.test.ts",
        TESTS / "test_white_route.py",
        TESTS / "test_frontend_probe.py",
        ROOT / "docs" / "imaging-next" / "WHITE-ROUTE.md",
    ]
    FORBIDDEN = [
        re.compile(r"\b[A-Z]:\\"),
        re.compile(r"\b[A-Z]:/"),
        re.compile(r"\brun_[0-9a-f]{8,}\b"),
        re.compile("/" + "home/"),
        re.compile("/" + "Users/"),
    ]

    def test_no_local_absolute_paths_or_run_ids(self):
        for path in self.COMMITTED:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for pattern in self.FORBIDDEN:
                self.assertIsNone(pattern.search(text), f"{path}: {pattern.pattern}")

    def test_tools_do_not_depend_on_external_contract_or_fake_fields(self):
        wr_text = (TOOLS / "white_route.py").read_text(encoding="utf-8")
        fp_text = (TOOLS / "frontend_probe.py").read_text(encoding="utf-8")
        test_text = (TOOLS / "frontend_integration.test.ts").read_text(encoding="utf-8")
        for text, name in ((wr_text, "white_route.py"), (fp_text, "frontend_probe.py")):
            self.assertNotIn("R1.py", text, name)
            self.assertNotIn("--contract", text, name)
            self.assertNotIn("same-engine-and-resident-key", text, name)
            self.assertNotIn("normalized", text, name)
            self.assertNotIn("last_photo", text, name)
            self.assertNotIn("ReplayAdapter", text, name)
        self.assertIn("supported_path_fully_established", fp_text)
        self.assertNotIn("sessionStore.setState", test_text)
        self.assertIn("installHostPort", test_text)
        self.assertIn("installPackPort", test_text)
        self.assertIn("simulated", test_text.lower())
        self.assertIn("harness", test_text.lower())

    def test_readme_and_doc_relative_links_resolve(self):
        for path in (TOOLS / "README.md", ROOT / "docs" / "imaging-next" / "WHITE-ROUTE.md"):
            text = path.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)]+)\)", text):
                if target.startswith(("http://", "https://", "#")):
                    continue
                self.assertNotIn("E:", target, f"{path}: {target}")
                resolved = (path.parent / target.split("#")[0]).resolve()
                self.assertTrue(resolved.exists(), f"{path}: {target} -> {resolved}")

    def test_frontend_export_paths_and_npm_helper(self):
        self.assertIn("desktop", fp.EXPORT_PATHS)
        self.assertIn("assets", fp.EXPORT_PATHS)
        self.assertIn("scripts", fp.EXPORT_PATHS)
        self.assertIn("schema", fp.EXPORT_PATHS)
        self.assertTrue(any("fonts" in item for item in fp.EXPORT_PATHS))
        self.assertTrue(callable(fp.npm_exe))

    def test_frontend_only_verify_and_negative_controls(self):
        with temp_root() as td:
            out = Path(td) / "old-batch"
            (out / "packs-root").mkdir(parents=True)
            (out / "tree" / "desktop" / "src" / "state").mkdir(parents=True)
            (out / "backend").mkdir(parents=True)
            sentinels = {
                out / "sentinel.txt": b"keep",
                out / "packs-root" / "sentinel.bin": b"keep-packs",
                out / "tree" / "desktop" / "src" / "state" / "whiteRoute.frontend.test.ts": b"keep-test",
                out / "backend" / "backend-info.json": b"keep-backend",
            }
            for path, data in sentinels.items():
                path.write_bytes(data)
            before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sentinels}
            with self.assertRaises(fp.ProbeGap):
                fp.check_out_dir(out, ROOT)
            with self.assertRaises(fp.ProbeGap):
                fp.verify(out, ROOT)
            after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sentinels}
            self.assertEqual(before, after)
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             sorted(["sentinel.txt", "packs-root", "tree", "backend"]))

            inside = ROOT / "engine" / "tests" / "_white_route_negative_control"
            self.assertFalse(inside.exists())
            with self.assertRaises(fp.ProbeGap):
                fp.check_out_dir(inside, ROOT)
            self.assertFalse(inside.exists())
            cli_inside = subprocess.run(
                [sys.executable, "-B", str(TOOLS / "frontend_probe.py"), "verify", "--out", str(inside)],
                capture_output=True, text=True, timeout=60)
            self.assertNotEqual(cli_inside.returncode, 0)
            self.assertFalse(inside.exists())

            link_out = Path(td) / "link-out"
            link_out.mkdir()
            with mock.patch.object(fp, "is_link_like", side_effect=lambda p: Path(p) == link_out):
                with self.assertRaises(fp.ProbeGap):
                    fp.check_out_dir(link_out, ROOT)
            self.assertEqual(list(link_out.iterdir()), [])

            existing_file = Path(td) / "file.txt"
            existing_file.write_text("sentinel", encoding="utf-8")
            with self.assertRaises(fp.ProbeGap):
                fp.check_out_dir(existing_file, ROOT)
            self.assertEqual(existing_file.read_text(encoding="utf-8"), "sentinel")

            cli = [sys.executable, "-B", str(TOOLS / "frontend_probe.py")]
            bad = subprocess.run(cli + ["verify", "--out", str(out)], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(before, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sentinels})
            for removed in ("prepare", "install", "run"):
                proc = subprocess.run(cli + [removed, "--out", str(out)], capture_output=True, text=True, timeout=60)
                self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(before, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sentinels})

    def test_selective_npm_cache_copy(self):
        import base64
        import hashlib
        from unittest import mock
        with temp_root() as td:
            base = Path(td)
            tree = base / "tree"
            (tree / "desktop").mkdir(parents=True)
            payload = b"needed-bytes"
            integrity = "sha512-" + base64.b64encode(hashlib.sha512(payload).digest()).decode()
            url = "https://registry.npmjs.org/needed/-/needed-1.0.0.tgz"
            (tree / "desktop" / "package-lock.json").write_text(json.dumps({
                "packages": {
                    "": {},
                    "node_modules/needed": {"resolved": url, "integrity": integrity},
                }
            }), encoding="utf-8")
            source = base / "source-cache"
            hex_digest = base64.b64decode(integrity.split("-", 1)[1]).hex()
            needed_content = source / "_cacache" / "content-v2" / "sha512" / hex_digest[:2] / hex_digest[2:4] / hex_digest[4:]
            needed_content.parent.mkdir(parents=True)
            needed_content.write_bytes(payload)
            unneeded = source / "_cacache" / "content-v2" / "sha512" / "00" / "00" / ("0" * 124)
            unneeded.parent.mkdir(parents=True)
            unneeded.write_bytes(b"unneeded-bytes")
            out = base / "out"
            out.mkdir()
            old = os.environ.get("WHITE_ROUTE_NPM_CACHE")
            os.environ["WHITE_ROUTE_NPM_CACHE"] = str(source)
            try:
                info = fp.copy_npm_cache(out, tree)
            finally:
                if old is None:
                    os.environ.pop("WHITE_ROUTE_NPM_CACHE", None)
                else:
                    os.environ["WHITE_ROUTE_NPM_CACHE"] = old
            self.assertFalse(info["whole_cache_copied"])
            self.assertEqual(info["matched_urls"], 1)
            self.assertFalse(info["index_read"])
            self.assertEqual(info["index_files_copied"], 0)
            self.assertEqual(info["content_files"], 1)
            self.assertEqual(info["content_bytes"], len(payload))
            self.assertEqual(info["verified_integrities"], 1)
            self.assertFalse((out / "npm-cache" / "_cacache" / "index-v5").exists())
            copied_content = out / "npm-cache" / "_cacache" / "content-v2" / "sha512" / hex_digest[:2] / hex_digest[2:4] / hex_digest[4:]
            self.assertEqual(copied_content.read_bytes(), payload)
            self.assertFalse((out / "npm-cache" / "_cacache" / "content-v2" / "sha512" / "00").exists())

            bad_tree = base / "bad-tree"
            (bad_tree / "desktop").mkdir(parents=True)
            (bad_tree / "desktop" / "package-lock.json").write_text(json.dumps({
                "packages": {"node_modules/x": {
                    "resolved": "https://example.invalid/x-1.0.0.tgz",
                    "integrity": integrity,
                }}
            }), encoding="utf-8")
            with self.assertRaises(fp.ProbeGap):
                fp.copy_npm_cache(base / "bad-out", bad_tree)

            link_out = base / "link-cache-out"
            link_out.mkdir()
            algo_dir = source / "_cacache" / "content-v2" / "sha512"
            old = os.environ.get("WHITE_ROUTE_NPM_CACHE")
            os.environ["WHITE_ROUTE_NPM_CACHE"] = str(source)
            try:
                with mock.patch.object(fp, "is_link_like", side_effect=lambda p: Path(p) == algo_dir):
                    with self.assertRaises(fp.ProbeGap):
                        fp.copy_npm_cache(link_out, tree)
            finally:
                if old is None:
                    os.environ.pop("WHITE_ROUTE_NPM_CACHE", None)
                else:
                    os.environ["WHITE_ROUTE_NPM_CACHE"] = old
            root_out = base / "link-root-out"
            root_out.mkdir()
            old = os.environ.get("WHITE_ROUTE_NPM_CACHE")
            os.environ["WHITE_ROUTE_NPM_CACHE"] = str(source)
            try:
                with mock.patch.object(fp, "is_link_like", side_effect=lambda p: Path(p) == source):
                    with self.assertRaises(fp.ProbeGap):
                        fp.copy_npm_cache(root_out, tree)
            finally:
                if old is None:
                    os.environ.pop("WHITE_ROUTE_NPM_CACHE", None)
                else:
                    os.environ["WHITE_ROUTE_NPM_CACHE"] = old

    def test_link_like_rejection(self):
        from unittest import mock
        with temp_root() as td:
            base = Path(td)
            target = base / "target"
            target.write_text("sentinel", encoding="utf-8")
            self.assertFalse(fp.is_link_like(target))
            candidate = base / "link-like"
            candidate.mkdir()
            with mock.patch.object(fp, "is_link_like", side_effect=lambda p: Path(p) == candidate):
                with self.assertRaises(fp.ProbeGap):
                    fp.check_out_dir(candidate, ROOT)
            parent = base / "link-parent"
            parent.mkdir()
            child = parent / "out"
            with mock.patch.object(fp, "is_link_like", side_effect=lambda p: Path(p) == parent):
                with self.assertRaises(fp.ProbeGap):
                    fp.check_out_dir(child, ROOT)
            self.assertFalse(child.exists())
            self.assertEqual(target.read_text(encoding="utf-8"), "sentinel")


class RootPathTests(unittest.TestCase):
    def test_expected_root_and_same_path(self):
        root = Path(tempfile.gettempdir()) / "wr-root"
        left = wr.expected_root(root, "1.0.0")
        self.assertTrue(wr.same_path(left, left))
        self.assertTrue(wr.same_path(left, left.replace("\\", "/")))
        self.assertFalse(wr.same_path(left, wr.expected_root(root, "2.0.0")))


if __name__ == "__main__":
    unittest.main()
