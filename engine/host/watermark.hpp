#pragma once
#include <cstdint>
#include <filesystem>
#include <string>
#include <string_view>
#include <vector>

namespace spkhost {

struct WatermarkSpec {
    std::string text;
    // bottom-right | bottom-left | top-right | top-left | center
    std::string position = "bottom-right";
    double opacity = 0.75;
    // Fraction of the short edge, 0.01..0.20.
    double size = 0.045;
};

// The wire selects one of the bundled fonts, never a path.
const char* watermark_font_file(std::string_view id);

// Draw a text watermark into packed RGB/RGBA pixels.  bpp is 3 (8-bit RGB),
// 4 (RGBA8), or 6 (RGBA16 little-endian).  Returns false if the text is empty,
// the font cannot be read, or the buffer does not match the dimensions.
bool draw_watermark(std::vector<std::uint8_t>& pixels, std::uint32_t width, std::uint32_t height,
                    std::uint32_t bytes_per_pixel, const WatermarkSpec& spec,
                    const std::filesystem::path& font_path);

}  // namespace spkhost
