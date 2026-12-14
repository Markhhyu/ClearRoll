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
        from onnx import TensorProto, helper
        from onnxconverter_common import float16
    except ImportError as exc:
        raise SystemExit(
            "Converting an FP32 model requires 'onnx' and 'onnxconverter-common':\n"
            "  pip install onnx onnxconverter-common\n"
            f"({exc})"
        ) from exc

    model = onnx.load(str(source))
    # Some segmentation graphs (including IS-Net) expose internal feature tensors in
    # `graph.output` alongside `output_image` and use `Resize` ops whose consumers fail
    # type inference under `onnxconverter_common`'s default `keep_io_types=True`.
    # Convert the full internal graph to FP16 first, then insert explicit FP32<->FP16
    # boundary Cast nodes so internal edges stay uniformly FP16 while I/O stays FP32.
    op_block_list = [
        op for op in float16.DEFAULT_OP_BLOCK_LIST if op not in ("Resize", "Upsample")
    ]
    fp16_model = float16.convert_float_to_float16(
        model,
        keep_io_types=False,
        op_block_list=op_block_list,
    )
    initializers = {init.name for init in fp16_model.graph.initializer}
    input_casts = []
    for inp in fp16_model.graph.input:
        if inp.name in initializers:
            continue
        if inp.type.tensor_type.elem_type == TensorProto.FLOAT16:
            orig_name = inp.name
            fp16_name = f"{orig_name}__fp16_in"
            for node in fp16_model.graph.node:
                for idx, tensor_name in enumerate(node.input):
                    if tensor_name == orig_name:
                        node.input[idx] = fp16_name
            input_casts.append(
                helper.make_node(
                    "Cast",
                    [orig_name],
                    [fp16_name],
                    name=f"CastIn_{orig_name}",
                    to=TensorProto.FLOAT16,
                )
            )
            inp.type.tensor_type.elem_type = TensorProto.FLOAT
    for idx, cast_node in enumerate(input_casts):
        fp16_model.graph.node.insert(idx, cast_node)

    for out in fp16_model.graph.output:
        if out.type.tensor_type.elem_type == TensorProto.FLOAT16:
            orig_name = out.name
            fp16_name = f"{orig_name}__fp16_out"
            for node in fp16_model.graph.node:
                for idx, tensor_name in enumerate(node.output):
                    if tensor_name == orig_name:
                        node.output[idx] = fp16_name
                for idx, tensor_name in enumerate(node.input):
                    if tensor_name == orig_name:
                        node.input[idx] = fp16_name
            fp16_model.graph.node.append(
                helper.make_node(
                    "Cast",
                    [fp16_name],
                    [orig_name],
                    name=f"CastOut_{orig_name}",
                    to=TensorProto.FLOAT,
                )
            )
            out.type.tensor_type.elem_type = TensorProto.FLOAT

    del fp16_model.graph.value_info[:]
    onnx.save(fp16_model, str(destination))


def build_pack(
    *,
    model_path: pathlib.Path,
    output_path: pathlib.Path,
    pack_id: str,
    version: str,
    precision: str,
    onnx_filename: str,
    arch: str = "isnet",
    runtime_dir: pathlib.Path | None = None,
    license_file: pathlib.Path | None = None,
) -> pathlib.Path:
    model_sha, model_size = sha256_file(model_path)
    desc_obj: dict[str, object] = {
        "task": "subject-segmentation",
        "file": onnx_filename,
        "precision": precision,
        "inputSize": 1024,
    }
    if arch == "birefnet":
        desc_obj["mean"] = [0.485, 0.456, 0.406]
        desc_obj["std"] = [0.229, 0.224, 0.225]
        desc_obj["activation"] = "sigmoid"
    descriptor = json.dumps(desc_obj, indent=2).encode("utf-8")
    desc_sha = hashlib.sha256(descriptor).hexdigest()

    extra_files: list[tuple[str, pathlib.Path, str, int]] = []
    if license_file is not None:
        notice_sha, notice_size = sha256_file(license_file)
        extra_files.append(("files/LICENSE.txt", license_file, notice_sha, notice_size))
    if runtime_dir is not None:
        if not runtime_dir.is_dir():
            raise SystemExit(f"runtime directory does not exist: {runtime_dir}")
        required_dlls = ("onnxruntime.dll", "DirectML.dll")
        optional_dlls = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")
        for dll_name in required_dlls:
            dll_path = runtime_dir / dll_name
            if not dll_path.is_file():
                raise SystemExit(f"required DirectML runtime DLL missing from {runtime_dir}: {dll_name}")
            dll_sha, dll_size = sha256_file(dll_path)
            extra_files.append((f"files/{dll_name}", dll_path, dll_sha, dll_size))
        for dll_name in optional_dlls:
            dll_path = runtime_dir / dll_name
            if dll_path.is_file():
                dll_sha, dll_size = sha256_file(dll_path)
                extra_files.append((f"files/{dll_name}", dll_path, dll_sha, dll_size))

    if arch == "birefnet":
        pack_name = (
            "BiRefNet Lite Subject Segmentation (FP16)"
            if precision == "fp16"
            else "BiRefNet Lite Subject Segmentation"
        )
        pack_license = "MIT"
        pack_description = (
            "Optional BiRefNet-lite ONNX model for AI subject/background masks "
            "(1024x1024, ImageNet normalization, sigmoid output)."
        )
        pack_provenance = {
            "source": "ZhengPeng7/BiRefNet (onnx-community/BiRefNet_lite-ONNX)",
            "status": "measured",
            "method": "Upstream MIT-licensed BiRefNet_lite ONNX packaged as an on-demand L1 model pack.",
        }
    else:
        pack_name = (
            "ISNet Subject Segmentation (FP16)"
            if precision == "fp16"
            else "ISNet Subject Segmentation"
        )
        pack_license = "Apache-2.0"
        pack_description = (
            "Optional IS-Net general-use ONNX model for AI subject/background masks "
            "(1024x1024, FP16 weights with FP32 I/O)."
        )
        pack_provenance = {
            "source": "IS-Net / DIS (rembg isnet-general-use)",
            "status": "measured",
            "method": (
                "Converted to FP16 with onnxconverter_common.float16.convert_float_to_float16"
                "(keep_io_types=True)."
                if precision == "fp16"
                else "Upstream FP32 ONNX weights packaged as an on-demand L1 model pack."
            ),
        }

    manifest = {
        "schemaVersion": 1,
        "id": pack_id,
        "name": pack_name,
        "version": version,
        "kind": "model",
        "app": ">=4 <5" if arch == "birefnet" else ">=3 <5",
        "license": pack_license,
        "author": {"name": "ClearRoll contributors"},
        "homepage": "https://github.com/Markhhyu/ClearRoll",
        "description": pack_description,
        "provenance": pack_provenance,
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
            *[
                {"path": arcname, "sha256": file_sha, "size": file_size}
                for arcname, _, file_sha, file_size in extra_files
            ],
        ],
    }
    if license_file is not None:
        manifest["licenseFile"] = "files/LICENSE.txt"
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        zf.writestr("files/model.json", descriptor)
        zf.write(model_path, arcname=f"files/{onnx_filename}")
        for arcname, file_path, _, _ in extra_files:
            zf.write(file_path, arcname=arcname)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", type=pathlib.Path, help="Source FP32 ONNX model to convert to FP16")
    src.add_argument("--prebuilt-fp16", type=pathlib.Path, help="Already-converted FP16 ONNX model")
    parser.add_argument("--output", type=pathlib.Path, required=True, help="Output .zip pack path")
    parser.add_argument("--id", help="Override the default pack id for this architecture")
    parser.add_argument("--license-file", type=pathlib.Path, help="UTF-8 license and runtime notices")
    parser.add_argument("--version", default="1.0.0", help="Pack semver version")
    parser.add_argument(
        "--arch",
        choices=("isnet", "birefnet"),
        default="isnet",
        help="Segmentation architecture preprocessing metadata (default: isnet)",
    )
    parser.add_argument(
        "--onnx-name",
        default=None,
        help="Override filename stored inside files/ (default: architecture-specific)",
    )
    parser.add_argument(
        "--runtime-dir",
        type=pathlib.Path,
        default=None,
        help="Optional directory with Windows onnxruntime.dll + DirectML.dll to bundle beside the model",
    )
    args = parser.parse_args(argv)

    default_name = (
        "birefnet-lite-fp16.onnx" if args.arch == "birefnet" else "isnet-general-use-fp16.onnx"
    )
    onnx_name = args.onnx_name or default_name

    with tempfile.TemporaryDirectory() as tmp:
        if args.input is not None:
            if not args.input.is_file():
                parser.error(f"input model does not exist: {args.input}")
            model_file = pathlib.Path(tmp) / onnx_name
            convert_to_fp16(args.input, model_file)
        else:
            if not args.prebuilt_fp16.is_file():
                parser.error(f"prebuilt model does not exist: {args.prebuilt_fp16}")
            model_file = args.prebuilt_fp16

        build_pack(
            model_path=model_file,
            output_path=args.output,
            pack_id=args.id or (
                "app.clearroll.model.birefnet-lite" if args.arch == "birefnet"
                else "app.spektralab.model.isnet-general-use"
            ),
            license_file=args.license_file,
            version=args.version,
            precision="fp16",
            onnx_filename=onnx_name,
            arch=args.arch,
            runtime_dir=args.runtime_dir,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
