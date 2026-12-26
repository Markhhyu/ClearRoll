// One synthetic cold engine session. Link this same file separately to X, T and N.
#include <spektrafilm/spk_engine.h>

#include <algorithm>
#include <bit>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace fs = std::filesystem;
namespace {
constexpr uint32_t W = 128, H = 96;
constexpr const char* hints[] = {
    "SONY ILCE-7M4", "SONY ILCE-7M3", "SONY ILCE-7RM2", "SONY FX3",
    "SONY ILCE-7M40", "SONY Unknown", ""
};

std::string request(unsigned index) {
    return std::string(R"({
        "film_stock":"kodak_vision3_50d", "print_stock":"kodak_2383",
        "scan_film":false, "camera_ssf_profile":"off",
        "input_color_space":"ProPhoto RGB", "input_cctf_decoding":false,
        "output_color_space":"ProPhoto RGB", "output_cctf_encoding":true,
        "auto_exposure":false, "exposure_baseline_ev":0, "exposure_compensation_ev":0,
        "diffusion_filter_active":false, "lens_aberrations_active":false,
        "grain_active":false, "grain_seed":12403, "glare_active":false,
        "print_grain_amount":0, "halation_active":false, "enlarger_lens_blur":0,
        "contrast_mask_active":false, "scanner_unsharp_amount":0, "scanner_lens_blur":0,
        "overscan_active":false, "date_imprint_active":false, "camera_model_hint":")")
        + hints[index] + "\"}";
}

std::vector<float> ramp() {
    std::vector<float> data;
    data.reserve(W * H * 3);
    for (uint32_t y = 0; y < H; ++y) {
        for (uint32_t x = 0; x < W; ++x) {
            data.push_back(float(128 + 11*x + 2*y) / 4096);
            data.push_back(float(256 + 3*x + 8*y) / 4096);
            data.push_back(float(96 + 6*x + 5*y) / 4096);
        }
    }
    return data;
}

void write(const fs::path& path, std::string_view bytes) {
    if (bytes.empty() || fs::exists(path)) throw std::runtime_error("invalid output");
    std::ofstream file(path, std::ios::binary);
    file.exceptions(std::ios::badbit | std::ios::failbit);
    file.write(bytes.data(), std::streamsize(bytes.size()));
    file.close();
}

void check(bool ok, const char* stage, spk_engine* engine) {
    if (!ok) {
        const char* detail = spk_last_error(engine);
        throw std::runtime_error(std::string(stage) + " failed " + (detail ? detail : ""));
    }
}

struct Frame {
    spk_result value{};
    ~Frame() { spk_result_free(&value); }
};

void run(const char* resources, const std::string& code, const fs::path& dir) {
    static_assert(std::endian::native == std::endian::little && sizeof(float) == 4);
    if (code.size() != 2 || code[0] != '0' || code[1] < '1' || code[1] > '7')
        throw std::runtime_error("case must be 01..07");
    const char* timing = std::getenv("SPEKTRAFILM_NODE_TIMINGS");
    if (!timing || std::string_view(timing) != "1")
        throw std::runtime_error("require SPEKTRAFILM_NODE_TIMINGS=1");
    const char* trace = std::getenv("CR_B1_TRACE");
    if (trace && fs::absolute(trace).lexically_normal() != fs::absolute(dir / "trace.bin").lexically_normal())
        throw std::runtime_error("trace must be local to the case");
    if (!fs::create_directory(dir)) throw std::runtime_error("output exists");
    const std::string delta = request(unsigned(code[1] - '1'));
    const auto rgb = ramp();
    const spk_image input{rgb.data(), W, H, 3};
    write(dir / "input.f32", {reinterpret_cast<const char*>(rgb.data()), rgb.size()*sizeof(float)});
    write(dir / "request.json", delta);
    std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine(
        spk_engine_create(resources, nullptr), spk_engine_destroy);
    check(bool(engine), "engine", engine.get());
    const char* caps = spk_capabilities(engine.get());
    check(caps != nullptr, "capabilities", engine.get());
    write(dir / "capabilities.json", caps);
    char* reply = nullptr;
    const auto save = [&](bool ok, const char* name) {
        std::unique_ptr<char, decltype(&spk_string_free)> text(reply, spk_string_free);
        reply = nullptr;
        check(ok && text, name, engine.get());
        write(dir / name, text.get());
    };
    {
        std::unique_ptr<spk_session, decltype(&spk_session_release)> session(
            spk_open(engine.get(), &input, delta.c_str(), &reply), spk_session_release);
        save(bool(session), "open.json");
        save(spk_get_params(session.get(), &reply) == SPK_OK, "before.json");
        Frame frame;
        auto& r = frame.value;
        check(spk_render(session.get(), "full", &r) == SPK_OK, "render", engine.get());
        check(r.texture && r.rgba16 && r.width == W && r.height == H && r.row_stride_px >= W
              && !r.reprint && !r.negative_was_cached, "full uncached result", engine.get());
        const std::string pid(r.progress_id);
        if (pid.size() < 2 || pid[0] != 'p' || pid.find_first_not_of("0123456789", 1) != std::string::npos)
            throw std::runtime_error("invalid progress id");
        save(spk_progress(session.get(), pid.c_str(), &reply) == SPK_OK, "progress.json");
        save(spk_get_params(session.get(), &reply) == SPK_OK, "after.json");
        std::vector<uint16_t> pixels(W * H * 4);
        for (uint32_t y = 0; y < H; ++y)
            std::copy_n(r.rgba16 + size_t(y)*r.row_stride_px*4, W*4, pixels.data() + size_t(y)*W*4);
        write(dir / "print.u16", {reinterpret_cast<const char*>(pixels.data()), pixels.size()*sizeof(uint16_t)});
        const int lost = spk_device_lost(engine.get());
        write(dir / "result.json", "{\"case\":\"" + code + "\",\"tier\":\"full\",\"width\":" +
              std::to_string(r.width) + ",\"height\":" + std::to_string(r.height) +
              ",\"row_stride_px\":" + std::to_string(r.row_stride_px) +
              ",\"reprint\":" + std::to_string(r.reprint) +
              ",\"negative_was_cached\":" + std::to_string(r.negative_was_cached) +
              ",\"progress_id\":\"" + pid + "\",\"device_lost\":" + std::to_string(lost) + "}");
        check(!lost, "device lost", engine.get());
    }
    check(!spk_device_lost(engine.get()), "release", engine.get());
    const char* memory = spk_memory_report(engine.get());
    check(memory != nullptr, "memory", engine.get());
    write(dir / "memory.json", memory);
    engine.reset();
    if (bool(trace) != fs::is_regular_file(dir / "trace.bin"))
        throw std::runtime_error("unexpected or missing probe trace");
    write(dir / "complete", code);
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 4) throw std::runtime_error("linear_driver <resources> <01..07> <new_output_dir>");
        run(argv[1], argv[2], argv[3]);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "C-B1 linear " << error.what() << '\n';
        return 1;
    }
}
