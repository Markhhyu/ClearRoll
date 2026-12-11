#!/bin/bash
# Refresh the shared runtime licences from their canonical copies.
#
# HANDOFF-DISTRIBUTION §2.3. Three obligations, and the second is the one that
# is easy to miss:
#
#   GPL-3.0-or-later   the application and the C++ engine. Distributing
#                      binaries requires the licence text and an offer of the
#                      corresponding source.
#   CC BY-SA 4.0       the 28 film and paper profiles, and the 8 baked print
#                      LUTs derived from them. They are Andrea Volpato's, and
#                      the licence names "an app's About screen" as a place
#                      the attribution must survive -- so the bundle carries
#                      the text and the app shows the credit.
#   Apache-2.0         vendored metal-cpp for the Metal reference engine.
#
# Copied rather than written by hand, and copied by a script rather than once:
# a licence text that drifts from the code it covers is worse than none, and
# the GPL is 674 lines nobody will diff.
#
# The result is checked in so a fresh clone can build immediately.
# Re-run when a source text changes.
set -euo pipefail

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$here/.." && pwd)     # the repository
out="$root/assets/Licenses"
mkdir -p "$out"

# The sources for ClearRoll, its upstream application, and its film profiles.
source_url="https://github.com/Markhhyu/ClearRoll"
spektralab_url="https://github.com/JamesQiu2005/SpektraLab"
upstream_url="https://github.com/andreavolpato/spektrafilm"

cp "$root/license/LICENSE" "$out/ClearRoll-GPL-3.0.txt"
cp "$root/license/SPEKTRAFILM_LICENSE.txt" "$out/Profiles-and-LUTs-CC-BY-SA-4.0.txt"
cp "$root/engine/third_party/metal-cpp/LICENSE.txt" "$out/metal-cpp-Apache-2.0.txt"

# Profiles-and-LUTs-CHANGELOG.txt is maintained alongside the profiles.

cat > "$out/README.txt" <<README
Licences and credits
====================

ClearRoll is free software. The application and its film assets are
accompanied by the licences and credits below.

  ClearRoll-GPL-3.0.txt
      The application and the C++ render engine, GPL-3.0-or-later. You have
      the right to the corresponding source code of this application:
      $source_url

  Profiles-and-LUTs-CC-BY-SA-4.0.txt
      The 28 film and paper profiles, and the 8 baked print-preview LUTs
      derived from them, by Andrea Volpato, CC BY-SA 4.0.
      $upstream_url
      Redistribution and derivatives must credit the author, link the
      project, and preserve that licence.

  Profiles-and-LUTs-CHANGELOG.txt
      What this application did and did not change about them. The profiles
      are unmodified; the LUTs are derivatives, and this says how they were
      made.

  metal-cpp-Apache-2.0.txt
      metal-cpp, Apple's C++ bindings for Metal, Apache-2.0. The retained
      Metal reference engine uses these bindings.

ClearRoll is derived from Hanze Qiu's SpektraLab, the upstream application and
C++ render engine: $spektralab_url
The film simulation, measured profiles and print+scan model are from
Andrea Volpato's spektrafilm.
README

printf 'licences   -> %s\n' "$out"
ls -1 "$out" | sed 's/^/             /'
