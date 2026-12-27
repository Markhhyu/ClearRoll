// RAW-08 packaged profiles. Query the existing database without changing any resource.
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

int main(int argc, char** argv) try {
    using namespace spkhost::lensdb;
    static_assert(std::endian::native == std::endian::little && sizeof(float) == 4 && sizeof(double) == 8);
    need(argc==2);
    Database db;
    need(db.load_directory(std::filesystem::path(argv[1]) / "lensfun" / "version_2"));
    const auto bodies = db.find_cameras(nullptr, "ILCE-7M4");
    need(bodies.size()==1 && bodies[0]->crop_factor==1 && bodies[0]->mount=="Sony E");
    constexpr int sizes[][2]={{6000,4000},{7028,4688}};
    constexpr const char* labels[]={"Tamron 28-75mm F2.8 Di III VXD G2 (A063)",
                                    "FE 35mm f/1.4 GM (SEL35F14GM)"};
    auto file = std::fopen("pt.bin","wbx");
    need(file != nullptr);
    for (int i=0;i<2;i++) {
        const auto matches=db.find_lenses(bodies[0],nullptr,labels[i]);
        need(!matches.empty() && (matches.size()==1 || matches[0].score>matches[1].score));
        const Lens& lens=*matches[0].lens;
        need(lens.model.get()==labels[i] && lens.center_x==0 && lens.center_y==0 && lens.crop_factor==1);
        need(lens.calib_distortion.size()==(i==0?5u:1u));
        for (const auto& entry:lens.calib_distortion) {
            need(entry.model==DistortionModel::PtLens);
            const double anchor[]={entry.focal,entry.real_focal,entry.terms[0],entry.terms[1],entry.terms[2]};
            need(std::fwrite(anchor,sizeof(double),5,file)==5);
        }
        const float mm=i==0?34.f:35.f;
        CalibDistortion cal;
        need(lens.interpolate_distortion(1,mm,cal));
        need(cal.model==DistortionModel::PtLens && cal.focal==mm &&
             cal.attr.crop_factor==1 && cal.attr.aspect_ratio==1.5f);
        const double readback[]={cal.focal,cal.real_focal,cal.terms[0],cal.terms[1],cal.terms[2]};
        need(std::fwrite(readback,sizeof(double),5,file)==5);
        for (const auto& size:sizes) {
            const int w=size[0],h=size[1];
            Modifier mod(lens,mm,1,w,h);
            need(mod.enable_distortion() && mod.distortion_model()==3 &&
                 !mod.has_tca() && !mod.has_vignetting() && mod.real_focal()==cal.real_focal);
            const float scale=mod.auto_scale();
            need(std::isfinite(scale) && scale>0 && scale<=8);
            mod.enable_scaling(scale);
            const auto& z=mod.distortion_terms();
            const double parameters[]={scale,mod.scale_factor(),mod.norm_scale(),mod.center_x(),
                                        mod.center_y(),mod.real_focal(),z[0],z[1],z[2]};
            for (double v:parameters) need(std::isfinite(v));
            const uint32_t ids[]={uint32_t(w),uint32_t(h),0u,uint32_t((h-1)/2),uint32_t(h-1)};
            need(std::fwrite(ids,sizeof(uint32_t),5,file)==5);
            need(std::fwrite(parameters,sizeof(double),9,file)==9);
            std::vector<float> row(size_t(w)*6);
            for (int j=2;j<5;++j) {
                need(mod.apply_subpixel_geometry_row(float(ids[j]),w,row.data()));
                for (float v:row) need(std::isfinite(v));
                need(std::fwrite(row.data(),sizeof(float),row.size(),file)==row.size());
            }
        }
    }
    need(std::fclose(file)==0);
    return 0;
} catch (...) {
    return 1;
}
