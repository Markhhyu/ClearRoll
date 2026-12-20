// Synthetic DIR residual. Check the actual binding map and a partially filled group.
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
    if (!gpu || !gpu->check_math_mode(error)) return 1;
    constexpr uint32_t n = 771;
    std::array<float, n+1> src{}, developed{}, flat{}, expected{}, result{};
    for (uint32_t i = 0; i < n; ++i) {
        src[i] = float(i % 13) / 16;
        developed[i] = float(i % 11) / 8;
        flat[i] = float(i % 17) / 32;
        expected[i] = src[i] + (developed[i] - flat[i]);
    }
    // Reassociation as (1 + 2^24) - 2^24 loses the unit.
    src[0] = expected[0] = 1;
    developed[0] = flat[0] = 16777216;
    result[n] = expected[n] = -5;
    auto a = gpu->upload(src.data(), sizeof(src), error);
    auto b = gpu->upload(developed.data(), sizeof(developed), error);
    auto c = gpu->upload(flat.data(), sizeof(flat), error);
    auto dst = gpu->upload(result.data(), sizeof(result), error);
    if (!a || !b || !c || !dst ||
        !gpu->dispatch("spk_dir_eff", {Arg::buf(a), Arg::buf(b), Arg::buf(c),
                      Arg::inline_bytes(&n, 1), Arg::buf(dst)}, n, error) ||
        !gpu->flush(error) || !gpu->read(dst.get(), 0, result.data(), sizeof(result), error) ||
        result != expected) {
        std::cerr << "DIR shader mismatch " << error << '\n';
        return 1;
    }
    std::cout << "771 FP32 values and guard matched\n";
}
