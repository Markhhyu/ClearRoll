#pragma once

#include "gpu/gpu.hpp"

#include <cstdint>
#include <string>

namespace spk::view {

// RGB plus measurement support on a four-photosite-pitch grid.
gpu::BufferRef solve_bayer_highlight_guide(gpu::Gpu& gpu, const gpu::BufferRef& mosaic,
                                         const gpu::BufferRef& params, uint32_t width,
                                         uint32_t height, uint32_t cfa, std::string& error);

} // namespace spk::view
