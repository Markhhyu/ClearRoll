// RAW-08 CPU boundary diagnostic. Read the existing calibration only.
// No lighting, resampling or rendering. Output 13 doubles followed by H*W*6 floats.
#include "lens_db.hpp"
#include <bit>
#include <cmath>
#include <cstdio>
#include <stdexcept>
#include <vector>

namespace {
void need(bool ok) {
    if (!ok) throw std::runtime_error("lens grid");
}
}

int main() try {
    using namespace spkhost::lensdb;
    static_assert(std::endian::native == std::endian::little && sizeof(float) == 4 && sizeof(double) == 8);
    Database db;
    need(db.load_directory("db"));
    const auto bodies = db.find_cameras(nullptr, "Fixture Body");
    need(bodies.size() == 1 && bodies[0]->crop_factor == 1);
    const auto matches = db.find_lenses(bodies[0], nullptr, "Anchor 50mm f/4");
    need(!matches.empty() && (matches.size() == 1 || matches[0].score > matches[1].score) &&
         matches[0].lens->model.get() == "Anchor 50mm f/4");
    constexpr int w = 384, h = 256;
    Modifier mod(*matches[0].lens, 50, bodies[0]->crop_factor, w, h);
    need(mod.enable_distortion() && mod.enable_tca() && mod.enable_vignetting(4, 1000));
    need(mod.distortion_model() == 2 && mod.tca_model() == 1 && mod.vignetting_model() == 1);
    const float scale = mod.auto_scale();
    need(scale > 0 && scale <= 8);
    mod.enable_scaling(scale);
    const double parameters[] = {
        scale,mod.scale_factor(),mod.norm_scale(),mod.center_x(),mod.center_y(),
        mod.real_focal(),mod.distortion_terms()[0],mod.distortion_terms()[1],
        mod.tca_terms()[0],mod.tca_terms()[1],mod.vignetting_terms()[0],
        mod.vignetting_terms()[1],mod.vignetting_terms()[2]
    };
    std::vector<float> all(w*h*6);
    for (int y = 0; y < h; ++y)
        need(mod.apply_subpixel_geometry_row(float(y), w, all.data() + w*y*6));
    for (float z : all) need(std::isfinite(z));
    for (double z : parameters) need(std::isfinite(z));
    auto file = std::fopen("coordinates.bin","wbx");
    need(file != nullptr);
    const bool saved = std::fwrite(parameters,sizeof(double),13,file) == 13 &&
        std::fwrite(all.data(),sizeof(float),all.size(),file) == all.size();
    need(std::fclose(file) == 0 && saved);
    return 0;
} catch (...) {
    return 1;
}
