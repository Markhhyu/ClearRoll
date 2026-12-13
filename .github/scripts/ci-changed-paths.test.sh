#!/usr/bin/env bash
# Classifier cases for ci-changed-paths.sh. The git/API half is the Actions
# step; this checks the decision the jobs actually branch on.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
script="$here/ci-changed-paths.sh"
fail=0

check() {
  local name="$1" input="$2" want="$3" got
  got="$(printf '%s\n' "$input" | bash "$script" --classify)"
  if [[ "$got" != "$want" ]]; then
    echo "FAIL $name"
    printf 'want:\n%s\ngot:\n%s\n' "$want" "$got"
    fail=1
  else
    echo "ok $name"
  fi
}

check "readme only" "README.md" $'frontend=false\nsafety_net=false'
check "engine prose" "engine/WINDOWS.md" $'frontend=false\nsafety_net=false'
check "desktop prose" "desktop/docs/WINDOWS-INSTALLER.md" $'frontend=false\nsafety_net=false'
check "ui source" "desktop/src/App.tsx" $'frontend=true\nsafety_net=false'
check "ui plus readme" $'README.md\ndesktop/src/App.tsx' $'frontend=true\nsafety_net=false'
check "engine source" "engine/src/pipeline.cpp" $'frontend=false\nsafety_net=true'
check "root cmake" "CMakeLists.txt" $'frontend=false\nsafety_net=true'
check "tauri" "desktop/src-tauri/src/lib.rs" $'frontend=true\nsafety_net=true'
check "agent reference" "desktop/agent/workspace.ts" $'frontend=true\nsafety_net=true'
check "agent fixture" "desktop/agent/fixtures/retouch-wire.json" $'frontend=true\nsafety_net=true'
check "shared recipe" "desktop/src/shared/adjustments.ts" $'frontend=true\nsafety_net=true'
check "export prep" "desktop/src/export/recipePrep.ts" $'frontend=true\nsafety_net=true'
check "agent docs" "desktop/agent/README.md" $'frontend=false\nsafety_net=false'
check "package script" "desktop/scripts/package.mjs" $'frontend=true\nsafety_net=true'
check "package json" "desktop/package.json" $'frontend=true\nsafety_net=true'
check "workflow" ".github/workflows/desktop.yml" $'frontend=true\nsafety_net=true'
check "hello script" ".github/scripts/host_hello.py" $'frontend=true\nsafety_net=true'
check "shipped licence markdown" "license/third-party/openexr-3.5.5-LICENSE.md" $'frontend=false\nsafety_net=true'
check "shared stock catalog" "assets/FilmStocks/StockCatalog.json" $'frontend=true\nsafety_net=true'
check "shared film cover" "assets/FilmStocks/FilmCovers/fujifilm_provia_100f.jpg" $'frontend=true\nsafety_net=true'
check "shared runtime licence" "assets/Licenses/Profiles-and-LUTs-CC-BY-SA-4.0.txt" $'frontend=true\nsafety_net=true'
check "shared Cineon LUT" "assets/DI/SpektraLab DI view, Cineon to ProPhoto RGB.cube" $'frontend=false\nsafety_net=true'
check "shared translations" "assets/i18n/zh-Hans.json" $'frontend=true\nsafety_net=false'
check "shared icon art" "assets/icons/Assets/1.background.svg" $'frontend=false\nsafety_net=true'
check "empty" "" $'frontend=false\nsafety_net=false'

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "ci-changed-paths: all cases passed"
