#!/usr/bin/env python3
"""Package an L1 Tier-2 (`inpaint-smart` / `sd-worker`) ClearRoll model pack ZIP."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import zipfile

DEFAULT_LICENSE_TEXT = """Smart Object Removal Model Pack Licensing & Notice
===================================================

- Bundled ClearRoll L1 pack descriptor & packaging metadata: Apache-2.0.
- Stable Diffusion 1.5 Inpainting weights (quantized GGUF): CreativeML OpenRAIL-M License.
- stable-diffusion.cpp / ggml inference binaries: MIT License (with libwebp / webm BSD-3-Clause).
"""


def sha256_file(path: pathlib.Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def build_smart_pack(
    *,
    model_path: pathlib.Path,
    output_path: pathlib.Path,
    pack_id: str,
    name: str,
    version: str,
    precision: str,
    app_range: str = ">=3.4.1 <4",
    cli_path: pathlib.Path | None = None,
    extra_files: list[pathlib.Path] | None = None,
) -> pathlib.Path:
    if model_path.suffix.lower() not in (".gguf", ".safetensors"):
        raise SystemExit(f"Smart model must be .gguf or .safetensors, got: {model_path}")
    if not model_path.is_file():
        raise SystemExit(f"Model file does not exist: {model_path}")

    model_sha, model_size = sha256_file(model_path)
    desc_obj: dict[str, object] = {
        "task": "inpaint-smart",
        "backend": "sd-worker",
        "file": model_path.name,
        "precision": precision,
    }

    payloads: list[tuple[str, pathlib.Path, str, int]] = [
        (f"files/{model_path.name}", model_path, model_sha, model_size),
    ]
    if cli_path is not None:
        if not cli_path.is_file():
            raise SystemExit(f"sd-cli binary does not exist: {cli_path}")
        if cli_path.name.lower() not in ("sd-cli.exe", "sd.exe", "sd-cli", "sd"):
            raise SystemExit(f"CLI filename must be sd-cli(.exe) or sd(.exe), got: {cli_path.name}")
        desc_obj["cli"] = cli_path.name
        c_sha, c_size = sha256_file(cli_path)
        payloads.append((f"files/{cli_path.name}", cli_path, c_sha, c_size))

    for extra in extra_files or []:
        if not extra.is_file():
            raise SystemExit(f"Extra file does not exist: {extra}")
        e_sha, e_size = sha256_file(extra)
        payloads.append((f"files/{extra.name}", extra, e_sha, e_size))

    descriptor = json.dumps(desc_obj, indent=2).encode("utf-8")
    desc_sha = hashlib.sha256(descriptor).hexdigest()
    license_bytes = DEFAULT_LICENSE_TEXT.encode("utf-8")
    license_sha = hashlib.sha256(license_bytes).hexdigest()

    manifest = {
        "schemaVersion": 1,
        "id": pack_id,
        "name": name,
        "version": version,
        "kind": "model",
        "app": app_range,
        "license": "LicenseRef-ClearRoll-SmartInpaint-Weights",
        "licenseFile": "files/LICENSE.txt",
        "author": {"name": "ClearRoll contributors"},
        "homepage": "https://github.com/Markhhyu/ClearRoll",
        "description": (
            f"Optional generative complex-scene object removal model ({precision.upper()} weights, "
            "runs in an isolated out-of-process worker)."
        ),
        "provenance": {
            "source": "stable-diffusion.cpp / community quantized weights",
            "status": "measured",
            "method": "Packaged as an L1 inpaint-smart sd-worker pack with isolated subprocess execution.",
        },
        "files": [
            {"path": "files/model.json", "sha256": desc_sha, "size": len(descriptor)},
            {"path": "files/LICENSE.txt", "sha256": license_sha, "size": len(license_bytes)},
            *[
                {"path": arcname, "sha256": file_sha, "size": file_size}
                for arcname, _, file_sha, file_size in payloads
            ],
        ],
    }
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w") as zf:
        zf.writestr("manifest.json", manifest_bytes, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("files/model.json", descriptor, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("files/LICENSE.txt", license_bytes, compress_type=zipfile.ZIP_DEFLATED)
        for arcname, fpath, _, _ in payloads:
            low = arcname.lower()
            ctype = zipfile.ZIP_STORED if low.endswith((".gguf", ".safetensors")) else zipfile.ZIP_DEFLATED
            zf.write(fpath, arcname=arcname, compress_type=ctype)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=pathlib.Path, required=True, help="Input .gguf or .safetensors weight file")
    parser.add_argument("--output", type=pathlib.Path, required=True, help="Output .zip pack path")
    parser.add_argument("--id", default="app.clearroll.model.smart-inpaint-q4", help="Pack id")
    parser.add_argument("--name", default="Smart Object Removal (GGUF Q4)", help="Display name")
    parser.add_argument("--version", default="1.0.0", help="Pack SemVer")
    parser.add_argument("--app", default=">=3.4.1 <4", help="Compatible ClearRoll SemVer range")
    parser.add_argument("--precision", default="q4", choices=["q4", "q5", "q8", "fp8", "fp16", "fp32"])
    parser.add_argument("--cli", type=pathlib.Path, default=None, help="Optional sd-cli executable to bundle")
    parser.add_argument("--extra", type=pathlib.Path, action="append", default=[], help="Optional ggml DLLs / split weights")
    args = parser.parse_args(argv)

    out = build_smart_pack(
        model_path=args.model,
        output_path=args.output,
        pack_id=args.id,
        name=args.name,
        version=args.version,
        precision=args.precision,
        app_range=args.app,
        cli_path=args.cli,
        extra_files=args.extra,
    )
    sha, size = sha256_file(out)
    print(f"Wrote smart inpaint pack: {out} ({size / (1024 * 1024):.2f} MiB, sha256={sha})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
