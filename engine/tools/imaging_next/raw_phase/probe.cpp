// Build the pinned decoder translation unit unchanged. Both arms get its exact private
// configure_compatible policy, without a replacement open/unpack or a second implementation.
#include "raw_decoder.cpp"

#include <bit>
#include <iomanip>
#include <iostream>
#include <span>
#include <string_view>

#ifdef _WIN32
#include <windows.h>
#else
#include <csignal>
#include <sys/prctl.h>
#include <unistd.h>
#endif

namespace {
using namespace spk::io;
const std::filesystem::path source{"fixture.dng"};

#ifdef _WIN32
void CALLBACK parent_exit(void*, BOOLEAN) { std::_Exit(125); }
#endif

// A worker never spawns other processes. Do not outlive the capturing process on abnormal exit.
void bind_parent(unsigned pid) {
#ifdef _WIN32
    HANDLE parent = OpenProcess(SYNCHRONIZE, FALSE, pid);
    HANDLE wait = nullptr;
    if (!parent || !RegisterWaitForSingleObject(&wait, parent, parent_exit, nullptr, INFINITE,
                                                WT_EXECUTEONLYONCE))
        throw std::runtime_error("parent wait failed");
    // These two handles stay live until the one-shot worker exits.
#else
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) != 0 || static_cast<unsigned>(getppid()) != pid)
        throw std::runtime_error("parent changed");
#endif
}

template <typename Sequence>
void array(const Sequence& values) {
    std::cout << '[';
    bool first = true;
    for (const auto& value : values) {
        if (!first) std::cout << ',';
        std::cout << +value;
        first = false;
    }
    std::cout << ']';
}

void float_bits(const std::array<float, 4>& values) {
    std::array<std::uint32_t, 4> bits{};
    for (unsigned i = 0; i < 4; ++i) bits[i] = std::bit_cast<std::uint32_t>(values[i]);
    array(bits);
}

template <typename Sizes>
void geometry(const Sizes& s, int flip) {
    array(std::array<unsigned, 7>{s.raw_width, s.raw_height, s.top_margin, s.left_margin,
                                  s.width, s.height, static_cast<unsigned>(flip)});
}

void state(LibRaw& camera, int top, int left, const libraw_colordata_t& color) {
    const auto& s = camera.imgdata.sizes;
    std::cout << R"({"geometry":)";
    geometry(s, s.flip);
    std::cout << R"(,"filters":)" << camera.imgdata.idata.filters;
    std::array<int, 16> fc{};
    std::array<int, 4> request{}, landed{};
    for (int i = 0; i < 16; ++i) {
        fc[i] = camera.FC(i / 2, i % 2);
        if (i < 4) {
            request[i] = camera.FC(i / 2 + top, i % 2 + left);
            landed[i] = camera.FC(i / 2 + s.top_margin, i % 2 + s.left_margin);
        }
    }
    std::cout << R"(,"fc":)";
    array(fc);
    std::cout << R"(,"fc_request":)";
    array(request);
    std::cout << R"(,"fc_landed":)";
    array(landed);
    std::cout << R"(,"black":)" << color.black << R"(,"cblack":)";
    if (color.cblack[4] > 2 || color.cblack[5] > 2) throw std::runtime_error("unexpected pattern");
    array(std::span(color.cblack, 6u + color.cblack[4] * color.cblack[5]));
    std::cout << R"(,"maximum":)" << color.maximum << R"(,"linear_max":)";
    array(color.linear_max);
    std::cout << '}';
}

void observe_library(int top, int left) {
    RawDecodeThreadScope threads;
    auto raw = std::make_unique<detail::CameraLibRaw>();
    configure_compatible(raw->imgdata.params, false);
    if (raw->open_file(source.c_str()) != LIBRAW_SUCCESS || raw->error_count())
        throw std::runtime_error("LibRaw open failed");
    const auto& data = raw->imgdata;
    std::cout << R"(,"decoder":)" << std::quoted(raw->unpack_function_name())
              << R"(,"workers":)" << threads.workers() << R"(,"open":)";
    state(*raw, top, left, data.color);
    if (raw->unpack() != LIBRAW_SUCCESS || raw->error_count() || !data.rawdata.raw_image)
        throw std::runtime_error("LibRaw unpack failed");
    std::cout << R"(,"unpack":)";
    state(*raw, top, left, data.rawdata.color);
    const auto& s = data.sizes;
    if (s.raw_width != 48 || s.raw_height != 40 || s.raw_pitch % 2 || s.raw_pitch < 2u * s.raw_width)
        throw std::runtime_error("unexpected sensor layout");
    std::cout << R"(,"pitch":)" << s.raw_pitch << R"(,"sensor":)";
    std::vector<std::uint16_t> sensor;
    for (unsigned y = 0; y < s.raw_height; ++y) {
        const auto* row = data.rawdata.raw_image + std::size_t(y) * (s.raw_pitch / 2);
        sensor.insert(sensor.end(), row, row + s.raw_width);
    }
    array(sensor);
}

void observe_production() {
    const std::array<float, 4> wb{2.0f, 1.0f, 3.0f, 1.5f};
    UnpackedBayerRaw pack;
    bool supported = false;
    std::string error;
    if (!unpack_bayer_raw(source, &wb, false, false, supported, pack, error) || !supported)
        throw std::runtime_error("production Bayer unavailable: " + error);
    const auto& meta = pack.metadata;
    std::cout << R"(,"decoder":)" << std::quoted(meta.decoder_name) << R"(,"geometry":)";
    geometry(meta.sizes_before_postprocess, meta.raw_flip);
    std::cout << R"(,"workers":)" << pack.timings.workers
              << R"(,"supported":)" << supported << R"(,"output":)";
    array(std::array<unsigned, 8>{pack.width, pack.height, pack.output_width, pack.output_height,
                                  static_cast<unsigned>(pack.flip), pack.half_size, pack.headroom,
                                  pack.timings.openmp_enabled});
    std::cout << R"(,"common":)" << meta.black << R"(,"maximum":)" << meta.white_level
              << R"(,"channels":)";
    array(meta.black_level_per_channel);
    std::cout << R"(,"repeat":)";
    array(std::array{meta.black_pattern_rows, meta.black_pattern_cols});
    std::cout << R"(,"pattern":)";
    array(meta.black_pattern);
    std::cout << R"(,"linear_max":)";
    array(meta.camera_white_level_per_channel);
    std::cout << R"(,"cfa":)";
    array(pack.cfa);
    std::cout << R"(,"black":)";
    array(pack.black);
    std::cout << R"(,"white":)";
    array(pack.white);
    std::cout << R"(,"wb_bits":)";
    float_bits(pack.wb_norm);
    std::cout << R"(,"inv_span_bits":)" << std::bit_cast<std::uint32_t>(pack.inv_span)
              << R"(,"scale_bits":)";
    float_bits(pack.scale);
    std::cout << R"(,"clipped":)";
    array(pack.clipped_pixels);
    std::cout << R"(,"bayer":)";
    array(pack.bayer);
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 5) return 2;
        bind_parent(static_cast<unsigned>(std::stoul(argv[4])));
        const auto mode = std::string_view(argv[1]);
        const int top = std::stoi(argv[2]), left = std::stoi(argv[3]);
        if ((mode != "libraw" && mode != "production") || top < 0 || top > 2 || left < 0 || left > 2 ||
            !std::filesystem::is_regular_file(std::filesystem::symlink_status(source)) ||
            std::filesystem::file_size(source) > 8192)
            return 2;
        std::cout << std::setprecision(17) << R"({"version":)" << std::quoted(LibRaw::version());
        if (mode == "libraw") observe_library(top, left);
        else observe_production();
        std::cout << "}\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << ex.what() << '\n';
        return 1;
    }
}
