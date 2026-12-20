// B1 test only. Link to the same native libraries as the Vulkan CTest targets.
// Walk the public stage tables, preserving both live planes through couplers.
// Reject the capture unless this replay reproduces the normal whole-frame path.
#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"

#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
using namespace spk;
using gpu::Gpu;
using gpu::Arg;
constexpr uint32_t w = 64, h = 48;
std::string error;

void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

Json read_json(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    require(bool(f), "missing " + path);
    std::string text((std::istreambuf_iterator<char>(f)), {});
    Json result;
    require(Json::parse(text, result, error), error);
    return result;
}

void save(const std::string& name, const void* data, size_t bytes) {
    std::ofstream f(name, std::ios::binary);
    f.write(static_cast<const char*>(data), bytes);
    f.close();
    require(bool(f), "cannot write " + name);
}

// Reuse the setup cache built by this pipeline. The two grey measurements
// deliberately use different RGB matrices (scene input and sRGB print probe).
void grey(const Params& p, Colour& colour, Blob& blob, SetupCache& cache) {
    require(p.camera.ssf_profile == "off", "probe requires unadapted camera input");
    Vec sensitivity;
    require(film_sensitivity(colour, blob, p.film, p.camera, sensitivity, error), error);
    std::shared_ptr<const Vec> lut;
    size_t side = 0;
    const auto hits = cache.stats().hits;
    require(cache.tc_lut(colour, blob, p.film, p.settings, p.io.input_gamut_compress, sensitivity,
                         lut, side, error, p.film_render.fuji_fourth_layer), error);
    require(cache.stats().hits == hits + 1, "exposure LUT did not match the pipeline");
    Mat3 matrix;
    require(tc_b_matrix(colour, blob, p.io.input_color_space,
                        p.film.info.reference_illuminant, matrix, error), error);
    double exposure[3];
    neutral_film_exposure(matrix, *lut, side, 0.184, exposure);
    save("grey_exposure.f64", exposure, sizeof(exposure));
    PrintConstants pc;
    require(std::string(kMidgrayProbeColourSpace) == "sRGB", "changed print probe space");
    require(print_constants(colour, blob, p, *lut, side, pc, error), error);
    save("grey_print_gain.f64", pc.gain, sizeof(pc.gain));
}

std::vector<float> readback(Gpu& gpu, const Image& im) {
    require(im.w == w && im.h == h && im.c == 3 && im.buf, "unexpected image shape");
    std::vector<float> out(im.elements());
    require(gpu.flush(error) && gpu.read(im.buf.get(), 0, out.data(), im.bytes(), error), error);
    return out;
}

void replay(Gpu& gpu, Pipeline& pipe, Image source, const Pipeline::Stage* stages,
            size_t count, const std::vector<float>& expected) {
    Pipeline::Chain current;
    current.cur = std::move(source);
    for (size_t i = 0; i < count; ++i) {
        const auto run = stages[i].run;
        Pipeline::Chain next;
        require((pipe.*run)(std::move(current), next, error), error);
        const auto data = readback(gpu, next.cur);
        save(std::string(stages[i].name) + ".f32", data.data(), next.cur.bytes());
        if (i + 1 == count)
            require(std::memcmp(data.data(), expected.data(), next.cur.bytes()) == 0,
                    "stage replay diverged from native path");
        current = std::move(next);
    }
}

void capture(Gpu& gpu, Pipeline& pipe) {
    std::vector<float> scene(w * h * 3);
    std::ifstream f("scene.f32", std::ios::binary);
    f.read(reinterpret_cast<char*>(scene.data()), scene.size() * sizeof(float));
    require(bool(f) && f.peek() == EOF, "invalid scene");
    Image source;
    source.w = w;
    source.h = h;
    source.c = 3;
    source.buf = gpu.upload(scene.data(), source.bytes(), error);
    require(bool(source.buf), error);
    pipe.set_source_shape(w, h, w, h);

    // run_film and run_print initialise pitch and print constants. The fixed
    // B1 fixture has identity preprocessing and no stochastic or local effects.
    Image negative, rgb;
    require(pipe.run_film(source, negative, nullptr, error), error);
    replay(gpu, pipe, source, Pipeline::kFilmStages, Pipeline::kFilmStageCount, readback(gpu, negative));
    require(pipe.run_print(negative, rgb, nullptr, error), error);
    replay(gpu, pipe, negative, Pipeline::kPrintStages, Pipeline::kPrintStageCount, readback(gpu, rgb));

    // Use the engine's own pack kernel for the cross-check against spk_render.
    const uint32_t meta[3] = {w * h, w, w};
    std::vector<uint16_t> pixels(w * h * 4);
    size_t bytes = pixels.size() * sizeof(uint16_t);
    auto packed = gpu.alloc(bytes, error);
    require(bool(packed) && gpu.dispatch("spk_to_rgba16",
                {Arg::buf(rgb.buf), Arg::inline_bytes(meta, 3), Arg::buf(packed)}, w * h, error) &&
            gpu.flush(error) && gpu.read(packed.get(), 0, pixels.data(), bytes, error), error);
    save("packed.u16", pixels.data(), bytes);
}
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 2, "stages <resources> (run inside a fresh B1 capture directory)");
    const std::string resources = argv[1];
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", error));
    require(bool(gpu), error);
    Blob blob;
    Colour colour;
    SetupCache cache;
    require(blob.open(resources + "/spektrafilm_constants.bin", error) &&
            colour.init(blob, error) && cache.set_resources_dir(resources, error), error);
    const auto db = read_json(resources + "/neutral_print_filters.json");
    const auto delta = read_json("params.json");
    Params params;
    require(init_params(resources, delta.at("film_stock").as_string(),
                        delta.at("print_stock").as_string(), db, params, error), error);
    apply_delta(params, delta);
    params.settings.working_precision = "float32";
    require(digest(params, db, error), error);
    apply_stock_grain_calibration(params);
    apply_stock_grain_structure(params);
    Pipeline pipe(gpu.get(), &colour, &blob, &cache);
    require(pipe.build(params, error), error);
    require(params.settings.rgb_to_raw_method == "hanatos2025", "unexpected model");
    require(pipe.minilab_active() == (std::getenv("SPK_V2_REFERENCE_OPTICAL") == nullptr),
            "unexpected print path");
    grey(params, colour, blob, cache);
    gpu->begin_frame();
    capture(*gpu, pipe);
    gpu->end_frame();
    Json info = Json::object();
    info.set("api", Json(std::string(gpu->vulkan_api_version())));
    info.set("gpu", Json(gpu->device_name()));
    info.set("minilab", Json(pipe.minilab_active()));
    info.set("model", Json(params.settings.rgb_to_raw_method));
    info.set("params", read_params(params));
    std::cout << info.dump() << '\n';
    return 0;
} catch (const std::exception& ex) {
    std::cerr << "stage capture failed: " << ex.what() << '\n';
    return 1;
}
