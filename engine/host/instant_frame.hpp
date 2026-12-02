// instant_frame.hpp -- the instant-print card drawn around finished pixels.
//
// An integral instant photograph is a dye image on a white card: the 600
// family is 88 x 107 mm with a 79 x 79 mm image (4.5 mm at the sides and top,
// 23.5 mm at the foot); Instax mini is 86 x 54 mm with a 62 x 46 mm image.
// The engine has no such format (its `overscan` knows film strips), so the
// host draws the card around the finished pixels at export.
//
// The card's paper border is a separate choice from its physical family:
// `kPapers` below is the same table as `INSTANT_PAPER_STYLES` in
// `desktop/src/shared/instantFrame.ts`, so the canvas preview and the file
// wear the same border. The `auto` style asks the family for its own paper,
// which is what an older frontend's absent `paper` field has always meant.
//
// Header-only and free of project dependencies so the card maths can be
// compiled and run on its own (engine/tests/host_instant_frame.cpp).
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace spkhost {

enum class InstantPaperPattern : uint8_t {
    solid = 0,
    gradient = 1,
    stripes = 2,
    rainbow = 3,
    dots = 4,
    checker = 5,
    pinstripe = 6,
};

struct InstantFrameFamily {
    const char* id = "";
    double side = 0.0;    // left and right
    double top = 0.0;
    double bottom = 0.0;  // the wide foot on the Polaroid card
    double short_mm = 0.0; // the image window's short side, for print MTF
    uint8_t paper[3] = {247, 243, 235};
    // The card is landscape in its own orientation; a portrait image is the
    // same print rotated 90 degrees, so the short/long margins swap.
    bool portrait_swap = false;
};

struct InstantPaperStyle {
    const char* id = "";
    uint8_t base[3] = {247, 243, 235};
    uint8_t accent[3] = {247, 243, 235};
    uint8_t ink[3] = {74, 68, 58};
    InstantPaperPattern pattern = InstantPaperPattern::solid;
    uint8_t frequency = 0;   // stripes / dots / checker cells
    float duty = 0.0f;       // lit fraction of a stripe, or dot radius in tile units
    bool auto_paper = false; // the family's own paper (the default)
};

namespace instant_frame_detail {

struct FamilyRow {
    const char* id;
    double short_mm;
    double side, top, bottom;
    uint8_t r, g, b;
    bool portrait_swap;
};

// Fractions of the image's short side, from the physical cards:
//   600 / SX-70 / i-Type  88 x 107 mm, image 79 x 79  -> 4.5 / 4.5 / 23.5
//   Spectra              102 x 102 mm, image 92 x 73  -> 5 / 14.5 / 14.5
//   Instax mini           86 x 54 mm,  image 62 x 46  -> 12 / 4 / 4
//   Instax SQUARE         86 x 72 mm,  image 62 x 62  -> 12 / 5 / 5
//   Instax WIDE          108 x 86 mm,  image 99 x 62  -> 4.5 / 12 / 12
inline constexpr FamilyRow kFamilies[] = {
    {"polaroid600", 79.0, 4.5 / 79.0, 4.5 / 79.0, 23.5 / 79.0, 247, 243, 235, false},
    {"polaroid_spectra", 73.0, 5.0 / 73.0, 14.5 / 73.0, 14.5 / 73.0, 247, 243, 235, true},
    {"instax_mini", 46.0, 12.0 / 46.0, 4.0 / 46.0, 4.0 / 46.0, 250, 250, 249, true},
    {"instax_square", 62.0, 12.0 / 62.0, 5.0 / 62.0, 5.0 / 62.0, 250, 250, 249, false},
    {"instax_wide", 62.0, 4.5 / 62.0, 12.0 / 62.0, 12.0 / 62.0, 250, 250, 249, true},
};

struct PaperRow {
    const char* id;
    uint8_t base[3];
    uint8_t accent[3];
    uint8_t ink[3];
    uint8_t pattern;
    uint8_t frequency;
    float duty;
    bool auto_paper;
};

// Keep this table in step with `INSTANT_PAPER_STYLES` in
// desktop/src/shared/instantFrame.ts. The colours are sRGB code values; the
// frontend paints the same numbers in CSS. `pattern` is the enum above.
inline constexpr PaperRow kPapers[] = {
    // Classic papers -------------------------------------------------------
    {"auto", {247, 243, 235}, {247, 243, 235}, {74, 68, 58}, 0, 0, 0.0f, true},
    {"classic", {247, 243, 235}, {247, 243, 235}, {74, 68, 58}, 0, 0, 0.0f, false},
    {"pure", {250, 250, 249}, {250, 250, 249}, {74, 68, 58}, 0, 0, 0.0f, false},
    {"ivory", {245, 236, 218}, {245, 236, 218}, {82, 70, 55}, 0, 0, 0.0f, false},
    {"cream", {243, 229, 204}, {243, 229, 204}, {84, 70, 52}, 0, 0, 0.0f, false},
    // Coloured papers ------------------------------------------------------
    {"black", {24, 24, 26}, {24, 24, 26}, {214, 210, 202}, 0, 0, 0.0f, false},
    {"charcoal", {47, 47, 50}, {47, 47, 50}, {214, 210, 202}, 0, 0, 0.0f, false},
    {"blush", {246, 214, 214}, {246, 214, 214}, {94, 64, 64}, 0, 0, 0.0f, false},
    {"rose", {233, 167, 173}, {233, 167, 173}, {93, 48, 56}, 0, 0, 0.0f, false},
    {"peach", {248, 206, 178}, {248, 206, 178}, {96, 63, 42}, 0, 0, 0.0f, false},
    {"butter", {247, 232, 168}, {247, 232, 168}, {84, 72, 38}, 0, 0, 0.0f, false},
    {"mint", {197, 228, 211}, {197, 228, 211}, {47, 79, 66}, 0, 0, 0.0f, false},
    {"sage", {207, 219, 194}, {207, 219, 194}, {61, 74, 51}, 0, 0, 0.0f, false},
    {"sky", {198, 221, 239}, {198, 221, 239}, {44, 68, 88}, 0, 0, 0.0f, false},
    {"ice", {218, 235, 242}, {218, 235, 242}, {50, 74, 84}, 0, 0, 0.0f, false},
    {"lilac", {221, 209, 234}, {221, 209, 234}, {70, 55, 85}, 0, 0, 0.0f, false},
    {"lavender", {197, 184, 223}, {197, 184, 223}, {60, 45, 88}, 0, 0, 0.0f, false},
    {"coral", {242, 162, 149}, {242, 162, 149}, {96, 46, 38}, 0, 0, 0.0f, false},
    {"navy", {35, 52, 79}, {35, 52, 79}, {216, 220, 228}, 0, 0, 0.0f, false},
    {"emerald", {31, 92, 74}, {31, 92, 74}, {214, 226, 220}, 0, 0, 0.0f, false},
    {"wine", {92, 35, 46}, {92, 35, 46}, {230, 214, 214}, 0, 0, 0.0f, false},
    // Gradients and printed patterns --------------------------------------
    {"sunset", {250, 199, 150}, {214, 126, 152}, {86, 50, 52}, 1, 0, 0.0f, false},
    {"aurora", {176, 226, 222}, {168, 180, 232}, {43, 63, 72}, 1, 0, 0.0f, false},
    {"rainbow", {247, 243, 235}, {230, 77, 60}, {74, 68, 58}, 3, 5, 0.0f, false},
    {"candy", {250, 244, 240}, {240, 150, 164}, {90, 55, 62}, 2, 14, 0.5f, false},
    {"pinstripe", {246, 243, 236}, {72, 88, 112}, {70, 64, 54}, 6, 40, 0.22f, false},
    {"polka", {250, 247, 240}, {60, 60, 64}, {70, 64, 54}, 4, 6, 0.16f, false},
    {"checker", {248, 246, 241}, {38, 38, 42}, {74, 68, 58}, 5, 16, 0.5f, false},
    // Metallic papers ------------------------------------------------------
    {"gold", {237, 212, 148}, {189, 150, 76}, {70, 55, 25}, 1, 0, 0.0f, false},
    {"silver", {230, 232, 234}, {172, 177, 183}, {60, 60, 62}, 1, 0, 0.0f, false},
    {"copper", {218, 158, 116}, {151, 88, 51}, {246, 235, 222}, 1, 0, 0.0f, false},
};

inline constexpr uint8_t kRainbow[5][3] = {
    {217, 74, 74},
    {235, 144, 61},
    {239, 203, 73},
    {67, 156, 104},
    {62, 112, 181},
};

inline uint32_t paper_hash(uint32_t x, uint32_t y) {
    uint32_t h = x * 374761393u + y * 668265263u;
    h = (h ^ (h >> 13)) * 1274126177u;
    return h ^ (h >> 16);
}

inline double paper_unit(uint32_t x, uint32_t y) {
    return double(paper_hash(x, y) & 0xffu) / 255.0 - 0.5;
}

// A smooth, deterministic paper mottle (the reference frame.py uses a blurred
// Gaussian field; this is a bilinearly interpolated value noise with the same
// ~±0.9 code-value amplitude).
inline double paper_mottle(uint32_t x, uint32_t y) {
    const double cell = 32.0;
    const double gx = double(x) / cell, gy = double(y) / cell;
    const uint32_t x0 = uint32_t(gx), y0 = uint32_t(gy);
    const double tx = gx - double(x0), ty = gy - double(y0);
    const double v00 = paper_unit(x0, y0), v10 = paper_unit(x0 + 1, y0);
    const double v01 = paper_unit(x0, y0 + 1), v11 = paper_unit(x0 + 1, y0 + 1);
    const double top = v00 + (v10 - v00) * tx;
    const double bottom = v01 + (v11 - v01) * tx;
    return (top + (bottom - top) * ty) * 1.8;
}

// 1.8 % corner falloff, the same number as polaroid/py/frame.py.
inline double paper_vignette(double u, double v) {
    const double nx = (u - 0.5) * 2.0, ny = (v - 0.5) * 2.0;
    const double radius = std::sqrt(nx * nx + ny * ny);
    return 1.0 - 0.018 * std::max(0.0, radius - 0.55);
}

}  // namespace instant_frame_detail

// "polaroid600", "polaroid_spectra", "instax_mini", "instax_square",
// "instax_wide". False on an unknown id.
inline bool instant_frame_family(const std::string& id, InstantFrameFamily& out) {
    for (const auto& row : instant_frame_detail::kFamilies) {
        if (id != row.id) continue;
        out.id = row.id;
        out.side = row.side;
        out.top = row.top;
        out.bottom = row.bottom;
        out.short_mm = row.short_mm;
        out.paper[0] = row.r;
        out.paper[1] = row.g;
        out.paper[2] = row.b;
        out.portrait_swap = row.portrait_swap;
        return true;
    }
    return false;
}

// "auto" (the family's own paper) or one of the border ids in `kPapers`.
inline bool instant_paper_style(const std::string& id, InstantPaperStyle& out) {
    for (const auto& row : instant_frame_detail::kPapers) {
        if (id != row.id) continue;
        out.id = row.id;
        for (int c = 0; c < 3; ++c) {
            out.base[c] = row.base[c];
            out.accent[c] = row.accent[c];
            out.ink[c] = row.ink[c];
        }
        out.pattern = static_cast<InstantPaperPattern>(row.pattern);
        out.frequency = row.frequency;
        out.duty = row.duty;
        out.auto_paper = row.auto_paper;
        return true;
    }
    return false;
}

// The paper before any pattern. `auto` is the stock's own card.
inline void instant_paper_base(const InstantPaperStyle& style, const InstantFrameFamily& family, uint8_t out[3]) {
    const uint8_t* source = style.auto_paper ? family.paper : style.base;
    out[0] = source[0];
    out[1] = source[1];
    out[2] = source[2];
}

// The handwriting's ink. A dark paper needs light ink or the card looks blank.
inline void instant_paper_ink(const InstantPaperStyle& style, const InstantFrameFamily& family, uint8_t out[3]) {
    if (!style.auto_paper) {
        out[0] = style.ink[0];
        out[1] = style.ink[1];
        out[2] = style.ink[2];
        return;
    }
    const double luma = 0.2126 * family.paper[0] + 0.7152 * family.paper[1] + 0.0722 * family.paper[2];
    // The table's dark ink is unreadable on a black card; use the same warm
    // light grey the dark styles carry.
    out[0] = uint8_t(luma > 150.0 ? style.ink[0] : 214);
    out[1] = uint8_t(luma > 150.0 ? style.ink[1] : 210);
    out[2] = uint8_t(luma > 150.0 ? style.ink[2] : 202);
}

// One card pixel, before the deterministic paper grain. x/y are card pixels.
inline void instant_paper_rgb(const InstantPaperStyle& style, const InstantFrameFamily& family,
                              uint32_t x, uint32_t y, uint32_t width, uint32_t height, uint8_t out[3]) {
    uint8_t base[3];
    instant_paper_base(style, family, base);
    const double u = width ? (double(x) + 0.5) / double(width) : 0.0;
    const double v = height ? (double(y) + 0.5) / double(height) : 0.0;
    const auto copy = [&](const uint8_t (&source)[3]) {
        out[0] = source[0];
        out[1] = source[1];
        out[2] = source[2];
    };
    switch (style.pattern) {
        case InstantPaperPattern::solid:
            copy(base);
            return;
        case InstantPaperPattern::gradient: {
            for (int c = 0; c < 3; ++c)
                out[c] = uint8_t(std::clamp(std::lround(double(base[c]) + (double(style.accent[c]) - base[c]) * v), 0L, 255L));
            return;
        }
        case InstantPaperPattern::stripes:
        case InstantPaperPattern::pinstripe: {
            const double frequency = std::max(1, int(style.frequency));
            const double phase = u * frequency;
            const double frac = phase - std::floor(phase);
            copy(frac < style.duty ? style.accent : base);
            return;
        }
        case InstantPaperPattern::rainbow: {
            const int count = std::max(1, int(style.frequency));
            const size_t index = size_t(std::min(count - 1, int(v * double(count))));
            copy(instant_frame_detail::kRainbow[index]);
            return;
        }
        case InstantPaperPattern::dots: {
            const double frequency = std::max(1, int(style.frequency));
            double fx = u * frequency;
            double fy = v * frequency;
            fx -= std::floor(fx);
            fy -= std::floor(fy);
            fx -= 0.5;
            fy -= 0.5;
            copy(fx * fx + fy * fy <= double(style.duty) * double(style.duty) ? style.accent : base);
            return;
        }
        case InstantPaperPattern::checker: {
            const int frequency = std::max(1, int(style.frequency));
            const int cell_x = int(u * double(frequency));
            const int cell_y = int(v * double(frequency));
            copy(((cell_x + cell_y) & 1) ? style.accent : base);
            return;
        }
    }
    copy(base);
}

struct InstantFrameMetrics {
    double side = 0.0;
    double top = 0.0;
    double bottom = 0.0;
};

// A portrait image on a landscape card is the same print rotated 90 degrees:
// the short-side margins become top/bottom and the long-side margins become
// left/right. Square cards never rotate.
inline InstantFrameMetrics instant_frame_metrics(uint32_t width, uint32_t height,
                                                 const InstantFrameFamily& family) {
    if (height > width && family.portrait_swap)
        return InstantFrameMetrics{family.top, family.side, family.side};
    return InstantFrameMetrics{family.side, family.top, family.bottom};
}

// The foot's height for an image of this size, in the image's own pixels.
inline uint32_t instant_frame_foot(uint32_t width, uint32_t height, const InstantFrameFamily& family) {
    const double short_side = double(std::min(width, height));
    return uint32_t(std::max(1.0, std::round(short_side * instant_frame_metrics(width, height, family).bottom)));
}

// Replaces `pixels` (interleaved RGB8, RGBA8, or RGB16 little-endian) with the
// card: paper, the image at its own resolution, and a 1 px hairline. Updates
// `width`/`height`. A no-op for an empty image or a byte depth that is not
// 3, 4 or 6.
inline void compose_instant_frame(std::vector<uint8_t>& pixels, uint32_t& width, uint32_t& height,
                                  uint32_t bytes_per_pixel, const InstantFrameFamily& family,
                                  const InstantPaperStyle& paper) {
    using instant_frame_detail::paper_hash;
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return;
    if (width == 0 || height == 0) return;
    const uint64_t expected = uint64_t(width) * height * bytes_per_pixel;
    if (uint64_t(pixels.size()) != expected) return;

    const double short_side = double(std::min(width, height));
    const InstantFrameMetrics metrics = instant_frame_metrics(width, height, family);
    const uint32_t side = uint32_t(std::max(1.0, std::round(short_side * metrics.side)));
    const uint32_t top = uint32_t(std::max(1.0, std::round(short_side * metrics.top)));
    const uint32_t bottom = uint32_t(std::max(1.0, std::round(short_side * metrics.bottom)));
    const uint64_t card_w = uint64_t(width) + 2u * side;
    const uint64_t card_h = uint64_t(height) + top + bottom;
    if (card_w > 200000 || card_h > 200000 || card_w * card_h * bytes_per_pixel > (uint64_t(1) << 34))
        return;

    std::vector<uint8_t> card(size_t(card_w * card_h * bytes_per_pixel), 0);
    const bool wide = bytes_per_pixel == 6;
    const uint32_t samples = 3u + (bytes_per_pixel == 4 ? 1u : 0u);

    const auto put = [&](uint8_t* px, const uint8_t rgb[3]) {
        for (uint32_t c = 0; c < samples; ++c) {
            const bool alpha = c == 3;
            const int value = alpha ? 255 : rgb[c];
            if (wide) {
                const uint16_t v16 = uint16_t(value * 257);
                px[2 * c] = uint8_t(v16 & 0xff);
                px[2 * c + 1] = uint8_t(v16 >> 8);
            } else {
                px[c] = uint8_t(value);
            }
        }
    };

    for (uint32_t y = 0; y < uint32_t(card_h); ++y) {
        uint8_t* row = card.data() + size_t(y) * card_w * bytes_per_pixel;
        for (uint32_t x = 0; x < uint32_t(card_w); ++x) {
            uint8_t rgb[3];
            instant_paper_rgb(paper, family, x, y, uint32_t(card_w), uint32_t(card_h), rgb);
            const double vignette = instant_frame_detail::paper_vignette(
                (double(x) + 0.5) / double(card_w), (double(y) + 0.5) / double(card_h));
            const double mottle = instant_frame_detail::paper_mottle(x, y);
            const int jitter = (paper_hash(x, y) & 1u) ? -1 : 0;
            for (int c = 0; c < 3; ++c) {
                const int value = int(std::lround(double(rgb[c]) * vignette + mottle)) + jitter;
                rgb[c] = uint8_t(std::clamp(value, 0, 255));
            }
            put(row + size_t(x) * bytes_per_pixel, rgb);
        }
    }

    for (uint32_t y = 0; y < height; ++y) {
        const uint8_t* src = pixels.data() + size_t(y) * width * bytes_per_pixel;
        uint8_t* dst = card.data() + (size_t(y + top) * card_w + side) * bytes_per_pixel;
        std::memcpy(dst, src, size_t(width) * bytes_per_pixel);
    }

    // A hairline where the emulsion meets the card: one pixel of the paper,
    // 6 % darker. It is read from the same border so a patterned card keeps
    // its pattern under the line instead of showing a plain-colour ring.
    const auto darken = [&](uint8_t* px, uint32_t gx, uint32_t gy) {
        uint8_t rgb[3];
        instant_paper_rgb(paper, family, gx, gy, uint32_t(card_w), uint32_t(card_h), rgb);
        for (int c = 0; c < 3; ++c) rgb[c] = uint8_t(std::clamp(int(rgb[c] * 0.94f), 0, 255));
        put(px, rgb);
    };
    const uint32_t ring_left = side - 1, ring_top = top - 1;
    for (uint32_t x = 0; x <= width + 1; ++x) {
        darken(card.data() + (size_t(ring_top) * card_w + ring_left + x) * bytes_per_pixel, ring_left + x, ring_top);
        darken(card.data() + (size_t(top + height) * card_w + ring_left + x) * bytes_per_pixel, ring_left + x, top + height);
    }
    for (uint32_t y = 0; y <= height + 1; ++y) {
        darken(card.data() + (size_t(ring_top + y) * card_w + ring_left) * bytes_per_pixel, ring_left, ring_top + y);
        darken(card.data() + (size_t(ring_top + y) * card_w + side + width) * bytes_per_pixel, side + width, ring_top + y);
    }

    pixels = std::move(card);
    width = uint32_t(card_w);
    height = uint32_t(card_h);
}

inline bool instant_corner_inside(double px, double py, double width, double height, double radius) {
        if (px < radius && py < radius) {
            const double dx = radius - px, dy = radius - py;
            return dx * dx + dy * dy <= radius * radius;
        }
        if (px > double(width) - radius && py < radius) {
            const double dx = px - (double(width) - radius), dy = radius - py;
            return dx * dx + dy * dy <= radius * radius;
        }
        if (px < radius && py > double(height) - radius) {
            const double dx = radius - px, dy = py - (double(height) - radius);
            return dx * dx + dy * dy <= radius * radius;
        }
        if (px > double(width) - radius && py > double(height) - radius) {
            const double dx = px - (double(width) - radius), dy = py - (double(height) - radius);
            return dx * dx + dy * dy <= radius * radius;
        }
        return true;
}

/** 4x4 coverage of one corner pixel; 16 is fully paper. */
inline int instant_corner_covered(uint32_t x, uint32_t y, uint32_t width, uint32_t height, double radius) {
    const auto inside = [&](double px, double py) {
        return instant_corner_inside(px, py, double(width), double(height), radius);
    };
    int covered = 0;
    for (int sy = 0; sy < 4; ++sy)
        for (int sx = 0; sx < 4; ++sx)
            if (inside(double(x) + (double(sx) + 0.5) / 4.0,
                       double(y) + (double(sy) + 0.5) / 4.0)) ++covered;
    return covered;
}

/** The card's cut-out as an 8-bit alpha plane, for a lossless PNG. */
inline std::vector<uint8_t> instant_corner_alpha(uint32_t width, uint32_t height, double radius_ratio = 0.03) {
    std::vector<uint8_t> alpha(size_t(width) * height, 255);
    if (width == 0 || height == 0) return alpha;
    const double radius = double(std::min(width, height)) * radius_ratio;
    if (radius < 1.0) return alpha;
    const uint32_t corner = uint32_t(std::ceil(radius));
    for (uint32_t y = 0; y < height; ++y) {
        const bool y_corner = y < corner || y + corner >= height;
        for (uint32_t x = 0; x < width; ++x) {
            if (!y_corner && x >= corner && x + corner < width) continue;
            alpha[size_t(y) * width + x] = uint8_t(std::clamp(instant_corner_covered(x, y, width, height, radius) * 255 / 16, 0, 255));
        }
    }
    return alpha;
}

/**
 * Round the physical card's four corners for an RGBA proof. JPEG/PNG/TIFF
 * files use the alpha plane / square path instead; this helper is for the
 * proof's own RGBA buffer.
 */
inline void round_instant_corners(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                                  uint32_t bytes_per_pixel, double radius_ratio = 0.03) {
    if (bytes_per_pixel != 4) return;
    if (width == 0 || height == 0) return;
    if (pixels.size() != size_t(width) * height * bytes_per_pixel) return;
    const std::vector<uint8_t> alpha = instant_corner_alpha(width, height, radius_ratio);
    for (size_t i = 0; i < alpha.size(); ++i) pixels[i * 4 + 3] = alpha[i];
}

// The legacy five-argument card: the family's own paper, no border choice.
inline void compose_instant_frame(std::vector<uint8_t>& pixels, uint32_t& width, uint32_t& height,
                                  uint32_t bytes_per_pixel, const InstantFrameFamily& family) {
    InstantPaperStyle paper;
    paper.auto_paper = true;
    compose_instant_frame(pixels, width, height, bytes_per_pixel, family, paper);
}

}  // namespace spkhost
