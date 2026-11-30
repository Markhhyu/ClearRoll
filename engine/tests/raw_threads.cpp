// Thread policy and restoration, the compatible16 fused-pack flip mapping
// checked against LibRaw's protected flip_index, plus an optional real-RAW
// exact comparison. No Vulkan device is involved.
// Usage: spk_raw_threads [RAW [dump-directory]].
#include "io/raw_decoder.hpp"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <libraw/libraw.h>

#if SPEKTRALAB_RAW_OPENMP
#include <omp.h>
#endif

namespace {
void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void set_threads(const char* value) {
#ifdef _WIN32
    _putenv_s("SPEKTRALAB_RAW_THREADS", value ? value : "");
#else
    if (value) setenv("SPEKTRALAB_RAW_THREADS", value, 1);
    else unsetenv("SPEKTRALAB_RAW_THREADS");
#endif
}

void set_legacy_pack(const char* value) {
#ifdef _WIN32
    _putenv_s("SPEKTRAFILM_RAW_LEGACY_PACK", value ? value : "");
#else
    if (value) setenv("SPEKTRAFILM_RAW_LEGACY_PACK", value, 1);
    else unsetenv("SPEKTRAFILM_RAW_LEGACY_PACK");
#endif
}

struct EnvironmentRestore {
    std::optional<std::string> saved;
    std::optional<std::string> saved_legacy;
    EnvironmentRestore() {
        if (const char* value = std::getenv("SPEKTRALAB_RAW_THREADS")) saved = value;
        if (const char* value = std::getenv("SPEKTRAFILM_RAW_LEGACY_PACK")) saved_legacy = value;
    }
    ~EnvironmentRestore() {
        set_threads(saved ? saved->c_str() : nullptr);
        set_legacy_pack(saved_legacy ? saved_legacy->c_str() : nullptr);
    }
};

void thread_contract() {
    set_threads(nullptr);
    const unsigned available = std::max(1u, std::thread::hardware_concurrency());
    require(spk::io::raw_worker_limit() ==
            (spk::io::raw_openmp_enabled() ? std::min(8u, available) : 1u), "default worker limit");
    set_threads("99999");
    require(spk::io::raw_worker_limit() ==
            (spk::io::raw_openmp_enabled() ? available : 1u), "override must be bounded by hardware");
    for (const char* bad : {"0", "-1", "two", "2junk", "4294967296", " 2"}) {
        set_threads(bad);
        bool rejected = false;
        try { (void)spk::io::raw_worker_limit(); }
        catch (const std::invalid_argument&) { rejected = true; }
        require(rejected, "invalid worker override accepted");
    }
    set_threads("2");
    std::exception_ptr failure;
    std::thread worker([&] {
        try {
#if SPEKTRALAB_RAW_OPENMP
            omp_set_num_threads(3);
            omp_set_dynamic(1);
#if _OPENMP >= 200805
            omp_set_max_active_levels(2);
            const int old_levels = omp_get_max_active_levels();
#endif
            const int old_nested = omp_get_nested();
#endif
            {
                spk::io::RawDecodeThreadScope scope;
                require(scope.workers() == (spk::io::raw_openmp_enabled() ? std::min(2u, available) : 1u),
                        "scope did not set the decoding worker's limit");
#if SPEKTRALAB_RAW_OPENMP
                require(omp_get_max_threads() == int(scope.workers()) && !omp_get_dynamic() && !omp_get_nested(),
                        "OpenMP policy not applied to worker");
#endif
            }
            spk::io::DecodedRaw unchanged;
            unchanged.width = 19;
            std::string error;
            require(!spk::io::decode_raw_compatible({}, unchanged, error) && unchanged.width == 19,
                    "failed decode changed its output");
#if SPEKTRALAB_RAW_OPENMP
            require(omp_get_max_threads() == 3 && omp_get_dynamic() == 1 && omp_get_nested() == old_nested,
                    "OpenMP policy leaked out of a scope or failed decode");
#if _OPENMP >= 200805
            require(omp_get_max_active_levels() == old_levels, "OpenMP active nesting limit changed");
#endif
#endif
        } catch (...) { failure = std::current_exception(); }
    });
    worker.join();
    if (failure) std::rethrow_exception(failure);
}

void same_metadata(const spk::io::RawMetadata& a, const spk::io::RawMetadata& b) {
    require(a.camera_whitebalance == b.camera_whitebalance && a.post_scale_pre_mul == b.post_scale_pre_mul &&
            a.rgb_cam == b.rgb_cam && a.camera_to_output == b.camera_to_output && a.raw_flip == b.raw_flip &&
            a.black_level_per_channel == b.black_level_per_channel && a.black_pattern == b.black_pattern &&
            a.white_level == b.white_level && a.process_warnings == b.process_warnings &&
            a.white_balance_exposure_restore == b.white_balance_exposure_restore,
            "thread count changed RAW colour metadata");
}

// LibRaw::flip_index is protected, and the fused pack reproduces it; expose
// the original here so the unit test compares against LibRaw, not itself.
struct FlipIndexProbe final : LibRaw {
    using LibRaw::flip_index;
};

// Every flip 0..7 and both orientations, using a synthetic four-channel
// plane whose fourth channel is deliberately non-zero: the fused pack must
// ignore it and must place RGB exactly where dcraw's flip_index says.
void synthetic_pack_flips() {
    FlipIndexProbe probe;
    for (const auto [width, height] :
         {std::pair<unsigned, unsigned>{5, 3}, std::pair<unsigned, unsigned>{3, 5}}) {
        for (int flip = 0; flip < 8; ++flip) {
            std::vector<std::uint16_t> image(std::size_t(width) * height * 4);
            for (unsigned i = 0; i < width * height; ++i) {
                image[std::size_t(i) * 4 + 0] = static_cast<std::uint16_t>(i * 3 + 1);
                image[std::size_t(i) * 4 + 1] = static_cast<std::uint16_t>(i * 3 + 2);
                image[std::size_t(i) * 4 + 2] = static_cast<std::uint16_t>(65535 - i * 3);
                image[std::size_t(i) * 4 + 3] = 0xFFFF;
            }
            std::vector<float> rgb;
            std::uint32_t out_width = 0, out_height = 0;
            std::string error;
            require(spk::io::detail::pack_identity_curve_rgb16(
                        image.data(), width, height, flip, 2, rgb, out_width,
                        out_height, error),
                    "synthetic fused pack rejected a supported flip");
            const unsigned expected_width = (flip & 4) ? height : width;
            const unsigned expected_height = (flip & 4) ? width : height;
            require(out_width == expected_width && out_height == expected_height,
                    "fused pack dimensions ignore the flip transpose");
            require(rgb.size() == std::size_t(out_width) * out_height * 3,
                    "fused pack sample count");
            probe.imgdata.sizes.flip = flip;
            probe.imgdata.sizes.iwidth = width;
            probe.imgdata.sizes.iheight = height;
            for (unsigned y = 0; y < out_height; ++y) {
                for (unsigned x = 0; x < out_width; ++x) {
                    int row = (flip & 4) ? int(x) : int(y);
                    int col = (flip & 4) ? int(y) : int(x);
                    if (flip & 2) row = int(height) - 1 - row;
                    if (flip & 1) col = int(width) - 1 - col;
                    const int source = row * int(width) + col;
                    require(probe.flip_index(int(y), int(x)) == source,
                            "fused pack flip order disagrees with LibRaw::flip_index");
                    for (unsigned c = 0; c < 3; ++c) {
                        const float expected = static_cast<float>(
                            static_cast<double>(image[std::size_t(source) * 4 + c]) / 65535.0);
                        const std::size_t target =
                            (std::size_t(y) * out_width + x) * 3 + c;
                        require(std::memcmp(&rgb[target], &expected, sizeof(float)) == 0,
                                "fused pack pixel or channel order mismatch");
                    }
                }
            }
        }
    }
    // Unsupported orientations must be refused, not silently mapped.
    std::vector<std::uint16_t> image(4 * 4 * 4, 0);
    for (int flip : {-1, 8, 360}) {
        std::vector<float> rgb{1.0f};
        std::uint32_t out_width = 7, out_height = 9;
        std::string error;
        require(!spk::io::detail::pack_identity_curve_rgb16(
                    image.data(), 4, 4, flip, 2, rgb, out_width, out_height, error),
                "fused pack accepted an unsupported flip");
        require(rgb.size() == 1 && out_width == 7 && out_height == 9,
                "rejected fused pack changed its outputs");
    }
}

// The fused and legacy pack must agree bit for bit on a real camera file.
// Only the opt-in RAW test invokes this; the synthetic flip test above never
// skips.
void real_raw_pack_equivalence(const std::filesystem::path& path) {
    std::string error;
    set_legacy_pack(nullptr);
    spk::io::DecodedRaw fused;
    require(spk::io::decode_raw_compatible(path, fused, error), error.c_str());
    set_legacy_pack("1");
    spk::io::DecodedRaw legacy;
    const bool legacy_ok = spk::io::decode_raw_compatible(path, legacy, error);
    set_legacy_pack(nullptr);
    require(legacy_ok, error.c_str());
    require(fused.timings.fused_pack,
            "this RAW did not take the fused compatible16 pack path");
    require(!legacy.timings.fused_pack,
            "SPEKTRAFILM_RAW_LEGACY_PACK=1 did not force the legacy pack");
    require(fused.width == legacy.width && fused.height == legacy.height &&
            fused.rgb.size() == legacy.rgb.size(),
            "fused and legacy packs disagree on dimensions");
    require(std::memcmp(fused.rgb.data(), legacy.rgb.data(),
                        fused.rgb.size() * sizeof(float)) == 0,
            "fused and legacy compatible16 float pixels differ");
    require(fused.clipped_pixels == legacy.clipped_pixels,
            "fused and legacy packs disagree on clipped pixels");
    same_metadata(fused.metadata, legacy.metadata);
    std::cout << "{\"pack_equivalence\":true,\"width\":" << fused.width
              << ",\"height\":" << fused.height
              << ",\"fused_total_ms\":" << fused.timings.total_ms
              << ",\"legacy_total_ms\":" << legacy.timings.total_ms
              << ",\"fused_convert_ms\":" << fused.timings.convert_ms
              << ",\"legacy_convert_ms\":" << legacy.timings.convert_ms << "}\n";
    // Half size never qualifies for the fused pack; it must still decode
    // through the legacy path so the fallback keeps working.
    spk::io::DecodedRaw half;
    require(spk::io::decode_raw_compatible(path, half, error, true), error.c_str());
    require(!half.timings.fused_pack,
            "half-size decode must keep the legacy pack");
}

void real_raw(const std::filesystem::path& path, const std::filesystem::path& dumps) {
    for (const std::string mode : {"compatible16", "headroom", "custom_wb", "headroom_custom_wb"}) {
        spk::io::DecodedRaw baseline;
        std::set<unsigned> tested;
        for (unsigned requested : {1u, 2u, 4u, 8u}) {
            set_threads(std::to_string(requested).c_str());
            if (!tested.insert(spk::io::raw_worker_limit()).second) continue;
            spk::io::DecodedRaw frame;
            std::string error;
            const std::array<float, 4> wb{2.0f, 1.0f, 1.5f, 1.0f};
            const bool ok = mode.starts_with("headroom")
                ? spk::io::decode_raw_headroom(path, mode == "headroom_custom_wb" ? &wb : nullptr, frame, error)
                : spk::io::decode_raw_compatible(path, mode == "custom_wb" ? &wb : nullptr, frame, error);
            if (!ok) throw std::runtime_error(error);
            const auto& t = frame.timings;
            require(t.openmp_enabled == spk::io::raw_openmp_enabled() && t.workers == spk::io::raw_worker_limit(),
                    "decode omitted its threading diagnostics");
            std::cout << "{\"mode\":\"" << mode << "\",\"workers\":" << t.workers
                      << ",\"openmp\":" << (t.openmp_enabled ? "true" : "false")
                      << ",\"width\":" << frame.width << ",\"height\":" << frame.height
                      << ",\"open_ms\":" << t.open_ms << ",\"unpack_ms\":" << t.unpack_ms
                      << ",\"process_ms\":" << t.process_ms << ",\"convert_ms\":" << t.convert_ms
                      << ",\"total_ms\":" << t.total_ms << "}\n";
            if (baseline.rgb.empty()) {
                if (!dumps.empty()) {
                    std::filesystem::create_directories(dumps);
                    std::ofstream out(dumps / (mode + ".f32"), std::ios::binary);
                    out.write(reinterpret_cast<const char*>(frame.rgb.data()), std::streamsize(frame.rgb.size() * sizeof(float)));
                    if (!out) throw std::runtime_error("cannot save RAW comparison buffer");
                }
                baseline = std::move(frame);
            } else {
                require(frame.width == baseline.width && frame.height == baseline.height &&
                        frame.rgb.size() == baseline.rgb.size(), "thread count changed RAW dimensions");
                require(std::memcmp(frame.rgb.data(), baseline.rgb.data(), frame.rgb.size() * sizeof(float)) == 0,
                        "thread count changed RAW pixels");
                same_metadata(frame.metadata, baseline.metadata);
            }
        }
    }
}
}

int main(int argc, char** argv) {
    try {
        EnvironmentRestore restore;
        thread_contract();
        synthetic_pack_flips();
        if (argc > 1) {
            const std::filesystem::path raw_path(reinterpret_cast<const char8_t*>(argv[1]));
            real_raw(raw_path, argc > 2 ? std::filesystem::path(
                reinterpret_cast<const char8_t*>(argv[2])) : std::filesystem::path{});
            real_raw_pack_equivalence(raw_path);
        }
        std::cout << "RAW thread policy and exact comparisons passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
