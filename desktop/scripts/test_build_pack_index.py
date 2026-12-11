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


def find_openssl():
    exe = shutil.which("openssl")
    if exe:
        return exe
    if sys.platform == "win32":
        git_exe = shutil.which("git")
        if git_exe:
            candidate = Path(git_exe).resolve().parents[1] / "usr" / "bin" / "openssl.exe"
            if candidate.is_file():
                return str(candidate)
    return None


@unittest.skipUnless(find_openssl(), "requires OpenSSL Ed25519 support")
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
        return subprocess.run([find_openssl(), *map(str, args)], check=True, capture_output=True)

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

    def test_supports_model_kind_and_custom_url_prefix(self):
        onnx_bytes = b"ONNX" + b"\x00" * 2048
        model_json = json.dumps({
            "task": "subject-segmentation",
            "file": "isnet-general-use-fp16.onnx",
            "precision": "fp16",
        }).encode()
        dll_stub = b"MZ\x90\x00" + b"\x00" * 2044
        manifest = {
            "schemaVersion": 1, "id": "app.spektralab.model.isnet-general-use",
            "name": "ISNet Subject Segmentation (FP16)", "kind": "model",
            "version": "1.0.0", "app": ">=3 <4", "license": "Apache-2.0",
            "author": {"name": "ClearRoll contributors"},
            "description": "Optional subject segmentation model.",
            "provenance": {"status": "measured", "source": "IS-Net", "method": "fp16"},
            "files": [
                {"path": "files/model.json", "size": len(model_json), "sha256": hashlib.sha256(model_json).hexdigest()},
                {"path": "files/isnet-general-use-fp16.onnx", "size": len(onnx_bytes), "sha256": hashlib.sha256(onnx_bytes).hexdigest()},
                {"path": "files/onnxruntime.dll", "size": len(dll_stub), "sha256": hashlib.sha256(dll_stub).hexdigest()},
            ],
        }
        with ZipFile(self.packs / "ClearRoll-model-isnet-fp16-1.0.0-win-x64.zip", "w") as z:
            z.writestr("manifest.json", json.dumps(manifest).encode())
            z.writestr("files/model.json", model_json)
            z.writestr("files/isnet-general-use-fp16.onnx", onnx_bytes)
            z.writestr("files/onnxruntime.dll", dll_stub)
        prefix = "/Markhhyu/ClearRoll/releases/download/v3.2.1/"
        self.run_tool("build", self.root, "--signing-key", self.private, "--url-prefix", prefix)
        index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["packs"][0]["kind"], "model")
        self.assertEqual(index["packs"][0]["url"], f"{prefix}ClearRoll-model-isnet-fp16-1.0.0-win-x64.zip")
        self.run_tool("verify", self.root, "--public-key", self.public, "--url-prefix", prefix)

    def test_appends_explicit_pack_while_preserving_signed_entries(self):
        self.fixture("first.zip", "1.0.0")
        prefix = "/Markhhyu/ClearRoll/releases/download/v3.3.0/"
        self.run_tool("build", self.root, "--signing-key", self.private, "--url-prefix", prefix)

        shutil.rmtree(self.packs)
        gguf = b"GGUF" + b"\x00" * 2048
        pe = b"MZ\x90\x00" + b"\x00" * 2044
        elf = b"\x7fELF" + b"\x00" * 2044
        model_json = json.dumps({
            "task": "inpaint-smart",
            "backend": "sd-worker",
            "file": "sd15-q8.gguf",
            "precision": "q8",
            "cli": "sd-cli.exe",
        }).encode()
        manifest = {
            "schemaVersion": 1, "id": "app.clearroll.model.smart-q8",
            "name": "Smart Inpaint Q8", "kind": "model",
            "version": "1.0.0", "app": ">=3.4.1 <4", "license": "Apache-2.0",
            "author": {"name": "ClearRoll contributors"},
            "description": "Smart inpaint pack.",
            "provenance": {"status": "measured", "source": "SD1.5", "method": "q8"},
            "files": [
                {"path": "files/model.json", "size": len(model_json), "sha256": hashlib.sha256(model_json).hexdigest()},
                {"path": "files/sd15-q8.gguf", "size": len(gguf), "sha256": hashlib.sha256(gguf).hexdigest()},
                {"path": "files/sd-cli.exe", "size": len(pe), "sha256": hashlib.sha256(pe).hexdigest()},
                {"path": "files/stable-diffusion.dll", "size": len(pe), "sha256": hashlib.sha256(pe).hexdigest()},
                {"path": "files/libstable-diffusion.so", "size": len(elf), "sha256": hashlib.sha256(elf).hexdigest()},
                {"path": "files/libggml-vulkan.so", "size": len(elf), "sha256": hashlib.sha256(elf).hexdigest()},
            ],
        }
        ext_zip = self.root.parent / "ClearRoll-model-smart-q8.zip"
        with ZipFile(ext_zip, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest).encode())
            z.writestr("files/model.json", model_json)
            z.writestr("files/sd15-q8.gguf", gguf)
            z.writestr("files/sd-cli.exe", pe)
            z.writestr("files/stable-diffusion.dll", pe)
            z.writestr("files/libstable-diffusion.so", elf)
            z.writestr("files/libggml-vulkan.so", elf)
        smart_url = "/Markhhyu/ClearRoll/releases/download/v3.4.1/ClearRoll-model-smart-q8.zip"
        self.run_tool("build", self.root, "--signing-key", self.private, "--preserve-existing", "--pack", str(ext_zip), smart_url)
        packs = json.loads((self.root / "index.json").read_text(encoding="utf-8"))["packs"]
        self.assertEqual([p["id"] for p in packs], ["app.clearroll.model.smart-q8", "org.clearroll.fixture"])
        self.assertEqual(packs[0]["url"], smart_url)
        self.assertEqual(packs[1]["url"], f"{prefix}first.zip")
