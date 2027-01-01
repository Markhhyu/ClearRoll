#include "fuji_fourth_layer.hpp"
#include "harness.inc"

namespace {
Vec input(const string& name, size_t n) {
    Vec data(n);
    std::ifstream f(name+".f64", std::ios::binary);
    f.read(reinterpret_cast<char*>(data.data()), n*sizeof(double));
    require(f.good() && f.peek() == EOF, name);
    for (double v : data) require(std::isfinite(v) && v >= 0, name);
    return data;
}

// Recover the effective spectrum at exactly the tc coordinates used by FilmHost.
// Keep gamut remapping and cubic interpolation. Only the three linear readout
// columns change. Closure against both independently built LUTs is compulsory.
void project(Params& p, Colour& colour, Blob& blob, const Trace& t, const Vec& work) {
    const auto& stock = p.film.info.base_stock.empty() ? p.film.info.stock : p.film.info.base_stock;
    const auto f4 = fuji_fourth_layer_for_stock(stock, p.film_render.fuji_fourth_layer, p.film.info.is_bw());
    require(!p.settings.apply_hanatos2025_adaptation_window && f4.strength == 0.0, "projection");
    Vec spectra(12*81);
    for (int j = 0; j < 81; j += 3) {
        Vec channels(243, 0.0), lut;
        for (int k = 0; k < 3; ++k) channels[3*(j+k)+k] = 1.0;
        size_t side = 0;
        string err;
        require(build_tc_lut(colour, blob, p.film, p.settings, p.io.input_gamut_compress,
                             channels, lut, side, err, p.film_render.fuji_fourth_layer), err);
        require(side == t.baked_.tc_lut_side && lut.size() == 3*side*side, "basis size");
        FilmHost observer(p, lut, side, t.tc_b_host_);
        for (int i = 0; i < 12; ++i) observer.raw(&work[i*3], &spectra[i*81+j]);
    }
    store("spectra.f64", spectra);
}

Vec prepare(Colour& colour, Blob& blob) {
    Vec work, d55;
    const Vec rho = input("rho", 7*81);
    const auto& cmf = colour.cmfs_1931_2deg();
    string error;
    require(standard_illuminant(colour, blob, "D55", d55, error), error);
    require(cmf.size() == 243 && d55.size() == 81, "grid");
    store("cmf.f64", cmf);
    store("D55.f64", d55);
    for (const string name : {"D55", "A"}) {
        const Vec light = name == "D55" ? d55 : input("A", 81);
        double xy[2], row[9];
        illuminant_to_xy(colour, light, xy);
        Mat3 matrix;
        require(colour.matrix_RGB_to_XYZ("ProPhoto RGB", xy, "CAT02", matrix, error), error);
        const Mat3 inv = matrix.inverse();
        row_major(inv, row);
        store(name+"inv.f64", Vec(row, row+9));
        auto convert = [&](int i, double out[3]) {
            double xyz[3] = {};
            for (int j = 0; j < 81; ++j)
                for (int k = 0; k < 3; ++k) xyz[k] += light[j]*rho[i*81+j]*cmf[j*3+k];
            inv.apply(xyz, out);
        };
        double white[3];
        convert(4, white);
        for (int i = 0; i < (name == "A" ? 7 : 5); ++i) {
            double rgb[3];
            convert(i, rgb);
            for (int k = 0; k < 3; ++k) {
                const double x = rgb[k]/white[k];
                require(white[k] > 0 && std::isfinite(x) && x >= 0, "work input");
                work.push_back(x);
            }
        }
    }
    store("work.f64", work);
    return work;
}
}

int main() try {
    static_assert(std::endian::native == std::endian::little);
    Colour colour;
    Blob blob;
    SetupCache cache;
    Json db;
    string err;
    require(blob.open("spektrafilm_constants.bin", err) && colour.init(blob, err) &&
            Json::parse(read("neutral_print_filters.json"), db, err), err);
    const Vec work = prepare(colour, blob);
    for (const string name : {"initial", "bare", "restore"}) {
        Json row = sample(name, "off", db, colour, blob, cache, work);
        require(!row.has("rejected"), "rejected");
        std::cout << row.dump() << std::endl;
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << std::endl;
    return 1;
}
