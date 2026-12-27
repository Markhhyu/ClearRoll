// CPU-only parameter paths up to the spectral table upload. See WARM.md.
#include "blob.hpp"
#include "colour.hpp"
#include "hanatos.hpp"
#include "params.hpp"
#include "setup_cache.hpp"

#include <bit>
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

void need(bool valid, const char* what) {
    if (!valid) throw std::runtime_error(what);
}

Json document(const std::string& path) {
    std::ifstream stream(path, std::ios::binary);
    std::string data((std::istreambuf_iterator<char>(stream)), {});
    Json object;
    std::string error;
    need(!stream.bad() && Json::parse(data, object, error) && object.is_object(), "input");
    return object;
}

void record(const std::string& name, const Vec& values, size_t count) {
    need(values.size() == count, "shape");
    auto* stream = std::fopen(name.c_str(), "wbx");
    need(stream != nullptr, "exclusive output");
    const bool ok = std::fwrite(values.data(), sizeof(double), count, stream) == count;
    need(std::fclose(stream) == 0 && ok, "output");
}

struct Trial {
    std::string res = "../host/engine";
    Blob blob;
    Colour colour;
    SetupCache cache;
    Json filters = document(res + "/neutral_print_filters.json");
    Json delta = document("../delta.json");
    Json plan = document("../plan.json");
    std::weak_ptr<const Vec> prior;
    std::weak_ptr<const Vec> first;

    Trial() {
        std::string error;
        need(blob.open(res + "/spektrafilm_constants.bin", error) && colour.init(blob, error) &&
             cache.set_resources_dir(res, error), "setup");
    }

    void step(size_t index, const std::string& token) {
        const auto& route = plan.at("routes").at(token.substr(1));
        const std::vector<std::string> roots{route.at("root_copy").as_string()};
        const auto film = route.at("params").at("film_stock").as_string();
        const auto print = route.at("params").at("print_stock").as_string();
        need((token[0] == 'W' || token[0] == 'O') && (token[1] == 'A' || token[1] == 'B') &&
             film == "custom" && print == "kodak_2383" && route.at("processVersion").as_int() == 1 &&
             delta.at("film_stock").as_string() == film && delta.at("print_stock").as_string() == print,
             "route");
        need(!index || (prior.use_count() == 1 && first.use_count() == 1), "unexpected lifetime");

        // No model hint or product_defaults override. apply_product_defaults would return immediately.
        std::string error, param;
        Params p;
        const bool opening = token[0] == 'O';
        if (opening) need(validate_delta(delta, error, param), "delta");
        need(init_params(res, film, print, filters, p, error, &roots), "init");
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
        need(p.film_stock == film && p.print_stock == print && p.camera.camera_model_hint.empty() &&
             p.film.info.reference_illuminant == route.at("white").as_string(), "profile");
        const auto& gamut = p.io.input_gamut_compress;
        const auto& f4 = p.film_render.fuji_fourth_layer;
        Vec sensitivity;
        need(film_sensitivity(colour, blob, p.film, p.camera, sensitivity, error), "sensitivity");

        std::shared_ptr<const Vec> table;
        size_t side = 0;
        need(cache.tc_lut(colour, blob, p.film, p.settings, gamut, sensitivity,
                          table, side, error, f4) && side == 192 && table, "lookup");
        const auto stats = cache.stats();
        need(stats.cam16_entries == 0 && stats.hits + stats.misses == index + 1 &&
             table.use_count() == 2, "statistics");
        auto same = [&](const std::weak_ptr<const Vec>& older) {
            return !older.owner_before(table) && !table.owner_before(older) &&
                   older.lock().get() == table.get();
        };

        Vec control;
        size_t cold_side = 0;
        need(build_tc_lut(colour, blob, p.film, p.settings, gamut, sensitivity,
                          control, cold_side, error, f4) && cold_side == side, "independent table");
        auto name = std::to_string(index);
        record(name + ".actual", *table, 110592);
        record(name + ".target", control, 110592);
        record(name + ".sensitivity", sensitivity, 243);
        Json row = Json::object();
        row.set("step", Json(token));
        row.set("root", Json(roots.front()));
        row.set("white", Json(p.film.info.reference_illuminant));
        row.set("params", read_params(p));
        row.set("window", Json(p.settings.apply_hanatos2025_adaptation_window));
        row.set("surface", Json(p.settings.apply_hanatos2025_adaptation_surface));
        row.set("blur", Json(double(p.settings.spectral_gaussian_blur)));
        row.set("compress", Json(gamut.active));
        row.set("algorithm", Json(gamut.algorithm));
        Json knee = Json::array();
        for (int k = 0; k < 3; ++k) knee.push(Json(double(gamut.knee[k])));
        row.set("knee", std::move(knee));
        row.set("fourth", Json(f4));
        row.set("hits", Json(double(stats.hits)));
        row.set("misses", Json(double(stats.misses)));
        row.set("slots", Json(double(stats.lut_entries)));
        row.set("same_prior", Json(same(prior)));
        row.set("same_first", Json(same(first)));
        std::cout << row.dump() << std::endl;
        if (!index) first = table;
        prior = table;
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        need(argc == 2, "expected sequence");
        const std::string sequence = argv[1];
        need(sequence.size() >= 2 && sequence.size() <= 6 && sequence.size() % 2 == 0, "sequence");
        Trial trial;
        for (size_t i = 0; i < sequence.size(); i += 2) {
            trial.step(i / 2, sequence.substr(i, 2));
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << std::endl;
        return 1;
    }
}
