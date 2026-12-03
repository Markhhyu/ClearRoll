"""Offline checks for the signed pack-publisher helper."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZipInfo

TOOL = Path(__file__).with_name("build-pack-index.py")


@unittest.skipUnless(shutil.which("openssl"), "requires OpenSSL Ed25519 support")
class BuildPackIndexTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name) / "site"
        self.packs = self.root / "packs"
        self.packs.mkdir(parents=True)
        self.private = self.root.parent / "test-only-key.pem"
        self.public = self.root.parent / "test-only-public.pem"
        self.openssl("genpkey", "-algorithm", "Ed25519", "-out", self.private)
        self.openssl("pkey", "-in", self.private, "-pubout", "-out", self.public)

    def openssl(self, *args):
        return subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True)

    def run_tool(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return r

    def fixture(self, name="preset.zip", version="1.0.0", *, bad_hash=False, payload=b"{}"):
        manifest = {
            "schemaVersion": 1, "id": "org.clearroll.fixture", "name": "测试",
            "kind": "preset", "version": version, "app": ">=2.3 <3", "license": "MIT",
            "author": {"name": "Test"}, "description": "Fixture",
            "provenance": {"status": "unsourced", "source": "none", "method": "Test"},
            "files": [{"path": "files/preset.json", "size": len(payload),
                       "sha256": "0" * 64 if bad_hash else hashlib.sha256(payload).hexdigest()}],
        }
        with ZipFile(self.packs / name, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest).encode())
            z.writestr("files/preset.json", payload)

    def build(self, ok=True):
        return self.run_tool("build", self.root, "--signing-key", self.private, ok=ok)

    def verify(self, ok=True):
        return self.run_tool("verify", self.root, "--public-key", self.public, ok=ok)

    def test_exact_bytes_signing_and_deterministic_semver_order(self):
        self.fixture("first.zip", "1.2.0")
        self.fixture("second.zip", "1.10.0")
        result = self.build()
        self.assertRegex(result.stdout, r"CLEARROLL_PACK_INDEX_PUBLIC_KEY=[0-9a-f]{64}")
        index, sig = self.root / "index.json", self.root / "index.json.sig"
        before = index.read_bytes(), sig.read_bytes()
        self.assertEqual(len(before[1]), 64)
        self.assertEqual([p["version"] for p in json.loads(before[0])["packs"]], ["1.2.0", "1.10.0"])
        self.verify()
        self.build()
        self.assertEqual((index.read_bytes(), sig.read_bytes()), before)
        index.write_bytes(before[0] + b" ")
        self.assertIn("signature", self.verify(ok=False).stderr)

    def test_payload_hash_duplicate_precedence_and_immutable_archives(self):
        self.fixture(bad_hash=True)
        self.assertIn("SHA-256", self.build(ok=False).stderr)
        self.fixture()
        self.fixture("duplicate.zip", "1.0.0+other")
        self.assertIn("duplicate", self.build(ok=False).stderr)
        (self.packs / "duplicate.zip").unlink()
        self.build()
        self.fixture(payload=b'{"different":true}')
        self.assertIn("immutable", self.build(ok=False).stderr)
        self.assertIn("does not match", self.verify(ok=False).stderr)

    def test_rejects_shipping_the_private_key(self):
        local_key = self.root / "test-only-private.pem"
        shutil.copyfile(self.private, local_key)
        self.fixture()
        self.assertIn("outside", self.run_tool("build", self.root, "--signing-key", local_key, ok=False).stderr)

    def test_rejects_special_zip_members_and_wrong_key(self):
        self.fixture()
        link = ZipInfo("files/bad-link")
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        with ZipFile(self.packs / "preset.zip", "a") as z:
            z.writestr(link, "files/preset.json")
        self.assertIn("special ZIP member", self.build(ok=False).stderr)
        self.fixture()
        self.build()
        wrong_private = self.root.parent / "wrong-test-key.pem"
        self.openssl("genpkey", "-algorithm", "Ed25519", "-out", wrong_private)
        self.openssl("pkey", "-in", wrong_private, "-pubout", "-out", self.public)
        self.assertIn("signature", self.verify(ok=False).stderr)
