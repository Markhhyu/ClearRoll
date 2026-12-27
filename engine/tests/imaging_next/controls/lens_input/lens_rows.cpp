// RAW-08 extent check, coordinate rows only. Eagerly record the actual parameters.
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
    constexpr int dims[][2]={{384,256},{1920,1280},{4000,2667},{6000,4000},
                             {7028,4688},{8192,5464},{9504,6336}};
    auto file = std::fopen("sizes.bin","wbx");
    need(file != nullptr);
    for (const auto& dim : dims) {
        const int w=dim[0],h=dim[1];
        Modifier mod(*matches[0].lens, 50, bodies[0]->crop_factor, w, h);
        need(mod.enable_tca() && mod.tca_model() == 1 && !mod.has_vignetting() && !mod.has_distortion());
        const float scale = mod.auto_scale();
        need(scale == 1.001f);
        mod.enable_scaling(scale);
        const uint32_t ids[] = {uint32_t(w),uint32_t(h),0u,uint32_t((h-1)/2),uint32_t(h-1)};
        const double parameters[] = {
            scale,mod.scale_factor(),mod.norm_scale(),mod.center_x(),mod.center_y(),
            mod.real_focal(),mod.tca_terms()[0],mod.tca_terms()[1]
        };
        for (double z : parameters) need(std::isfinite(z));
        need(std::fwrite(ids,sizeof(uint32_t),5,file) == 5);
        need(std::fwrite(parameters,sizeof(double),8,file) == 8);
        std::vector<float> row(size_t(w)*6);
        for (int j=2; j<5; ++j) {
            need(mod.apply_subpixel_geometry_row(float(ids[j]), w, row.data()));
            for (float z : row) need(std::isfinite(z));
            need(std::fwrite(row.data(),sizeof(float),row.size(),file) == row.size());
        }
    }
    need(std::fclose(file) == 0);
    return 0;
} catch (...) {
    return 1;
}
