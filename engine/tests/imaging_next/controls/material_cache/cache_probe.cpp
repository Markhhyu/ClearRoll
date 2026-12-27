// Synthetic two-root material test of the actual CPU SetupCache. No GPU or persistent engine.
// Run one preregistered sequence from an empty output directory, retaining failures.
#include "blob.hpp"
#include "colour.hpp"
#include "digital_intermediate.hpp"
#include "fuji_fourth_layer.hpp"
#include "hanatos.hpp"
#include "params.hpp"
#include "setup_cache.hpp"

#include <bit>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace spk;
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
static_assert(std::endian::native == std::endian::little);
constexpr size_t side0 = 192;
constexpr size_t samples = 125;

void need(bool ok, const std::string& where) {
    if (!ok) throw std::runtime_error(where);
}

std::string stock(char id) {
    if (id == 'A' || id == 'B') return "cache_trial";
    return std::string("cache_trial_") + char(id - 'A' + 'a');
}

std::string light(char id) {
    return (id == 'B' || id == 'C') ? "D65" : "D55";
}

std::string read(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    need(bool(f), "read");
    std::string bytes((std::istreambuf_iterator<char>(f)), {});
    need(!f.bad() && !bytes.empty(), "contents");
    return bytes;
}

void record(const std::string& path, const void* src, size_t bytes) {
    std::FILE* f = std::fopen(path.c_str(), "wbx");
    need(f != nullptr, "exclusive output");
    const bool ok = std::fwrite(src, 1, bytes, f) == bytes;
    need(std::fclose(f) == 0 && ok, "write");
}

void roots(const std::string& resource, const std::string& folder) {
    std::string error;
    Profile absent;
    need(!load_profile(resource, stock('A'), absent, error) && !error.empty(), "unlisted");
    for (char id : std::string("AB")) {
        const std::vector<std::string> search = {folder + "/" + id, folder + "/" + (id == 'A' ? "B" : "A")};
        Profile resolved;
        error.clear();
        need(load_profile(resource, stock(id), resolved, error, &search) &&
             resolved.info.stock == stock(id) && resolved.info.reference_illuminant == light(id), "root order");
        Profile bundled;
        error.clear();
        need(load_profile(resource, "kodak_vision3_50d", bundled, error, &search) &&
             bundled.info.stock == "kodak_vision3_50d" &&
             bundled.info.reference_illuminant == "D55", "bundled priority");
    }
}

Vec chart() {
    Vec result;
    const double levels[] = {.01, .04, .18, .5, .9};
    for (double r : levels)
        for (double g : levels)
            for (double b : levels) result.insert(result.end(), {r, g, b});
    return result;
}

void append(Vec& dst, const Vec& values, size_t n) {
    need(values.size() == n, "shape");
    for (double x : values) need(std::isfinite(x), "finite");
    dst.insert(dst.end(), values.begin(), values.end());
}

void sequence(const std::string& res, const std::string& folder, const std::string& flags,
              const std::string& ids) {
    need(flags.size() == 2 && flags.find_first_not_of("01") == std::string::npos, "modes");
    need(ids == "A" || ids == "B" || ids == "AABA" || ids == "BBAB" || ids == "ACA" ||
         (ids == "ACDEFB" && flags == "11"), "sequence");
    roots(res, folder);
    std::string error;
    Blob blob;
    Colour colour;
    Json filters;
    SetupCache cache;
    need(blob.open(res + "/spektrafilm_constants.bin", error), "blob");
    need(colour.init(blob, error), "colour");
    need(Json::parse(read(res + "/neutral_print_filters.json"), filters, error), "filters");
    need(cache.set_resources_dir(res, error), "catalog");

    const Vec pixels = chart();
    std::shared_ptr<const Vec> prior;
    for (size_t step = 0; step < ids.size(); ++step) {
        const char id = ids[step];
        Params p;
        std::vector<std::string> search{folder + "/" + id};
        need(init_params(res, stock(id), "kodak_2383", filters, p, error, &search), "init");
        const Profile& film = p.film;
        const ProfileInfo& info = film.info;
        need(info.stock == stock(id) && p.film_stock == info.stock && p.print_stock == "kodak_2383" &&
             info.reference_illuminant == light(id) && info.base_stock.empty() &&
             !info.is_bw() && !info.is_positive() && film.data.adaptation_window_params.size() == 4, "profile");
        need(p.camera.filter.empty() && p.camera.filter_ir[0] == 0 && p.camera.filter_uv[0] == 0, "lens");
        p.camera.ssf_profile = "off";
        const std::string f4 = p.film_render.fuji_fourth_layer;
        need(fuji_fourth_layer_for_stock(info.stock, f4, info.is_bw()).strength == 0, "fourth layer");
        SettingsParams& settings = p.settings;
        GamutCompressSpec& gamut = p.io.input_gamut_compress;
        need(!settings.apply_hanatos2025_adaptation_surface && settings.spectral_gaussian_blur == 0 &&
             settings.apply_hanatos2025_adaptation_window && settings.rgb_to_raw_method == "hanatos2025" &&
             gamut.active && gamut.algorithm == "xy" && gamut.knee[0] == 0 && gamut.knee[1] == 1 &&
             gamut.knee[2] == 6 && p.io.input_color_space == "ProPhoto RGB" &&
             !p.io.input_cctf_decoding, "defaults");
        settings.apply_hanatos2025_adaptation_window = (flags[0] == '1');
        gamut.active = (flags[1] == '1');

        Vec sensitivity, weights, uncached;
        size_t side = 0, other = 0;
        Mat3 matrix;
        need(film_sensitivity(colour, blob, film, p.camera, sensitivity, error), "sensitivity");
        need(tc_lut_weights(colour, blob, film, settings, sensitivity, weights, error), "weights");
        need(tc_b_matrix(colour, blob, p.io.input_color_space, info.reference_illuminant,
                         matrix, error), "matrix");
        need(build_tc_lut(colour, blob, film, settings, gamut, sensitivity, uncached, side, error, f4) &&
             side == side0 && uncached.size() == side0 * side0 * 3, "uncached");
        std::shared_ptr<const Vec> actual;
        need(cache.tc_lut(colour, blob, film, settings, gamut, sensitivity, actual, other, error, f4) &&
             other == side && actual && actual->size() == uncached.size(), "cached");
        const auto stats = cache.stats();
        need(stats.cam16_entries == 0 && stats.hits + stats.misses == step + 1, "stats");

        Vec buf, row;
        append(buf, sensitivity, 243);
        append(buf, weights, 243);
        for (const auto& r : matrix.m)
            row.insert(row.end(), std::begin(r), std::end(r));
        append(buf, row, 9);
        append(buf, uncached, 110592);
        append(buf, *actual, 110592);
        append(buf, pixels, samples * 3);
        auto develop = [&](const Vec& lut) {
            Vec cmy(samples * 3);
            film_host_develop(p, lut, side, matrix, pixels.data(), samples, cmy.data());
            append(buf, cmy, samples * 3);
        };
        develop(uncached);
        develop(*actual);
        develop(prior ? *prior : uncached);
        prior = actual;

        Json info_row = Json::object();
        info_row.set("id", Json(std::string(1, id)));
        info_row.set("stock", Json(info.stock));
        info_row.set("light", Json(info.reference_illuminant));
        info_row.set("window", Json(settings.apply_hanatos2025_adaptation_window));
        info_row.set("compress", Json(gamut.active));
        info_row.set("hits", Json(double(stats.hits)));
        info_row.set("misses", Json(double(stats.misses)));
        info_row.set("entries", Json(double(stats.lut_entries)));
        const std::string name = std::to_string(step);
        const std::string text = info_row.dump() + "\n";
        record(name + ".bin", buf.data(), buf.size() * sizeof(double));
        record(name + ".json", text.data(), text.size());
    }
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 5) return 2;
    try {
        sequence(argv[1], argv[2], argv[3], argv[4]);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "cache probe: " << error.what() << '\n';
        return 1;
    }
}
