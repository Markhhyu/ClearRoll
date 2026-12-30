// CPU-only parameter replay. No product code is included from the source checkout.
#include "blob.hpp"
#include "colour.hpp"
#include "fuji_fourth_layer.hpp"
#include "hanatos.hpp"
#include "params.hpp"
#include "setup_cache.hpp"
#include "spectral.hpp"

#include <bit>
#include <cmath>
#include <cstdio>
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
static_assert(std::endian::native == std::endian::little && sizeof(double) == 8 &&
              std::numeric_limits<double>::is_iec559);

void need(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

Json document(const std::string& path) {
    std::ifstream file(path, std::ios::binary);
    std::string data((std::istreambuf_iterator<char>(file)), {});
    Json object;
    std::string error;
    need(!file.bad() && Json::parse(data, object, error) && object.is_object(), "input");
    return object;
}

Json numbers(const Vec& values) {
    Json array = Json::array();
    for (double value : values) array.push(Json(value));
    return array;
}

void record(const std::string& name, const Vec& values, size_t n) {
    need(values.size() == n, "shape");
    for (double v : values) need(std::isfinite(v), "nonfinite");
    auto* file = std::fopen(name.c_str(), "wbx");
    need(file, "exclusive output");
    const bool ok = std::fwrite(values.data(), sizeof(double), n, file) == n;
    need(std::fclose(file) == 0 && ok, "output");
}

// The main histories use the unmodified #418 parameter sequence. The named
// controls use explicit inputs at the boundary of the actual CPU table function.
void controls(Params& p, const std::string& mode) {
    auto& s = p.settings;
    auto& c = p.io.input_gamut_compress;
    auto& f = p.film_render.fuji_fourth_layer;
    need(s.apply_hanatos2025_adaptation_window && !s.apply_hanatos2025_adaptation_surface &&
         c.active && c.algorithm == "xy" && f == "auto", "unexpected defaults");
    if (mode == "normal") return;
    if (mode == "knee1" || mode == "knee2") {
        c.knee[0] = 0.00012345678901234567;
        c.knee[1] = 0.98765432101234567;
        c.knee[2] = mode == "knee1" ? 6.12345678901211 : 6.12345678901219;
        return;
    }
    s.apply_hanatos2025_adaptation_window = mode == "window" || mode == "empty";
    s.apply_hanatos2025_adaptation_surface = mode == "surface" || mode == "inactive" || mode == "shape";
    c.active = mode == "compression" || mode == "shape";
    f = mode == "fourth" ? "on" : (mode == "automatic" ? "auto" : "off");
}

struct Trial {
    const std::string resources = "../../engine";
    Blob blob;
    Colour colour;
    SetupCache cache;
    Json filters = document(resources + "/neutral_print_filters.json");
    Json delta = document("../../delta.json");
    std::vector<std::weak_ptr<const Vec>> objects;

    Trial() {
        std::string error;
        need(blob.open(resources + "/spektrafilm_constants.bin", error) && colour.init(blob, error) &&
             cache.set_resources_dir(resources, error), "setup");
    }

    void step(const Json& spec) {
        Json row = Json::object();
        auto field = [&](const char* key) { return spec.at(key).as_string(); };
        const auto root = field("root"), stock = field("stock"), role = field("role");
        const std::vector<std::string> roots{"../../" + root};
        Json alive = Json::array();
        for (const auto& weak : objects) {
            need(weak.use_count() <= 1, "caller retained the previous table");
            alive.push(Json(!weak.expired()));
        }

        std::string error, param;
        Params p;
        const bool opening = role == "O";
        need(opening || role == "W", "role");
        delta.set("film_stock", Json(stock));
        if (opening) need(validate_delta(delta, error, param), "invalid delta");
        need(init_params(resources, stock, "kodak_2383", filters, p, error, &roots), "init");
        if (opening) {
            p.io.output_color_space = "ProPhoto RGB";
            p.io.output_cctf_encoding = true;
            apply_delta(p, delta);
        }
        p.settings.working_precision = "float32";
        if (opening) {
            need(digest(p, filters, error), "digest");
            p.film.apply_trix_d76(p.film_render.development.trix_d76_minutes);
            apply_stock_grain_calibration(p);
            apply_stock_grain_structure(p);
        }
        controls(p, field("mode"));
        const auto& film = p.film;
        const auto& info = film.info;
        const auto& white = info.reference_illuminant;
        const auto& data = film.data;
        const auto& settings = p.settings;
        const auto& gamut = p.io.input_gamut_compress;
        const auto& fourth = p.film_render.fuji_fourth_layer;
        const auto f4 = fuji_fourth_layer_for_stock(
            info.base_stock.empty() ? info.stock : info.base_stock, fourth, info.is_bw());
        need(stock == p.film_stock && stock == info.stock && p.print_stock == "kodak_2383" &&
             p.camera.camera_model_hint.empty() && white == field("white"), "profile");
        need(data.adaptation_surface_rows != 3 || (data.adaptation_surface_cols == 15 &&
             data.adaptation_surface_params.size() == 45), "unsupported surface");

        Vec sensitivity, light, target;
        std::string light_error, target_error, actual_error;
        const std::string index = std::to_string(objects.size());
        need(film_sensitivity(colour, blob, film, p.camera, sensitivity, error), "sensitivity");
        record(index + ".sensitivity", sensitivity, 243);

        std::shared_ptr<const Vec> actual;
        size_t side = 0;
        const bool hit_ok = cache.tc_lut(colour, blob, film, settings, gamut, sensitivity,
                                         actual, side, actual_error, fourth);
        const auto stats = cache.stats();
        need(stats.cam16_entries == 0 && stats.hits + stats.misses == objects.size() + 1 &&
             hit_ok == bool(actual), "statistics");
        if (hit_ok) {
            need(side == 192 && actual.use_count() == 2, "table");
            record(index + ".actual", *actual, 110592);
        }
        const bool cold_ok = build_tc_lut(colour, blob, film, settings, gamut, sensitivity,
                                          target, side, target_error, fourth);
        if (cold_ok) {
            need(side == 192, "target side");
            record(index + ".target", target, 110592);
        }
        // Independent diagnostics only. Do not pass this result to the cache or builder.
        const bool light_ok = standard_illuminant(colour, blob, white, light, light_error);
        if (light_ok) record(index + ".light", light, 81);

        Json owners = Json::array();
        for (const auto& weak : objects)
            owners.push(Json(actual && !weak.owner_before(actual) && !actual.owner_before(weak) &&
                             weak.lock().get() == actual.get()));
        objects.emplace_back(actual);
        row.set("alive", std::move(alive));
        row.set("owners", std::move(owners));
        row.set("token", spec.at("token"));
        row.set("root", Json(root));
        row.set("stock", Json(stock));
        row.set("white", Json(white));
        row.set("params", read_params(p));
        row.set("window", Json(settings.apply_hanatos2025_adaptation_window));
        row.set("surface", Json(settings.apply_hanatos2025_adaptation_surface));
        row.set("rows", Json(double(data.adaptation_surface_rows)));
        row.set("cols", Json(double(data.adaptation_surface_cols)));
        row.set("window_values", numbers(data.adaptation_window_params));
        row.set("surface_values", numbers(data.adaptation_surface_params));
        row.set("compress", Json(gamut.active));
        row.set("algorithm", Json(gamut.algorithm));
        const auto& k = gamut.knee;
        row.set("knee", numbers({k[0], k[1], k[2]}));
        char text[160], key[64];
        const auto* fmt = "|c%s,%.17g,%.17g,%.17g";
        std::snprintf(text, sizeof text, fmt, gamut.algorithm.c_str(), k[0], k[1], k[2]);
        std::snprintf(key, sizeof key, fmt, gamut.algorithm.c_str(), k[0], k[1], k[2]);
        row.set("knee_text", Json(std::string(text)));
        row.set("knee_key", Json(std::string(key)));
        row.set("blur", Json(settings.spectral_gaussian_blur));
        row.set("fourth", Json(fourth));
        row.set("f4", numbers({f4.strength, f4.peak_nm, f4.sigma_nm, f4.k_red, f4.k_green}));
        row.set("hits", Json(double(stats.hits)));
        row.set("misses", Json(double(stats.misses)));
        row.set("slots", Json(double(stats.lut_entries)));
        row.set("actual_ok", Json(hit_ok));
        row.set("target_ok", Json(cold_ok));
        row.set("light_ok", Json(light_ok));
        row.set("actual_error", Json(actual_error));
        row.set("target_error", Json(target_error));
        row.set("light_error", Json(light_error));
        std::cout << row.dump() << std::endl;
    }
};
}  // namespace

int main() {
    try {
        Trial trial;
        const auto spec = document("case.json");
        const auto& steps = spec.at("steps").items();
        need(!steps.empty() && steps.size() <= 8, "sequence");
        for (const auto& step : steps) trial.step(step);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << std::endl;
        return 1;
    }
}
