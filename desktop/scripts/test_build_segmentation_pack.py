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


if __name__ == "__main__":
    unittest.main()
