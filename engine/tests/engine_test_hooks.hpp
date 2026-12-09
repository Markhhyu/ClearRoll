// Test-only: the backend behind a C-ABI engine, so `device_lost_api` can latch
// a loss exactly as a real TDR would, without provoking one. Declared next to
// the tests that use it rather than in a public header: the engine itself never
// calls it, and a shipping build pays one unused symbol for the ability to
// exercise the recovery policy on a developer machine.
#pragma once

#include "gpu/gpu.hpp"

struct spk_engine;

namespace spk::gpu {

// The backend `engine` renders on, or null when the engine has none.
Gpu* test_gpu(spk_engine* engine);

}  // namespace spk::gpu
