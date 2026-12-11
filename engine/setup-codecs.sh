#!/usr/bin/env bash
# Pinned source dependencies. The system supplies CMake, a compiler, NASM and Perl.
set -euo pipefail
# GNU coreutils on Linux; macOS before 14 has only shasum.
command -v sha256sum >/dev/null || sha256sum() { shasum -a 256 "$@"; }
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
deps="${1:-$here/../build/deps/export-codecs}"
mkdir -p "$deps"
deps="$(cd "$deps" && pwd)"
fetch() {
    local name="$1" archive="$2" url="$3" sha="$4" temp
    shift 4
    [[ -f "$deps/$archive" ]] || curl --fail --location "$url" -o "$deps/$archive"
    printf '%s  %s\n' "$sha" "$deps/$archive" | sha256sum --check -
    temp="$(mktemp -d "$deps/.verify-XXXXXXXX")"
    tar "$@" -xf "$deps/$archive" -C "$temp"
    if [[ -d "$deps/$name" ]]; then
        if ! diff -qr "$temp/$name" "$deps/$name"; then
            rm -rf -- "$temp"
            echo "Modified codec source $name; existing files not overwritten." >&2
            return 1
        fi
    else
        mv -- "$temp/$name" "$deps/$name"
    fi
    rm -rf -- "$temp"
}
fetch libjpeg-turbo-3.2.1 libjpeg-turbo-3.2.1.tar.gz \
 https://github.com/libjpeg-turbo/libjpeg-turbo/releases/download/3.2.1/libjpeg-turbo-3.2.1.tar.gz \
 c27ad72a68da151177929aa969ae773a2da5ac2af9ce946079314fdac8cece7f
fetch libpng-1.6.59 libpng-1.6.59.tar.xz \
 https://download.sourceforge.net/libpng/libpng-1.6.59.tar.xz \
 d80dd2a38a37f803cb9b6ac7b14bd6e74ddc3b654780a8380bdf93523fdb4389
fetch zlib-ng-2.3.3 zlib-ng-2.3.3.tar.gz \
 https://codeload.github.com/zlib-ng/zlib-ng/tar.gz/refs/tags/2.3.3 \
 f9c65aa9c852eb8255b636fd9f07ce1c406f061ec19a2e7d508b318ca0c907d1
fetch libwebp-1.6.0 libwebp-1.6.0.tar.gz \
 https://storage.googleapis.com/downloads.webmproject.org/releases/webp/libwebp-1.6.0.tar.gz \
 e4ab7009bf0629fd11982d4c2aa83964cf244cffba7347ecd39019a9e38c4564
fetch libavif-1.4.2 libavif-1.4.2.tar.gz \
 https://codeload.github.com/AOMediaCodec/libavif/tar.gz/refs/tags/v1.4.2 \
 2b645287340ba5a631d268b551dc2d72bd73ac33335962dd36dcdb6d8366921d
fetch libaom-3.15.3 libaom-3.15.3.tar.gz \
 https://storage.googleapis.com/aom-releases/libaom-3.15.3.tar.gz \
 12c01dc731ed7b5a999e28120b45bf58a002ba3435a4ba2cfbc1e084a27c9c04
fetch libjxl-0.13.0 libjxl-0.13.0.tar.gz \
 https://codeload.github.com/libjxl/libjxl/tar.gz/refs/tags/v0.13.0 \
 24d18c9af2d1f5a17730b3f8d3f70a5c16e5ac303f5d9d5fe9dc00cf7ca82af2 --exclude='libjxl-0.13.0/tools/benchmark/metrics/*'
fetch brotli-1.2.1 brotli-1.2.1.tar.gz \
 https://codeload.github.com/google/brotli/tar.gz/refs/tags/v1.2.1 \
 98d35d11a78dc453aebb7d10c3748f3f73ff78c8267c0dc697b8631f67bf7e8f
fetch highway-1.2.0 highway-1.2.0.tar.gz \
 https://codeload.github.com/google/highway/tar.gz/refs/tags/1.2.0 \
 7e0be78b8318e8bdbf6fa545d2ecb4c90f947df03f7aadc42c1967f019e63343
