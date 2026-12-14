import hashlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
import zipfile

SCRIPT_PATH = pathlib.Path(__file__).resolve().with_name("build-segmentation-pack.py")
SPEC = importlib.util.spec_from_file_location("build_segmentation_pack", SCRIPT_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class BuildSegmentationPackTests(unittest.TestCase):
    def test_birefnet_has_separate_identity_preprocessing_and_notices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            model, notices, output = root / "model.onnx", root / "notice.txt", root / "pack.zip"
            model.write_bytes(b"ONNX" + bytes(range(256)) * 8)
            notices.write_bytes(b"MIT License")
            MOD.main(["--arch", "birefnet", "--prebuilt-fp16", str(model), "--version", "1.0.1",
                      "--output", str(output), "--license-file", str(notices)])
            with zipfile.ZipFile(output) as zf:
                manifest = json.loads(zf.read("manifest.json"))
                self.assertEqual(manifest["id"], "app.clearroll.model.birefnet-lite")
                self.assertEqual(manifest["app"], ">=4 <5")
                self.assertEqual(zf.read(manifest["licenseFile"]), notices.read_bytes())
                descriptor = json.loads(zf.read("files/model.json"))
                self.assertEqual(descriptor["activation"], "sigmoid")
                self.assertEqual(descriptor["inputSize"], 1024)
                self.assertEqual(zf.read("files/" + descriptor["file"]), model.read_bytes())

    def test_builds_valid_l1_model_pack_from_prebuilt_fp16(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            model = root / "model.onnx"
            payload = b"ONNX" + bytes(range(256)) * 8
            model.write_bytes(payload)
            out_zip = root / "isnet-fp16.zip"

            rc = MOD.main(
                [
                    "--prebuilt-fp16",
                    str(model),
                    "--output",
                    str(out_zip),
                    "--version",
                    "1.2.0",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_zip.is_file())

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertEqual(
                    names,
                    {
                        "manifest.json",
                        "files/model.json",
                        "files/isnet-general-use-fp16.onnx",
                    },
                )
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertEqual(manifest["schemaVersion"], 1)
                self.assertEqual(manifest["kind"], "model")
                self.assertEqual(manifest["id"], "app.spektralab.model.isnet-general-use")
                self.assertEqual(manifest["version"], "1.2.0")

                descriptor = json.loads(zf.read("files/model.json").decode("utf-8"))
                self.assertEqual(descriptor["task"], "subject-segmentation")
                self.assertEqual(descriptor["file"], "isnet-general-use-fp16.onnx")
                self.assertEqual(descriptor["precision"], "fp16")

                by_path = {item["path"]: item for item in manifest["files"]}
                onnx_bytes = zf.read("files/isnet-general-use-fp16.onnx")
                self.assertEqual(onnx_bytes, payload)
                self.assertEqual(
                    by_path["files/isnet-general-use-fp16.onnx"]["sha256"],
                    hashlib.sha256(payload).hexdigest(),
                )
                self.assertEqual(
                    by_path["files/isnet-general-use-fp16.onnx"]["size"],
                    len(payload),
                )

    def test_bundles_optional_windows_directml_runtime_dlls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            model = root / "model.onnx"
            model.write_bytes(b"ONNX" + bytes(range(256)) * 8)
            runtime_dir = root / "runtime"
            runtime_dir.mkdir()
            ort_bytes = b"MZ" + b"\x01" * 2046
            dml_bytes = b"MZ" + b"\x02" * 2046
            (runtime_dir / "onnxruntime.dll").write_bytes(ort_bytes)
            (runtime_dir / "DirectML.dll").write_bytes(dml_bytes)
            out_zip = root / "isnet-fp16-win.zip"

            rc = MOD.main(
                [
                    "--prebuilt-fp16",
                    str(model),
                    "--runtime-dir",
                    str(runtime_dir),
                    "--output",
                    str(out_zip),
                ]
            )
            self.assertEqual(rc, 0)
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertEqual(
                    names,
                    {
                        "manifest.json",
                        "files/model.json",
                        "files/isnet-general-use-fp16.onnx",
                        "files/onnxruntime.dll",
                        "files/DirectML.dll",
                    },
                )
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                by_path = {item["path"]: item for item in manifest["files"]}
                self.assertEqual(
                    by_path["files/onnxruntime.dll"]["sha256"],
                    hashlib.sha256(ort_bytes).hexdigest(),
                )
                self.assertEqual(
                    by_path["files/DirectML.dll"]["sha256"],
                    hashlib.sha256(dml_bytes).hexdigest(),
                )


if __name__ == "__main__":
    unittest.main()
