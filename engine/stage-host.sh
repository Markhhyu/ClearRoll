#!/usr/bin/env bash
# stage-host.sh <cmake-build-dir> <stage-dir> <host-binary-name>
#
# Copies a built clearroll-host, the engine resources it renders with and the
# licence texts its binary and data carry into the layout HOST-PROTOCOL.md §4
# names. Shared by build-linux.sh and build-windows-cross.sh.
#
# What the binary carries, and therefore what licenses/ must hold:
#   ClearRoll, GPL-3.0-or-later             license/LICENSE
#   spektrafilm (upstream engine), GPL-3.0  license/SPEKTRAFILM_LICENSE.txt
#   profiles and LUTs, CC BY-SA 4.0         engine/resources/profiles, print LUTs
#   LibRaw 0.22.3, LGPL-2.1 (of its LGPL/CDDL dual licence), statically linked
#   stb (public domain / MIT), volk (MIT), Vulkan-Headers (Apache-2.0 OR MIT,
#   compile time only)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
build="$1"; stage="$2"; binary="$3"
deps="${CLEARROLL_DEPS_DIR:-${SPEKTRALAB_DEPS_DIR:-$repo/build/deps}}"

host="$build/engine/host/$binary"
[[ -f "$host" ]] || { echo "no $host; build first" >&2; exit 1; }
[[ -d "$build/engine/resources/vulkan" ]] || { echo "no SPIR-V in $build/engine/resources/vulkan" >&2; exit 1; }

rm -rf "$stage.partial"
mkdir -p "$stage.partial/engine" "$stage.partial/licenses"
cp "$host" "$stage.partial/"
worker="$build/engine/host/clearroll-inpaint-worker${binary#clearroll-host}"
if [[ -f "$worker" ]]; then
  cp "$worker" "$stage.partial/"
fi
cp -R "$build/engine/resources/." "$stage.partial/engine/"
[[ -f "$stage.partial/engine/io/sRGB.icc" ]] || { echo "io/sRGB.icc missing from resources" >&2; exit 1; }
ls "$stage.partial/engine/vulkan/"*.spv >/dev/null

lic="$stage.partial/licenses"
cp "$repo/license/LICENSE" "$lic/ClearRoll-GPL-3.0.txt"
cp "$repo/license/SPEKTRAFILM_LICENSE.txt" "$lic/spektrafilm-LICENSE.txt"
cp "$repo/assets/Licenses/Profiles-and-LUTs-CC-BY-SA-4.0.txt" "$lic/"
cp "$repo/assets/Licenses/Profiles-and-LUTs-CHANGELOG.txt" "$lic/"
cp "$here/resources_product/NOTICE.md" "$lic/Product-profiles-NOTICE.md"
cp "$here/resources_product/fonts/LICENSE" "$lic/Imprint-fonts-LICENSE.txt"
cp "$here/resources_product/fonts/DejaVu-LICENSE" "$lic/Imprint-mono-font-DejaVu-LICENSE.txt"
cp "$here/resources_product/fonts/MaShanZheng-OFL.txt" "$lic/MaShanZheng-OFL.txt"
cp "$here/third_party/stb/LICENSE" "$lic/stb-LICENSE.txt"
cp "$deps/LibRaw-0.22.3/LICENSE.LGPL" "$lic/LibRaw-LGPL-2.1.txt"
cp "$deps/LibRaw-0.22.3/COPYRIGHT" "$lic/LibRaw-COPYRIGHT.txt"
cp "$here/third_party/stb/LICENSE" "$lic/stb-LICENSE.txt"
cp "$here/third_party/volk/LICENSE.md" "$lic/volk-LICENSE.txt"
cp "$here/third_party/vma/LICENSE.txt" "$lic/vma-LICENSE.txt"
cp "$deps/Vulkan-Headers/LICENSE.md" "$lic/Vulkan-Headers-LICENSE.txt"
cp "$build/engine/host/third-party/codecs/"* "$lic/"
cp "$build/engine/host/third-party/input-codecs/"* "$lic/"
cp "$build/engine/host/third-party/lens/"* "$lic/"

# The subject mask needs the DirectML ONNX Runtime beside the host on Windows.
# onnxruntime.dll imports DirectML.dll from its own directory, so the two files
# stay together. They are not tracked (binaries under .gitignore). A build that
# never ran engine/setup-onnxruntime.sh would stage a host that cannot load the
# model. find_dll's first candidate is the parent of the resources directory,
# which is this stage root (and, once packaged, host/ next to host/engine).
# A second copy inside engine/ is not staged: the DirectML build cannot load
# from there unless DirectML.dll is copied again, and the parent copy is the
# one the host opens.
case "$binary" in
  *.exe)
    if [[ "${CLEARROLL_BUNDLE_ONNXRUNTIME:-${SPEKTRALAB_BUNDLE_ONNXRUNTIME:-0}}" == "1" ]]; then
      ort_dir="$deps/onnxruntime/win-x64"
      ort="$ort_dir/onnxruntime.dll"
      dml="$ort_dir/DirectML.dll"
      [[ -f "$ort" && -f "$dml" ]] || { echo "no DirectML runtime in $ort_dir; run engine/setup-onnxruntime.sh $deps first" >&2; exit 1; }
      cp "$ort" "$stage.partial/onnxruntime.dll"
      cp "$dml" "$stage.partial/DirectML.dll"
    fi
    ;;
esac

cat > "$lic/README.txt" <<'EOF'
clearroll-host is free software under the GNU General Public License,
version 3 or (at your option) any later version (ClearRoll-GPL-3.0.txt).
The full corresponding source is the ClearRoll repository at the commit
this build was made from.

Bundled third-party components:
  LibRaw 0.22.3        LGPL-2.1, statically linked; source: libraw.org, and
                       engine/setup-libraw.sh fetches the exact pinned tree.
  stb_image, stb_image_write, stb_truetype   public domain / MIT (stb-LICENSE.txt)
  volk                 MIT (volk-LICENSE.txt)
  Vulkan-Headers       Apache-2.0 OR MIT, compile time only
  ONNX Runtime 1.24.4 / DirectML 1.15.4  Optional Windows L1 subject-segmentation model pack (installed on demand)
  libjpeg-turbo 3.2.1   IJG and BSD-3-Clause, statically linked
  libpng 1.6.59        PNG Reference Library License v2, statically linked
  zlib-ng 2.3.3        zlib license, statically linked
  libwebp 1.6.0       BSD-3-Clause and WebM patent grant, statically linked
  libavif 1.4.2, libaom 3.15.3   BSD-2-Clause, with AOMedia patent grant and bundled third-party notices
  JPEG XL 0.13.0     BSD-3-Clause with patent grant, statically linked with Brotli and Highway
  libheif 1.23.7      LGPL-3.0, statically linked, HEVC input only
  libde265 1.1.3      LGPL-3.0, statically linked
  OpenEXR 3.5.5      BSD-3-Clause, statically linked (plus embedded
                      libdeflate MIT, OpenJPH BSD-2-Clause, zstd BSD-3-Clause)
  Imath 3.2.3        BSD-3-Clause, statically linked
  LittleCMS 2.20     MIT, statically linked
  Lensfun DB       CC BY-SA 3.0 bundled calibration database; lens correction
                   algorithms ported from Lensfun (LGPL-3.0-or-later) under GPL-3.0-or-later.
Exact codec sources and checksums: engine/setup-codecs.sh / setup-codecs.ps1.
Input codec sources/checksums: engine/cmake/input-codecs-pins.json;
engine/setup-input-codecs.py builds them without fetching unpinned subprojects.
This software is based in part on the work of the Independent JPEG Group.
The original spektrafilm profiles and print LUTs under engine/: CC BY-SA 4.0
(Profiles-and-LUTs-CC-BY-SA-4.0.txt, with attribution in the CHANGELOG).
ClearRoll's black-and-white product profiles: Product-profiles-NOTICE.md.
Embedded Liberation Sans imprint fonts: Imprint-fonts-LICENSE.txt (SIL OFL 1.1).
Embedded DejaVu Sans Mono Bold imprint font: Imprint-mono-font-DejaVu-LICENSE.txt
(Bitstream Vera / DejaVu licence).
stb_truetype: stb-LICENSE.txt (MIT option).
EOF
rm -rf "$stage"
mv "$stage.partial" "$stage"
