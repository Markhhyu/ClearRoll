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
        import numpy as np
        import onnx
        from onnx import TensorProto, helper, numpy_helper, shape_inference
    except ImportError as exc:
        raise SystemExit(
            "Converting an FP32 model requires 'onnx' and 'numpy':\n"
            "  pip install onnx numpy\n"
            f"({exc})"
        ) from exc

    with tempfile.TemporaryDirectory() as tmpdir:
        inferred_path = pathlib.Path(tmpdir) / "inferred.onnx"
        shape_inference.infer_shapes_path(str(source), str(inferred_path))
        model = onnx.load(str(inferred_path))

    for inp in model.graph.input:
        dims = inp.type.tensor_type.shape.dim
        if dims and dims[0].dim_param and inp.name in ("image", "mask"):
            dims[0].ClearField("dim_param")
            dims[0].dim_value = 1

    elem_types: dict[str, int] = {}
    for vi in list(model.graph.value_info) + list(model.graph.input) + list(model.graph.output):
        if vi.type.HasField("tensor_type"):
            elem_types[vi.name] = vi.type.tensor_type.elem_type
    for init in model.graph.initializer:
        elem_types[init.name] = init.data_type

    producer_idx: dict[str, int] = {}
    for idx, node in enumerate(model.graph.node):
        if node.op_type == "Constant":
            for attr in node.attribute:
                if attr.name == "value":
                    elem_types[node.output[0]] = attr.t.data_type
        elif node.op_type == "Cast":
            for attr in node.attribute:
                if attr.name == "to":
                    elem_types[node.output[0]] = attr.i
        for out_name in node.output:
            producer_idx[out_name] = idx

    def is_fft_subgraph(node: object) -> bool:
        return "/fu/" in node.name and "/fu/conv_layer" not in node.name and "/fu/relu" not in node.name

    # Preserve BatchNormalization (running_var in Big-LaMa reaches 484,322 > FP16 max 65,504)
    # and Fourier DFT subgraphs in FP32 while converting Conv/ConvTranspose weights and spatial ops.
    fp16_ops = {
        "Conv", "ConvTranspose", "Relu", "Add", "Sub", "Mul",
        "Sigmoid", "Clip", "Pad", "Reshape", "Transpose", "Slice", "Concat",
    }
    fp16_set: set[int] = set()
    for idx, node in enumerate(model.graph.node):
        if not is_fft_subgraph(node) and node.op_type in fp16_ops:
            if node.op_type in ("Slice", "Concat", "Reshape", "Transpose", "Pad"):
                in0 = node.input[0] if node.input else ""
                if elem_types.get(in0, TensorProto.UNDEFINED) in (
                    TensorProto.INT64, TensorProto.INT32, TensorProto.BOOL,
                ):
                    continue
            fp16_set.add(idx)

    for idx, node in enumerate(model.graph.node):
        if idx in fp16_set and node.output and elem_types.get(node.output[0], 0) == 0:
            in0_t = elem_types.get(node.input[0], 0) if node.input else 0
            if in0_t == TensorProto.FLOAT or node.op_type in ("Conv", "ConvTranspose", "Relu"):
                for out_name in node.output:
                    elem_types[out_name] = TensorProto.FLOAT

    fp16_set = {
        idx for idx in fp16_set
        if model.graph.node[idx].output
        and elem_types.get(model.graph.node[idx].output[0]) == TensorProto.FLOAT
    }

    init_map = {init.name: i for i, init in enumerate(model.graph.initializer)}
    for name, idx in init_map.items():
        if model.graph.initializer[idx].data_type == TensorProto.FLOAT:
            arr = numpy_helper.to_array(model.graph.initializer[idx])
            if np.abs(arr).max() > 65500.0:
                for nidx, node in enumerate(model.graph.node):
                    if name in node.input:
                        fp16_set.discard(nidx)

    init_consumers: dict[str, set[bool]] = {}
    for idx, node in enumerate(model.graph.node):
        for inp in node.input:
            init_consumers.setdefault(inp, set()).add(idx in fp16_set)

    init_fp16: set[str] = set()
    for name, idx in init_map.items():
        if (
            model.graph.initializer[idx].data_type == TensorProto.FLOAT
            and init_consumers.get(name) == {True}
        ):
            init_fp16.add(name)

    for name in init_fp16:
        idx = init_map[name]
        arr = numpy_helper.to_array(model.graph.initializer[idx]).astype(np.float16)
        model.graph.initializer[idx].CopyFrom(numpy_helper.from_array(arr, name=name))

    cast16_name: dict[str, str] = {}
    cast32_name: dict[str, str] = {}
    new_nodes = []

    def ensure_fp16(tensor_name: str) -> str:
        if not tensor_name or tensor_name in init_fp16 or elem_types.get(tensor_name) != TensorProto.FLOAT:
            return tensor_name
        pidx = producer_idx.get(tensor_name)
        if pidx is not None and pidx in fp16_set:
            return tensor_name
        if tensor_name not in cast16_name:
            out_name = f"{tensor_name}__to16"
            cast16_name[tensor_name] = out_name
            new_nodes.append(
                helper.make_node(
                    "Cast",
                    [tensor_name],
                    [out_name],
                    name=f"CastTo16_{len(cast16_name)}",
                    to=TensorProto.FLOAT16,
                )
            )
        return cast16_name[tensor_name]

    def ensure_fp32(tensor_name: str) -> str:
        if not tensor_name or elem_types.get(tensor_name) != TensorProto.FLOAT:
            return tensor_name
        pidx = producer_idx.get(tensor_name)
        if pidx is None or pidx not in fp16_set:
            return tensor_name
        if tensor_name not in cast32_name:
            out_name = f"{tensor_name}__to32"
            cast32_name[tensor_name] = out_name
            new_nodes.append(
                helper.make_node(
                    "Cast",
                    [tensor_name],
                    [out_name],
                    name=f"CastTo32_{len(cast32_name)}",
                    to=TensorProto.FLOAT,
                )
            )
        return cast32_name[tensor_name]

    for idx, node in enumerate(model.graph.node):
        if idx in fp16_set:
            for i, inp in enumerate(node.input):
                node.input[i] = ensure_fp16(inp)
        else:
            for i, inp in enumerate(node.input):
                node.input[i] = ensure_fp32(inp)
        new_nodes.append(node)

    for out in model.graph.output:
        pidx = producer_idx.get(out.name)
        if pidx is not None and pidx in fp16_set:
            prod = model.graph.node[pidx]
            fp16_out = f"{out.name}__fp16_out"
            for i, out_name in enumerate(prod.output):
                if out_name == out.name:
                    prod.output[i] = fp16_out
            new_nodes.append(
                helper.make_node(
                    "Cast",
                    [fp16_out],
                    [out.name],
                    name=f"CastOut_{out.name}",
                    to=TensorProto.FLOAT,
                )
            )

    # Lower 5D Fourier MatMul(A, Unsqueeze(X, axes)) -> Unsqueeze(MatMul(X, Transpose(A)), axes)
    # because DirectML MatMul rejects 5D tensors with E_INVALIDARG (80070057).
    unsq_map = {n.output[0]: n for n in new_nodes if n.op_type == "Unsqueeze" and len(n.input) >= 2}
    final_nodes = []
    for node in new_nodes:
        if node.op_type == "MatMul" and "/rttn/" in node.name and node.input[1] in unsq_map:
            unsq = unsq_map[node.input[1]]
            a_name = node.input[0]
            x_name = unsq.input[0]
            axes_name = unsq.input[1]
            at_name = f"{node.name}__AT"
            mm_name = f"{node.name}__MM4D"
            final_nodes.append(helper.make_node("Transpose", [a_name], [at_name], name=f"{node.name}_T", perm=[1, 0]))
            final_nodes.append(helper.make_node("MatMul", [x_name, at_name], [mm_name], name=f"{node.name}_4D"))
            final_nodes.append(helper.make_node("Unsqueeze", [mm_name, axes_name], list(node.output), name=f"{node.name}_U"))
        else:
            final_nodes.append(node)

    del model.graph.node[:]
    model.graph.node.extend(final_nodes)
    del model.graph.value_info[:]
    onnx.save(model, str(destination))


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
                "Hybrid FP16 conversion (Conv/ConvTranspose weights and spatial backbone in FP16, "
                "BatchNormalization and Fourier DFT subgraphs preserved in FP32, "
                "and 5D Fourier MatMuls lowered to 4D for DirectML compatibility)."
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
