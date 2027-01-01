// The private engine definition gives the research probe a single place to
// install the forwarding observer. Use the production Bayer and view APIs.
#include "pipeline/engine.cpp"
#include <bit>
#include <iostream>

namespace r47 {
using namespace spk::gpu;
constexpr uint32_t w = 400, h = 240, n = w*h;

void require(bool ok, const std::string& why) {
    if (!ok) throw std::runtime_error(why);
}

template<class T> void write_plane(const char* file, const std::vector<T>& data) {
    std::ofstream stream(file, std::ios::binary);
    stream.write(reinterpret_cast<const char*>(data.data()), data.size()*sizeof(T));
    stream.close();
    require(!stream.fail(), file);
}

struct Observer final : Gpu {
    Gpu& out;
    Json nodes = Json::array();
    explicit Observer(Gpu& gpu) : out(gpu) {}
    ~Observer() override { delete &out; }
#include "forward.inc"
    BufferRef upload(const void* p, size_t bytes, std::string& error) override {
        return out.upload(p, bytes, error);
    }
    BufferRef upload_persistent_f32(const double* p, size_t count, std::string& error) override {
        return out.upload_persistent_f32(p, count, error);
    }
    bool dispatch(const char* name, const std::vector<Arg>& a, size_t count,
                  std::string& e) override {
        const std::string op(name);
        nodes.push(Json(op));
        auto read = [&](size_t index, const char* path, size_t size = 3*n) {
            auto* b = a.at(index).buffer;
            std::vector<float> v(size);
            require(b && out.size_bytes(b) >= size*4 && out.flush(e) &&
                    out.read(b, 0, v.data(), size*4, e), path);
            write_plane(path, v);
        };
        auto words = [&](size_t index, const char* path) {
            const auto& u = a.at(index);
            require(u.bytes && !u.buffer && u.size && u.size%4 == 0, path);
            std::vector<uint32_t> data(u.size/4);
            std::memcpy(data.data(), u.bytes, u.size);
            write_plane(path, data);
        };
        if (op == "spk_bayer_highlights") {
            require(count == n, "strip");
            read(0, "bound", n/2);
            read(1, "parameters", 22);
            words(2, "mosaic_meta");
        } else if (op == "spk_bayer_rcd_finish") {
            words(2, "finish_meta");
            read(0, "rcd_input", n);
        } else if (op == "spk_print_expose_develop") {
            read(0, "negative");
            read(3, "ixs", 243);
            read(4, "ep", 9);
        } else if (op == "spk_negative_hue") {
            read(1, "xyz");
        } else if (op == "spk_view_grade_linear") {
            read(0, "base");
            words(1, "uniform");
        } else if (op == "spk_view_pack") {
            read(0, "target");
            words(1, "pack");
        }
        if (!out.dispatch(name, a, count, e)) return false;
        if (op == "spk_bayer_highlights") read(3, "recovered", n);
        if (op == "spk_bayer_rcd_finish") read(6, "scene");
        if (op == "spk_print_expose_develop") read(9, "paper");
        if (op == "spk_negative_hue") read(7, "hue");
        if (op == "spk_view_grade_linear") read(4, "grade");
        if (op == "spk_cam16ucs_compress") {
            read(0, "matrix");
            read(6, "compressed");
        }
        return true;
    }
};

void run(const char* root, const std::string& arm, bool watch) {
    std::vector<uint16_t> data(n);
    std::ifstream f("input", std::ios::binary);
    f.read(reinterpret_cast<char*>(data.data()), n*2);
    require(f.good() && f.peek() == EOF, "Bayer input");
    std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine(
        spk_engine_create(root, nullptr), spk_engine_destroy);
    require(bool(engine), "create");
    Observer* observer = nullptr;
    if (watch) {
        observer = new Observer(*engine->gpu);
        engine->gpu = observer;
    }
    view::BayerInput input;
    input.width = w; input.height = h;
    input.bayer = data.data();
    input.black.fill(512.f);
    input.white.fill(15872.f);
    input.scale.fill(1.f/15360.f);
    input.camera_to_output = {1,0,0, 0,1,0, 0,0,1};
    input.process_version = view::ProcessVersion::Linear;
    constexpr auto delta = R"({"film_stock":"kodak_vision3_50d","print_stock":"kodak_2393","auto_exposure":false})";
    char* reply = nullptr;
    std::unique_ptr<spk_session, decltype(&spk_session_release)> s(
        view::open_bayer(engine.get(), input, nullptr, 0, delta, &reply), spk_session_release);
    spk_string_free(reply);
    if (!s) throw std::runtime_error(spk_last_error(engine.get()));
    require(view::has_bayer(s.get()), "open");
    auto& p = s->params;
    p.debug.deactivate_stochastic_effects = p.debug.deactivate_spatial_effects = true;
    p.film_render.halation.active = false;
    p.film_render.fuji_fourth_layer = "off";
    p.camera.ssf_profile = "off";
    p.enlarger.filter_shift_scale = 40;
    std::string e;
    require(digest(p, engine->neutral_filters, e), e);
    require(p.film.info.stock == "kodak_vision3_50d" && p.print.info.stock == "kodak_2393" &&
            !p.camera.auto_exposure && !p.camera.exposure_baseline_ev &&
            !p.camera.exposure_compensation_ev && !p.film_render.halation.active &&
            !p.film_render.grain.active && !p.print_render.glare.active &&
            !p.print_render.print_grain.amount && !p.enlarger.lens_blur &&
            p.enlarger.print_exposure == 1 && !p.enlarger.m_filter_shift &&
            !p.enlarger.y_filter_shift && p.enlarger.illuminant == "TH-KG3" &&
            !p.print_render.edr_enabled && !p.io.scan_film &&
            p.io.input_color_space == "ProPhoto RGB" && !p.io.input_cctf_decoding &&
            p.io.output_color_space == "ProPhoto RGB", "recipe");
    s->pipeline = std::make_unique<Pipeline>(engine->gpu, &engine->colour, &engine->blob,
                                             &engine->setup_cache);
    require(s->pipeline->build(p, e) && !s->pipeline->minilab_active(), e);
    view::Request q;
    q.process_version = input.process_version;
    q.no_film = arm[0] == 'N';
    q.adjustments.set("enabled", Json(true));
    q.adjustments.set("shadows", Json(arm[1] == '0' ? 0. : 20.));
    q.rgba16 = q.export_intent = true;
    view::Result r;
    require(view::render(s.get(), q, r, e), e);
    require(!r.print_cached && r.width == w && r.height == h && r.pixels.size() == n*8 &&
            !engine->gpu->device_lost(), "delivery");
    write_plane("rgba", r.pixels);
    Json result = Json::object();
    result.set("nodes", watch ? observer->nodes : Json::array());
    result.set("device", Json(engine->gpu->device_name()));
    result.set("api", Json(std::string(engine->gpu->vulkan_api_version())));
    result.set("film", Json(p.film.info.stock));
    result.set("paper", Json(p.print.info.stock));
    result.set("m", Json(p.enlarger.m_filter_neutral));
    result.set("y", Json(p.enlarger.y_filter_neutral));
    std::cout << result.dump() << '\n';
}
} // namespace r47

int main(int argc, char** argv) try {
    static_assert(std::endian::native == std::endian::little);
    if (argc != 4) return 2;
    const std::string arm(argv[2]), mode(argv[3]);
    if ((arm != "N0" && arm != "N20" && arm != "P0" && arm != "P20") ||
        (mode != "watch" && mode != "plain")) return 2;
    r47::run(argv[1], arm, mode == "watch");
} catch (const std::exception& ex) {
    std::cerr << ex.what() << '\n';
    return 1;
}
