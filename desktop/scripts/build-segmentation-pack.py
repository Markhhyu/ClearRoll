#!/usr/bin/env python3
"""Convert ISNet FP32 ONNX to FP16 (keeping FP32 I/O) and package an L1 model pack."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import tempfile
import zipfile


def sha256_file(path: pathlib.Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def convert_to_fp16(source: pathlib.Path, destination: pathlib.Path) -> None:
    try:
        import onnx
        from onnxconverter_common import float16
    except ImportError as exc:
        raise SystemExit(
            "Converting an FP32 model requires 'onnx' and 'onnxconverter-common':\n"
            "  pip install onnx onnxconverter-common\n"
            f"({exc})"
        ) from exc

    model = onnx.load(str(source))
    fp16_model = float16.convert_float_to_float16(model, keep_io_types=True)
    onnx.save(fp16_model, str(destination))


def build_pack(
    *,
    model_path: pathlib.Path,
    output_path: pathlib.Path,
    pack_id: str,
    version: str,
    precision: str,
    onnx_filename: str,
) -> pathlib.Path:
    model_sha, model_size = sha256_file(model_path)
    descriptor = json.dumps(
        {
            "task": "subject-segmentation",
            "file": onnx_filename,
            "precision": precision,
            "inputSize": 1024,
        },
        indent=2,
    ).encode("utf-8")
    desc_sha = hashlib.sha256(descriptor).hexdigest()

    manifest = {
        "schemaVersion": 1,
        "id": pack_id,
        "name": "ISNet Subject Segmentation (FP16)"
        if precision == "fp16"
        else "ISNet Subject Segmentation",
        "version": version,
        "kind": "model",
        "app": ">=3 <4",
        "license": "Apache-2.0",
        "author": {"name": "ClearRoll contributors"},
        "homepage": "https://github.com/Markhhyu/ClearRoll",
        "description": (
            "Optional IS-Net general-use ONNX model for AI subject/background masks "
            "(1024x1024, FP16 weights with FP32 I/O)."
        ),
        "provenance": {
            "source": "IS-Net / DIS (rembg isnet-general-use)",
            "status": "measured",
            "method": (
                "Converted to FP16 with onnxconverter_common.float16.convert_float_to_float16"
                "(keep_io_types=True)."
                if precision == "fp16"
                else "Upstream FP32 ONNX weights packaged as an on-demand L1 model pack."
            ),
        },
        "files": [
            {
                "path": "files/model.json",
                "sha256": desc_sha,
                "size": len(descriptor),
            },
            {
                "path": f"files/{onnx_filename}",
                "sha256": model_sha,
                "size": model_size,
            },
        ],
    }
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        zf.writestr("files/model.json", descriptor)
        zf.write(model_path, arcname=f"files/{onnx_filename}")
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", type=pathlib.Path, help="Source FP32 ONNX model to convert to FP16")
    src.add_argument("--prebuilt-fp16", type=pathlib.Path, help="Already-converted FP16 ONNX model")
    parser.add_argument("--output", type=pathlib.Path, required=True, help="Output .zip pack path")
    parser.add_argument("--id", default="app.spektralab.model.isnet-general-use", help="Pack id")
    parser.add_argument("--version", default="1.0.0", help="Pack semver version")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        if args.input is not None:
            if not args.input.is_file():
                parser.error(f"input model does not exist: {args.input}")
            model_file = pathlib.Path(tmp) / "isnet-general-use-fp16.onnx"
            convert_to_fp16(args.input, model_file)
        else:
            if not args.prebuilt_fp16.is_file():
                parser.error(f"prebuilt model does not exist: {args.prebuilt_fp16}")
            model_file = args.prebuilt_fp16

        build_pack(
            model_path=model_file,
            output_path=args.output,
            pack_id=args.id,
            version=args.version,
            precision="fp16",
            onnx_filename="isnet-general-use-fp16.onnx",
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
