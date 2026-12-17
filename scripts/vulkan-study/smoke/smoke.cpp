// Synthetic synchronization check, independent of RAW decoding and the B1 study.
#include "gpu/gpu.hpp"
#include <array>
#include <iostream>
#include <memory>
#include <string>

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    using namespace spk::gpu;
    std::string error;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(argv[1], error));
    if (!gpu || !gpu->vulkan_api_version() || std::string(gpu->vulkan_api_version()) != "1.2" ||
        !gpu->check_math_mode(error)) {
        std::cerr << "Vulkan 1.2 and math probe required\n";
        return 1;
    }
    auto checkpoint = [&] {
        std::cerr << "snapshot begin\n";
        gpu->device_heap_capacity_bytes();
        std::cerr << "snapshot end\n";
    };
    checkpoint();
    for (int i = 1; i <= 3; ++i) {
        std::array<float, 4> input{float(i), 3.f, -2.f, 0.5f}, output{};
        // Last pass reads a transfer fill directly in the same batch.
        // Seed the destination so a skipped dispatch cannot pass as zeros.
        const bool fill = i == 3;
        auto seeded = gpu->upload(input.data(), sizeof(input), error);
        if (!seeded) return 1;
        auto src = fill ? gpu->alloc_zeroed(sizeof(input), error) : seeded;
        auto dst = fill ? seeded : gpu->alloc(sizeof(output), error);
        const auto expected = fill ? std::array<float, 4>{} : std::array<float, 4>{3.f * i, 0.f, -1.f, 0.f};
        if (!src || !dst ||
            !gpu->dispatch("spk_split_probe", {Arg::buf(src), Arg::buf(dst)}, 2, error) ||
            !gpu->flush(error) ||
            !gpu->read(dst.get(), 0, output.data(), sizeof(output), error) ||
            output != expected) {
            std::cerr << "Synthetic dispatch or readback failed\n";
            return 1;
        }
        checkpoint();
    }
    return 0;
}
