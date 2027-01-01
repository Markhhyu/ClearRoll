#include "basis.inc"
#include "harness.inc"

namespace {
Vec input(const string& path, size_t count) {
    Vec values(count);
    std::ifstream stream(path, std::ios::binary);
    stream.read(reinterpret_cast<char*>(values.data()), count*sizeof(double));
    require(stream.good() && stream.peek() == EOF, path);
    for (double v : values) require(std::isfinite(v) && v >= 0, "input range");
    return values;
}

Mat3 inverse(const Colour& colour, const Vec& light, const string& label) {
    Mat3 m;
    double xy[2], row[9];
    string err;
    illuminant_to_xy(colour, light, xy);
    require(colour.matrix_RGB_to_XYZ("ProPhoto RGB", xy, "CAT02", m, err), err);
    m = m.inverse();
    row_major(m, row);
    store(label+".f64", Vec(row, row+9));
    return m;
}

// Freeze training before reading any test light or reflectance. Output row-major matrices.
void fit(Colour& colour, Blob& blob) {
    const Vec sensor = input("weta.f64", 243);
    const auto& cmf = colour.cmfs_1931_2deg();
    Vec d55;
    string error;
    require(standard_illuminant(colour, blob, "D55", d55, error), error);
    require(d55.size() == 81 && cmf.size() == 243, "grid");
    store("cmf.f64", cmf);
    store("d55.f64", d55);
    const Mat3 xyz_to_work = inverse(colour, d55, "train");
    double white[3] = {}, y = 0;
    for (int i = 0; i < 81; ++i) {
        for (int c = 0; c < 3; ++c) white[c] += d55[i]*sensor[i*3+c];
        y += d55[i]*cmf[i*3+1];
    }
    double cam[24][3] = {}, eye[24][3] = {};
    Vec training;
    for (int j = 0; j < 24; ++j) {
        const auto reflectance = basis::colorchecker_spectrum(j);
        training.insert(training.end(), reflectance.begin(), reflectance.end());
        double xyz[3] = {};
        for (int i = 0; i < 81; ++i) {
            const double w = reflectance[i]*d55[i];
            for (int c = 0; c < 3; ++c) {
                cam[j][c] += w*sensor[i*3+c];
                xyz[c] += w*cmf[i*3+c];
            }
        }
        for (int c = 0; c < 3; ++c) {
            cam[j][c] /= white[c];
            xyz[c] /= y;
        }
        xyz_to_work.apply(xyz, eye[j]);
    }
    Mat3 transform;
    require(basis::solve_3x3_fit(cam, eye, 1e-4, transform), "fit");
    double row[9];
    row_major(transform, row);
    store("camera.f64", Vec(row, row+9));
    store("templates.f64", training);
    for (const string name : {"A", "B3"}) inverse(colour, input(name+".f64", 81), name+"inv");
}
}

int main(int argc, char** argv) try {
    static_assert(std::endian::native == std::endian::little);
    require(argc == 2, "expected stage");
    Colour colour;
    Blob blob;
    string err;
    require(blob.open("spektrafilm_constants.bin", err) && colour.init(blob, err), err);
    if (string(argv[1]) == "fit") {
        fit(colour, blob);
        return 0;
    }
    require(string(argv[1]) == "render", "invalid stage");
    Json db;
    require(Json::parse(read("neutral_print_filters.json"), db, err), err);
    SetupCache cache;
    const Vec work = input("work.f64", 410*3);
    store("accepted.f64", work);
    for (const string name : {"initial", "active", "restore"}) {
        const string mode = name == "active" ? "sony_a7m4" : "off";
        Json row = sample(name, mode, db, colour, blob, cache, work);
        require(!row.has("rejected"), "rejected");
        std::cout << row.dump() << std::endl;
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << std::endl;
    return 1;
}
