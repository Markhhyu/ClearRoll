// WP-3J offline feasibility check. Read-only captures or pre-sampled patches.
#include <algorithm>
#include <filesystem>
#include <iostream>
#include <memory>

#include "compare.hpp"
#include "digital_intermediate.hpp"

using namespace negative;

namespace {
double peak(const Batch& a, const Batch& b) {
    require(!a.empty() && a.size() == b.size(), "bad patch count");
    double result = 0;
    for (size_t i = 0; i < a.size(); ++i) {
        for (int c = 0; c < 3; ++c) {
            const double delta = std::abs(a[i][c] - b[i][c]);
            require(std::isfinite(delta), "non-finite difference");
            result = std::max(result, delta);
        }
    }
    return result;
}

Json fixture(const Printer& p, const Colour& colour, const SpectralConstants& sensor,
             const Batch& raw, const Batch& xyz, bool chart = false) {
    Json input = Json::object(), response = Json::array(), patches = Json::array();
    for (size_t w = 0; w < kNumWavelengths; ++w) {
        const auto* v = &sensor.illum_x_sens[3*w];
        response.push(array({v[0], v[1], v[2]}));
    }
    const Triple base{0.8, 0.7, 0.6};
    auto add = [&](size_t i, bool skin) {
        Triple sample;
        for (int c = 0; c < 3; ++c) sample[c] = base[c] * raw[i][c] / raw[0][c];
        Json patch = Json::object();
        patch.set("kind", Json(std::string(skin ? "skin" : "gray")));
        if (chart) patch.set("ev", Json(double((i - 1) / 8) - 2));
        patch.set("raw", array(sample));
        patch.set("scan_srgb", array(srgb(colour, p, xyz[i])));
        patches.push(std::move(patch));
    };
    if (chart) {
        for (size_t i = 1; i < raw.size(); ++i) add(i, (i - 1) % 8 < 2);
    } else {
        // The three arbitrary cube samples only test metric routing.
        for (int i : {31, 62, 67}) add(i, i == 67);
    }
    input.set("source", Json(std::string("synthetic")));
    input.set("film", Json(p.params.film.info.stock));
    input.set("base", array(base));
    input.set("response", std::move(response));
    input.set("patches", std::move(patches));
    return input;
}

void verify_color_difference() {
    // Reference values from parity_metal_vulkan.py, feeding floating sRGB
    // scaled by 65535 to srgb_u16_to_lab without integer rounding.
    struct Pair { Triple a, b; double expected; };
    constexpr Pair pairs[] = {
        {{0, 0, 0}, {0, 0, 0}, 0},
        {{0, 0, 0}, {1, 1, 1}, 100.000003866669},
        {{1, 0, 0}, {0, 1, 0}, 86.608237453537},
        {{0, 0, 1}, {.3, .05, .7}, 8.785280620443},
        {{1, .2, .3}, {1, .15, .24}, 3.056210368216},
        {{.04, .03, .01}, {.02, .05, .03}, 3.932900970049},
        {{.8, .8, .8}, {.9, .9, .9}, 5.872657467970},
        {{.45, .32, .27}, {.47, .32, .27}, 1.787377879566},
        {{.123456, .23456, .34567}, {.123457, .23456, .34567}, .000065726879}
    };
    for (const auto& [a, b, expected] : pairs)
        require(std::abs(delta_e00(a, b) - expected) < 1e-9 &&
                std::abs(delta_e00(b, a) - expected) < 1e-9, "CIEDE2000 reference mismatch");
    DeltaEGroup identical;
    identical.add(0, 3);
    identical.add(0, 5);
    require(identical.report().at("worst_patch").as_double() == 3,
            "tied differences must identify the first matching patch");
}

void expect_rejection(gpu::Gpu& gpu, const Printer& p, const Colour& colour,
                      const Json& bad, const std::string& expected) {
    try {
        compare(gpu, p, colour, bad);
    } catch (const std::runtime_error& e) {
        if (e.what() == expected) return;
        throw;
    }
    throw std::runtime_error("accepted invalid input: " + expected);
}

void verify_pairs(gpu::Gpu& gpu, const Printer& p, const Colour& colour, Json input) {
    auto check = [&](double gray, double skin) {
        const auto report = compare(gpu, p, colour, input);
        require(std::abs(report.at("gray_axis_peak_255").as_double(-1) - gray) < .01 &&
                std::abs(report.at("skin_channel_peak_255").as_double(-1) - skin) < .01,
                "paired comparison drift");
    };
    check(0, 0);
    auto patches = input.at("patches");
    for (auto& patch : patches.items()) {
        auto ref = triple(patch.at("scan_srgb"), false);
        ref[0] += (ref[0] < .5 ? 1 : -1) *
                  (patch.at("kind").as_string() == "gray" ? 7 : 13) / 255.;
        patch.set("scan_srgb", array(ref));
    }
    input.set("patches", patches);
    check(7, 13);

    auto reject = [&](const Json& bad, const std::string& expected) {
        expect_rejection(gpu, p, colour, bad, expected);
    };
    Json bad = input;
    bad.set("base", array({.8, 0, .6}));
    reject(bad, "black or clipped capture");
    bad.set("base", array({.8, 1, .6}));
    reject(bad, "black or clipped capture");
    bad = input;
    auto invalid = patches;
    invalid.items()[0].set("raw", array({.2, .3, 1}));
    bad.set("patches", invalid);
    reject(bad, "black or clipped capture");
    invalid.items()[0].set("raw", array({1e-12, 1e-12, 1e-12}));
    bad.set("patches", invalid);
    reject(bad, "capture outside fitted dye range or no convergence");
    bad = input;
    Json mono = Json::array();
    for (size_t i = 0; i < kNumWavelengths; ++i) mono.push(array({1, 1, 1}));
    bad.set("response", mono);
    reject(bad, "degenerate sensor response");
    mono.items().pop_back();
    bad.set("response", mono);
    reject(bad, "expected 81x3 sensor response");
    patches.items().pop_back();
    bad = input;
    bad.set("patches", patches);
    reject(bad, "both gray and skin patches are required");
}

SpectralConstants observer(const Profile& film, const Vec& light, const Colour& colour) {
    // Baked CMF interpolation leaves zeros as small as -1.2e-21. Only the
    // synthetic sensor gets this roundoff correction, never an external table.
    auto cmfs = colour.cmfs_1931_2deg();
    for (double& v : cmfs) {
        require(v >= -1e-15, "unexpected negative CMF");
        v = std::max(0., v);
    }
    SpectralConstants sensor;
    prepare_spectral_constants(film.data.channel_density, film.data.base_density,
                               light, cmfs, 1, sensor);
    return sensor;
}

Batch chart_dyes(const Printer& p, const Colour& colour, const Blob& blob) {
    // ColorChecker Classic sRGB codes from CHECKER in ../parity_metal_vulkan.py.
    // Two skin patches followed by six neutrals. Scale light, not encoded RGB.
    constexpr Triple codes[] = {
        {115, 82, 68}, {194, 150, 130}, {243, 243, 242}, {200, 200, 200},
        {160, 160, 160}, {122, 122, 121}, {85, 85, 85}, {52, 52, 52}
    };
    Vec rgb;
    for (int ev = -2; ev <= 2; ++ev)
        for (const auto& patch : codes)
            for (double code : patch)
                rgb.push_back(colour.cctf_decode(code / 255., "sRGB") * std::exp2(ev));

    std::string err;
    const auto& film = p.params.film;
    Mat3 matrix;
    require(tc_b_matrix(colour, blob, "sRGB", film.info.reference_illuminant, matrix, err), err);
    Vec cmy(rgb.size());
    film_host_develop(p.params, p.lut, p.side, matrix, rgb.data(), rgb.size()/3, cmy.data());
    Batch truth{{0, 0, 0}}; // Unexposed border, separate from the darkest patch.
    for (size_t i = 0; i < cmy.size(); i += 3)
        truth.push_back({cmy[i], cmy[i+1], cmy[i+2]});
    return truth;
}

Json exposure_chart(gpu::Gpu& gpu, const Printer& p, const Colour& colour, const Blob& blob) {
    const auto truth = chart_dyes(p, colour, blob);
    std::string err;
    Vec light;
    require(standard_illuminant(colour, blob, "D65", light, err), err);
    const auto sensor = observer(p.params.film, light, colour);
    const auto raw = expose(gpu, sensor, truth);
    return fixture(p, colour, sensor, raw, print_xyz(gpu, p, truth), true);
}

void verify_spectral_drift(gpu::Gpu& gpu, const Printer& p, const Colour& colour, const Blob& blob,
                           const Vec& bright_light, const SpectralConstants& bright_sensor) {
    const auto& film = p.params.film;
    const auto truth = chart_dyes(p, colour, blob);
    const auto reference = print_xyz(gpu, p, truth);
    Vec dim_light;
    std::string err;
    require(standard_illuminant(colour, blob, "D50", dim_light, err), err);
    Vec residual = bright_light, close = bright_light;
    for (size_t w = 0; w < kNumWavelengths; ++w) {
        close[w] -= .875 * dim_light[w];
        dim_light[w] *= .5;
        residual[w] -= dim_light[w];
        require(residual[w] >= 0, "negative difference spectrum");
    }

    // Subtract two independent exposures before normalising by the border.
    const auto bright = expose(gpu, bright_sensor, truth);
    const auto dim = expose(gpu, observer(film, dim_light, colour), truth);
    Batch difference(truth.size()), control(truth.size());
    for (int c = 0; c < 3; ++c) {
        // Gain-only dimming gives exactly the same three dim border readings.
        const double gain = dim.front()[c] / bright.front()[c];
        require(gain > 0 && gain < 1, "invalid dim border");
        for (size_t i = 0; i < truth.size(); ++i) {
            difference[i][c] = bright[i][c] - dim[i][c];
            control[i][c] = bright[i][c] * (1 - gain);
            require(difference[i][c] > 0, "non-positive difference signal");
        }
    }

    auto print_error = [&](const SpectralConstants& sensor, const Batch& raw) {
        const auto report = compare(gpu, p, colour, fixture(p, colour, sensor, raw, reference, true));
        double worst = 0;
        for (auto key : {"gray_axis_peak_255", "gray_level_peak_255", "skin_channel_peak_255"}) {
            const double error = report.at(key).as_double(-1);
            require(std::isfinite(error) && error >= 0, "invalid print error");
            worst = std::max(worst, error);
        }
        return worst;
    };
    const double gain_only = print_error(bright_sensor, control);
    const double ignored = print_error(bright_sensor, difference);
    const double calibrated = print_error(observer(film, residual, colour), difference);
    std::cout << "  spectral_drift gain_only_255=" << gain_only << " ignored_255=" << ignored
              << " calibrated_255=" << calibrated << '\n';
    require(gain_only < .01 && ignored > 1 && calibrated < .01, "spectral drift regression");

    // At 87.5% D50 some bands exceed D65. Keep valid patches to isolate
    // the signed response table, which the non-negative model must reject.
    const auto invalid = observer(film, close, colour);
    expect_rejection(gpu, p, colour, fixture(p, colour, invalid, difference, reference, true),
                     "invalid response");
}

void stress(gpu::Gpu& gpu, const Printer& p, const Colour& colour, const Blob& blob,
            const SpectralConstants& sensor, const Batch& raw, const Batch& reference) {
    const auto& film = p.params.film;
    Vec light;
    std::string err;
    require(standard_illuminant(colour, blob, "D50", light, err), err);
    const auto wrong = observer(film, light, colour);
    Batch expected, quantised, mismatch;
    const Triple clear{13000, 11000, 9000};
    for (size_t i = 0; i < raw.size(); ++i) {
        // Interior of the 5x5x5 cube: no zero-dye boundary to clip a noisy sample.
        if (i/25 == 0 || i/5%5 == 0 || i%5 == 0) continue;
        Triple sample;
        for (int c = 0; c < 3; ++c)
            sample[c] = std::round(clear[c] * raw[i][c] / raw.front()[c]);
        expected.push_back(reference[i]);
        quantised.push_back(invert(sensor, film, sample, clear));
        mismatch.push_back(invert(wrong, film, raw[i], raw.front()));
    }
    const double quant = peak(expected, print_xyz(gpu, p, quantised));
    const double bias = peak(expected, print_xyz(gpu, p, mismatch));
    std::cout << "  interior=" << expected.size() << " quantised_xyz=" << quant
              << " wrong_light_xyz=" << bias << '\n';
    require(expected.size() == 64 && quant > 0 && quant < .002 && bias > 10 * quant, "stress test did not engage");
}

void synthetic(gpu::Gpu& gpu, const Printer& p, const Colour& colour, const Blob& blob, bool example) {
    // D65 + standard observer is an explicit surrogate, not a camera calibration.
    std::string err;
    Vec light;
    require(standard_illuminant(colour, blob, "D65", light, err), err);
    const auto& film = p.params.film;
    const auto sensor = observer(film, light, colour);
    Batch truth;
    for (int i = 0; i < 125; ++i)
        truth.push_back({film.density_max[0] * (i/25) / 5,
                         film.density_max[1] * (i/5%5) / 5,
                         film.density_max[2] * (i%5) / 5});
    // Generate the simulated capture independently with the GPU, including
    // the unexposed strip at index zero. Channel gains cancel in the ratio.
    const auto raw = expose(gpu, sensor, truth);
    Batch recovered, baseline;
    for (const auto& patch : raw) {
        recovered.push_back(invert(sensor, film, patch, raw.front()));
        Triple naive;
        for (int c = 0; c < 3; ++c) naive[c] = -std::log10(patch[c] / raw.front()[c]);
        baseline.push_back(naive);
    }
    const auto reference = print_xyz(gpu, p, truth);
    const auto pairs = fixture(p, colour, sensor, raw, reference);
    if (example) {
        std::cout << pairs.dump() << '\n';
        return;
    }
    const double naive_xyz = peak(reference, print_xyz(gpu, p, baseline));
    const double dye = peak(truth, recovered);
    const double xyz = peak(reference, print_xyz(gpu, p, recovered));
    std::cout << film.info.stock << " patches=" << truth.size()
              << " naive_xyz=" << naive_xyz << " max_cmy=" << dye << " max_print_xyz=" << xyz << '\n';
    require(reference.back()[1] > reference.front()[1] + 0.1, "flat or reversed print");
    require(naive_xyz > 1e-2 && dye < 1e-4 && xyz < 1e-4, "round trip failed");
    verify_pairs(gpu, p, colour, pairs);
    stress(gpu, p, colour, blob, sensor, raw, reference);
    verify_spectral_drift(gpu, p, colour, blob, light, sensor);
}
} // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t** args) try {
    // file_path consumes UTF-8. The Windows narrow argv may use a legacy code page.
    std::vector<std::string> argv;
    for (int i = 0; i < argc; ++i) {
        const auto s = std::filesystem::path(args[i]).u8string();
        argv.emplace_back(s.begin(), s.end());
    }
#else
int main(int argc, char** argv) try {
#endif
    const bool images = argc >= 6 && std::string(argv[2]) == "--images";
    ImageReferences refs;
    if (images) {
        for (int i = 6; i < argc; i += 2) {
            const std::string option = argv[i];
            auto assign = [&](std::string& path) {
                require(path.empty(), "duplicate " + option);
                require(i+1 < argc && !std::string(argv[i+1]).empty(), "expected RAW path for " + option);
                path = argv[i+1];
            };
            if (option == "--flat-field") assign(refs.flat);
            else if (option == "--dark-frame") assign(refs.dark);
            else if (option == "--flat-dark-frame") assign(refs.flat_dark);
            else throw std::runtime_error("unknown image option " + option);
        }
        require(refs.flat_dark.empty() || !refs.flat.empty(), "--flat-dark-frame requires --flat-field");
    }
    const bool chart = argc == 4 && std::string(argv[2]) == "--chart";
    require(images || chart || argc == 3,
            "usage: negative_probe resources (--synthetic | --example | --chart film | pairs.json | --images regions.json capture.raw scan.png "
            "[--dark-frame dark.raw] [--flat-field light.raw [--flat-dark-frame light-dark.raw]])");
    const std::string res = argv[1];
    std::string err;
    Blob blob;
    Colour colour;
    require(blob.open(res + "/spektrafilm_constants.bin", err), err);
    require(colour.init(blob, err), err);
    std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(res + "/vulkan", err));
    require(bool(gpu), err);
    std::cerr << gpu->device_name() << " Vulkan " << gpu->vulkan_api_version() << '\n';
    const std::string mode = argv[2];
    const std::array<std::string, 3> stocks{"kodak_portra_400", "kodak_gold_200", "fujifilm_c200"};
    const std::string paper = "kodak_portra_endura";
    if (mode == "--synthetic") verify_color_difference();
    if (mode == "--synthetic" || mode == "--example") {
        for (const auto& stock : stocks) {
            Printer p(res, colour, blob, stock, paper);
            synthetic(*gpu, p, colour, blob, mode == "--example");
            if (mode == "--example") break;
        }
    } else {
        auto input = chart ? Json::object() : read_json(images ? argv[3] : mode);
        if (chart) input.set("film", Json(std::string(argv[3])));
        if (images) {
#ifdef NEGATIVE_IMAGE_PAIRS
            input = sample_images(std::move(input), argv[4], argv[5], refs);
#else
            throw std::runtime_error("configure with SPEKTRALAB_BUILD_NATIVE_RAW=ON");
#endif
        }
        const auto& stock = input.at("film").as_string();
        require(std::find(stocks.begin(), stocks.end(), stock) != stocks.end(), "unsupported film");
        Printer p(res, colour, blob, stock, paper);
        const auto result = chart ? exposure_chart(*gpu, p, colour, blob)
                                  : compare(*gpu, p, colour, input, images);
        std::cout << result.dump() << '\n';
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << "negative_probe: " << e.what() << '\n';
    return 1;
}
