// WP-3D: the colour-balance balance — the slider whose `settings[56]` moves the
// tonePosition split the shadow / midtone / highlight wheels grade through. The
// data layer owns the wire and the settings block
// (desktop/src/shared/adjustments.test.ts), the host owns the packing, and the
// shader owns the split; this gate pins the kernel-level promises at the same
// boundary as gpu_vulkan_hsl_mixer.cpp:
//
//  1. Zero is the pre-slider split and nothing else moves. A block with no wheel
//     engaged renders the source ramp byte for byte at balance 0 *and* at
//     balance +-1 — the slider is invisible when nothing is graded. With the
//     shadows wheel lifted, balance 0 equals a CPU model of the old split
//     (`tonePosition(y)` with no balance term) to within a millionth of a
//     channel value, far under one code; that model is the promise a document
//     written before the slider keeps. `-0.0` takes the same branch: the kernel
//     compares `balance == 0.0`, and -0.0 == 0.0, so a balance that decodes to
//     negative zero still renders the old split bit for bit.
//  2. The slider has a direction. The shadows wheel's luminance at +100 %
//     (`settings[29] = 0.25`, `cbLum[1]` in adjustments.ts) is a lift a user can
//     actually set; with it, balance +100 has to move the dark quarter of the
//     ramp more than the bright quarter, and balance -100 the bright quarter
//     more. Both are measured against balance 0 on the same block, in 1/65535
//     codes, and the means are printed.
//  3. Both API tiers agree. A second engine is created with the other
//     SPEKTRAFILM_VULKAN_API tier inside this process — vulkan_gpu.cpp keeps
//     two devices per process correct — and every frame has to match bit for
//     bit, so the numbers printed above are the numbers on 1.0 and on 1.2.
//
// The lift is the multiplicative one on purpose. The shadows wheel's chroma
// offset (`settings[19..21]`) adds a constant scaled by `low`, which is highest
// at black for balance 0 and still highest near black for -100, so "the bright
// band moved more at -100" would not be true of it; `settings[29]` scales by
// `low`, and that is what moving the split actually rearranges.

#include "gpu/gpu.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <memory>
#include <string>
#include <vector>

#ifdef _WIN32
#include <process.h>
#endif

namespace {

using spk::gpu::Arg;
using spk::gpu::Gpu;

// The block desktop/src/shared/adjustments.ts builds: 0…31 the pre-WP-3D
// settings, 32…55 the WP-3D hue mixer, 56 the colour-balance `balance / 100`
// (`-1…1`) and 57…63 reserved zeros.
constexpr size_t kSettingsFloats = 64;
constexpr size_t kBalanceOffset = 56;
// `settings[29]` is `cbLum[1]`, the shadows wheel's luminance * 0.25; the UI
// slider runs -1…1, so +1 (the end a user can reach) is 0.25 here.
constexpr size_t kShadowsLuminanceOffset = 29;
constexpr float kShadowsLuminance = 0.25f;
constexpr size_t kCurveFloats = 5 * 256;

// One pixel per grey level, 0…1. A neutral ramp keeps the three channels equal,
// so the zone wheels' chroma offsets cannot enter and every difference below is
// the split's alone.
constexpr uint32_t kRampPixels = 32;
// A "dark" / "bright" band is a quarter of the ramp: 0…0.226 and 0.774…1.
constexpr size_t kBandPixels = kRampPixels / 4;
// A band mean has to move at least this many codes (1/65535 of a channel value)
// and by at least kDirectionRatio times the other band. Measured means are 528
// vs 91 codes at +100 and 860 vs 2443 at -100, so both clear it by a wide
// margin; the floor stops a kernel that dropped the lift entirely (0 vs 0) from
// reading as "directional".
constexpr double kDirectionFloorCodes = 100.0;
constexpr double kDirectionRatio = 1.5;
// `pre_slider_split()` is the kernel's own arithmetic in double; the difference
// to the float32 kernel is ~3e-8 (measured, see the printed worst), so 1e-6 is
// a gate on the formula rather than on rounding. One code is 1.5e-5.
constexpr double kSplitTolerance = 1e-6;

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

std::string describe(const Diff& diff) {
    char text[192];
    std::snprintf(text, sizeof text, "first float %zu %.9g vs %.9g, max %.2f of 65535 codes",
                  diff.index, double(diff.left), double(diff.right), diff.codes);
    return text;
}

bool require_identical(const char* label, const std::vector<float>& left,
                       const std::vector<float>& right) {
    const Diff diff = compare(left, right);
    std::printf("  %-34s %s (%s)\n", label, diff.identical ? "identical" : "MOVED",
                describe(diff).c_str());
    return diff.identical;
}

bool require_split(const char* label, double worst) {
    const bool ok = worst < kSplitTolerance;
    std::printf("  %-34s %s (worst %.2e, gate %.0e)\n", label, ok ? "matches" : "DIVERGED",
                worst, kSplitTolerance);
    return ok;
}

// Mean |difference| over `count` pixels from `first`, in 1/65535 codes, taking
// the worst channel of each pixel (the ramp is neutral, so they agree).
double band_mean(const std::vector<float>& left, const std::vector<float>& right,
                 size_t first, size_t count) {
    double total = 0.0;
    for (size_t pixel = first; pixel < first + count; ++pixel) {
        double peak = 0.0;
        for (size_t channel = 0; channel < 3; ++channel) {
            const size_t at = pixel * 3 + channel;
            peak = std::max(peak, std::abs(double(left[at]) - double(right[at])));
        }
        total += peak;
    }
    return total / double(count) * 65535.0;
}

bool require_direction(const char* label, double moving, double still) {
    const bool ok = moving >= kDirectionFloorCodes && moving >= kDirectionRatio * still;
    std::printf("  %-34s %s (moving %.1f vs %.1f of 65535 codes, %.1fx, floor %.0f, %.1fx)\n",
                label, ok ? "directional" : "NOT DIRECTIONAL", moving, still,
                still > 0.0 ? moving / still : std::numeric_limits<double>::infinity(),
                kDirectionFloorCodes, kDirectionRatio);
    return ok;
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

std::vector<float> grey_ramp() {
    std::vector<float> ramp(size_t(kRampPixels) * 3);
    for (uint32_t i = 0; i < kRampPixels; ++i) {
        const float grey = float(i) / float(kRampPixels - 1);
        ramp[size_t(i) * 3] = ramp[size_t(i) * 3 + 1] = ramp[size_t(i) * 3 + 2] = grey;
    }
    return ramp;
}

// `spk_view_grade_linear`: source, 64-float settings, five 256-entry curves, the
// {pixelCount, width, height} frame words, output — the dispatch the renderer
// and the cross-backend probe use.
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

// The pre-slider split, exactly as `grade()` computes it with no balance:
// `x = saturate(y)`, then `x <= 0.18 ? 0.5 * x / 0.18 : 0.5 + 0.5 * (x - 0.18)
// / 0.82`, with `y = luminance(rgb) = dot(rgb, (0.2880, 0.7119, 0.0001))`.
double pre_slider_split(double y) {
    const double x = std::clamp(y, 0.0, 1.0);
    return x <= 0.18 ? 0.5 * x / 0.18 : 0.5 + 0.5 * (x - 0.18) / (1.0 - 0.18);
}

// The same split with the slider: `clamp(position + balance * 0.35, 0, 1)`. The
// 0.35 is the shader's documented full-scale travel at +-100 %, and the model
// pins it: a direction-only check would accept any positive travel.
double slider_split(double y, double balance) {
    if (balance == 0.0) return pre_slider_split(y);
    return std::clamp(pre_slider_split(y) + balance * 0.35, 0.0, 1.0);
}

struct Frames {
    std::vector<float> empty;             // no wheel, balance 0
    std::vector<float> empty_plus;        // no wheel, balance +1
    std::vector<float> empty_minus;       // no wheel, balance -1
    std::vector<float> zone_zero;         // shadows luminance +100 %, balance 0
    std::vector<float> zone_negative;     // … balance -0.0
    std::vector<float> zone_plus;         // … balance +1
    std::vector<float> zone_minus;        // … balance -1
};

// The band means the direction checks read, kept together so the cross-tier leg
// can compare the numbers themselves and not only the pixels behind them.
struct Numbers {
    double plus_dark = 0.0;
    double plus_bright = 0.0;
    double minus_dark = 0.0;
    double minus_bright = 0.0;
};

Numbers measure(const Frames& frames) {
    Numbers numbers;
    numbers.plus_dark = band_mean(frames.zone_plus, frames.zone_zero, 0, kBandPixels);
    numbers.plus_bright = band_mean(frames.zone_plus, frames.zone_zero,
                                    kRampPixels - kBandPixels, kBandPixels);
    numbers.minus_dark = band_mean(frames.zone_minus, frames.zone_zero, 0, kBandPixels);
    numbers.minus_bright = band_mean(frames.zone_minus, frames.zone_zero,
                                     kRampPixels - kBandPixels, kBandPixels);
    return numbers;
}

void print_numbers(const char* label, const Numbers& numbers) {
    std::printf("  %-34s +100 dark %.1f bright %.1f | -100 dark %.1f bright %.1f\n", label,
                numbers.plus_dark, numbers.plus_bright, numbers.minus_dark, numbers.minus_bright);
}

bool require_same_numbers(const char* label, const Numbers& left, const Numbers& right) {
    const bool ok = left.plus_dark == right.plus_dark && left.plus_bright == right.plus_bright &&
                    left.minus_dark == right.minus_dark && left.minus_bright == right.minus_bright;
    std::printf("  %-34s %s\n", label, ok ? "identical" : "DIFFER");
    return ok;
}

bool render_frames(Gpu& gpu, Frames& frames, std::string& error) {
    const std::vector<float> ramp = grey_ramp();
    const auto identity = identity_settings();
    if (!render(gpu, kRampPixels, 1, ramp, identity, frames.empty, error)) return false;
    auto empty_plus = identity;
    empty_plus[kBalanceOffset] = 1.0f;
    if (!render(gpu, kRampPixels, 1, ramp, empty_plus, frames.empty_plus, error)) return false;
    auto empty_minus = identity;
    empty_minus[kBalanceOffset] = -1.0f;
    if (!render(gpu, kRampPixels, 1, ramp, empty_minus, frames.empty_minus, error)) return false;
    // The one lift a user can set: the shadows wheel's luminance at its end.
    auto zone = identity;
    zone[kShadowsLuminanceOffset] = kShadowsLuminance;
    if (!render(gpu, kRampPixels, 1, ramp, zone, frames.zone_zero, error)) return false;
    auto negative_zero = zone;
    negative_zero[kBalanceOffset] = -0.0f;
    if (!render(gpu, kRampPixels, 1, ramp, negative_zero, frames.zone_negative, error)) return false;
    auto plus = zone;
    plus[kBalanceOffset] = 1.0f;
    if (!render(gpu, kRampPixels, 1, ramp, plus, frames.zone_plus, error)) return false;
    auto minus = zone;
    minus[kBalanceOffset] = -1.0f;
    if (!render(gpu, kRampPixels, 1, ramp, minus, frames.zone_minus, error)) return false;
    return true;
}

void set_env(const char* name, const char* value) {
#ifdef _WIN32
    _putenv_s(name, value ? value : "");
#else
    if (value) setenv(name, value, 1);
    else unsetenv(name);
#endif
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "usage: spk_vulkan_color_balance <resources>\n");
        return 2;
    }
    std::string error;
    const std::string shaders = std::string(argv[1]) + "/vulkan";
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(shaders, error));
    if (!gpu) {
        std::fprintf(stderr, "Vulkan device: %s\n", error.c_str());
        return 1;
    }
    std::printf("colour balance gate on Vulkan %s (%s)\n", gpu->vulkan_api_version(),
                gpu->device_name().c_str());

    const std::vector<float> ramp = grey_ramp();
    Frames frames;
    if (!render_frames(*gpu, frames, error)) {
        std::fprintf(stderr, "render failed: %s\n", error.c_str());
        return 1;
    }
    bool ok = true;

    // 1. Zero is the pre-slider split. The no-wheel block is a true identity in
    // `grade()`, so it renders the ramp byte for byte, and the shifted split
    // multiplies zeros — the slider cannot touch a document with no wheel.
    std::printf("zero, %ux%u grey ramp:\n", kRampPixels, 1);
    ok &= require_identical("no wheel, balance 0 vs source", frames.empty, ramp);
    ok &= require_identical("no wheel, balance +1 vs source", frames.empty_plus, ramp);
    ok &= require_identical("no wheel, balance -1 vs source", frames.empty_minus, ramp);
    ok &= require_identical("balance -0.0 vs balance 0", frames.zone_negative, frames.zone_zero);
    {
        // With the shadows wheel lifted the kernel's only change is the zone
        // gain `1 + settings[29] * low`, `low = (1 - position)^2`. The ramp is a
        // byte-exact identity above, so a level g reaches this step as (g, g, g)
        // and the model below is the whole difference: it pins both the
        // pre-slider split and the slider's full travel.
        struct SplitCase {
            const char* label;
            double balance;
            const std::vector<float>* pixels;
        };
        const SplitCase cases[] = {
            {"balance 0 vs pre-slider split", 0.0, &frames.zone_zero},
            {"balance +100 vs slider model", 1.0, &frames.zone_plus},
            {"balance -100 vs slider model", -1.0, &frames.zone_minus},
        };
        for (const auto& test : cases) {
            double worst = 0.0;
            for (uint32_t i = 0; i < kRampPixels; ++i) {
                const double grey = double(i) / double(kRampPixels - 1);
                const double position = slider_split(grey * (0.2880 + 0.7119 + 0.0001), test.balance);
                const double expected = grey * (1.0 + double(kShadowsLuminance) * std::pow(1.0 - position, 2.0));
                for (size_t channel = 0; channel < 3; ++channel)
                    worst = std::max(worst,
                                     std::abs(expected - double((*test.pixels)[i * 3 + channel])));
            }
            ok &= require_split(test.label, worst);
        }
    }

    // 2. Direction, each end against balance 0 on the same block: the split
    // moves towards the highlights at +100 (the dark quarter loses its zone
    // weight) and towards the shadows at -100 (the bright quarter gains one).
    const Numbers numbers = measure(frames);
    const double plus_ramp = band_mean(frames.zone_plus, frames.zone_zero, 0, kRampPixels);
    const double minus_ramp = band_mean(frames.zone_minus, frames.zone_zero, 0, kRampPixels);
    std::printf("direction, shadows luminance +100 %% (%g), mean |delta| against balance 0:\n",
                double(kShadowsLuminance));
    std::printf("  %-34s +100 %.1f, -100 %.1f of 65535 codes\n", "whole ramp", plus_ramp, minus_ramp);
    print_numbers("dark / bright quarter", numbers);
    ok &= require_direction("+100: dark band over bright", numbers.plus_dark, numbers.plus_bright);
    ok &= require_direction("-100: bright band over dark", numbers.minus_bright, numbers.minus_dark);

    // 3. Both API tiers. A second engine with the other tier in this process
    // must produce the same bytes on every frame; the tier the process was
    // started on is the one every number above came from.
    {
        const std::string ambient = gpu->vulkan_api_version();
        const char* saved = std::getenv("SPEKTRAFILM_VULKAN_API");
        const std::string saved_value = saved ? saved : "";
        const std::string other = ambient == "1.0" ? "1.2" : "1.0";
        const char* saved_cache = std::getenv("SPEKTRAFILM_VULKAN_PIPELINE_CACHE");
        const std::string saved_cache_value = saved_cache ? saved_cache : "";
        set_env("SPEKTRAFILM_VULKAN_API", other.c_str());
        // Compile the twin's pipelines from SPIR-V instead of from the cache
        // file the primary may have written: the comparison must be between two
        // tiers, not between a tier and a cached blob.
        set_env("SPEKTRAFILM_VULKAN_PIPELINE_CACHE", "off");
        Frames twin_frames;
        std::unique_ptr<Gpu> twin(Gpu::create_vulkan(shaders, error));
        std::printf("cross-tier, %s vs %s:\n", ambient.c_str(), other.c_str());
        if (!twin) {
            // Only a device without the 1.2 feature set can land here, and only
            // when it was started on 1.0: the 1.0 tier has to exist, 1.2 is a
            // capability the process may not have.
            const bool required = other == "1.0";
            std::printf("  second tier unavailable: %s%s\n", error.c_str(),
                        required ? " (the 1.0 tier has to exist)" : "");
            ok &= !required;
        } else if (!render_frames(*twin, twin_frames, error)) {
            std::printf("  second tier render failed: %s\n", error.c_str());
            ok = false;
        } else {
            const std::string actual = twin->vulkan_api_version();
            std::printf("  (asked %s, got %s on %s)\n", other.c_str(), actual.c_str(),
                        twin->device_name().c_str());
            ok &= require_same_numbers("band means on both tiers", measure(twin_frames), numbers);
            ok &= require_identical("empty", twin_frames.empty, frames.empty);
            ok &= require_identical("empty +100", twin_frames.empty_plus, frames.empty_plus);
            ok &= require_identical("empty -100", twin_frames.empty_minus, frames.empty_minus);
            ok &= require_identical("zone balance 0", twin_frames.zone_zero, frames.zone_zero);
            ok &= require_identical("zone balance -0.0", twin_frames.zone_negative,
                                    frames.zone_negative);
            ok &= require_identical("zone balance +100", twin_frames.zone_plus, frames.zone_plus);
            ok &= require_identical("zone balance -100", twin_frames.zone_minus, frames.zone_minus);
        }
        twin.reset();
        set_env("SPEKTRAFILM_VULKAN_PIPELINE_CACHE", saved_cache ? saved_cache_value.c_str() : nullptr);
        set_env("SPEKTRAFILM_VULKAN_API", saved ? saved_value.c_str() : nullptr);
    }

    if (!ok) {
        std::fprintf(stderr, "colour balance gate failed\n");
        return 1;
    }
    std::printf("colour balance gate passed; zero is the pre-slider split and both tiers agree\n");
    return 0;
}
