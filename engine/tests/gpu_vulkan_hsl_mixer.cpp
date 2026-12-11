// WP-3D: the eight-band HSL mixer inside the PV2 linear grade. Three promises
// are pinned here, all at the kernel boundary rather than in the data layer
// (desktop/src/shared/adjustments.test.ts owns the wire and the settings block):
//
//  1. An untouched mixer is invisible. A document with no `hsl` key and one with
//     every band at zero encode to the same settings block — zeros at 32…63 — so
//     both have to reproduce the fixture byte for byte. The grade chain really is
//     an identity here: with settings 0…31 at their neutral values every step is
//     a multiply by 1.0, an add of 0.0, or a branch that is skipped.
//  2. A band slider never reaches a pixel another band owns. `hslMix` returns the
//     caller's exact rgb (not a reconstruction) when no band this pixel's hue
//     reaches carries a slider, so an out-of-band patch is bit for bit, not
//     "within a code": the Oklch round trip alone costs 1-2 ULP.
//  3. A neutral grey is never tinted. The kernel skips the mixer below Oklab
//     chroma 0.01 and ramps its weight in over 0.01…0.02, so a neutral ramp takes
//     no conversion at all under any single slider at ±100 %.
//
// Known and correct exception, do not read it as a leak: a *graded* neutral ramp
// from the film + paper path is not achromatic (Oklab chroma 0.0109…0.0204 at
// hue 162…175 degrees at its four darkest levels). Those pixels are colour the
// base and the recipe actually produced, they sit above the 0.01 gate, and the
// green and cyan bands legitimately reach them. This gate feeds neutral source
// values instead, which stay achromatic (chroma ~1e-4) through the identity
// grade.

#include "gpu/gpu.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <memory>
#include <string>
#include <vector>

namespace {

using spk::gpu::Arg;
using spk::gpu::Gpu;

// The block desktop/src/shared/adjustments.ts builds: 0…31 the pre-WP-3D
// settings, 32…55 the mixer (`32 + band * 3 + {0,1,2}` = hue, sat, lum, each
// divided by 100) and 56…63 reserved zeros.
constexpr size_t kSettingsFloats = 64;
constexpr size_t kHslOffset = 32;
constexpr size_t kBandCount = 8;
constexpr size_t kChannelCount = 3;
constexpr size_t kCurveFloats = 5 * 256;

// A patch counts as visibly moved at 1000 of 65535 codes (~1.5 % of the range).
// The measured hits are 5.4k (orange hue +50 %) and 34.4k (green sat -100 %), so
// the floor catches a mixer that stopped turning or scaling, not float noise.
constexpr double kVisibleCodes = 1000.0;

// Band order, mirrored from HSL_BANDS and the kernel's hslCentre. A rename or a
// reorder moves stored values, so this list is pinned on purpose.
constexpr const char* kBandNames[kBandCount] = {
    "red", "orange", "yellow", "green", "cyan", "blue", "purple", "magenta"};
constexpr const char* kChannelNames[kChannelCount] = {"hue", "sat", "lum"};
constexpr size_t kOrange = 1;
constexpr size_t kGreen = 3;
constexpr size_t kBlue = 5;
// Patch order in the isolation frame (a different list from the band indices).
constexpr size_t kOrangePatch = 0;
constexpr size_t kGreenPatch = 1;
constexpr size_t kBluePatch = 2;
constexpr size_t kFirstGreyPatch = 3;

struct Diff {
    bool identical = true;
    double codes = 0.0;
    size_t index = 0;
    float left = 0.0f;
    float right = 0.0f;
};

// Byte-for-byte: -0.0 and +0.0 differ, so "bit-identical" means what it says.
Diff compare(const std::vector<float>& left, const std::vector<float>& right) {
    Diff diff;
    if (left.size() != right.size()) {
        diff.identical = false;
        diff.codes = std::numeric_limits<double>::infinity();
        return diff;
    }
    for (size_t i = 0; i < left.size(); ++i) {
        if (std::bit_cast<uint32_t>(left[i]) == std::bit_cast<uint32_t>(right[i])) continue;
        if (diff.identical) {
            diff.index = i;
            diff.left = left[i];
            diff.right = right[i];
        }
        diff.identical = false;
        diff.codes = std::max(diff.codes, std::abs(double(left[i]) - double(right[i])) * 65535.0);
    }
    return diff;
}

// One pixel of a three-float-per-pixel frame.
std::vector<float> pixel_at(const std::vector<float>& pixels, size_t index) {
    const auto begin = pixels.begin() + std::ptrdiff_t(index * 3);
    return std::vector<float>(begin, begin + 3);
}

std::vector<float> tail_from(const std::vector<float>& pixels, size_t pixel) {
    return std::vector<float>(pixels.begin() + std::ptrdiff_t(pixel * 3), pixels.end());
}

std::array<float, kSettingsFloats> identity_settings() {
    // Enabled with every control at its neutral value: white balance and
    // exposure gain 1, contrast/brightness 0, saturation 1, curves and vignette
    // off, no colour balance, mixer zeros. This is the block
    // `layer2Settings()` returns for a document with no adjustments.
    std::array<float, kSettingsFloats> settings{};
    settings[0] = 1.0f;
    settings[1] = settings[2] = settings[3] = 1.0f;
    settings[4] = 1.0f;
    settings[7] = 1.0f;
    return settings;
}

const std::array<float, kCurveFloats>& identity_curves() {
    static const std::array<float, kCurveFloats> curves = [] {
        std::array<float, kCurveFloats> out{};
        for (size_t i = 0; i < kCurveFloats; ++i) out[i] = float(i % 256) / 255.0f;
        return out;
    }();
    return curves;
}

// `spk_view_grade_linear`: source, 64-float settings, five 256-entry curves, the
// {pixelCount, width, height} frame words, output. The same dispatch the
// renderer and the cross-backend probe use.
bool render(Gpu& gpu, uint32_t width, uint32_t height, const std::vector<float>& source,
            const std::array<float, kSettingsFloats>& settings, std::vector<float>& pixels,
            std::string& error) {
    const uint32_t pixel_count = width * height;
    if (source.size() != size_t(pixel_count) * 3) {
        error = "fixture size does not match its frame";
        return false;
    }
    const size_t bytes = source.size() * sizeof(float);
    const auto image = gpu.upload(source.data(), bytes, error);
    if (!image) return false;
    const auto uniforms = gpu.upload(settings.data(), sizeof(settings), error);
    if (!uniforms) return false;
    const auto curves = identity_curves();
    const auto tone = gpu.upload(curves.data(), sizeof(curves), error);
    if (!tone) return false;
    const auto output = gpu.alloc(bytes, error);
    if (!output) return false;
    const uint32_t meta[] = {pixel_count, width, height};
    if (!gpu.dispatch("spk_view_grade_linear",
                      {Arg::buf(image), Arg::buf(uniforms), Arg::buf(tone),
                       Arg::inline_bytes(meta, 3), Arg::buf(output)},
                      std::max<size_t>(pixel_count, 1), error)) {
        return false;
    }
    // Read exactly the frame, not the whole pooled allocation: the Vulkan arena
    // hands back a block that may be larger than the request.
    pixels.resize(source.size());
    return gpu.read(output.get(), 0, pixels.data(), bytes, error);
}

std::string describe(const Diff& diff) {
    char text[192];
    std::snprintf(text, sizeof text, "first float %zu %.9g vs %.9g, max %.2f of 65535 codes",
                  diff.index, double(diff.left), double(diff.right), diff.codes);
    return text;
}

bool require_identical(const char* label, const std::vector<float>& left,
                       const std::vector<float>& right) {
    const Diff diff = compare(left, right);
    std::printf("  %-32s %s (%s)\n", label, diff.identical ? "identical" : "MOVED", describe(diff).c_str());
    return diff.identical;
}

bool require_changed(const char* label, const std::vector<float>& left,
                     const std::vector<float>& right) {
    const Diff diff = compare(left, right);
    const bool moved = !diff.identical && diff.codes >= kVisibleCodes;
    std::printf("  %-32s %s %s\n", label, moved ? "moved" : "DID NOT MOVE ENOUGH",
                describe(diff).c_str());
    return moved;
}

// 16 px: neutral greys, super-white, negatives and the saturated primaries the
// grade has to leave alone with an empty mixer.
std::vector<float> mixed_fixture() {
    const float greys[] = {0.0f, 0.02f, 0.18f, 0.5f, 0.75f, 1.0f};
    std::vector<float> pixels;
    for (const float grey : greys) pixels.insert(pixels.end(), {grey, grey, grey});
    const float rgb[][3] = {
        {1.4f, 1.4f, 1.4f}, {4.0f, 4.0f, 4.0f},           // super-white
        {-0.05f, -0.05f, -0.05f}, {-0.5f, -0.5f, -0.5f},  // below black
        {1.0f, 0.0f, 0.0f}, {1.0f, 0.4f, 0.0f}, {0.0f, 1.0f, 0.0f},
        {0.1f, 0.0f, 0.7f}, {1.0f, 0.0f, 1.0f}, {0.0f, 1.0f, 1.0f},
    };
    for (const auto& value : rgb) pixels.insert(pixels.end(), {value[0], value[1], value[2]});
    return pixels;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "usage: spk_vulkan_hsl_mixer <resources>\n");
        return 2;
    }
    std::string error;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(std::string(argv[1]) + "/vulkan", error));
    if (!gpu) {
        std::fprintf(stderr, "Vulkan device: %s\n", error.c_str());
        return 1;
    }
    std::printf("HSL mixer gate on Vulkan %s (%s)\n", gpu->vulkan_api_version(),
                gpu->device_name().c_str());

    const std::array<float, kSettingsFloats> identity = identity_settings();
    bool ok = true;

    // 1. An empty mixer renders the fixture byte for byte: `bypass` is the block
    // a document with no adjustments at all produces (enabled 0), `identity` is
    // the same document with the grade on but every control neutral — which is
    // what both "no hsl" and "hsl all zero" encode to.
    {
        const std::vector<float> source = mixed_fixture();
        const uint32_t width = uint32_t(source.size() / 3);
        std::vector<float> bypass, graded;
        if (!render(*gpu, width, 1, source, std::array<float, kSettingsFloats>{}, bypass, error) ||
            !render(*gpu, width, 1, source, identity, graded, error)) {
            std::fprintf(stderr, "render failed: %s\n", error.c_str());
            return 1;
        }
        std::printf("empty mixer, %ux%u fixture:\n", width, 1);
        ok &= require_identical("all-zero block vs source", bypass, source);
        ok &= require_identical("identity block vs source", graded, source);
    }

    // 2. A neutral grey is not tinted: 8 bands x hue/sat/lum x +-100 % against
    // the identity baseline. A grey has Oklab chroma ~1e-4, far under the
    // kernel's 0.01 gate, so every one of the 48 has to be bit-identical.
    {
        constexpr uint32_t width = 32;
        std::vector<float> ramp(size_t(width) * 3);
        for (uint32_t i = 0; i < width; ++i) {
            const float grey = float(i) / float(width - 1);
            ramp[size_t(i) * 3] = ramp[size_t(i) * 3 + 1] = ramp[size_t(i) * 3 + 2] = grey;
        }
        std::vector<float> baseline;
        if (!render(*gpu, width, 1, ramp, identity, baseline, error)) {
            std::fprintf(stderr, "render failed: %s\n", error.c_str());
            return 1;
        }
        ok &= require_identical("grey ramp, identity vs source", baseline, ramp);

        size_t passes = 0, total = 0;
        double worst = 0.0;
        for (size_t band = 0; band < kBandCount; ++band) {
            for (size_t channel = 0; channel < kChannelCount; ++channel) {
                for (const float value : {1.0f, -1.0f}) {
                    std::array<float, kSettingsFloats> push = identity;
                    push[kHslOffset + band * 3 + channel] = value;
                    std::vector<float> pushed;
                    if (!render(*gpu, width, 1, ramp, push, pushed, error)) {
                        std::fprintf(stderr, "render failed: %s\n", error.c_str());
                        return 1;
                    }
                    const Diff diff = compare(pushed, baseline);
                    ++total;
                    worst = std::max(worst, diff.identical ? 0.0 : diff.codes);
                    if (diff.identical) {
                        ++passes;
                        continue;
                    }
                    std::fprintf(stderr, "  grey ramp MOVED by %s %s %+.0f %%: %s\n",
                                 kBandNames[band], kChannelNames[channel], double(value * 100.0),
                                 describe(diff).c_str());
                }
            }
        }
        std::printf("  one slider at a time: %zu/%zu bit-identical, worst %.2f of 65535 codes\n",
                    passes, total, worst);
        ok &= passes == total;
    }

    // 3. Band isolation. The patches sit inside one band each (measured Oklab hue
    // / chroma of the encoded values: orange 51.9 deg / 0.254, green 153.7 /
    // 0.522, blue 261.1 / 0.313), all above the 0.02 full-weight chroma. Pushing
    // a band must move its own patch by thousands of codes and leave the other
    // two — and the greys — exactly as they were.
    {
        const float patches[][3] = {
            {1.0f, 0.40f, 0.0f},   // orange band (centre 60 deg)
            {0.0f, 1.0f, 0.0f},    // green band (142 deg)
            {0.10f, 0.0f, 0.70f},  // blue band (264 deg)
            {0.18f, 0.18f, 0.18f}, {0.50f, 0.50f, 0.50f},
        };
        constexpr size_t kPatchCount = sizeof(patches) / sizeof(patches[0]);
        std::vector<float> source;
        for (const auto& patch : patches) source.insert(source.end(), {patch[0], patch[1], patch[2]});
        std::vector<float> baseline;
        if (!render(*gpu, uint32_t(kPatchCount), 1, source, identity, baseline, error)) {
            std::fprintf(stderr, "render failed: %s\n", error.c_str());
            return 1;
        }
        std::printf("band isolation, %zu patches (orange, green, blue, grey 0.18, grey 0.50):\n",
                    kPatchCount);

        std::array<float, kSettingsFloats> green_sat = identity;
        green_sat[kHslOffset + kGreen * 3 + 1] = -1.0f;
        std::vector<float> pushed;
        if (!render(*gpu, uint32_t(kPatchCount), 1, source, green_sat, pushed, error)) {
            std::fprintf(stderr, "render failed: %s\n", error.c_str());
            return 1;
        }
        ok &= require_identical("green sat -100: orange", pixel_at(pushed, kOrangePatch),
                                pixel_at(baseline, kOrangePatch));
        ok &= require_identical("green sat -100: blue", pixel_at(pushed, kBluePatch),
                                pixel_at(baseline, kBluePatch));
        ok &= require_identical("green sat -100: greys", tail_from(pushed, kFirstGreyPatch),
                                tail_from(baseline, kFirstGreyPatch));
        ok &= require_changed("green sat -100: green", pixel_at(pushed, kGreenPatch),
                              pixel_at(baseline, kGreenPatch));

        std::array<float, kSettingsFloats> orange_hue = identity;
        orange_hue[kHslOffset + kOrange * 3] = 0.5f;
        if (!render(*gpu, uint32_t(kPatchCount), 1, source, orange_hue, pushed, error)) {
            std::fprintf(stderr, "render failed: %s\n", error.c_str());
            return 1;
        }
        ok &= require_identical("orange hue +50: green", pixel_at(pushed, kGreenPatch),
                                pixel_at(baseline, kGreenPatch));
        ok &= require_identical("orange hue +50: blue", pixel_at(pushed, kBluePatch),
                                pixel_at(baseline, kBluePatch));
        ok &= require_identical("orange hue +50: greys", tail_from(pushed, kFirstGreyPatch),
                                tail_from(baseline, kFirstGreyPatch));
        ok &= require_changed("orange hue +50: orange", pixel_at(pushed, kOrangePatch),
                              pixel_at(baseline, kOrangePatch));
    }

    if (!ok) {
        std::fprintf(stderr, "HSL mixer gate failed\n");
        return 1;
    }
    std::printf("HSL mixer gate passed; every isolation and neutral check bit-identical\n");
    return 0;
}
