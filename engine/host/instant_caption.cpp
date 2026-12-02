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

constexpr float kStrength = 0.88f;
constexpr int kMaxLines = 4;
constexpr size_t kMaxLineCodepoints = 80;
constexpr size_t kMaxCaptionBytes = 200;
constexpr float kMaxGlyphPx = 512.0f;

bool load_font(const std::filesystem::path& path, std::vector<uint8_t>& bytes, stbtt_fontinfo& font) {
    std::ifstream input(path, std::ios::binary);
    if (!input) return false;
    bytes.assign((std::istreambuf_iterator<char>(input)), {});
    if (bytes.empty()) return false;
    return stbtt_InitFont(&font, bytes.data(), stbtt_GetFontOffsetForIndex(bytes.data(), 0)) != 0;
}

bool has_non_ascii(const std::string& text) {
    for (unsigned char c : text)
        if (c >= 0x80) return true;
    return false;
}

size_t utf8_length(unsigned char lead) {
    if (lead < 0x80) return 1;
    if ((lead & 0xE0) == 0xC0) return 2;
    if ((lead & 0xF0) == 0xE0) return 3;
    if ((lead & 0xF8) == 0xF0) return 4;
    return 0;
}

// The next Unicode scalar, or 0 for an invalid byte (i advances by one).
uint32_t next_codepoint(const std::string& text, size_t& i) {
    if (i >= text.size()) return 0;
    const unsigned char lead = static_cast<unsigned char>(text[i]);
    const size_t length = utf8_length(lead);
    if (!length || i + length > text.size()) { ++i; return 0; }
    uint32_t codepoint = 0;
    if (length == 1) codepoint = lead;
    else if (length == 2) codepoint = lead & 0x1Fu;
    else if (length == 3) codepoint = lead & 0x0Fu;
    else codepoint = lead & 0x07u;
    for (size_t j = 1; j < length; ++j) {
        const unsigned char c = static_cast<unsigned char>(text[i + j]);
        if ((c & 0xC0) != 0x80) { ++i; return 0; }
        codepoint = (codepoint << 6) | (c & 0x3Fu);
    }
    i += length;
    return codepoint;
}

std::vector<uint32_t> codepoints(const std::string& line) {
    std::vector<uint32_t> out;
    size_t i = 0;
    while (i < line.size()) {
        const uint32_t cp = next_codepoint(line, i);
        if (cp) out.push_back(cp);
    }
    return out;
}

std::string sanitize_line(const std::string& raw) {
    std::string out;
    size_t i = 0;
    while (i < raw.size()) {
        const unsigned char c = static_cast<unsigned char>(raw[i]);
        if (c < 0x20 || c == 0x7f) { ++i; continue; }
        if (c < 0x80) {
            out.push_back(char(c));
            ++i;
            continue;
        }
        const size_t length = utf8_length(c);
        if (!length || i + length > raw.size()) { ++i; continue; }
        bool valid = true;
        for (size_t j = 1; j < length; ++j)
            if ((static_cast<unsigned char>(raw[i + j]) & 0xC0) != 0x80) { valid = false; break; }
        if (!valid) { ++i; continue; }
        out.append(raw, i, length);
        i += length;
    }
    size_t begin = 0, end = out.size();
    while (begin < end && (out[begin] == ' ' || out[begin] == '\t')) ++begin;
    while (end > begin && (out[end - 1] == ' ' || out[end - 1] == '\t')) --end;
    return out.substr(begin, end - begin);
}

std::string truncate_codepoints(const std::string& text, size_t maximum) {
    size_t i = 0, count = 0;
    while (i < text.size() && count < maximum) {
        size_t next = i;
        if (!next_codepoint(text, next)) break;
        i = next;
        ++count;
    }
    return text.substr(0, i);
}

std::vector<std::string> caption_lines(const std::string& text) {
    std::vector<std::string> lines;
    size_t used = 0;
    size_t start = 0;
    for (size_t i = 0; i <= text.size(); ++i) {
        if (i != text.size() && text[i] != '\n') continue;
        if (lines.size() >= size_t(kMaxLines)) break;
        const std::string line = truncate_codepoints(sanitize_line(text.substr(start, i - start)),
                                                     kMaxLineCodepoints);
        start = i + 1;
        if (line.empty()) continue;
        const size_t separator = lines.empty() ? 0 : 1;
        if (used + separator + line.size() > kMaxCaptionBytes) {
            // A Chinese character costs three bytes; fit what the byte budget
            // allows instead of dropping the whole line.
            std::string fitted;
            size_t at = 0;
            while (at < line.size()) {
                size_t next = at;
                if (!next_codepoint(line, next)) break;
                if (used + separator + fitted.size() + (next - at) > kMaxCaptionBytes) break;
                fitted.append(line, at, next - at);
                at = next;
            }
            if (fitted.empty()) break;
            lines.push_back(fitted);
            used += separator + fitted.size();
            break;
        }
        lines.push_back(line);
        used += separator + line.size();
    }
    return lines;
}

double line_width(const stbtt_fontinfo& font, const std::vector<uint32_t>& line, float scale) {
    double width = 0.0;
    for (uint32_t cp : line) {
        int advance = 0, lsb = 0;
        stbtt_GetCodepointHMetrics(&font, cp, &advance, &lsb);
        width += advance * scale;
    }
    return width;
}

}  // namespace

bool draw_instant_caption(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                          uint32_t bytes_per_pixel, uint32_t foot_px, const std::string& text,
                          const uint8_t ink[3], const std::filesystem::path& font_path,
                          const std::filesystem::path& cjk_font_path) {
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return false;
    if (width == 0 || height == 0 || foot_px == 0 || foot_px > height) return false;
    if (pixels.size() != size_t(width) * height * bytes_per_pixel) return false;

    const std::vector<std::string> lines = caption_lines(text);
    if (lines.empty()) return false;

    // Patrick Hand for an ASCII-only foot (the established look); Ma Shan
    // Zheng when any CJK character is present, because the Latin face has no
    // Chinese glyphs. Using one face for a mixed line keeps the baseline and
    // stroke weight consistent.
    std::vector<uint8_t> latin_data, cjk_data;
    stbtt_fontinfo latin{}, cjk{};
    const bool latin_ok = load_font(font_path, latin_data, latin);
    const bool cjk_ok = !cjk_font_path.empty() && load_font(cjk_font_path, cjk_data, cjk);
    const bool use_cjk = has_non_ascii(text) && cjk_ok;
    const stbtt_fontinfo* font = use_cjk ? &cjk : (latin_ok ? &latin : (cjk_ok ? &cjk : nullptr));
    if (!font) return false;

    int ascent = 0, descent = 0, line_gap = 0;
    stbtt_GetFontVMetrics(font, &ascent, &descent, &line_gap);
    if (ascent <= 0) return false;

    // Start about a third of the foot, then shrink until the block fits.
    double px = std::max(8.0, std::min(double(foot_px) * 0.30, double(width) * 0.065));
    px = std::min(px, double(kMaxGlyphPx));
    float scale = 0.0f;
    double widest = 0.0;
    double block = 0.0;
    std::vector<std::vector<uint32_t>> points;
    points.reserve(lines.size());
    for (const auto& line : lines) points.push_back(codepoints(line));
    if (use_cjk) {
        // Ma Shan Zheng has no U+00B7/U+30FB; use its bullet so a typed
        // "2026·11·30" is a dot rather than a box.
        for (auto& line : points)
            for (auto& cp : line)
                if (cp == 0xB7 || cp == 0x30FB || cp == 0xFF65) cp = 0x2022;
    }
    for (int attempt = 0; attempt < 24; ++attempt) {
        scale = stbtt_ScaleForPixelHeight(font, float(px));
        widest = 0.0;
        for (const auto& line : points) widest = std::max(widest, line_width(*font, line, scale));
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
    for (const auto& line : points) {
        const double x0 = (double(width) - line_width(*font, line, scale)) * 0.5;
        double pen = x0;
        for (uint32_t cp : line) {
            int advance = 0, lsb = 0;
            stbtt_GetCodepointHMetrics(font, cp, &advance, &lsb);
            int bx = 0, by = 0, bw = 0, bh = 0;
            unsigned char* bitmap = stbtt_GetCodepointBitmap(font, scale, scale, cp, &bw, &bh, &bx, &by);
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
                                const double value = old * (1.0 - a) + double(ink[ch]) * 257.0 * a;
                                const uint16_t next = uint16_t(std::clamp(std::lround(value), 0L, 65535L));
                                px8[2 * ch] = uint8_t(next & 0xff);
                                px8[2 * ch + 1] = uint8_t(next >> 8);
                            } else {
                                const double value = px8[ch] * (1.0 - a) + double(ink[ch]) * a;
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
