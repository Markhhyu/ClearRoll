// New resource roots only. This executable has no GPU implementation or decoder.
#include "setup_cache.hpp"
#include "camera_ssf.hpp"
#include "digital_intermediate.hpp"
#include "printing.hpp"
#include "spectral.hpp"
#include <algorithm>
#include <bit>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
using namespace spk;
using std::string;
namespace fs = std::filesystem;
#include "film.inc"

void require(bool ok, const string& msg) {
    if (!ok) throw std::runtime_error(msg);
}
string read(const string& name) {
    std::ifstream file(name, std::ios::binary);
    require(file.good(), "read " + name);
    return string(std::istreambuf_iterator<char>(file), {});
}
Json numbers(const Vec& values) {
    Json out = Json::array();
    for (double value : values) {
        require(std::isfinite(value), "non-finite receipt");
        out.push(Json(value));
    }
    return out;
}
Json mat(const Mat3& m) {
    double row[9];
    row_major(m, row);
    return numbers(Vec(row, row + 9));
}
Json bad_counts(const Vec& v) {
    Vec bad(3);
    for (size_t i = 0; i < v.size(); ++i) bad[i % 3] += !std::isfinite(v[i]);
    return numbers(bad);
}
void store(const string& name, const Vec& values) {
    require(!fs::exists(name), "existing output");
    std::ofstream f(name, std::ios::binary);
    f.write(reinterpret_cast<const char*>(values.data()), std::streamsize(sizeof(double)*values.size()));
    f.close();
    require(f.good(), "write " + name);
}

struct Trace {
    struct { size_t tc_lut_side = 0; } baked_;
    Mat3 base, adaptation = Mat3::identity(), tc_b_host_;
    Vec out_row, film_sensitivity_, film_sensitivity_edge_, tc_lut_host_;
    int calls = 0, products = 0;
    string selected;
    bool setup(Params& params_, Colour* colour_, Blob* blob_, SetupCache* cache_, string& error) {
        const auto& film = params_.film;
#include "setup.inc"
        return true;
    }
};

Json sample(const string& root, const string& mode, const Json& db, Colour& colour,
            Blob& blob, SetupCache& cache, const Vec& pixels) {
    Json result = Json::object();
    result.set("root", Json(root));
    result.set("mode", Json(mode));
    string err;
    Params p;
    if (!init_params(root, "kodak_vision3_50d", "kodak_2393", db, p, err)) {
        result.set("rejected", Json(err));
        return result;
    }
    Json delta = Json::object();
    delta.set("camera_ssf_profile", Json(mode));
    delta.set("auto_exposure", Json(false));
    delta.set("exposure_compensation_ev", Json(0.0));
    string key;
    require(validate_delta(delta, err, key), err);
    apply_delta(p, delta);
    require(digest(p, db, err), err);
    const auto wire = read_params(p);
    require(wire.at("camera_ssf_profile").as_string() == mode && !p.camera.auto_exposure &&
            p.camera.filter.empty() && p.camera.filter_uv[0] == 0 && p.camera.filter_ir[0] == 0 &&
            p.io.input_color_space == "ProPhoto RGB" && p.film.info.reference_illuminant == "D55" &&
            p.film.info.stock == "kodak_vision3_50d" && p.print.info.stock == "kodak_2393" &&
            !p.film.info.is_bw() && p.film.data.log_sensitivity.size() == 243, "unexpected recipe");
    const string dir = root + "/" + mode + "/";
    require(fs::create_directory(dir), "output exists");
    result.set("wire", wire);
    result.set("window", Json(p.settings.apply_hanatos2025_adaptation_window));
    result.set("grid", numbers(p.film.data.wavelengths));
    store(dir+"log.f64", p.film.data.log_sensitivity);
    Trace t;
    const auto before = cache.stats();
    require(t.setup(p, &colour, &blob, &cache, err), err);
    const auto after = cache.stats();
    result.set("hit", Json(double(after.hits - before.hits)));
    result.set("miss", Json(double(after.misses - before.misses)));
    result.set("selected", Json(t.selected));
    result.set("calls", Json(double(t.calls)));
    result.set("products", Json(double(t.products)));
    result.set("base", mat(t.base));
    result.set("adapt", mat(t.adaptation));
    result.set("effective", numbers(t.out_row));
    require(mat(t.tc_b_host_).dump() == numbers(t.out_row).dump(), "matrix orientation");
    store(dir+"sensitivity.f64", t.film_sensitivity_);
    Vec weights;
    require(tc_lut_weights(colour, blob, p.film, p.settings, t.film_sensitivity_, weights, err), err);
    store(dir+"weights.f64", weights);
    result.set("invalid_weights", bad_counts(weights));
    const auto side = t.baked_.tc_lut_side;
    result.set("side", Json(double(side)));
    require(side >= 2 && t.tc_lut_host_.size() == side*side*3, "LUT shape");
    result.set("invalid_lut", bad_counts(t.tc_lut_host_));
    store(dir+"lut.f64", t.tc_lut_host_);
    // Only observe invalid setup products. Never send them to the pixel evaluator.
    for (const auto& v : {&weights, &t.tc_lut_host_})
        for (double x : *v) if (!std::isfinite(x)) return result;

    Vec raw(pixels.size()), cmy(raw.size()), control(raw.size());
    const FilmHost observer(p, t.tc_lut_host_, side, t.tc_b_host_);
    for (size_t i = 0; i < pixels.size(); i += 3) {
        observer.raw(&pixels[i], &raw[i]);
        observer.develop(&raw[i], &control[i]);
    }
    store(dir+"raw.f64", raw);
    film_host_develop(p, t.tc_lut_host_, side, t.tc_b_host_, pixels.data(), pixels.size()/3, cmy.data());
    store(dir+"cmy.f64", cmy);
    require(cmy == control, "public API vs observer");
    return result;
}
} // namespace

int main(int argc, char** argv) try {
    static_assert(std::endian::native == std::endian::little);
    require(argc > 1, "expected root names");
    Blob blob;
    Colour colour;
    SetupCache cache;
    Json db;
    string err;
    require(blob.open("spektrafilm_constants.bin", err) && colour.init(blob, err) &&
            Json::parse(read("neutral_print_filters.json"), db, err), err);
    std::vector<float> input(68*3);
    std::ifstream f("linear.f32", std::ios::binary);
    f.read(reinterpret_cast<char*>(input.data()), sizeof(float)*input.size());
    require(f.good() && f.peek() == EOF, "linear input");
    const Vec rgb(input.begin(), input.end());
    for (int i = 1; i < argc; ++i) {
        const string root(argv[i]);
        require(!root.empty() && root.find_first_not_of("abcdefghijklmnopqrstuvwxyz") == string::npos &&
                fs::is_directory(root) && !fs::is_symlink(root), "invalid case");
        for (const string mode : {"off", "sony_a7m4"})
            std::cout << sample(root, mode, db, colour, blob, cache, rgb).dump() << std::endl;
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << std::endl;
    return 1;
}
