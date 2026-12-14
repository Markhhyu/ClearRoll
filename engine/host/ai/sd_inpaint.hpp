#pragma once

#include <cstdint>
#include <filesystem>
#include <span>
#include <string>
#include <vector>

namespace spkhost {

struct SdInpaintRequest {
    std::filesystem::path model, vae, clip, t5, lora;
    std::string prompt, negative_prompt;
    uint32_t width, height, seed;
    int steps;
    float cfg;
    std::span<const uint8_t> rgb, mask;
};

enum class SdInpaintResult { unavailable, failed, complete, complete_release_worker };
using SdInpaintProgress = void (*)(float, const std::string&);

SdInpaintResult sd_inpaint_vulkan(const SdInpaintRequest& request,
                                SdInpaintProgress progress,
                                std::vector<uint8_t>& output,
                                std::string& error);

} // namespace spkhost
