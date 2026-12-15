"""Build an offline, reproducible portrait data pack from pinned upstream files."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_STORED

SOURCES = {
    "yunet.onnx": ("8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
                   "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"),
    "face_landmarker.task": ("64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
                             "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"),
    "yunet-LICENSE.txt": ("c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958",
                          "https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/LICENSE"),
    "Apache-2.0.txt": ("cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
                       "https://www.apache.org/licenses/LICENSE-2.0.txt"),
}


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(weights, output):
    data = {}
    for name, (sha, url) in SOURCES.items():
        content = (weights / name).read_bytes()
        if digest(content) != sha:
            raise ValueError(f"Unexpected {name}, expected {sha} from {url}")
        data[name] = content
    notices = ("YuNet 2023mar (MIT), unmodified.\n" + SOURCES["yunet.onnx"][1] +
               "\nMediaPipe Face Landmarker float16/1 (Apache-2.0), unmodified.\n" +
               SOURCES["face_landmarker.task"][1] +
               "\nhttps://huggingface.co/litert-community/MediaPipe-FaceLandmarker\n\n")
    files = {
        "files/model.json": encode({"task": "portrait", "backend": "web", "file": "yunet.onnx",
                                    "landmarker": "face_landmarker.task"}),
        "files/yunet.onnx": data["yunet.onnx"],
        "files/face_landmarker.task": data["face_landmarker.task"],
        "files/LICENSE.txt": notices.encode() + data["yunet-LICENSE.txt"] + b"\n" + data["Apache-2.0.txt"],
    }
    manifest = {
        "schemaVersion": 1, "kind": "model", "id": "app.clearroll.model.portrait",
        "version": "1.0.0", "app": ">=4.0.1 <5", "name": "YuNet + MediaPipe Face Landmarker",
        "author": {"name": "ClearRoll contributors"},
        "license": "LicenseRef-YuNet-MIT-MediaPipe-Apache-2.0", "licenseFile": "files/LICENSE.txt",
        "description": "Offline face detection and landmarks for automatic portrait lighting.",
        "provenance": {"status": "community", "source": "OpenCV Zoo and Google MediaPipe",
                       "method": "Original YuNet 2023mar and Face Landmarker float16/1. See LICENSE.txt."},
        "files": [{"path": name, "size": len(content), "sha256": digest(content)}
                  for name, content in files.items()],
    }
    output.mkdir(exist_ok=True, parents=True)
    path = output / "ClearRoll-model-portrait-1.0.0.zip"
    with ZipFile(path, "w", compression=ZIP_STORED) as archive:
        for name, content in {"manifest.json": encode(manifest), **files}.items():
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)
    checksum = digest(path.read_bytes())
    path.with_suffix(".zip.sha256").write_bytes(f"{checksum}  {path.name}\n".encode())
    print(path.name, path.stat().st_size, checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path, help="directory containing the four files listed in SOURCES")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.weights, args.output)
