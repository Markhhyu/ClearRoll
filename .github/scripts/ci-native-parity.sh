#!/usr/bin/env bash
# Run from desktop/ with either the unbundled debug executable or the packaged build.
set -euo pipefail
export OMP_NUM_THREADS=2
npm run build:agent
python3 scripts/make-realhost-raw.py "$RUNNER_TEMP/agent.dng"
python3 agent/native-parity.py \
  --exe "${1:?expected path to clearroll}" \
  --host ../build/host-linux-x64/clearroll-host \
  --resources ../build/host-linux-x64/engine \
  --reference agent-dist/agents/agent.mjs \
  --node "$(command -v node)" --raw "$RUNNER_TEMP/agent.dng"
