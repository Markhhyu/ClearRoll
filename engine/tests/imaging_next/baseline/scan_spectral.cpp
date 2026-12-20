// Standalone B1 diagnostic. Only this translation unit needs -fno-access-control.
// Read linear scanner XYZ before any colour adaptation or output transform.
#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
using namespace spk;
using gpu::Gpu;
constexpr char film[] = "kodak_portra_400";
constexpr char paper[] = "kodak_portra_endura";
constexpr size_t bands = 81;
constexpr std::array<float, 7> levels{0.f, .0625f, .25f, .5f, 1.f, 1.75f, 2.5f};
constexpr double tolerance = 1e-5;
std::string error;

void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

Json read_json(const std::string& path) {
    std::ifstream file(path, std::ios::binary);
    require(bool(file), "missing " + path);
    std::string text((std::istreambuf_iterator<char>(file)), {});
    Json result;
    require(Json::parse(text, result, error), error);
    return result;
}

// Use original paper tables and unnormalised source spectra. No pipeline
// constants, standard_illuminant(), prepared GPU weights or shader arithmetic.
Vec reference(const Blob& blob, const Json& data, const std::vector<float>& input,
              const std::string& lamp, bool truncate_normalizer = false) {
    Vec wl, cmf, light, dyes, base, profile_wl;
    size_t rows = 0, cols = 0;
    require(blob.get("spectral/wavelengths", wl, error) &&
            blob.get("colour/cmfs_1931_2deg", cmf, error) &&
            blob.get("colour/sd_illuminant/" + lamp, light, error), error);
    require(json_to_vec(data.at("wavelengths"), profile_wl) &&
            json_to_vec(data.at("base_density"), base) &&
            json_to_mat(data.at("channel_density"), dyes, rows, cols) &&
            wl.size() == bands && wl == profile_wl && base.size() == bands &&
            rows == bands && cols == 3 && cmf.size() == 3 * bands && light.size() == bands,
            "unexpected spectral tables");

    Vec xyz(input.size(), 0.);
    double white_y = 0;
    for (size_t i = 0; i < bands; ++i) {
        require(wl[i] == 380 + 5 * i && std::isfinite(base[i]) &&
                std::isfinite(light[i]) && light[i] > 0, "invalid wavelength, base or light");
        bool complete = true;
        for (size_t c = 0; c < 3; ++c) {
            double dye = dyes[3*i + c];
            require(!std::isinf(dye) && std::isfinite(cmf[3*i + c]), "invalid dye or CMF");
            if (std::isnan(dye)) complete = false;
        }
        // Endura includes a partially missing row at 700 nm. Any missing dye
        // removes that whole row from the numerator, even for zero density.
        require(complete == (405 <= wl[i] && wl[i] <= 695), "Endura coverage changed");
        if (complete || !truncate_normalizer) white_y += light[i] * cmf[3*i + 1];
        if (!complete) continue;
        for (size_t j = 0; j < input.size(); j += 3) {
            double density = base[i];
            for (size_t c = 0; c < 3; ++c) density += double(input[j + c]) * dyes[3*i + c];
            double reflected = light[i] * std::pow(10., -density);
            for (size_t c = 0; c < 3; ++c) xyz[j + c] += reflected * cmf[3*i + c];
        }
    }
    require(std::isfinite(white_y) && white_y > 0, "invalid white normalizer");
    for (double& v : xyz) {
        require(std::isfinite(v), "non-finite reference");
        v = std::max(0., v / white_y) + 1e-10;
    }
    return xyz;
}

std::vector<float> scan(Gpu& gpu, Pipeline& pipe, const std::vector<float>& cmy) {
    Image in, out;
    in.w = levels.size() * levels.size();
    in.h = levels.size();
    in.c = 3;
    require(cmy.size() == in.elements(), "incomplete grid");
    in.buf = gpu.upload(cmy.data(), in.bytes(), error);
    require(bool(in.buf) && pipe.node_scan_spectral(in, out, error), error);
    require(out.buf && out.w == in.w && out.h == in.h && out.c == 3, "invalid XYZ shape");
    std::vector<float> xyz(out.elements());
    require(gpu.flush(error) && gpu.read(out.buf.get(), 0, xyz.data(), out.bytes(), error), error);
    return xyz;
}

struct Difference {
    double peak = 0, sum2 = 0;
    size_t worst = 0;
    Difference(const std::vector<float>& actual, const Vec& expected) {
        require(!actual.empty() && actual.size() == expected.size(), "missing samples");
        for (size_t i = 0; i < actual.size(); ++i) {
            double delta = std::abs(double(actual[i]) - expected[i]);
            require(std::isfinite(delta), "non-finite XYZ error");
            if (delta > peak) { peak = delta; worst = i; }
            sum2 += delta * delta;
        }
    }
};

template<typename T>
Json triple(const std::vector<T>& values, size_t index) {
    Json out = Json::array();
    size_t start = index / 3 * 3;
    for (size_t i = start; i < start + 3; ++i) out.push(Json(double(values.at(i))));
    return out;
}
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 3, "scan_spectral <resources> <expected Vulkan API: 1.0 or 1.2>");
    const std::string resources = argv[1], api = argv[2];
    require(api == "1.0" || api == "1.2", "unsupported API");
    Blob blob;
    Colour colour;
    SetupCache cache;
    require(blob.open(resources + "/spektrafilm_constants.bin", error) &&
            colour.init(blob, error) && cache.set_resources_dir(resources, error), error);
    const auto db = read_json(resources + "/neutral_print_filters.json");
    const auto profile = read_json(resources + "/profiles/" + paper + ".json");
    const auto& data = profile.at("data");
    Params defaults;
    require(init_params(resources, film, paper, db, defaults, error), error);
    require(defaults.io.scan_illuminant.empty(), "unexpected default scan override");
    std::vector<float> input;
    for (float c : levels) for (float m : levels) for (float y : levels)
        input.insert(input.end(), {c, m, y});

    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", error));
    require(bool(gpu), error);
    require(gpu->vulkan_api_version() && api == gpu->vulkan_api_version(), "unexpected Vulkan API");
    Json report = Json::object(), cases = Json::array();
    report.set("api", Json(api));
    report.set("gpu", Json(gpu->device_name()));
    report.set("film", Json(std::string(film)));
    report.set("paper", Json(std::string(paper)));
    report.set("patches_per_light", Json(double(input.size() / 3)));
    report.set("linear_xyz_absolute_limit", Json(tolerance));
    bool passed = true;
    for (bool override_light : {false, true}) {
        const std::string lamp = override_light ? "D65" : "D50";
        const std::string other = override_light ? "D50" : "D65";
        Params params = defaults;
        if (override_light) params.io.scan_illuminant = lamp;
        params.settings.working_precision = "float32";
        require(digest(params, db, error), error);
        Pipeline pipe(gpu.get(), &colour, &blob, &cache);
        require(pipe.build(params, error), error);
        const auto& p = pipe.params();
        require(!p.io.scan_film && !p.io.digital_intermediate &&
                p.film.info.stock == film && p.print.info.stock == paper &&
                p.print.info.viewing_illuminant == "D50" && p.io.viewing_illuminant.empty() &&
                p.io.scan_illuminant == (override_light ? "D65" : "") &&
                p.settings.working_precision == "float32", "unexpected scan settings");
        gpu->begin_frame();
        const auto actual = scan(*gpu, pipe, input);
        gpu->end_frame();

        const auto expected = reference(blob, data, input, lamp);
        const Difference good(actual, expected);
        const Difference wrong_light(actual, reference(blob, data, input, other));
        const Difference wrong_norm(actual, reference(blob, data, input, lamp, true));
        const bool ok = good.peak <= tolerance && wrong_light.peak > 100 * tolerance &&
                        wrong_norm.peak > 10 * tolerance;
        Json row = Json::object();
        row.set("scan_override", Json(p.io.scan_illuminant));
        row.set("expected_light", Json(lamp));
        row.set("max_abs", Json(good.peak));
        row.set("rmse", Json(std::sqrt(good.sum2 / input.size())));
        row.set("worst_channel", Json(std::string(1, "XYZ"[good.worst % 3])));
        row.set("worst_cmy", triple(input, good.worst));
        row.set("worst_reference_xyz", triple(expected, good.worst));
        row.set("worst_gpu_xyz", triple(actual, good.worst));
        row.set("paper_white_gpu_xyz", triple(actual, 0));
        row.set("wrong_light_max_abs", Json(wrong_light.peak));
        row.set("truncated_normalizer_max_abs", Json(wrong_norm.peak));
        row.set("passed", Json(ok));
        cases.push(std::move(row));
        passed &= ok;
    }
    report.set("cases", std::move(cases));
    report.set("passed", Json(passed));
    std::cout << report.dump() << '\n';
    return passed ? 0 : 1;
} catch (const std::exception& ex) {
    std::cerr << "scan_spectral failed: " << ex.what() << '\n';
    return 1;
}
