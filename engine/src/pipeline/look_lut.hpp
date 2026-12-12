#pragma once

#include <array>
#include <cmath>
#include <span>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace spk::view {

// Borrowed for a single view::process call. No file paths or pack lookups
// belong on the GPU thread. The caller supplies a resolved L1 table.
struct Lut3DNode {
    unsigned size;
    std::string_view input, output;
    std::array<float, 3> domain_min, domain_max;
    std::span<const float> rgb;
    float strength; // percent

    static float encoding(std::string_view name) {
        if (name == "linear") return 0;
        if (name == "prophoto") return 1;
        if (name == "srgb") return 2;
        if (name == "display-p3") return 3;
        throw std::runtime_error("view: unsupported LUT encoding");
    }

    // Keep binding 2's five curve rows intact. The LUT suffix is present
    // only for active looks, so ordinary frames use the original allocation.
    std::vector<float> pack(const std::array<float, 1280>& curves, std::array<float, 64>& settings) const {
        if (!std::isfinite(strength) || strength < 0 || strength > 100)
            throw std::runtime_error("view: invalid LUT strength");
        if ((size != 17 && size != 33 && size != 65) || rgb.size() != 3u * size * size * size)
            throw std::runtime_error("view: invalid LUT size");
        for (unsigned i = 0; i < 3; ++i) {
            const float width = domain_max[i] - domain_min[i];
            if (!(width > 0) || !std::isfinite(width))
                throw std::runtime_error("view: invalid LUT domain");
        }
        settings[57] = strength / 100.f;
        settings[58] = float(size);
        settings[59] = encoding(input);
        settings[60] = encoding(output);
        std::vector<float> packed;
        packed.reserve(curves.size() + 6 + rgb.size());
        packed.insert(packed.end(), curves.begin(), curves.end());
        packed.insert(packed.end(), domain_min.begin(), domain_min.end());
        packed.insert(packed.end(), domain_max.begin(), domain_max.end());
        for (const float sample : rgb) {
            if (!std::isfinite(sample)) throw std::runtime_error("view: non-finite LUT sample");
            packed.push_back(sample);
        }
        return packed;
    }
};
} // namespace spk::view
