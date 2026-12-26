// G/B. Link the original engine. The generated include defines only renamed
// observations of view::process and never overrides an original engine symbol.
#include "pipeline/view_process.hpp"
#include "core/cam16.hpp"
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

namespace gb {
namespace fs = std::filesystem;
using namespace spk;
using gpu::Gpu;
using gpu::Arg;
using gpu::BufferRef;
constexpr uint32_t W = 4097, H = 10, N = W*H;
constexpr size_t rgb_bytes = N*3*4, packed_bytes = N*4*2;
static_assert(std::endian::native == std::endian::little && sizeof(float) == 4);

void need(bool ok, const std::string& why) {
    if (!ok) throw std::runtime_error(why);
}
void write(const fs::path& path, const void* bytes, size_t n) {
    need(bytes && n && !fs::exists(path), "invalid or duplicate file");
    std::ofstream f(path, std::ios::binary);
    f.write(static_cast<const char*>(bytes), std::streamsize(n));
    f.close();
    need(bool(f), "evidence write failed");
}
void text(const fs::path& path, const std::string& s) { write(path, s.data(), s.size()); }
std::string owned(char* v) {
    std::unique_ptr<char, decltype(&spk_string_free)> p(v, spk_string_free);
    need(v != nullptr, "missing json");
    return v;
}
Json number(size_t n) { return Json(double(n)); }

// Retain every boundary until process() has finished its normal final flush.
// Inline arguments are borrowed only during dispatch, so copy their bytes now.
struct Frame {
    struct Plane { std::string name; BufferRef ref; size_t bytes; };
    std::vector<Plane> planes;
    std::vector<std::pair<std::string, std::vector<uint8_t>>> constants;
    std::set<gpu::Buffer*> written;
    gpu::Buffer* previous = nullptr;
    Json calls = Json::array();

    void keep(Gpu* gpu, const Arg& arg, const std::string& name, size_t bytes) {
        need(arg.buffer && !arg.bytes && !arg.size, "expected buffer");
        gpu->retain(arg.buffer);
        BufferRef ref(gpu, arg.buffer);
        planes.push_back({name, std::move(ref), bytes});
    }
    void uniform(const Arg& arg, const std::string& name, size_t count) {
        need(!arg.buffer && arg.bytes && arg.size == count*4, "bad constants");
        const auto* p = static_cast<const uint8_t*>(arg.bytes);
        constants.emplace_back(name, std::vector<uint8_t>(p, p+arg.size));
    }
    void record(Gpu* gpu, const std::string& kernel, const std::vector<Arg>& a, size_t jobs) {
        need(jobs == N && !a.empty() && a[0].buffer, "unexpected dispatch dimensions");
        need(!previous || previous == a[0].buffer, "disconnected dispatch");
        if (!previous) written.insert(a[0].buffer);
        std::string stage;
        size_t meta = 0, output = 0;
        if (kernel == "spk_view_grade_linear" && a.size() == 5) {
            stage = "grade"; meta = 3; output = 4;
            uniform(a[1], "settings.f32", 64);
        } else if (kernel == "spk_matmul3" && a.size() == 4) {
            stage = "matrix"; meta = 2; output = 3;
            uniform(a[1], "transpose.f32", 9);
        } else if (kernel == "spk_cam16ucs_compress" && a.size() == 7) {
            stage = "cam16"; meta = 5; output = 6;
            uniform(a[1], "m2x.f32", 9);
            uniform(a[2], "m2r.f32", 9);
            need(written.insert(a[3].buffer).second, "aliased table");
            keep(gpu, a[3], "bound.f32", kCmaxNL*kCmaxNH*4);
            uniform(a[4], "k.f32", 22);
        } else if (kernel == "spk_view_pack" && a.size() == 4) {
            stage = "pack"; meta = 1; output = 2;
        } else {
            throw std::runtime_error("unexpected kernel or argument count: "+kernel);
        }
        need(written.insert(a[output].buffer).second, "reused output");
        keep(gpu, a[0], stage+"_input.f32", rgb_bytes);
        keep(gpu, a[output], stage+(stage == "pack" ? ".u16" : ".f32"),
             stage == "pack" ? packed_bytes : rgb_bytes);
        previous = a[output].buffer;
        const Arg& m = a[meta];
        need(!m.buffer && m.bytes && m.size && m.size % 4 == 0, "invalid metadata");
        Json words = Json::array();
        for (size_t i = 0; i < m.size; i += 4) {
            uint32_t word;
            std::memcpy(&word, static_cast<const uint8_t*>(m.bytes)+i, 4);
            words.push(number(word));
        }
        Json step = Json::array();
        step.push(Json(kernel)); step.push(number(jobs)); step.push(std::move(words));
        calls.push(std::move(step));
    }
    void save(Gpu* gpu, const fs::path& path) {
        std::string error;
        for (const Plane& plane : planes) {
            std::vector<uint8_t> bytes(plane.bytes);
            need(gpu->read(plane.ref.get(), 0, bytes.data(), bytes.size(), error), error);
            write(path/plane.name, bytes.data(), bytes.size());
        }
        for (const auto& [name, bytes] : constants)
            write(path/name, bytes.data(), bytes.size());
        planes.clear();
    }
};

static Frame* current = nullptr;
bool observe(Gpu* gpu, const char* kernel, const std::vector<Arg>& args,
             size_t jobs, std::string& error) {
    need(current != nullptr, "observation outside M/C");
    if (!gpu->dispatch(kernel, args, jobs, error)) return false;
    current->record(gpu, kernel, args, jobs);
    return true;
}
} // namespace gb

#include "gamut_view.inc"

namespace gb {
using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;

Engine create(const std::string& resources, const fs::path& path) {
    need(fs::create_directory(path), "arm directory not new");
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    need(bool(engine), spk_last_error(nullptr));
    text(path/"caps.json", spk_capabilities(engine.get()));
    return engine;
}

void check_engine(spk_engine* engine, const fs::path& path) {
    const std::string report = spk_memory_report(engine);
    text(path/"memory.json", report);
    const int lost = spk_device_lost(engine);
    text(path/"engine_lost", std::to_string(lost));
    Json state;
    std::string error;
    need(Json::parse(report, state, error), error);
    const auto& pool = state.at("pool");
    const auto& pressure = state.at("pressure");
    need(lost == 0 && pool.at("pending_bytes").as_int(-1) == 0 &&
         pool.at("pending_buffers").as_int(-1) == 0 &&
         pressure.at("warn_events").as_int(-1) == 0 &&
         pressure.at("critical_events").as_int(-1) == 0 &&
         !pressure.at("critical_pending").as_bool(true), "device or engine drain error");
}

struct Setup {
    Json transform;
    std::vector<float> table;
};

Setup capture_setup(spk_engine* engine, const fs::path& path, bool matrix_only) {
    char* json = nullptr;
    const float* table = nullptr;
    uint32_t count = 0;
    const char* options = matrix_only ? "{\"algorithm\":\"off\"}" : nullptr;
    need(spk_output_transform(engine, "ProPhoto RGB", "sRGB", options, &json, &table, &count)
         == SPK_OK, "output transform failed");
    const auto raw = owned(json);
    need(table && count == kCmaxNL*kCmaxNH, "invalid table");
    text(path/"transform.json", raw);
    write(path/"table.f32", table, count*4);
    Setup setup;
    std::string error;
    need(Json::parse(raw, setup.transform, error), error);
    setup.table.assign(table, table+count);
    return setup;
}

// Fresh setup through the production core, independent of the session cache,
// JSON transport and binding capture. This is not an external colour oracle.
void anchor(const std::string& resources, const fs::path& root) {
    std::string error;
    Blob blob;
    Colour colour;
    Mat3 matrix;
    Cam16Setup s;
    need(blob.open(resources+"/spektrafilm_constants.bin", error) && colour.init(blob, error), error);
    need(colour.matrix_RGB_to_RGB("ProPhoto RGB", "sRGB", "CAT02", matrix, error), error);
    need(cam16_setup_for(colour, "sRGB", s, error), error);
    std::vector<float> words;
    for (auto* m : {&matrix, &s.m_to_xyz, &s.m_to_rgb}) {
        double row[9];
        m->to_row_major(row);
        for (double v : row) words.push_back(float(v));
    }
    const double k[] = {s.F_L, s.N_bb, s.N_cb, s.n, s.z, s.A_w, s.c, s.N_c,
        s.l_grid.front(), s.l_grid.back(), s.h_grid.front(), s.h_grid[1]-s.h_grid[0],
        0., 1., 6., .7, 1., 2.2, s.white_Jp, s.D_rgb[0], s.D_rgb[1], s.D_rgb[2]};
    for (double v : k) words.push_back(float(v));
    for (double v : s.c_max_table) words.push_back(float(v));
    write(root/"anchor.f32", words.data(), words.size()*4);
}

view::Request request() {
    view::Request q;
    q.process_version = view::ProcessVersion::Linear;
    q.tier = "full"; q.no_film = true; q.target_space = "sRGB";
    q.adjustments.set("enabled", Json(false));
    q.rgba16 = true; q.output_channels = 4;
    q.export_intent = false; q.proof_long_edge = 0; q.linear_output = false;
    return q;
}

void save_result(const fs::path& path, const view::Request& q, const view::Result& r) {
    need(r.width == W && r.height == H && r.source_width == W && r.source_height == H &&
         r.file_width == W && r.file_height == H && !r.used_pixel_sink &&
         r.pixel_bytes == packed_bytes && r.pixels.size() == packed_bytes, "unexpected output");
    Json j = Json::object();
    j.set("pv", number(uint32_t(q.process_version)));
    j.set("no_film", Json(q.no_film)); j.set("tier", Json(q.tier));
    j.set("long_edge", number(q.long_edge)); j.set("target", Json(q.target_space));
    j.set("channels", number(q.output_channels)); j.set("rgba16", Json(q.rgba16));
    j.set("linear_output", Json(q.linear_output)); j.set("export_intent", Json(q.export_intent));
    j.set("proof_long_edge", number(q.proof_long_edge)); j.set("geometry", q.geometry);
    j.set("adjustments", q.adjustments); j.set("local_layers", number(q.local_layers.size()));
    j.set("look", Json(bool(q.look))); j.set("pair", Json(!q.pair.is_null()));
    j.set("cineon", Json(q.cineon)); j.set("print_cached", Json(r.print_cached));
    j.set("width", number(r.width)); j.set("height", number(r.height));
    j.set("stride", number(r.pixel_bytes/r.height/8));
    text(path/"request.json", j.dump());
    write(path/"pixels.u16", r.pixels.data(), r.pixels.size());
}

std::vector<uint8_t> original(const std::string& resources, const fs::path& path,
                              const std::vector<float>& source) {
    auto engine = create(resources, path);
    spk_image img{source.data(), W, H, 3};
    const char* params = R"({"input_color_space":"ProPhoto RGB","input_cctf_decoding":false,
        "output_color_space":"ProPhoto RGB","output_cctf_encoding":true,
        "camera_ssf_profile":"off","auto_exposure":false,"exposure_baseline_ev":0})";
    char* reply = nullptr;
    Session session(spk_open(engine.get(), &img, params, &reply), spk_session_release);
    need(bool(session), spk_last_error(engine.get()));
    text(path/"open.json", owned(reply));
    auto q = request();
    view::Result result;
    std::string error;
    need(view::render(session.get(), q, result, error), error);
    save_result(path, q, result);
    capture_setup(engine.get(), path, false);
    session.reset();
    check_engine(engine.get(), path);
    return std::move(result.pixels);
}

void observed(const std::string& resources, const fs::path& path, const std::vector<float>& source,
              bool matrix_only, const std::vector<uint8_t>& baseline) {
    auto engine = create(resources, path);
    const auto setup = capture_setup(engine.get(), path, matrix_only);
    check_engine(engine.get(), path);
    engine.reset();
    std::string error, math;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources+"/vulkan", error));
    need(bool(gpu), error);
    need(gpu->check_math_mode(math), math);
    auto q = request();
    view::Result result;
    Frame frame;
    gpu->begin_frame();
    {
        struct End { Gpu* g; ~End() { g->end_frame(); } } end{gpu.get()};
        Image print;
        print.w = W; print.h = H; print.c = 3;
        print.buf = gpu->upload(source.data(), rgb_bytes, error);
        need(bool(print.buf), error);
        current = &frame;
        const bool ok = view::gamut_process(gpu.get(), print, q, setup.transform, setup.table.data(),
            uint32_t(setup.table.size()), result, error, {}, 0, nullptr);
        current = nullptr;
        need(ok, error);
        save_result(path, q, result);
        frame.save(gpu.get(), path);
    }
    const auto stats = gpu->pool_stats();
    need(gpu->vulkan_api_version() != nullptr && !gpu->device_lost() &&
         !stats.pending_bytes && !stats.pending_buffers &&
         !stats.pressure_warn_events && !stats.pressure_critical_events && !stats.pressure_critical_pending,
         "device or drain error");
    Json trace = Json::object();
    trace.set("gpu", Json(gpu->device_name()));
    trace.set("api", Json(std::string(gpu->vulkan_api_version())));
    trace.set("math_mode", Json(math)); trace.set("device_lost", Json(gpu->device_lost()));
    trace.set("pending_bytes", number(stats.pending_bytes));
    trace.set("pending_buffers", number(stats.pending_buffers));
    trace.set("warn_events", number(stats.pressure_warn_events));
    trace.set("critical_events", number(stats.pressure_critical_events));
    trace.set("critical_pending", Json(stats.pressure_critical_pending));
    trace.set("calls", std::move(frame.calls));
    text(path/"trace.json", trace.dump());
    need(matrix_only ? result.pixels != baseline : result.pixels == baseline, "X/M/C control failed");
}

void run(const std::string& resources, const fs::path& input, const fs::path& root) {
    need(fs::is_regular_file(input) && fs::file_size(input) == rgb_bytes, "unexpected input");
    std::vector<float> source(N*3);
    std::ifstream f(input, std::ios::binary);
    need(bool(f.read(reinterpret_cast<char*>(source.data()), rgb_bytes)), "input read");
    need(fs::create_directory(root), "output directory not new");
    write(root/"input.f32", source.data(), rgb_bytes);
    const auto x = original(resources, root/"X", source);
    anchor(resources, root);
    observed(resources, root/"M", source, true, x);
    observed(resources, root/"C", source, false, x);
    text(root/"complete", "XMC");
}
} // namespace gb

int main(int argc, char** argv) {
    try {
        gb::need(argc == 4, "usage: gamut_driver <resources> <input.f32> <new_dir>");
        gb::run(argv[1], argv[2], argv[3]);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "G/B failed: %s\n", e.what());
        return 1;
    }
}
