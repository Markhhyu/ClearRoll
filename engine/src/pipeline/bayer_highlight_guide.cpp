#include "bayer_highlight_guide.hpp"

#include <array>
#include <utility>

namespace spk::view {
namespace {

struct GuideLevel {
    uint32_t w = 0, h = 0;
    gpu::BufferRef measured;

    size_t cells() const { return size_t(w) * h; }
    size_t bytes() const { return cells() * 4 * sizeof(float); }
};

} // namespace

gpu::BufferRef solve_bayer_highlight_guide(gpu::Gpu& gpu, const gpu::BufferRef& mosaic,
                                         const gpu::BufferRef& params, uint32_t width,
                                         uint32_t height, uint32_t cfa, std::string& error) {
    // The finest cell is a 4x4 sensor block. Four reductions grow support up
    // to 64-pixel cells without allocating any full-resolution RGB scratch.
    std::array<GuideLevel, 5> levels;
    auto& base = levels.front();
    base.w = (width + 3) / 4;
    base.h = (height + 3) / 4;
    base.measured = gpu.alloc(base.bytes(), error);
    if (!base.measured) return {};
    const uint32_t seed_meta[] = {width, height, cfa, base.w};
    if (!gpu.dispatch("spk_bayer_guide_seed",
                      {gpu::Arg::buf(mosaic), gpu::Arg::buf(params), gpu::Arg::inline_bytes(seed_meta, 4),
                       gpu::Arg::buf(base.measured)}, base.cells(), error)) return {};

    size_t count = 1;
    while (count < levels.size()) {
        const auto& parent = levels[count - 1];
        if (parent.w == 1 && parent.h == 1) break;
        auto& level = levels[count++];
        level.w = (parent.w + 1) / 2;
        level.h = (parent.h + 1) / 2;
        level.measured = gpu.alloc(level.bytes(), error);
        if (!level.measured) return {};
        const uint32_t meta[] = {parent.w, parent.h, level.w, level.h};
        if (!gpu.dispatch("spk_bayer_guide_reduce",
                          {gpu::Arg::buf(parent.measured), gpu::Arg::inline_bytes(meta, 4),
                           gpu::Arg::buf(level.measured)}, level.cells(), error)) return {};
    }

    gpu::BufferRef coarse;
    uint32_t coarse_w = 0, coarse_h = 0;
    while (count > 0) {
        auto& level = levels[--count];
        auto current = gpu.alloc(level.bytes(), error);
        if (!current) return {};
        auto next = gpu.alloc(level.bytes(), error);
        if (!next) return {};
        const uint32_t meta[] = {level.w, level.h, coarse_w, coarse_h};
        const auto measured = gpu::Arg::buf(level.measured);
        const auto sizes = gpu::Arg::inline_bytes(meta, 4);
        if (!gpu.dispatch("spk_bayer_guide_init",
                          {measured, gpu::Arg::buf(coarse ? coarse : level.measured),
                           sizes, gpu::Arg::buf(current)}, level.cells(), error)) return {};
        // Direct coarse interpolation transports the boundary over long
        // distances. A fixed number of local relaxations then restores
        // gradients at each finer scale and bounds the decode cost.
        constexpr unsigned relaxations = 6;
        for (unsigned step = 0; step < relaxations; ++step) {
            if (!gpu.dispatch("spk_bayer_guide_relax",
                              {measured, gpu::Arg::buf(current), sizes, gpu::Arg::buf(next)},
                              level.cells(), error)) return {};
            std::swap(current, next);
        }
        if (!gpu.flush(error)) return {};
        level.measured.reset();
        coarse = std::move(current);
        coarse_w = level.w;
        coarse_h = level.h;
    }
    return coarse;
}

} // namespace spk::view
