// The C ABI view of the device-lost latch.
//
// A real loss needs a Windows TDR or a driver fault, which no test can ask for.
// The latch is injected instead, through the same backend the engine renders
// on, and what this checks is the contract the host relies on: a fresh engine
// reports a live device, an injected loss is visible through spk_device_lost,
// and the engine still tears down on the lost device (Vulkan defines object
// destruction and memory release there, and a host that is exiting must not
// leak its process just because the GPU went away).
#include "spektrafilm/spk_engine.h"

#include "engine_test_hooks.hpp"
#include "vulkan_test_hooks.hpp"

#include <cstdio>
#include <memory>
#include <string>

namespace {

int fail(const char* what) {
    std::fprintf(stderr, "device-lost api: %s\n", what);
    return 1;
}

struct EngineDeleter {
    void operator()(spk_engine* engine) const { spk_engine_destroy(engine); }
};

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "usage: spk_device_lost_api <resources>\n");
        return 2;
    }
    std::unique_ptr<spk_engine, EngineDeleter> engine(spk_engine_create(argv[1], nullptr));
    if (!engine) {
        std::fprintf(stderr, "device-lost api: the engine did not start: %s\n", spk_last_error(nullptr));
        return 77;  // no usable Vulkan device: CTest skips this probe
    }
    if (spk_device_lost(engine.get()) != 0) return fail("a fresh engine reported a lost device");
    spk::gpu::Gpu* gpu = spk::gpu::test_gpu(engine.get());
    if (!gpu) return fail("the engine exposed no backend to latch");
    std::string error;
    if (!spk::gpu::test_latch_device_lost(gpu, error)) {
        std::fprintf(stderr, "device-lost api: %s\n", error.c_str());
        return 1;
    }
    if (spk_device_lost(engine.get()) != 1) return fail("an injected loss was not reported");
    const std::string name = gpu->device_name();
    // Destroying the engine on the lost device must still succeed, and must
    // not try to submit anything: the destructor only tears down.
    engine.reset();
    std::printf("device-lost api: %s, latched and torn down\n", name.c_str());
    return 0;
}
