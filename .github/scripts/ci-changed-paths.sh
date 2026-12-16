#!/usr/bin/env bash
# Which desktop CI jobs a change can affect.
#
#   ci-changed-paths.sh --classify          filenames on stdin
#   ci-changed-paths.sh                     GitHub Actions step
#
# --classify prints two lines, frontend= and safety_net=, each true or false.
# The Actions step also reports package_windows and package_linux. Tags,
# dispatches and incomplete diffs force all tests. Only explicit packaging
# requests and version tag pushes produce installers.
set -euo pipefail

classify() {
  local frontend=false safety=false f
  while IFS= read -r f || [[ -n "${f:-}" ]]; do
    [[ -z "${f:-}" ]] && continue
    # Prose does not change the host or the tests. Licence texts do: the
    # installer copies license/third-party and the shared runtime assets.
    case "$f" in
      .node-version|assets/FilmStocks/*|assets/Licenses/*)
        frontend=true
        safety=true
        continue
        ;;
      assets/DI/*)
        safety=true
        continue
        ;;
      assets/i18n/*)
        frontend=true
        continue
        ;;
      assets/icons/*|scripts/gen-stock-catalog.py|scripts/bundle-licenses.sh)
        safety=true
        continue
        ;;
      license/*) ;;
      *.md) continue ;;
    esac
    case "$f" in
      desktop/docs/*) ;;
      desktop/*|.github/workflows/desktop.yml|.github/scripts/*)
        frontend=true
        ;;
    esac
    case "$f" in
      desktop/agent/*|desktop/src/shared/*|desktop/src/export/*)
        # The native parity suite exercises both clients.
        safety=true
        ;;
      engine/*|CMakeLists.txt|license/*|desktop/src-tauri/*|desktop/scripts/*|desktop/package.json|desktop/package-lock.json|.github/workflows/desktop.yml|.github/scripts/*)
        safety=true
        ;;
    esac
  done
  printf 'frontend=%s\nsafety_net=%s\n' "$frontend" "$safety"
}

if [[ "${1:-}" == "--classify" ]]; then
  classify
  exit 0
fi

emit() {
  local frontend="$1" safety="$2" reason="$3"
  local windows=false linux=false
  # Never infer a packaging request from changed files or an API failure.
  if [[ "${EVENT_NAME:-}" == push && "${GITHUB_REF:-}" == refs/tags/v* ]]; then
    windows=true
    linux=true
  elif [[ "${EVENT_NAME:-}" == workflow_dispatch ]]; then
    case "${PACKAGE_TARGET:-none}" in
      windows) windows=true ;;
      linux) linux=true ;;
      both) windows=true; linux=true ;;
      none) ;;
      *) echo "Unknown package target" >&2; return 1 ;;
    esac
    # The existing pre-release gate requires both packages to pass.
    if [[ "${GITHUB_REF:-}" == refs/heads/main && "${PUBLISH_WINDOWS:-}" == true ]]; then
      windows=true
      linux=true
    fi
  fi
  echo "CI path filter: frontend=$frontend safety_net=$safety package_windows=$windows package_linux=$linux ($reason)"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    {
      echo "frontend=$frontend"
      echo "safety_net=$safety"
      echo "package_windows=$windows"
      echo "package_linux=$linux"
      echo "reason=$reason"
    } >> "$GITHUB_OUTPUT"
  fi
}

force_all() {
  emit true true "$1"
  exit 0
}

if [[ "${REF_TYPE:-}" == "tag" ]]; then
  force_all "version tag"
fi
if [[ "${FORCE_ALL:-}" == "1" || "${EVENT_NAME:-}" == "workflow_dispatch" ]]; then
  force_all "manual run"
fi

base=""
head=""
if [[ "${EVENT_NAME:-}" == "pull_request" ]]; then
  base="${BASE_SHA:-}"
  head="${HEAD_SHA:-}"
else
  base="${BEFORE_SHA:-}"
  head="${GITHUB_SHA:-}"
  if [[ -z "$base" || "$base" == 0000000000000000000000000000000000000000 ]]; then
    force_all "new branch, no parent to diff"
  fi
fi
if [[ -z "$base" || -z "$head" ]]; then
  force_all "missing base or head sha"
fi

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
if ! gh api "repos/${GITHUB_REPOSITORY}/compare/${base}...${head}" > "$tmp"; then
  force_all "compare API failed; running all checks"
fi

parsed="$(python3 - "$tmp" << 'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
files = data.get("files")
if not isinstance(files, list):
    sys.exit(2)
# The compare response stops at 300 files and does not say which were cut.
if len(files) >= 300:
    sys.exit(3)
for item in files:
    # A rename lists the new path. The old path has to count too, or moving
    # a file out of engine/ would skip the host build.
    for key in ("filename", "previous_filename"):
        name = item.get(key)
        if name:
            print(name)
PY
)" || {
  status=$?
  if [[ "$status" -eq 3 ]]; then
    force_all "diff has 300 or more files; running all checks"
  fi
  force_all "compare response had no file list; running all checks"
}

echo "Changed files:"
if [[ -n "$parsed" ]]; then
  printf '%s\n' "$parsed"
else
  echo "(none)"
fi
result="$(printf '%s\n' "$parsed" | classify)"
frontend="${result%%$'\n'*}"
safety="${result#*$'\n'}"
emit "${frontend#frontend=}" "${safety#safety_net=}" "paths"
