#!/usr/bin/env bash
# build-linux.sh -- build clearroll-host for Linux x64 and stage it.
#
#   engine/build-linux.sh [--test] [--no-deps] [--clang]
#
# 1. engine/setup-deps.sh: pinned LibRaw 0.22.3 + Vulkan-Headers into the
#    gitignored build/deps (verified; skipped with --no-deps).
# 2. CMake + Ninja in build/linux: the engine (Vulkan backend, kernels to
#    SPIR-V), LibRaw, clearroll-host, and the tests. libstdc++/libgcc are
#    linked statically so the binary needs only glibc and a Vulkan loader.
# 3. --test: CTest (on whatever Vulkan device is present -- lavapipe on CI)
#    and engine/tests/host_smoke.py against the staged host.
# 4. Stages build/host-linux-x64/ in the layout desktop/HOST-PROTOCOL.md §4
#    names: clearroll-host, engine/ (baked resources, vulkan/*.spv,
#    io/sRGB.icc) and licenses/.
#
# The macOS build (engine/build.sh, Xcode) does not read anything here.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
build="${CLEARROLL_BUILD_DIR:-${SPEKTRALAB_BUILD_DIR:-$repo/build/linux}}"
stage="$repo/build/host-linux-x64"
run_tests=0
fetch=1
use_clang=0
for arg in "$@"; do
  case "$arg" in
    --test) run_tests=1 ;;
    --no-deps) fetch=0 ;;
    --clang) use_clang=1 ;;
    *) echo "usage: $0 [--test] [--no-deps] [--clang]" >&2; exit 2 ;;
  esac
done

if [[ $use_clang == 1 ]]; then
  command -v clang >/dev/null && command -v clang++ >/dev/null || { echo "--clang requires clang and clang++ on PATH" >&2; exit 2; }
  export CC=clang
  export CXX=clang++
fi

deps="${CLEARROLL_DEPS_DIR:-${SPEKTRALAB_DEPS_DIR:-$repo/build/deps}}"
input_prefix="${CLEARROLL_INPUT_CODEC_PREFIX:-${SPEKTRALAB_INPUT_CODEC_PREFIX:-$deps/input-codecs/install-linux}}"
lens_prefix="${CLEARROLL_LENS_PREFIX:-${SPEKTRALAB_LENS_PREFIX:-$deps/lens-codecs/install-linux}}"
if [[ $fetch == 1 ]]; then
  "$here/setup-deps.sh" "$deps" >/dev/null
  python3 "$here/setup-input-codecs.py" --sources "$deps/input-codecs" \
    --build "$build/input-codecs" --install "$input_prefix" --generator Ninja
  python3 "$here/setup-lens-codecs.py" --sources "$deps/lens-codecs" \
    --build "$build/lens-codecs" --install "$lens_prefix"
fi

version="$(git -C "$repo" describe --always --dirty 2>/dev/null || echo unknown)"
cmake -S "$repo" -B "$build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DSPEKTRALAB_BUILD_NATIVE_RAW=ON -DSPEKTRALAB_BUILD_HOST=ON \
  -DSPEKTRALAB_REQUIRE_VULKAN=ON -DSPEKTRALAB_STATIC_RUNTIME=ON \
  -DSPEKTRALAB_INPUT_CODEC_PREFIX="$input_prefix" \
  -DSPEKTRALAB_LENS_PREFIX="$lens_prefix" \
  -DSPEKTRALAB_HOST_VERSION="0.1.0+$version"
ninja -C "$build"

"$here/stage-host.sh" "$build" "$stage" clearroll-host

if [[ $run_tests == 1 ]]; then
  (cd "$build" && ctest --output-on-failure)
  python3 "$here/tests/host_smoke.py" --host "$stage/clearroll-host" --resources "$stage/engine"
fi
echo "staged $stage" >&2
