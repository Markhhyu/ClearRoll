#!/usr/bin/env bash
# Start isolated virtual displays. Do not connect to the user's desktop.
set -euo pipefail
cd "$(dirname "$0")"
runtime=$(mktemp -d)
export XDG_RUNTIME_DIR="$runtime"
export LIBGL_ALWAYS_SOFTWARE=1
node build.mjs "$runtime/chart.html"

GDK_BACKEND=x11 xvfb-run -a /usr/bin/python3 snapshot.py x11 "$runtime/chart.html"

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
GDK_BACKEND=wayland WAYLAND_DISPLAY=clearroll-wayland /usr/bin/python3 snapshot.py wayland "$runtime/chart.html"
