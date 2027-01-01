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
constexpr unsigned w = 64, h = 10, n = w * h;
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

struct Watch : Gpu {
    Gpu& out;
    Json kernels = Json::array();
    bool printing = false;
    explicit Watch(Gpu& gpu) : out(gpu) {}
#include "forward.inc"
    BufferRef upload(const void* p, size_t bytes, std::string& e) override {
        return out.upload(p, bytes, e);
    }
    BufferRef upload_persistent_f32(const double* p, size_t count, std::string& e) override {
        return out.upload_persistent_f32(p, count, e);
    }
    bool dispatch(const char* name, const std::vector<Arg>& a, size_t size, std::string& e) override {
        if (!printing) return out.dispatch(name, a, size, e);
        const std::string op(name);
        kernels.push(Json(op));
        check(size == n && out.flush(e), "dispatch " + op);
        auto tap = [&](size_t slot, const char* key, size_t count = n * 3) {
            save(key, readback(out, a.at(slot).buffer, count));
        };
        auto meta = [&](size_t slot, size_t count) {
            const auto& arg = a.at(slot);
            std::vector<uint32_t> m(count);
            check(arg.bytes && !arg.buffer && arg.size == count * 4, "metadata");
            std::memcpy(m.data(), arg.bytes, arg.size);
            check(m[0] == n, "grid");
            return m;
        };
        if (op == "spk_print_expose_develop") {
            auto m = meta(8, 3);
            check(a.size() == 10 && m[1] == 81 && m[2] > 1 && m[2] <= 65536, "print");
            tap(0, "negative");
            tap(1, "film_chd", 243);
            tap(2, "film_base", 81);
            tap(3, "ixs", 243);
            tap(4, "ep", 9);
            tap(5, "x", m[2]*3);
            tap(6, "inverse", (m[2]-1)*3);
            tap(7, "y", m[2]*3);
        } else if (op == "spk_spectral_epilogue") {
            auto m = meta(5, 3);
            check(a.size() == 7 && m[1] == 81 && m[2] == 1, "scan");
            tap(0, "scan_input");
            tap(1, "scan_chd", 243);
            tap(2, "scan_base", 81);
            tap(3, "scan_ixs", 243);
            tap(4, "scan_ep", 6);
        } else if (op == "spk_cctf_encode_matrix") {
            check(a.size() == 4 && meta(2, 2)[1] == 0, "encoding");
            tap(0, "linear");
        }
        if (!out.dispatch(name, a, size, e) || !out.flush(e)) return false;
        if (op == "spk_print_expose_develop") tap(9, "cmy");
        if (op == "spk_spectral_epilogue") tap(6, "xyz");
        return true;
    }
};

// Build the expected argument bytes separately from the dispatch observer.
void reference(const Params& p, Blob& blob, Colour& colour, SetupCache& cache) {
    Vec sensitivity;
    std::shared_ptr<const Vec> lut;
    size_t side = 0;
    PrintConstants pc;
    check(film_sensitivity(colour, blob, p.film, p.camera, sensitivity, err) &&
          cache.tc_lut(colour, blob, p.film, p.settings, p.io.input_gamut_compress,
                       sensitivity, lut, side, err, p.film_render.fuji_fourth_layer) &&
          print_constants(colour, blob, p, *lut, side, pc, err), err);
    auto expect = [](const std::string& key, const Vec& v) {
        save(key, std::vector<float>(v.begin(), v.end()));
    };
    save("light", pc.print_illuminant);
    expect("film_chd", pc.spectral.channel_density);
    expect("film_base", pc.spectral.base_density);
    expect("ixs", pc.spectral.illum_x_sens);
    expect("ep", {pc.gain[0], pc.gain[1], pc.gain[2], pc.offset[0], pc.offset[1], pc.offset[2], 1,1,1});
    const auto& d = p.print.data;
    Vec curves;
    check(print_curves_morph(d.log_exposure, d.model, p.print_render.density_curves_morph,
                             p.print.info.is_positive(), curves, err), err);
    InterpTables t;
    const double one[] = {1,1,1};
    build_interp_tables(d.log_exposure, one, curves, t);
    expect("x", t.x);
    expect("inverse", t.inv);
    expect("y", t.y);
    Vec lamp;
    check(standard_illuminant(colour, blob, p.io.scan_illuminant, lamp, err), err);
    const auto& observer = colour.cmfs_1931_2deg();
    double norm = 0;
    for (size_t i = 0; i < lamp.size(); ++i) norm += lamp[i] * observer[3*i+1];
    SpectralConstants sc;
    prepare_spectral_constants(d.channel_density, d.base_density, lamp, observer, norm, sc);
    expect("scan_chd", sc.channel_density);
    expect("scan_base", sc.base_density);
    expect("scan_ixs", sc.illum_x_sens);
    expect("scan_ep", {1,1,1,0,0,0});
}
} // namespace

#ifdef R46_SWITCHES
#include "path_watch.hpp"
#endif

int main(int argc, char** argv) try {
    static_assert(std::endian::native == std::endian::little);
    check(argc == 5, "r46 resources stock filter-source ref|watch|plain");
    const std::string dir = argv[1], stock = argv[2], head = argv[3], mode = argv[4];
    const std::string film = "kodak_vision3_50d";
    Blob blob;
    Colour colour;
    SetupCache cache;
    Json db, record = Json::object();
    Params p;
    std::ifstream file(dir + "/neutral_print_filters.json", std::ios::binary);
    std::string text{std::istreambuf_iterator<char>(file), {}};
    check(blob.open(dir + "/spektrafilm_constants.bin", err) && colour.init(blob, err) &&
          cache.set_resources_dir(dir, err) && Json::parse(text, db, err) &&
          init_params(dir, film, stock, db, p, err), err);
    p.camera.auto_exposure = false;
    p.camera.ssf_profile = "off";
    p.film_render.fuji_fourth_layer = "off";
    p.film_render.halation.active = false;
    p.debug.deactivate_stochastic_effects = p.debug.deactivate_spatial_effects = true;
    p.io.output_color_space = "sRGB";
    p.io.scan_illuminant = p.io.viewing_illuminant = "D65";
    p.enlarger.filter_shift_scale = 40;
    check(digest(p, db, err), err);
    auto& a = p.enlarger;
    Vec cc;
    check(json_to_vec(db.at(head).at(a.illuminant).at(film), cc) && cc.size() == 3, "pack");
#ifdef R46_PATHS
    if (mode != "ref") {
        check(stock == head && a.c_filter_neutral == cc[0] && a.m_filter_neutral == cc[1] &&
              a.y_filter_neutral == cc[2], "native filter");
    } else
#endif
    {
        a.c_filter_neutral = cc[0];
        a.m_filter_neutral = cc[1];
        a.y_filter_neutral = cc[2];
    }
    check(p.print.info.stock == stock && p.film.info.stock == film &&
          a.illuminant == "TH-KG3" && a.dichroics == "custom" &&
          !a.m_filter_shift && !a.y_filter_shift && !a.preflash_exposure && a.print_exposure == 1 &&
          a.normalize_print_exposure && a.print_exposure_compensation &&
          !p.camera.auto_exposure && !p.camera.exposure_baseline_ev && !p.camera.exposure_compensation_ev &&
          !p.scanner.black_correction && !p.scanner.white_correction && !p.print_render.edr_enabled &&
          !p.print_render.density_curves_morph.active && !p.film_render.grain.active &&
          !p.print_render.glare.active && !p.print_render.print_grain.amount &&
          !p.enlarger.lens_blur && !p.scanner.lens_blur && !p.film_render.halation.active &&
          p.film_render.fuji_fourth_layer == "off" && p.settings.working_precision == "float32" &&
          p.io.input_color_space == "ProPhoto RGB" && !p.io.input_cctf_decoding &&
          p.io.output_color_space == "sRGB" && p.io.output_cctf_encoding &&
          p.io.scan_illuminant == "D65" && p.io.viewing_illuminant == "D65", "setup");
    record.set("paper", Json(p.print.info.stock));
    Json pack = Json::array();
    for (double v : {a.c_filter_neutral, a.m_filter_neutral, a.y_filter_neutral}) pack.push(Json(v));
    record.set("cc", pack);
    if (mode == "ref") {
        reference(p, blob, colour, cache);
    } else {
        check(mode == "plain" || mode == "watch", "mode");
        std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(dir + "/vulkan", err));
        check(gpu && gpu->vulkan_api_version(), err);
        record.set("gpu", Json(gpu->device_name()));
        record.set("api", Json(std::string(gpu->vulkan_api_version())));
#ifdef R46_SWITCHES
        RouteWatch watch(*gpu);
#else
        Watch watch(*gpu);
#endif
        Pipeline pipe(mode == "plain" ? gpu.get() : &watch, &colour, &blob, &cache);
#ifdef R46_PATHS
        check(pipe.build(p, err) && pipe.minilab_active() == (stock == "kodak_2383"),
              "native print setup " + err);
#else
        check(pipe.build(p, err) && !pipe.minilab_active(), "optical " + err);
#endif
        gpu->begin_frame();
        Image source, neg, rgb;
        source.w = w; source.h = h; source.c = 3;
        std::vector<float> scene(n*3);
        std::ifstream input("scene", std::ios::binary);
        input.read(reinterpret_cast<char*>(scene.data()), source.bytes());
        check(input.good() && input.peek() == EOF, "scene");
        source.buf = gpu->upload(scene.data(), source.bytes(), err);
        pipe.set_source_shape(w,h,w,h);
        check(source.buf && pipe.run_film(source, neg, nullptr, err), err);
        watch.printing = true;
        check(pipe.run_print(neg, rgb, nullptr, err), err);
#ifdef R46_SWITCHES
        watch.finish(mode == "watch", stock == "kodak_2383", record);
#endif
        record.set("nodes", watch.kernels);
        const uint32_t meta[] = {n,w,w};
        std::vector<uint16_t> pixels(n*4);
        auto bytes = pixels.size() * sizeof(uint16_t);
        auto packed = gpu->alloc(bytes, err);
        check(packed && gpu->dispatch("spk_to_rgba16",
              {Arg::buf(rgb.buf), Arg::inline_bytes(meta, 3), Arg::buf(packed)}, n, err) &&
              gpu->flush(err) && gpu->read(packed.get(), 0, pixels.data(), bytes, err), err);
        save("rgba", pixels);
        save("encoded", readback(*gpu, rgb.buf.get(), n*3));
        gpu->end_frame();
        check(!gpu->device_lost(), "device lost");
    }
    std::cout << record.dump() << '\n';
} catch (const std::exception& e) {
    std::cerr << "R46: " << e.what() << '\n';
    return 1;
}
