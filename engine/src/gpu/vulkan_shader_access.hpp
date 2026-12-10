#pragma once

#include "volk.h"

#include <cstdint>
#include <limits>
#include <span>
#include <vector>

namespace spk::gpu {

// GLSL's buffer qualifiers appear on the variable or the sole member of
// glslang's SSBO wrapper. Unqualified bindings are conservatively read-write.
inline bool reflect_buffer_access(std::span<const uint32_t> spirv, std::span<VkAccessFlags> bindings) {
    constexpr uint32_t kMagic = 0x07230203;
    constexpr size_t kHeader = 5;
    if (spirv.size() < kHeader || spirv[0] != kMagic || spirv[3] > spirv.size()) return false;
    constexpr uint32_t kNoBinding = std::numeric_limits<uint32_t>::max();
    struct Resource {
        uint32_t binding = kNoBinding;
        uint32_t type = 0;
        bool non_readable = false;
        bool non_writable = false;
    };
    std::vector<Resource> ids(spirv[3]);
    auto decorate = [](Resource& resource, uint32_t decoration) {
        if (decoration == 24) resource.non_writable = true; // NonWritable
        if (decoration == 25) resource.non_readable = true; // NonReadable
    };
    for (size_t cursor = kHeader; cursor < spirv.size();) {
        const uint32_t header = spirv[cursor];
        const size_t words = header >> 16;
        if (!words || words > spirv.size() - cursor) return false;
        const auto ins = spirv.subspan(cursor, words);
        switch (header & 0xffffu) {
            case 32: // OpTypePointer
                if (words == 4 && ins[1] < ids.size() && ins[3] < ids.size())
                    ids[ins[1]].type = ins[3];
                break;
            case 59: // OpVariable
                if (words >= 4 && ins[2] < ids.size() && ins[1] < ids.size())
                    ids[ins[2]].type = ins[1];
                break;
            case 71: // OpDecorate
                if (words >= 3 && ins[1] < ids.size()) {
                    auto& target = ids[ins[1]];
                    if (words == 4 && ins[2] == 33) target.binding = ins[3]; // Binding
                    decorate(target, ins[2]);
                }
                break;
            case 72: // OpMemberDecorate
                if (words >= 4 && ins[1] < ids.size() && ins[2] == 0)
                    decorate(ids[ins[1]], ins[3]);
                break;
            default:
                break;
        }
        cursor += words;
    }
    for (const auto& variable : ids) {
        if (variable.binding >= bindings.size()) continue;
        const auto& block = ids[ids[variable.type].type];
        bindings[variable.binding] =
            (variable.non_readable || block.non_readable ? 0u : VK_ACCESS_SHADER_READ_BIT) |
            (variable.non_writable || block.non_writable ? 0u : VK_ACCESS_SHADER_WRITE_BIT);
    }
    return true;
}

} // namespace spk::gpu
