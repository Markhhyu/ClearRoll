#pragma once

#include "sd_inpaint.hpp"

#include <cstdlib>
#include <string_view>

namespace spkhost {

// Call once inside the dedicated worker, after selecting the Vulkan device but
// before GGML initializes its buffers. Windows/NVIDIA can otherwise sustain
// multi-GB/s PCIe traffic with host-visible VRAM during large inpaint requests.
inline bool configure_inpaint_vram(std::string_view description) {
#ifdef _WIN32
    constexpr auto option = "GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM";
    if (description.starts_with("NVIDIA ") && !std::getenv("GGML_VK_PREFER_HOST_MEMORY") &&
        !std::getenv(option))
        return _putenv_s(option, "1") == 0;
#else
    (void)description;
#endif
    return false;
}

// The da1c031 microbenchmark can select im2col even when its full-size VAE
// workspace alone needs nearly 8 GiB. Keep direct convolution for the tested pack and
// shape only. Other architectures and custom pipelines retain auto probing.
inline bool prefer_direct_inpaint_conv(std::string_view device, const SdInpaintRequest& request) {
    return device.starts_with("NVIDIA GeForce RTX ") &&
           request.width == 1024 && request.height == 1024 &&
           request.vae.empty() && request.lora.empty() &&
           request.model.filename() == "stable-diffusion-v1-5-inpainting-Q8_0.gguf";
}

} // namespace spkhost
