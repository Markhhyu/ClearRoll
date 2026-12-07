#!/usr/bin/env python3
"""Convert Big-LaMa FP32 ONNX to FP16 (keeping FP32 I/O & FFT/Resize stability) and package an L1 inpaint-fast pack."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import tempfile
import zipfile

LICENSE_TEXT = """Big-LaMa ONNX Pack Licensing & Provenance
===========================================

- Source code & ONNX conversion tooling: Apache-2.0 (LaMa / ClearRoll contributors).
- Pre-trained Big-LaMa weights: derived from Samsung AI Center Research (saic-mdal/lama)
  trained on the Places2 dataset. Places2 dataset terms restrict upstream weights to
  non-commercial / research & personal photography use unless separately cleared.
- Bundled ClearRoll L1 pack descriptor & packaging metadata: Apache-2.0.
"""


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
    # Keep spatial resize & any Fourier operators in FP32 for DirectML numeric stability.
    op_block_list = ["Resize", "Upsample", "DFT", "RFFT", "IRFFT", "FFT", "IFFT"]
    fp16_model = float16.convert_float_to_float16(
        model,
        keep_io_types=True,
        op_block_list=op_block_list,
    )
    onnx.save(fp16_model, str(destination))


def verify_ort_model(model_path: pathlib.Path) -> None:
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise SystemExit(
            "--verify-ort requires 'numpy' and 'onnxruntime' / 'onnxruntime-directml':\n"
            f"({exc})"
        ) from exc

    providers = [p for p in ("DmlExecutionProvider", "CPUExecutionProvider") if p in ort.get_available_providers()]
    if not providers:
        providers = ["CPUExecutionProvider"]

    img = np.full((1, 3, 512, 512), 0.35, dtype=np.float32)
    mask = np.zeros((1, 1, 512, 512), dtype=np.float32)
    mask[:, :, 224:288, 224:288] = 1.0

    for ep in providers:
        sess = ort.InferenceSession(str(model_path), providers=[ep])
        inputs = {sess.get_inputs()[0].name: img, sess.get_inputs()[1].name: mask}
        for inp in sess.get_inputs():
            low = inp.name.lower()
            if "mask" in low:
                inputs[inp.name] = mask
            elif "image" in low or "img" in low:
                inputs[inp.name] = img
        out = sess.run(None, inputs)[0]
        if not np.all(np.isfinite(out)):
            raise SystemExit(f"Verification failed on {ep}: non-finite values in output")
        print(f"Verified {model_path.name} on {ep}: shape={out.shape}, min={out.min():.4f}, max={out.max():.4f}")


def build_pack(
    *,
    model_path: pathlib.Path,
    output_path: pathlib.Path,
    pack_id: str,
    version: str,
    precision: str,
    onnx_filename: str,
    input_size: int = 512,
    runtime_dir: pathlib.Path | None = None,
) -> pathlib.Path:
    model_sha, model_size = sha256_file(model_path)
    descriptor = json.dumps(
        {
            "task": "inpaint-fast",
            "backend": "onnx",
            "file": onnx_filename,
            "precision": precision,
            "inputSize": input_size,
        },
        indent=2,
    ).encode("utf-8")
    desc_sha = hashlib.sha256(descriptor).hexdigest()

    license_bytes = LICENSE_TEXT.encode("utf-8")
    license_sha = hashlib.sha256(license_bytes).hexdigest()

    extra_files: list[tuple[str, pathlib.Path, str, int]] = []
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

    manifest = {
        "schemaVersion": 1,
        "id": pack_id,
        "name": "Big-LaMa Fast Object Removal (FP16)" if precision == "fp16" else "Big-LaMa Fast Object Removal",
        "version": version,
        "kind": "model",
        "app": ">=3 <4",
        "license": "LicenseRef-BigLaMa-Apache2-Places2",
        "licenseFile": "files/LICENSE.txt",
        "author": {"name": "ClearRoll contributors"},
        "homepage": "https://github.com/Markhhyu/ClearRoll",
        "description": (
            "Optional Big-LaMa FFC ONNX model for fast non-destructive object removal "
            f"({input_size}x{input_size}, {precision.upper()} weights with FP32 I/O)."
        ),
        "provenance": {
            "source": "saic-mdal/lama (Big-LaMa) / Carve/LaMa-ONNX",
            "status": "measured",
            "method": (
                "Converted to FP16 with onnxconverter_common.float16.convert_float_to_float16"
                "(keep_io_types=True, op_block_list=[Resize, Upsample, DFT, RFFT, IRFFT, FFT, IFFT])."
                if precision == "fp16"
                else "Upstream FP32 ONNX weights packaged as an on-demand L1 inpaint-fast model pack."
            ),
        },
        "files": [
            {"path": "files/model.json", "sha256": desc_sha, "size": len(descriptor)},
            {"path": f"files/{onnx_filename}", "sha256": model_sha, "size": model_size},
            {"path": "files/LICENSE.txt", "sha256": license_sha, "size": len(license_bytes)},
            *[
                {"path": arcname, "sha256": file_sha, "size": file_size}
                for arcname, _, file_sha, file_size in extra_files
            ],
        ],
    }
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        zf.writestr("files/model.json", descriptor)
        zf.writestr("files/LICENSE.txt", license_bytes)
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
    parser.add_argument("--id", default="app.clearroll.model.big-lama-fp16", help="Pack id")
    parser.add_argument("--version", default="1.0.0", help="Pack semver version")
    parser.add_argument("--input-size", type=int, default=512, help="Model square spatial size")
    parser.add_argument("--runtime-dir", type=pathlib.Path, default=None, help="Optional DirectML DLL dir")
    parser.add_argument("--verify-ort", action="store_true", help="Run a synthetic ORT smoke test after build")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        if args.input is not None:
            if not args.input.is_file():
                parser.error(f"input model does not exist: {args.input}")
            model_file = pathlib.Path(tmp) / "big-lama-fp16.onnx"
            convert_to_fp16(args.input, model_file)
        else:
            if not args.prebuilt_fp16.is_file():
                parser.error(f"prebuilt model does not exist: {args.prebuilt_fp16}")
            model_file = args.prebuilt_fp16

        if args.verify_ort:
            verify_ort_model(model_file)

        build_pack(
            model_path=model_file,
            output_path=args.output,
            pack_id=args.id,
            version=args.version,
            precision="fp16",
            onnx_filename="big-lama-fp16.onnx",
            input_size=args.input_size,
            runtime_dir=args.runtime_dir,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
