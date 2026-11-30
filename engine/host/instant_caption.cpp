// instant_caption.cpp -- see instant_caption.hpp.

#include "instant_caption.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iterator>

#define STB_TRUETYPE_IMPLEMENTATION
#include "stb_truetype.h"

namespace spkhost {
namespace {

constexpr uint8_t kInk[3] = {74, 68, 58};   // warm dark grey, not black
constexpr float kStrength = 0.88f;
constexpr int kMaxLines = 4;
constexpr size_t kMaxLineChars = 80;
constexpr float kMaxGlyphPx = 512.0f;

std::vector<std::string> caption_lines(const std::string& text) {
    std::vector<std::string> lines(1);
    size_t count = 1;
    for (unsigned char c : text) {
        if (c == '\n') {
            if (count == kMaxLines) break;
            lines.emplace_back();
            ++count;
            continue;
        }
        if (c < 32 || c > 126) continue;
        if (lines.back().size() >= kMaxLineChars) continue;
        lines.back().push_back(char(c));
    }
    lines.erase(std::remove_if(lines.begin(), lines.end(),
                               [](const std::string& s) { return s.find_first_not_of(' ') == std::string::npos; }),
                lines.end());
    return lines;
}

double line_width(const stbtt_fontinfo& font, const std::string& line, float scale) {
    double width = 0.0;
    for (unsigned char c : line) {
        int advance = 0, lsb = 0;
        stbtt_GetCodepointHMetrics(&font, c, &advance, &lsb);
        width += advance * scale;
    }
    return width;
}

}  // namespace

bool draw_instant_caption(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                          uint32_t bytes_per_pixel, uint32_t foot_px, const std::string& text,
                          const std::filesystem::path& font_path) {
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return false;
    if (width == 0 || height == 0 || foot_px == 0 || foot_px > height) return false;
    if (pixels.size() != size_t(width) * height * bytes_per_pixel) return false;

    const std::vector<std::string> lines = caption_lines(text);
    if (lines.empty()) return false;

    std::ifstream font_file(font_path, std::ios::binary);
    if (!font_file) return false;
    std::vector<uint8_t> font_data((std::istreambuf_iterator<char>(font_file)), {});
    if (font_data.empty()) return false;

    stbtt_fontinfo font{};
    if (!stbtt_InitFont(&font, font_data.data(), stbtt_GetFontOffsetForIndex(font_data.data(), 0))) return false;

    int ascent = 0, descent = 0, line_gap = 0;
    stbtt_GetFontVMetrics(&font, &ascent, &descent, &line_gap);
    if (ascent <= 0) return false;

    // Start about a third of the foot, then shrink until the block fits.
    double px = std::max(8.0, std::min(double(foot_px) * 0.30, double(width) * 0.065));
    px = std::min(px, double(kMaxGlyphPx));
    float scale = 0.0f;
    double widest = 0.0;
    double block = 0.0;
    for (int attempt = 0; attempt < 24; ++attempt) {
        scale = stbtt_ScaleForPixelHeight(&font, float(px));
        widest = 0.0;
        for (const auto& line : lines) widest = std::max(widest, line_width(font, line, scale));
        block = double(lines.size()) * (ascent - descent + line_gap) * scale;
        if (widest <= double(width) * 0.90 && block <= double(foot_px) * 0.82) break;
        px *= 0.93;
        if (px < 6.0) return false;
    }

    const double line_height = double(ascent - descent + line_gap) * scale;
    const double block_height = double(lines.size()) * line_height;
    double baseline = double(height - foot_px) + (double(foot_px) - block_height) * 0.5 + ascent * double(scale);
    baseline = std::max(baseline, 0.0);

    bool drew = false;
    for (const auto& line : lines) {
        const double x0 = (double(width) - line_width(font, line, scale)) * 0.5;
        double pen = x0;
        for (unsigned char c : line) {
            int advance = 0, lsb = 0;
            stbtt_GetCodepointHMetrics(&font, c, &advance, &lsb);
            int bx = 0, by = 0, bw = 0, bh = 0;
            unsigned char* bitmap = stbtt_GetCodepointBitmap(&font, scale, scale, c, &bw, &bh, &bx, &by);
            if (bitmap) {
                const int left = int(std::lround(pen)) + bx;
                const int top = int(std::lround(baseline)) + by;
                for (int row = 0; row < bh; ++row) {
                    const int y = top + row;
                    if (y < 0 || y >= int(height)) continue;
                    for (int col = 0; col < bw; ++col) {
                        const int x = left + col;
                        if (x < 0 || x >= int(width)) continue;
                        const unsigned alpha = bitmap[size_t(row) * bw + col];
                        if (alpha == 0) continue;
                        const float a = (alpha / 255.0f) * kStrength;
                        uint8_t* px8 = pixels.data() + (size_t(y) * width + x) * bytes_per_pixel;
                        for (int ch = 0; ch < 3; ++ch) {
                            if (bytes_per_pixel == 6) {
                                const uint16_t old = uint16_t(px8[2 * ch] | (px8[2 * ch + 1] << 8));
                                const double value = old * (1.0 - a) + double(kInk[ch]) * 257.0 * a;
                                const uint16_t next = uint16_t(std::clamp(std::lround(value), 0L, 65535L));
                                px8[2 * ch] = uint8_t(next & 0xff);
                                px8[2 * ch + 1] = uint8_t(next >> 8);
                            } else {
                                const double value = px8[ch] * (1.0 - a) + double(kInk[ch]) * a;
                                px8[ch] = uint8_t(std::clamp(std::lround(value), 0L, 255L));
                            }
                        }
                        drew = true;
                    }
                }
                stbtt_FreeBitmap(bitmap, nullptr);
            }
            pen += advance * scale;
        }
        baseline += line_height;
    }
    return drew;
}

}  // namespace spkhost
