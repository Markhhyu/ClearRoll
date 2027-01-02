// Research-only RAW-06 control. No external scene, image or edit input.
// Link against the unmodified Vulkan engine. Output is private binary readback.
#include "core/json.hpp"
#include "gpu/gpu.hpp"
#include "pipeline/view.hpp"
#include "spektrafilm/spk_engine.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cfenv>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
namespace fs = std::filesystem;
using spk::Json;
using Mode = spk::view::BayerChromaMode;
using Image = std::vector<float>;
using Layout = std::array<uint8_t, 4>;

#ifdef SPK_R13_ATLAS
constexpr uint32_t w = 576, h = 648;
#else
constexpr uint32_t w = 96, h = 32;
#endif
constexpr size_t cells = w * h;
constexpr size_t components = cells * 3;
constexpr std::array<Mode, 4> order{Mode::Off, Mode::Denoise, Mode::DenoiseAndDefringe, Mode::Off};
constexpr const char* labels[] = {"initial", "denoise", "both", "reset"};
static_assert(std::endian::native == std::endian::little);
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);

void require(bool test, const char* message) {
    if (!test) throw std::runtime_error(message);
}

// Independent construction in native code. The reader compares the actual
// uploaded bytes to its own fixed chart before evaluating any pixels.
Image chart() {
#ifdef SPK_R13_ATLAS
    // Research-only fixture from the isolated capture directory. The reader
    // regenerates and verifies this entire FP32 plane before decoding results.
    Image result(components);
    std::ifstream file("atlas.f32", std::ios::binary);
    require(file.read(reinterpret_cast<char*>(result.data()), components * sizeof(float))
            && file.peek() == std::char_traits<char>::eof(), "atlas size");
    for (float x : result) require(std::isfinite(x) && x >= 0 && x <= 1, "atlas domain");
    return result;
#else
    Image result;
    result.reserve(components);
    constexpr double cycle[]{1., .5, -.5, -1., -.5, .5};
    for (uint32_t y = 0; y < h; ++y) {
        for (int x = 0; x < int(w); ++x) {
            if (x >= 64) {
                const double a = .004 * cycle[(x - 62) % 6];
                result.insert(result.end(), {float(.18 + .712*a), float(.18 - .288*a), float(.18 - .288*a)});
            } else if (x == 56) {
                result.insert(result.end(), {.202714f, .142714f, .202714f});
            } else if (std::abs(x-8) <= 1 || std::abs(x-24) <= 2 || std::abs(x-40) <= 1) {
                result.insert(result.end(), {.24f, .18f, .24f});
            } else {
                result.insert(result.end(), 3, x/16 == 2 ? .197286f : x%16 < 8 ? .16f : .64f);
            }
        }
    }
    return result;
#endif
}

void write_new(const fs::path& path, const void* ptr, size_t n) {
    // All names are fixed, relative to a directory this process just created.
    require(!fs::exists(fs::symlink_status(path)), "output collision");
    std::ofstream out(path, std::ios::binary);
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.write(static_cast<const char*>(ptr), static_cast<std::streamsize>(n));
    out.close();
}

void record(const fs::path& dir, const std::string& batch, size_t index, const Image& values, const Image& original) {
    require(values.size() == components, "wrong size");
    for (const float x : values) require(std::isfinite(x) && x >= -3.e-6 && x <= 1.000003, "domain");
    if (index == order.size()-1) {
        require(original.size() == values.size() &&
                !std::memcmp(values.data(), original.data(), components*sizeof(float)), "reset drift");
    }
    const std::string header = batch + "/" + labels[index] + "\n";
    std::string packet(header);
    packet.append(reinterpret_cast<const char*>(values.data()), components*sizeof(float));
    write_new(dir / (std::string(labels[index])+".bin"), packet.data(), packet.size());
}

Json direct(const fs::path& dir, const std::string& resources, const Image& rgb, const std::string& batch) {
    using spk::gpu::Arg;
    std::string error, math;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(resources + "/vulkan", error));
    require(gpu && gpu->vulkan_api_version() && std::string(gpu->vulkan_api_version()) == "1.2", "API");
    if (const auto* cpu = std::getenv("R13_CPU_DEVICE"))
        require(gpu->device_name() == cpu, "unexpected direct device");
    require(gpu->check_math_mode(math), "math probe");
    Json engine = Json::object();
    engine.set("gpu", Json(gpu->device_name()));
    engine.set("vulkan_api_version", Json(std::string(gpu->vulkan_api_version())));
    engine.set("math_mode", Json(math));
    gpu->begin_frame();
    {
        const size_t bytes = rgb.size()*sizeof(float);
        const auto input = gpu->upload(rgb.data(), bytes, error);
        require(bool(input), "upload");
        const uint32_t meta[]{w, h, w, 0, 0, 0, 0, h};
        Json dispatched = Json::array();
        for (size_t i = 0; i < order.size(); ++i) {
            auto buffer = input;
            if (order[i] != Mode::Off) {
                const char* kernel = order[i] == Mode::Denoise ?
                    "spk_bayer_chroma_denoise" : "spk_bayer_chroma_defringe";
                buffer = gpu->alloc(bytes, error);
                require(buffer && buffer.get() != input.get(), "allocation");
                require(gpu->dispatch(kernel, {Arg::buf(input), Arg::inline_bytes(meta, 8),
                                              Arg::buf(buffer)}, cells, error), "dispatch");
                dispatched.push(Json(std::string(kernel)));
            }
            Image values(components);
            require(gpu->flush(error) && gpu->read(buffer.get(), 0, values.data(), bytes, error), "read");
            if (order[i] == Mode::Off) require(!std::memcmp(values.data(), rgb.data(), bytes), "input");
            record(dir, batch, i, values, rgb);
        }
        engine.set("dispatch", std::move(dispatched));
    }
    gpu->end_frame();
    return engine;
}

Layout layout(const std::string& name) {
    if (name == "RGGB") return {0,1,1,2};
    if (name == "GRBG") return {1,0,2,1};
    if (name == "GBRG") return {1,2,0,1};
    if (name == "BGGR") return {2,1,1,0};
    throw std::runtime_error("CFA");
}

Json cfa(const fs::path& dir, const std::string& resources, const Image& rgb, Layout phase, const std::string& batch) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    require(bool(engine), "engine");
    Json caps;
    std::string error;
    const char* reply = spk_capabilities(engine.get());
    require(reply && Json::parse(reply, caps, error), "capabilities");
    Json backend = caps.at("backend");
    if (const auto* cpu = std::getenv("R13_CPU_DEVICE"))
        require(backend.at("gpu").as_string() == cpu, "unexpected Bayer device");
    require(backend.at("gpu_available").as_bool() &&
            backend.at("vulkan_api_version").as_string() == "1.2" &&
            backend.at("working_precision").as_string() == "float32" &&
            backend.at("render_core").as_string() == "native-vulkan", "backend");
    std::vector<uint16_t> mosaic;
    require(std::fegetround() == FE_TONEAREST, "rounding");
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const auto color = phase[2*(y%2) + x%2];
            const double value = double(rgb[3*(y*w+x)+color]) * 65535.;
            mosaic.push_back(static_cast<uint16_t>(std::nearbyint(value)));
        }
    }
    const auto original = mosaic;
    write_new(dir / "mosaic.u16", original.data(), original.size()*sizeof(uint16_t));
    Image first;
    Json calls = Json::array();
    for (size_t i = 0; i < order.size(); ++i) {
        spk::view::BayerInput input{};
        input.width = w;
        input.height = h;
        input.bayer = mosaic.data();
        input.cfa = phase;
        input.scale.fill(1.f/65535.f);
        input.camera_to_output = {1,0,0, 0,1,0, 0,0,1};
        input.process_version = spk::view::ProcessVersion::Linear;
        input.chroma_mode = order[i];
        require(!input.headroom && !input.half_size && !input.flip && input.exposure_restore == 1.f &&
                input.black == std::array<float,4>{} && input.white == std::array<float,4>{}, "Bayer controls");
        Session s(spk::view::open_bayer(engine.get(), input, nullptr, 0, nullptr, nullptr), spk_session_release);
        require(s && spk::view::has_bayer(s.get()), "open Bayer");
        Image values;
        require(spk::view::read_source_roi(s.get(), 0, 0, w, h, false, values, error), "source ROI");
        s.reset();
        require(mosaic == original, "changed mosaic");
        if (i == 0) first = values;
        record(dir, batch, i, values, first);
        Json item = Json::array();
        for (uint8_t c : input.cfa) item.push(Json(double(c)));
        item.push(Json(double(static_cast<int>(input.process_version))));
        item.push(Json(double(static_cast<int>(input.chroma_mode))));
        calls.push(std::move(item));
    }
    backend.set("bayer_calls", std::move(calls));
    return backend;
}
}  // namespace

int main(int argc, char** argv) {
    try {
        require(argc == 5, "expected resource root, route, batch nonce and fresh output");
        const std::string route(argv[2]), nonce(argv[3]);
        const fs::path path(argv[4]);
        require(nonce.size() == 32 && nonce.find_first_not_of("0123456789abcdef") == std::string::npos,
                "batch nonce");
        if (route != "RGB") (void)layout(route);
        require(fs::create_directory(path), "fresh destination");
        const auto rgb = chart();
        require(rgb.size() == components, "chart");
        write_new(path / "input.f32", rgb.data(), rgb.size()*sizeof(float));
        auto manifest = Json::object();
        manifest.set("route", Json(route));
        manifest.set("nonce", Json(nonce));
        manifest.set("observed", route == "RGB" ? direct(path, argv[1], rgb, nonce+"/"+route) :
                     cfa(path, argv[1], rgb, layout(route), nonce+"/"+route));
        const auto blob = manifest.dump();
        write_new(path / "manifest.json", blob.data(), blob.size());
        return 0;
    } catch (const std::exception& ex) {
        std::fprintf(stderr, "chroma control failed: %s\n", ex.what());
        return 1;
    }
}
