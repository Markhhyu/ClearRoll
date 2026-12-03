// watermark.cpp -- see watermark.hpp.
#include "watermark.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iterator>

#include "stb_truetype.h"

namespace spkhost {
namespace {

std::vector<int> clean_text(const std::string& text) {
    std::vector<int> out;
    for (std::size_t i = 0; i < text.size();) {
        const auto lead = static_cast<unsigned char>(text[i++]);
        int cp = lead;
        unsigned tails = 0;
        int minimum = 0;
        if (lead >= 0xf0 && lead <= 0xf4) { cp &= 7; tails = 3; minimum = 0x10000; }
        else if (lead >= 0xe0 && lead <= 0xef) { cp &= 15; tails = 2; minimum = 0x800; }
        else if (lead >= 0xc2 && lead <= 0xdf) { cp &= 31; tails = 1; minimum = 0x80; }
        else if (lead >= 0x80) return {};
        if (tails > text.size() - i) return {};
        for (unsigned j = 0; j < tails; ++j) {
            const auto tail = static_cast<unsigned char>(text[i++]);
            if ((tail & 0xc0) != 0x80) return {};
            cp = (cp << 6) | (tail & 63);
        }
        if (cp < minimum || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) return {};
        if (cp < 32 || (cp >= 127 && cp <= 159)) continue;
        if (out.size() >= 200) return {};
        out.push_back(cp);
    }
    while (!out.empty() && out.back() == ' ') out.pop_back();
    return out;
}

double text_width(const stbtt_fontinfo& font, const std::vector<int>& text, float scale) {
    double width = 0.0;
    for (int c : text) {
        int advance = 0, lsb = 0;
        stbtt_GetCodepointHMetrics(&font, c, &advance, &lsb);
        width += advance * scale;
    }
    return width;
}

void blend(std::vector<std::uint8_t>& pixels, std::uint32_t width, std::uint32_t height,
           std::uint32_t bpp, int x, int y, unsigned alpha, float opacity, bool shadow) {
    if (x < 0 || y < 0 || x >= int(width) || y >= int(height)) return;
    const float a = (alpha / 255.0f) * opacity * (shadow ? 0.55f : 1.0f);
    if (a <= 0.0f) return;
    const std::uint8_t ink[3] = {std::uint8_t(shadow ? 0 : 248),
                                 std::uint8_t(shadow ? 0 : 248),
                                 std::uint8_t(shadow ? 0 : 248)};
    auto* px = pixels.data() + (std::size_t(y) * width + std::uint32_t(x)) * bpp;
    for (int c = 0; c < 3; ++c) {
        if (bpp == 6) {
            const std::uint16_t old = std::uint16_t(px[2 * c] | (px[2 * c + 1] << 8));
            const double value = old * (1.0 - a) + double(ink[c]) * 257.0 * a;
            const std::uint16_t next = std::uint16_t(std::clamp(std::lround(value), 0L, 65535L));
            px[2 * c] = std::uint8_t(next & 0xff);
            px[2 * c + 1] = std::uint8_t(next >> 8);
        } else {
            const double value = px[c] * (1.0 - a) + double(ink[c]) * a;
            px[c] = std::uint8_t(std::clamp(std::lround(value), 0L, 255L));
        }
    }
}

}  // namespace

const char* watermark_font_file(std::string_view id) {
    if (id == "sans") return "LiberationSans-Bold.ttf";
    if (id == "hand") return "PatrickHand-Regular.ttf";
    if (id == "cjk") return "MaShanZheng-Regular.ttf";
    return nullptr;
}

bool draw_watermark(std::vector<std::uint8_t>& pixels, std::uint32_t width, std::uint32_t height,
                    std::uint32_t bytes_per_pixel, const WatermarkSpec& spec,
                    const std::filesystem::path& font_path) {
    if (width == 0 || height == 0 ||
        (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) ||
        pixels.size() != std::size_t(width) * height * bytes_per_pixel) return false;
    const auto text = clean_text(spec.text);
    if (text.empty()) return false;
    std::ifstream file(font_path, std::ios::binary);
    if (!file) return false;
    std::vector<std::uint8_t> font_data((std::istreambuf_iterator<char>(file)), {});
    if (font_data.empty()) return false;
    stbtt_fontinfo font{};
    if (!stbtt_InitFont(&font, font_data.data(), stbtt_GetFontOffsetForIndex(font_data.data(), 0))) return false;
    for (int c : text)
        if (!stbtt_FindGlyphIndex(&font, c)) return false;
    int ascent = 0, descent = 0, line_gap = 0;
    stbtt_GetFontVMetrics(&font, &ascent, &descent, &line_gap);
    if (ascent <= 0) return false;
    double px = std::clamp(spec.size, 0.01, 0.20) * double(std::min(width, height));
    px = std::clamp(px, 8.0, 512.0);
    const float scale = stbtt_ScaleForPixelHeight(&font, float(px));
    const double text_w = text_width(font, text, scale);
    const double text_h = double(ascent - descent) * scale;
    const double margin = std::max(6.0, double(std::min(width, height)) * 0.025);
    double x = margin;
    double y = double(height) - margin - text_h;
    if (spec.position == "bottom-right") x = double(width) - margin - text_w;
    else if (spec.position == "top-left") y = margin;
    else if (spec.position == "top-right") { x = double(width) - margin - text_w; y = margin; }
    else if (spec.position == "center") {
        x = (double(width) - text_w) * 0.5;
        y = (double(height) - text_h) * 0.5;
    }
    const double baseline = y + double(ascent) * scale;
    bool drew = false;
    double pen = x;
    for (int c : text) {
        int advance = 0, lsb = 0;
        stbtt_GetCodepointHMetrics(&font, c, &advance, &lsb);
        int bx = 0, by = 0, bw = 0, bh = 0;
        unsigned char* bitmap = stbtt_GetCodepointBitmap(&font, scale, scale, c, &bw, &bh, &bx, &by);
        if (bitmap) {
            const int left = int(std::lround(pen)) + bx;
            const int top = int(std::lround(baseline)) + by;
            for (int row = 0; row < bh; ++row) {
                for (int col = 0; col < bw; ++col) {
                    const unsigned alpha = bitmap[std::size_t(row) * bw + col];
                    if (!alpha) continue;
                    blend(pixels, width, height, bytes_per_pixel, left + col + 1, top + row + 1, alpha,
                          float(spec.opacity), true);
                    blend(pixels, width, height, bytes_per_pixel, left + col, top + row, alpha,
                          float(spec.opacity), false);
                }
            }
            stbtt_FreeBitmap(bitmap, nullptr);
            drew = true;
        }
        pen += advance * scale;
    }
    return drew;
}

}  // namespace spkhost
