// Cold process per cell. Use the production pipeline and intercept only in watch mode.
#include "pipeline/pipeline.hpp"
#include "curves.hpp"
#include <bit>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
using namespace spk;
using namespace spk::gpu;
constexpr unsigned w = 2600, h = 256, n = w * h;
std::string err;

void check(bool ok, const std::string& why) {
    if (!ok) throw std::runtime_error(why);
}
template<class T>
void save(const std::string& key, const std::vector<T>& v) {
    std::ofstream f(key, std::ios::binary);
    f.write(reinterpret_cast<const char*>(v.data()), v.size() * sizeof(T));
    f.close();
    check(!f.fail(), key);
}
std::vector<float> readback(Gpu& gpu, Buffer* b, size_t count) {
    std::vector<float> v(count);
    check(b && gpu.size_bytes(b) >= count * sizeof(float) &&
          gpu.read(b, 0, v.data(), count * sizeof(float), err), "read " + err);
    return v;
}

struct Watch final : Gpu {
    Gpu& out;
    Json kernels = Json::array();
    Json seeds = Json::array();
    uint32_t layer = 0;
    explicit Watch(Gpu& gpu) : out(gpu) {}
#include "forward.inc"
    BufferRef upload(const void* p, size_t bytes, std::string& e) override {
        return out.upload(p, bytes, e);
    }
    BufferRef upload_persistent_f32(const double* p, size_t count, std::string& e) override {
        return out.upload_persistent_f32(p, count, e);
    }
    bool dispatch(const char* name, const std::vector<Arg>& a, size_t size, std::string& e) override {
        const std::string op(name);
        kernels.push(Json(op));
        if (op.starts_with("spk_grain_")) {
            check(op == "spk_grain_layer_delta", "unexpected grain kernel");
            const auto& arg = a.at(6);
            uint32_t m[6];
            check(arg.bytes && !arg.buffer && arg.size == sizeof(m), "grain binding");
            std::memcpy(m, arg.bytes, sizeof(m));
            check(m[1] == n && size == n && !m[2] && m[4] == layer++, "grain shape");
            seeds.push(Json(double(m[3])));
        }
        return out.dispatch(name, a, size, e);
    }
};
} // namespace

int main(int argc, char** argv) try {
    static_assert(std::endian::native == std::endian::little);
    check(argc == 7, "r48 resources seed grain back-reflection veil watch");
    const std::string dir = argv[1], film = "kodak_vision3_50d", paper = "kodak_2393";
    Blob blob;
    Colour colour;
    SetupCache cache;
    Json db, record = Json::object();
    Params p;
    std::ifstream file(dir + "/neutral_print_filters.json", std::ios::binary);
    std::string text{std::istreambuf_iterator<char>(file), {}};
    check(blob.open(dir + "/spektrafilm_constants.bin", err) && colour.init(blob, err) &&
          cache.set_resources_dir(dir, err) && Json::parse(text, db, err) &&
          init_params(dir, film, paper, db, p, err), err);
    auto& g = p.film_render.grain;
    auto& hal = p.film_render.halation;
    auto& v = p.print_render.glare;
    p.settings.film_seed = std::stoi(argv[2]);
    g.active = std::stoi(argv[3]);
    hal.active = true;
    hal.halation_amount = std::stoi(argv[4]);
    v.active = std::stoi(argv[5]);
    const bool observe = std::stoi(argv[6]);
    p.camera.auto_exposure = false;
    p.camera.ssf_profile = "off";
    p.film_render.fuji_fourth_layer = "off";
    p.print_render.print_grain.amount = 0;
    p.camera.lens_blur_um = p.scanner.lens_blur = p.enlarger.lens_blur = 0;
    p.scanner.unsharp_mask[0] = p.scanner.unsharp_mask[1] = 0;
    p.enlarger.filter_shift_scale = 40;
    p.io.output_color_space = "sRGB";
    p.io.output_cctf_encoding = false;
    p.io.scan_illuminant = p.io.viewing_illuminant = "D65";
    check(digest(p, db, err), err);
    apply_stock_grain_calibration(p);
    apply_stock_grain_structure(p);
    const auto& a = p.enlarger;
    check(p.film.info.stock == film && p.print.info.stock == paper &&
          !p.camera.auto_exposure && !p.camera.exposure_compensation_ev &&
          !p.camera.exposure_baseline_ev && p.camera.film_format_mm == 35 &&
          !p.film_render.overscan.active && !p.print_render.print_grain.amount &&
          g.amount == 1 && p.settings.grain_sampler == "stochastic" &&
          g.shape_active && hal.active && hal.scatter_amount == 1 &&
          !hal.antihalation_removed && v.model == "veiling_psf" && v.amount == 1 && v.blur > 0 &&
          !a.c_filter_neutral && !a.preflash_exposure && a.print_exposure == 1 && !a.m_filter_shift && !a.y_filter_shift &&
          a.illuminant == "TH-KG3" && !p.print_render.edr_enabled && !p.io.scan_film &&
          p.io.input_color_space == "ProPhoto RGB" && !p.io.input_cctf_decoding &&
          p.io.output_color_space == "sRGB" && !p.io.output_cctf_encoding &&
          p.settings.working_precision == "float32", "recipe");
    record.set("film", Json(film));
    record.set("paper", Json(paper));
    record.set("m", Json(a.m_filter_neutral));
    record.set("y", Json(a.y_filter_neutral));
    record.set("grain", Json(g.active));
    record.set("back", Json(hal.halation_amount));
    record.set("veil", Json(v.active));
    Json clump = Json::array();
    for (double x : g.clump_sigma_um) clump.push(Json(x));
    record.set("clump", clump);
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(dir + "/vulkan", err));
    check(gpu && gpu->vulkan_api_version(), err);
    record.set("gpu", Json(gpu->device_name()));
    record.set("api", Json(std::string(gpu->vulkan_api_version())));
    Watch watch(*gpu);
    Pipeline pipe(observe ? &watch : gpu.get(), &colour, &blob, &cache);
    check(pipe.build(p, err) && !pipe.minilab_active(), "optical " + err);
    gpu->begin_frame();
    Image source, neg, rgb;
    source.w = w; source.h = h; source.c = 3;
    std::vector<float> scene(n*3);
    std::ifstream input("scene", std::ios::binary);
    input.read(reinterpret_cast<char*>(scene.data()), source.bytes());
    check(input.good() && input.peek() == EOF, "scene");
    source.buf = gpu->upload(scene.data(), source.bytes(), err);
    pipe.set_source_shape(w,h,w,h);
    check(source.buf && pipe.run_film(source, neg, nullptr, err) && gpu->flush(err), err);
    save("negative", readback(*gpu, neg.buf.get(), n*3));
    check(pipe.run_print(neg, rgb, nullptr, err) && gpu->flush(err), err);
    save("linear", readback(*gpu, rgb.buf.get(), n*3));
    gpu->end_frame();
    check(!gpu->device_lost(), "device lost");
    record.set("nodes", watch.kernels);
    record.set("seeds", watch.seeds);
    std::cout << record.dump() << '\n';
} catch (const std::exception& e) {
    std::cerr << "R48: " << e.what() << '\n';
    return 1;
}
