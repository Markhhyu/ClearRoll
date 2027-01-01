// The test changes only the camera curve fed to the existing 24-template fit.
#include "sensor.inc"
namespace {
using namespace spk;
bool native = false;
bool route(const Colour& colour, const Blob& blob, const std::string& id, const std::string& cs,
           const std::string& light, const Vec& sensitivity, Mat3& matrix, std::string& error) {
    const auto fn = native ? spk::compute_camera_ssf_adaptation
                           : spk::study::compute_camera_ssf_adaptation;
    return fn(colour, blob, id, cs, light, sensitivity, matrix, error);
}
}
#include "harness.inc"

namespace {
template<class T>
Vec input(const string& name, size_t size) {
    std::vector<T> buf(size);
    std::ifstream f(name, std::ios::binary);
    f.read(reinterpret_cast<char*>(buf.data()), sizeof(T)*size);
    require(f.good() && f.peek() == EOF, "input length " + name);
    for (T x : buf) require(std::isfinite(x) && x >= 0, "invalid input");
    return Vec(buf.begin(), buf.end());
}

// Independent test samples. Convert to common linear ProPhoto via the CIE observer,
// never feed camera RGB into the ProPhoto input. The film model remains D55.
Vec common(const Colour& colour) {
    Vec pixels = input<float>("linear.f32", 68*3);
    const Vec light = input<double>("d65.f64", 81);
    const Vec rho = input<double>("rho.f64", 81*15);
    const auto& cmf = colour.cmfs_1931_2deg();
    require(cmf.size() == 243, "observer");
    double xy[2];
    illuminant_to_xy(colour, light, xy);
    Mat3 in;
    string err;
    require(colour.matrix_RGB_to_XYZ("ProPhoto RGB", xy, "CAT02", in, err), err);
    const Mat3 inv = in.inverse();
    auto convert = [&](size_t index, double rgb[3]) {
        double xyz[3] = {};
        for (size_t j = 0; j < 81; ++j) {
            const double power = light[j] * (index == 15 ? 1.0 : rho[index*81+j]);
            for (int c = 0; c < 3; ++c) xyz[c] += power * cmf[j*3+c];
        }
        inv.apply(xyz, rgb);
    };
    double white[3];
    convert(15, white);
    for (size_t i = 0; i < 16; ++i) {
        double rgb[3];
        convert(i, rgb);
        for (int c = 0; c < 3; ++c) {
            const double v = rgb[c]/white[c];
            require(white[c] > 0 && std::isfinite(v) && v >= 0, "holdout range");
            pixels.push_back(v);
        }
    }
    store("cmf.f64", cmf);
    double row[9];
    row_major(inv, row);
    store("inverse.f64", Vec(row, row+9));
    store("scene.f64", pixels);
    return pixels;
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
    const Vec pixels = common(colour);
    for (const string arm : {"original", "witness", "measured", "peak", "swapped", "restore"}) {
        native = arm == "original" || arm == "restore";
        study::requested.clear();
        if (!native && arm != "witness") study::requested = input<double>(arm + "/curve.f64", 243);
        for (const string mode : {"off", "sony_a7m4"}) {
            study::visits = 0;
            study::generated.clear();
            study::used.clear();
            Json row = sample(arm, mode, db, colour, blob, cache, pixels);
            require(!row.has("rejected") && study::visits == int(!native && mode != "off"), "arm");
            row.set("native", Json(native));
            row.set("visits", Json(double(study::visits)));
            if (study::visits) {
                store(arm + "/generated.f64", study::generated);
                store(arm + "/used.f64", study::used);
            }
            std::cout << row.dump() << std::endl;
        }
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << std::endl;
    return 1;
}
