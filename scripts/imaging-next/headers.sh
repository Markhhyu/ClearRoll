#!/usr/bin/env bash
# Research only. The product build keeps its own Vulkan SDK pin.
set -euo pipefail
dest=${1:?provide a fresh checkout directory}
git clone -q --depth 1 --branch v1.4.371 https://github.com/KhronosGroup/Vulkan-Headers.git "$dest"
test "$(git -C "$dest" rev-parse HEAD)" = 27673755cc88467e5d201001df7152475275a97f
test "$(git -C "$dest" rev-parse 'HEAD^{tree}')" = e4dc43e72f010542967ab29c400df44d485a9ef9
