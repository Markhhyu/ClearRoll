#pragma once

#include "image.hpp"
#include "view.hpp"

namespace spk::view {

bool resize_view(gpu::Gpu* gpu, Image& image, uint32_t width, uint32_t height,
                 ResizeFilter filter, std::string& error);

} // namespace spk::view
