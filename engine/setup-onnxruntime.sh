#!/usr/bin/env bash
# setup-onnxruntime.sh <dependency-directory>
#
# Puts the ONNX Runtime the Windows host loads at run time into
#   <dependency-directory>/onnxruntime/win-x64/onnxruntime.dll
#   <dependency-directory>/onnxruntime/win-x64/DirectML.dll
#
# engine/host/segmentation_model.cpp loads onnxruntime.dll beside the host and
# runs the ISNet subject model through it. The headers under
# engine/third_party/onnxruntime declare ORT_API_VERSION 24, i.e. version 1.24.x.
# The Windows package is Microsoft.ML.OnnxRuntime.DirectML 1.24.4, which exports
# OrtSessionOptionsAppendExecutionProvider_DML and still contains the CPU
# provider. DirectML.dll comes from that package's dependency,
# Microsoft.AI.DirectML 1.15.4, and has to sit in the same directory: the
# DirectML build imports it. Both extracted files are checked by SHA-256.
#
# Linux and macOS do not load this runtime. SPEKTRALAB_ORT_EP=dml|cuda|cpu|auto
# selects the attempt (auto is the default). A failed DirectML session or first
# run falls back to the CPU provider in the same DLL.
#
# NuGet is the source because Microsoft publishes no per-file download. The
# DirectML package is about 16 MB and Microsoft.AI.DirectML is about 193 MB
# (it also carries Xbox and Linux binaries this script does not extract), so
# the caller should cache this directory (CI does).
set -euo pipefail

destination="${1:?usage: setup-onnxruntime.sh <dependency-directory>}"
version='1.24.4'
ort_sha256='e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40'
dml_version='1.15.4'
dml_sha256='9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1'
directory="$destination/onnxruntime/win-x64"
ort="$directory/onnxruntime.dll"
dml="$directory/DirectML.dll"

pinned() {
  [[ -f "$1" ]] || return 1
  [[ "$(sha256sum "$1" | cut -d' ' -f1)" == "$2" ]]
}

if pinned "$ort" "$ort_sha256" && pinned "$dml" "$dml_sha256"; then
  echo "onnxruntime: have $ort and $dml"
  exit 0
fi
if [[ -f "$ort" || -f "$dml" ]]; then
  echo "onnxruntime: pinned DirectML runtime is missing or has the wrong hash, replacing it" >&2
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }
command -v unzip >/dev/null || { echo "unzip is required" >&2; exit 1; }

ort_url="https://www.nuget.org/api/v2/package/Microsoft.ML.OnnxRuntime.DirectML/$version"
dml_url="https://www.nuget.org/api/v2/package/Microsoft.AI.DirectML/$dml_version"
echo "fetch $ort_url"
curl -fsSL --retry 3 -o "$work/ort.nupkg" "$ort_url"
echo "fetch $dml_url"
curl -fsSL --retry 3 -o "$work/directml.nupkg" "$dml_url"
unzip -q -o "$work/ort.nupkg" 'runtimes/win-x64/native/onnxruntime.dll' -d "$work"
unzip -q -o "$work/directml.nupkg" 'bin/x64-win/DirectML.dll' -d "$work"
mkdir -p "$directory"
cp "$work/runtimes/win-x64/native/onnxruntime.dll" "$ort"
cp "$work/bin/x64-win/DirectML.dll" "$dml"

check() {
  local file="$1" expected="$2" label="$3"
  local actual
  actual="$(sha256sum "$file" | cut -d' ' -f1)"
  if [[ "$actual" != "$expected" ]]; then
    echo "onnxruntime: $label did not match the pinned SHA-256" >&2
    echo "  expected $expected" >&2
    echo "  actual   $actual" >&2
    rm -f "$ort" "$dml"
    exit 1
  fi
}
check "$ort" "$ort_sha256" "Microsoft.ML.OnnxRuntime.DirectML $version onnxruntime.dll"
check "$dml" "$dml_sha256" "Microsoft.AI.DirectML $dml_version DirectML.dll"
echo "onnxruntime: DirectML $version + DirectML.dll $dml_version -> $directory"
