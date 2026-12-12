#!/usr/bin/env bash
# Default to isolated virtual displays. Only --session uses the user's desktop.
set -euo pipefail
cd "$(dirname "$0")"
/usr/bin/python3 -B test_swatches.py
runtime=$(mktemp -d)
trap 'rm -f -- "$runtime/chart.html"; rmdir -- "$runtime" 2>/dev/null || true' EXIT
if [[ ${1:-} == --session ]]; then
  case "${2:-}" in
    x11|wayland) backend=$2 ;;
    *) echo "Usage: bash check.sh --session x11|wayland" >&2; exit 2 ;;
  esac
  node build.mjs "$runtime/chart.html"
  GDK_BACKEND="$backend" /usr/bin/python3 -B snapshot.py "$backend" "$runtime/chart.html" --session
  exit
fi
if (( $# )); then exit 2; fi
export XDG_RUNTIME_DIR="$runtime"
export LIBGL_ALWAYS_SOFTWARE=1
node build.mjs "$runtime/chart.html"

GDK_BACKEND=x11 xvfb-run -a /usr/bin/python3 -B snapshot.py x11 "$runtime/chart.html"

weston --backend=headless-backend.so --socket=clearroll-wayland --idle-time=0 \
  --width=1024 --height=768 --log="$runtime/weston.log" &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
for ((i=0; i<100; i++)); do
  [[ -S "$runtime/clearroll-wayland" ]] && break
  sleep .1
done
if [[ ! -S "$runtime/clearroll-wayland" ]]; then
  cat "$runtime/weston.log"
  exit 1
fi
GDK_BACKEND=wayland WAYLAND_DISPLAY=clearroll-wayland /usr/bin/python3 -B snapshot.py wayland "$runtime/chart.html"
