// B4, offline cost decomposition only. No engine cache or lifetime changes.
#include "hanatos.hpp"
#include "setup_cache.hpp"
#include "spectral.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
using namespace spk;
using Clock = std::chrono::steady_clock;
using Point = std::array<double, 2>;
using Grid = std::vector<Point>;
constexpr size_t side = 192;
std::string error;

void check(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

struct Stock {
    Params p;
    Vec sensitivity;
};

struct Lab {
    Blob blob;
    Colour colour;
    std::array<Stock, 6> stock;

    explicit Lab(const std::string& root) {
        check(blob.open(root + "/spektrafilm_constants.bin", error) && colour.init(blob, error), error);
        std::ifstream file(root + "/neutral_print_filters.json", std::ios::binary);
        check(bool(file), "missing neutral filters");
        Json db;
        check(Json::parse(std::string(std::istreambuf_iterator<char>(file), {}), db, error), error);
        const char* names[] = {"kodak_vision3_50d", "kodak_vision3_250d", "kodak_portra_400",
                               "kodak_ektar_100", "kodak_gold_200", "kodak_vision3_500t"};
        for (size_t i = 0; i < stock.size(); ++i) {
            auto& [p, sensitivity] = stock[i];
            check(init_params(root, names[i], "kodak_2383", db, p, error) &&
                  film_sensitivity(colour, blob, p.film, p.camera, sensitivity, error), error);
            check(p.film.info.stock == names[i] && p.film.info.reference_illuminant == (i == 5 ? "T" : "D55")
                  && p.io.input_gamut_compress.active && p.io.input_gamut_compress.algorithm == "xy",
                  "stock or default compression changed");
        }
    }

    Vec table(const Stock& s, bool active) const {
        auto spec = s.p.io.input_gamut_compress;
        spec.active = active;
        Vec result;
        size_t n = 0;
        check(build_tc_lut(colour, blob, s.p.film, s.p.settings, spec, s.sensitivity,
                           result, n, error, s.p.film_render.fuji_fourth_layer), error);
        check(n == side && result.size() == 3 * side * side, "unexpected table shape");
        return result;
    }

    // Reconstruct the coordinates alone using the production double-precision primitives.
    Grid coordinates(const Stock& s) const {
        Vec sd, locus;
        double white[2];
        check(standard_illuminant(colour, blob, s.p.film.info.reference_illuminant, sd, error), error);
        illuminant_to_xy(colour, sd, white);
        spectral_locus_xy(colour, locus);
        const auto& k = s.p.io.input_gamut_compress.knee;
        Grid grid(side * side);
        for (size_t i = 0; i < grid.size(); ++i) {
            const double tc[] = {double(i / side) / (side - 1), double(i % side) / (side - 1)};
            double xy[2], mapped[2];
            quad2tri(tc, xy);
            compress_xy_radial(xy, white, locus, k[0], k[1], k[2], mapped);
            tri2quad(mapped, grid[i].data());
            for (auto& x : grid[i]) {
                if (!std::isfinite(x)) throw std::runtime_error("nonfinite coordinate");
                x *= side - 1;
            }
        }
        return grid;
    }

    void trajectory(const std::string& sequence, bool hit, const Vec& expected) const {
        SetupCache cache;
        std::shared_ptr<const Vec> lut;
        for (char tag : sequence) {
            const auto& [p, sensitivity] = stock.at(tag - 'A');
            size_t n = 0;
            check(cache.tc_lut(colour, blob, p.film, p.settings, p.io.input_gamut_compress,
                               sensitivity, lut, n, error, p.film_render.fuji_fourth_layer), error);
            check(n == side && lut && lut->size() == expected.size(), "wrong cache payload");
        }
        auto stats = cache.stats();
        check(stats.lut_entries == 4 && stats.hits == (hit ? 2u : 0u)
              && stats.misses == (hit ? 4u : 6u) && !stats.cam16_entries, "wrong LUT trajectory");
        check(std::memcmp(lut->data(), expected.data(), expected.size() * sizeof(double)) == 0,
              "cache changed the target table");
    }
};

// Separate transcription of the bilinear sampler, preserving expression order.
// The independent comparator is the original complete build_tc_lut above.
Vec sample(const Vec& table, const Grid& grid) {
    Vec out(table.size());
    for (size_t i = 0; i < grid.size(); ++i) {
        const double y = std::clamp(grid[i][0], 0., double(side - 1));
        const double x = std::clamp(grid[i][1], 0., double(side - 1));
        const size_t row = size_t(y), col = size_t(x);
        const size_t next = std::min(row + 1, side - 1), right = std::min(col + 1, side - 1);
        const double a = y - row, b = x - col;
        for (size_t c = 0; c < 3; ++c) {
            auto at = [&](size_t r, size_t j) { return table[3 * (r * side + j) + c]; };
            out[3 * i + c] = at(row, col) * (1-a) * (1-b) + at(row, right) * (1-a) * b
                           + at(next, col) * a * (1-b) + at(next, right) * a * b;
        }
    }
    return out;
}

bool equal_bytes(const Vec& a, const Vec& b) {
    check(a.size() == b.size() && !a.empty(), "invalid shape");
    for (size_t i = 0; i < a.size(); ++i)
        if (!std::isfinite(a[i]) || !std::isfinite(b[i])) throw std::runtime_error("invalid sample");
    return std::memcmp(a.data(), b.data(), a.size() * sizeof(double)) == 0;
}

double ms(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}
}  // namespace

int main(int argc, char** argv) try {
    check(argc == 2, "geometry <resources>");
    Lab lab(argv[1]);
    auto& stocks = lab.stock;
    const auto grid = lab.coordinates(stocks[0]);
    std::array<Vec, 6> reference;
    for (size_t i = 0; i < stocks.size(); ++i) {
        const auto& s = stocks[i];
        const auto raw = lab.table(s, false);
        reference[i] = lab.table(s, true);
        check(equal_bytes(reference[i], sample(raw, lab.coordinates(s))), "own grid drift");
        check((lab.coordinates(s) == grid) == (i != 5), "unexpected coordinate match");
        check(!equal_bytes(raw, reference[i]), "compression control inactive");
        check(equal_bytes(reference[i], sample(raw, grid)) == (i != 5), "white-point control failed");
        for (size_t j = 0; j < i; ++j)
            check(!equal_bytes(reference[i], reference[j]), "stock switch ineffective");
    }
    Stock changed = stocks[0];
    changed.p.io.input_gamut_compress.knee[0] = 0.3;
    const auto other = lab.table(changed, true), raw = lab.table(changed, false);
    check(equal_bytes(other, sample(raw, lab.coordinates(changed))) &&
          !equal_bytes(other, sample(raw, grid)), "knee control failed");
    lab.trajectory("ABCDBA", true, reference[0]);
    lab.trajectory("ACDEBA", false, reference[0]);

    // Balance all six orders per stock. Compare fresh vs precomputed with
    // the SAME sampler. The original is the production control. Neither
    // preparation of the actual stock nor an LRU lookup is part of a build.
    constexpr const char* orders[] = {"OFP", "OPF", "FOP", "FPO", "POF", "PFO"};
    Json rows = Json::array();
    for (int run = -2; run < 24; ++run) {
        for (size_t i = 0; i < 5; ++i) {
            const auto& s = stocks[i];
            Json row = Json::object();
            row.set("stock", Json(s.p.film.info.stock));
            row.set("run", Json(double(run)));
            const std::string order = orders[(run + 6 + int(i)) % 6];
            row.set("order", Json(order));
            for (char arm : order) {
                const auto start = Clock::now();
                Vec result;
                if (arm == 'O') {
                    result = lab.table(s, true);
                } else {
                    const auto uncompressed = lab.table(s, false);
                    if (arm == 'F') {
                        auto fresh = lab.coordinates(s);
                        result = sample(uncompressed, fresh);
                    } else {
                        result = sample(uncompressed, grid);
                    }
                }
                const double elapsed = ms(start);
                check(equal_bytes(result, reference[i]), "timed table drift");
                const char* key = arm == 'O' ? "original_ms" : arm == 'F' ? "fresh_ms" : "precomputed_ms";
                row.set(key, Json(elapsed));
            }
            if (run >= 0) rows.push(std::move(row));
        }
    }
    Json report = Json::object();
    report.set("coordinate_bytes", Json(double(grid.size() * sizeof(Point))));
    report.set("checked_tables", Json(double(reference.size() + 1)));
    report.set("samples", std::move(rows));
    std::cout << report.dump() << '\n';
    return 0;
} catch (const std::exception& e) {
    std::cerr << "B4 geometry failed: " << e.what() << '\n';
    return 2;
}
