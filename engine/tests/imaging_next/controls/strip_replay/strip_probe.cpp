// RAW-07 synthetic source replay. No file decode or product registration.
#include "core/json.hpp"
#include "pipeline/view.hpp"
#include "spektrafilm/spk_engine.h"
#include "trace.hpp"  // controls/dcp_observer, not linked to its host driver

#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
namespace fs = std::filesystem;
using spk::Json;
using Layout = std::array<uint8_t, 4>;
constexpr uint32_t w = 39, h = 537;
constexpr size_t components = w * h * 3;
static_assert(std::endian::native == std::endian::little);
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);

void require(bool test, const char* message) {
    if (!test) throw std::runtime_error(message);
}

void write_new(const fs::path& path, const void* ptr, size_t n) {
    // All names are fixed, relative to a directory this process just created.
    require(!fs::exists(fs::symlink_status(path)), "output collision");
    std::ofstream out(path, std::ios::binary);
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.write(static_cast<const char*>(ptr), static_cast<std::streamsize>(n));
    out.close();
}

Layout layout(const std::string& name) {
    if (name == "RGGB") return {0,1,1,2};
    if (name == "GRBG") return {1,0,2,1};
    if (name == "GBRG") return {1,2,0,1};
    if (name == "BGGR") return {2,1,1,0};
    throw std::runtime_error("CFA");
}

// The two links use this same driver. Only the shadow engine calls the hooks.
struct Stamp {
    bool active = false;
    int flip = -1;
    uint32_t packed = 0;
    std::vector<uint32_t> uploaded;
    std::vector<std::string> kernels;
    unsigned done = 0;
} stamp;

Json observation(bool traced, int flip) {
    require(stamp.active && stamp.done == unsigned(traced), "missing completion");
    require(stamp.kernels.size() == (traced ? 18 : 0) && stamp.uploaded.size() == (traced ? 22 : 0),
            "path count");
    auto data = Json::object();
    data.set("done", Json(double(stamp.done)));
    data.set("flip", Json(double(stamp.flip)));
    data.set("cfa", Json(double(stamp.packed)));
    data.set("target", Json(double(flip)));
    auto arguments = Json::array();
    for (uint32_t word : stamp.uploaded) arguments.push(Json(double(word)));
    data.set("words", std::move(arguments));
    auto names = Json::array();
    for (const auto& name : stamp.kernels) names.push(Json(name));
    data.set("names", std::move(names));
    stamp = Stamp{};
    return data;
}
}  // namespace

namespace raw04 {
void upload(const float* data, std::size_t count, int flip, std::uint32_t cfa) {
    require(stamp.active && data && count == 22 && stamp.uploaded.empty() &&
            stamp.kernels.empty() && stamp.done == 0, "upload");
    stamp.flip = flip;
    stamp.packed = cfa;
    for (size_t i = 0; i < count; ++i) stamp.uploaded.push_back(std::bit_cast<uint32_t>(data[i]));
}

void dispatch(const char* name) {
    require(stamp.active && !stamp.uploaded.empty() && stamp.done == 0 &&
            stamp.kernels.size() < 18 && name, "unexpected dispatch");
    stamp.kernels.emplace_back(name);
}

bool dispatched(bool status, const char* name) {
    if (status) dispatch(name);
    return status;
}

void hit(Hit which) {
    require(which == Hit::Rcd && stamp.active && stamp.kernels.size() == 18 && !stamp.done,
            "unexpected completion");
    ++stamp.done;
}
}  // namespace raw04

namespace {
Json capture(const fs::path& dir, const char* resources, const std::string& route, const std::string& nonce) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources, nullptr), spk_engine_destroy);
    require(bool(engine), "engine");
    Json caps;
    std::string error;
    const char* reply = spk_capabilities(engine.get());
    require(reply && Json::parse(reply, caps, error), "capabilities");
    auto backend = caps.at("backend");
    require(backend.at("gpu_available").as_bool() &&
            backend.at("vulkan_api_version").as_string() == "1.2" &&
            backend.at("working_precision").as_string() == "float32" &&
            backend.at("render_core").as_string() == "native-vulkan", "backend");
    std::vector<uint16_t> codes(w * h);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x)
            codes[y*w+x] = uint16_t(3000 + 400*(y%16) + 18000*((x+(y%16)/2)%7 < 3));
    const auto original = codes;
    write_new(dir/"mosaic.u16", codes.data(), codes.size()*sizeof(uint16_t));
    auto steps = Json::array();
    constexpr int flips[] = {0, 6, 0};
    constexpr const char* labels[] = {"open", "rotate", "again"};
    for (unsigned i = 0; i < 3; ++i) {
        spk::view::BayerInput in{};
        in.width = w;
        in.height = h;
        in.flip = flips[i];
        in.bayer = codes.data();
        in.cfa = layout(route.substr(1));
        in.white.fill(65535.f);
        in.scale.fill(1.f/65535.f);
        in.camera_to_output = {1,0,0, 0,1,0, 0,0,1};
        in.process_version = spk::view::ProcessVersion::Linear;
        in.chroma_mode = spk::view::BayerChromaMode::DenoiseAndDefringe;
        require(!in.headroom && !in.half_size && in.black == std::array<float,4>{} &&
                in.exposure_restore == 1.f && int(in.process_version) == 2 &&
                int(in.chroma_mode) == 2, "controls");
        stamp.active = true;
        Session session(spk::view::open_bayer(engine.get(), in, nullptr, 0, nullptr, nullptr), spk_session_release);
        require(session && spk::view::has_bayer(session.get()), "Bayer session");
        std::vector<float> frame;
        const uint32_t cols = in.flip ? h : w, rows = in.flip ? w : h;
        require(spk::view::read_source_roi(session.get(), 0, 0, cols, rows, false, frame, error), "read");
        session.reset();
        require(codes == original && frame.size() == components, "source and frame");
        for (float v : frame) require(std::isfinite(v), "nonfinite");
        auto row = observation(route[0] == 'T', in.flip);
        row.set("mode", Json(double(int(in.chroma_mode))));
        row.set("pv", Json(double(int(in.process_version))));
        row.set("width", Json(double(cols)));
        row.set("height", Json(double(rows)));
        steps.push(std::move(row));
        std::string buffer = nonce + "/" + route + "/" + labels[i] + "\n";
        buffer.append(reinterpret_cast<const char*>(frame.data()), components*sizeof(float));
        write_new(dir/(std::string(labels[i])+".bin"), buffer.data(), buffer.size());
    }
    backend.set("sequence", std::move(steps));
    return backend;
}
}  // namespace

int main(int argc, char** argv) {
    try {
        require(argc == 5, "resource root, route, nonce and new output directory required");
        const std::string route(argv[2]), nonce(argv[3]);
        const fs::path path(argv[4]);
        require(nonce.size() == 32 && nonce.find_first_not_of("0123456789abcdef") == std::string::npos, "nonce");
        require(route.size() == 5 && (route[0] == 'U' || route[0] == 'T'), "route");
        (void)layout(route.substr(1));
        require(fs::create_directory(path), "fresh destination");
        auto manifest = Json::object();
        manifest.set("route", Json(route));
        manifest.set("nonce", Json(nonce));
        manifest.set("observed", capture(path, argv[1], route, nonce));
        const auto blob = manifest.dump();
        write_new(path/"manifest.json", blob.data(), blob.size());
        return 0;
    } catch (const std::exception& ex) {
        std::fprintf(stderr, "strip control failed: %s\n", ex.what());
        return 1;
    }
}
