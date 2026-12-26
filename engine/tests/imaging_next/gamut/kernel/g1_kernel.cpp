// G1, direct dispatch of one frozen CAM16 input. Link the unmodified engine.
#include "gpu/gpu.hpp"
#include "core/json.hpp"
#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#ifdef CLEARROLL_DEV_SHADER_RELOAD
#error "The diagnostic requires a release build without shader reload"
#endif

namespace {
namespace fs = std::filesystem;
using spk::Json;
using spk::gpu::Arg;
using spk::gpu::Gpu;
using Words = std::vector<uint32_t>;
constexpr size_t N = 40970, K = 72, guard = 256*K, words = N*(3+K)+guard;
constexpr uint32_t fill = 0x7fc1a5a5u;
static_assert(sizeof(float) == 4 && std::endian::native == std::endian::little);

void need(bool ok, const std::string& why) {
    if (!ok) throw std::runtime_error(why);
}
Words load(const fs::path& path, size_t count) {
    need(fs::is_regular_file(path) && !fs::is_symlink(path) && fs::hard_link_count(path) == 1
         && fs::file_size(path) == count*4, "invalid numeric input");
    std::ifstream f(path, std::ios::binary);
    Words data(count);
    need(bool(f.read(reinterpret_cast<char*>(data.data()), std::streamsize(count*4))), "input read");
    return data;
}
void save(const fs::path& path, const void* data, size_t bytes) {
    need(!fs::exists(path) && data && bytes, "invalid output");
    std::ofstream f(path, std::ios::binary);
    f.write(static_cast<const char*>(data), std::streamsize(bytes));
    f.close();
    need(bool(f), "output write");
}
void text(const fs::path& path, const std::string& value) {
    save(path, value.data(), value.size());
}
Json number(size_t n) { return Json(double(n)); }

void run(const std::string& arm, const std::string& shaders, const fs::path& source,
         const fs::path& dest) {
    need(arm == "A" || arm == "B", "invalid arm");
    const char* cache = std::getenv("SPEKTRAFILM_VULKAN_PIPELINE_CACHE");
    need(cache && std::strcmp(cache, "off") == 0, "set SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off");
    need(!std::getenv("CLEARROLL_SHADER_RELOAD_DIR"), "unset CLEARROLL_SHADER_RELOAD_DIR");
    const std::array<std::string, 6> names = {
        "cam16_input.f32", "m2x.f32", "m2r.f32", "bound.f32", "k.f32", "meta.u32"};
    const Words input = load(source/names[0], N*3), mx = load(source/names[1], 9),
        mr = load(source/names[2], 9), grid = load(source/names[3], 64*720),
        k = load(source/names[4], 22), meta = {uint32_t(N), 64, 720, 1};
    const Words expected = load(source/"cam16.f32", N*3);
    const std::array<const Words*, 6> inputs = {&input, &mx, &mr, &grid, &k, &meta};
    need(fs::create_directory(dest), "output directory must be new");
    std::string error, math;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(shaders, error));
    need(bool(gpu), error);
    need(gpu->check_math_mode(math), math);
    Words output(words, fill);
    Json sizes = Json::array();
    gpu->begin_frame();
    {
        struct End { Gpu* gpu; ~End() { gpu->end_frame(); } } end{gpu.get()};
        auto in = gpu->upload(input.data(), input.size()*4, error);
        need(bool(in), error);
        auto table = gpu->upload(grid.data(), grid.size()*4, error);
        need(bool(table), error);
        auto out = gpu->upload(output.data(), output.size()*4, error);
        need(bool(out), error);
        const std::vector<Arg> args = {
            Arg::buf(in), Arg::inline_bytes(mx.data(), 9), Arg::inline_bytes(mr.data(), 9),
            Arg::buf(table), Arg::inline_bytes(k.data(), 22), Arg::inline_bytes(meta.data(), 4),
            Arg::buf(out)};
        for (const auto& arg : args) sizes.push(number(arg.size));
        need(gpu->dispatch("spk_cam16ucs_compress", args, N, error), error);
        need(gpu->node_barrier(error) && gpu->flush(error), error);
        for (size_t i = 0; i < inputs.size(); ++i) {
            const auto& arg = args[i];
            const auto& ref = *inputs[i];
            const size_t size = ref.size()*4;
            Words actual(ref.size());
            if (arg.buffer) {
                need(!arg.bytes && !arg.size && (i == 0 || i == 3), "wrong buffer slot");
                need(gpu->read(arg.buffer, 0, actual.data(), size, error), error);
            } else {
                need(arg.bytes && arg.size == size && i != 0 && i != 3, "wrong inline slot");
                std::memcpy(actual.data(), arg.bytes, size);
            }
            save(dest/names[i], actual.data(), size);
            need(actual == ref, "binding mismatch");
        }
        need(gpu->read(args.back().buffer, 0, output.data(), words*4, error), error);
    }
    const auto stats = gpu->pool_stats();
    need(gpu->vulkan_api_version() != nullptr, "missing Vulkan API");
    Json trace = Json::object();
    trace.set("arm", Json(arm));
    trace.set("kernel", Json(std::string("spk_cam16ucs_compress")));
    trace.set("jobs", number(N));
    trace.set("fields", number(K));
    trace.set("pipeline_cache_off", Json(true));
    trace.set("reload_directory_set", Json(false));
    trace.set("flush_complete", Json(true));
    trace.set("bindings_read", number(inputs.size()));
    trace.set("output_words", number(output.size()));
    trace.set("inline_bytes", std::move(sizes));
    trace.set("gpu", Json(gpu->device_name()));
    trace.set("api", Json(std::string(gpu->vulkan_api_version())));
    trace.set("math_mode", Json(math));
    trace.set("device_lost", Json(gpu->device_lost()));
    trace.set("pending_bytes", number(stats.pending_bytes));
    trace.set("pending_buffers", number(stats.pending_buffers));
    trace.set("warn_events", number(stats.pressure_warn_events));
    trace.set("critical_events", number(stats.pressure_critical_events));
    trace.set("critical_pending", Json(stats.pressure_critical_pending));
    text(dest/"trace.json", trace.dump());
    save(dest/"output.f32", output.data(), output.size()*4);
    need(!gpu->device_lost() && !stats.pending_bytes && !stats.pending_buffers &&
         !stats.pressure_warn_events && !stats.pressure_critical_events &&
         !stats.pressure_critical_pending, "device or drain error");
    need(std::equal(expected.begin(), expected.end(), output.begin()), "original C mismatch");
    const auto end = output.end()-guard;
    need(std::all_of(arm == "A" ? output.begin()+3*N : end, output.end(),
                     [](uint32_t v) { return v == fill; }), "guard or A tail drift");
    if (arm == "B") {
        need(std::all_of(output.begin()+3*N, end, [](uint32_t v) {
            return (v & 0x7f800000u) != 0x7f800000u;
        }), "missing or nonfinite observation");
    }
    gpu.reset();
    text(dest/"complete", arm);
}
}  // namespace

int main(int argc, char** argv) {
    try {
        need(argc == 5, "g1_kernel A|B <vulkan_dir> <baseC> <new_dir>");
        run(argv[1], argv[2], argv[3], argv[4]);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "G1: %s\n", e.what());
        return 1;
    }
}
