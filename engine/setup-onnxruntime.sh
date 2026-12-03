#!/usr/bin/env bash
# setup-onnxruntime.sh <dependency-directory>
#
# Puts the ONNX Runtime the Windows host loads at run time into
#   <dependency-directory>/onnxruntime/win-x64/onnxruntime.dll
#
# engine/host/segmentation_model.cpp loads onnxruntime.dll beside the host and
# runs the ISNet subject model through it. The headers under
# engine/third_party/onnxruntime declare ORT_API_VERSION 20, i.e. version 1.20.x,
# so the package is pinned to 1.20.1 and the extracted DLL is checked by SHA-256.
#
# This package is the CPU provider. The host also looks for
# OrtSessionOptionsAppendExecutionProvider_DML and, failing that, the CUDA
# execution provider, then keeps this CPU session if neither can be created.
# A DirectML build is Microsoft.ML.OnnxRuntime.DirectML at the same version,
# with DirectML.dll beside onnxruntime.dll; SPEKTRALAB_ORT_EP=dml|cuda|cpu|auto
# selects the attempt (auto is the default). The pinned CPU DLL stays the
# default download so a machine without a GPU provider still segments.
#
# NuGet is the source because Microsoft publishes no per-file download; the
# package is 103 MB, so the caller should cache this directory (CI does).
set -euo pipefail

destination="${1:?usage: setup-onnxruntime.sh <dependency-directory>}"
version='1.20.1'
dll_sha256='4cb41e89b8bf30578e1dd95e9c40292d61974a4bfcd666409302c4f0c5aa8ce0'
target="$destination/onnxruntime/win-x64/onnxruntime.dll"

if [[ -f "$target" ]]; then
  actual="$(sha256sum "$target" | cut -d' ' -f1)"
  if [[ "$actual" == "$dll_sha256" ]]; then
    echo "onnxruntime: have $target"
    exit 0
  fi
  echo "onnxruntime: $target has the wrong hash, replacing it" >&2
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
url="https://www.nuget.org/api/v2/package/Microsoft.ML.OnnxRuntime/$version"
echo "fetch $url"
command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }
command -v unzip >/dev/null || { echo "unzip is required" >&2; exit 1; }
curl -fsSL --retry 3 -o "$work/ort.nupkg" "$url"
unzip -q -o "$work/ort.nupkg" 'runtimes/win-x64/native/onnxruntime.dll' -d "$work"
mkdir -p "$(dirname "$target")"
cp "$work/runtimes/win-x64/native/onnxruntime.dll" "$target"
actual="$(sha256sum "$target" | cut -d' ' -f1)"
if [[ "$actual" != "$dll_sha256" ]]; then
  echo "onnxruntime: $version did not match the pinned SHA-256" >&2
  echo "  expected $dll_sha256" >&2
  echo "  actual   $actual" >&2
  rm -f "$target"
  exit 1
fi
echo "onnxruntime: $version -> $target"
