#include "lens_correction.hpp"
#include "lens_db.hpp"
#include "platform.hpp"
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <future>
#include <memory>
#include <mutex>
#include <stdexcept>

namespace spkhost {
namespace {
std::mutex database_mutex;
std::unique_ptr<lensdb::Database> database;
std::string database_error="lens database is not configured";
using Matrix=std::array<double,9>;
const Matrix identity={1,0,0,0,1,0,0,0,1};
template<class F> void parallel_rows(uint32_t rows,F&& body) {
    const unsigned count=std::min({8u,hardware_threads(),std::max(1u,rows/16)});
    if(count<=1){body(0,rows);return;}
    std::vector<std::future<void>> tasks;
    const uint32_t step=(rows+count-1)/count;
    for(unsigned t=0;t<count;++t) {
        const auto begin=t*step,end=std::min(rows,begin+step);
        if(begin<end)tasks.push_back(std::async(std::launch::async,[&body,begin,end]{body(begin,end);}));
    }
    std::exception_ptr failure;
    for(auto& task:tasks)try{task.get();}catch(...){if(!failure)failure=std::current_exception();}
    if(failure)std::rethrow_exception(failure);
}
Matrix inverse(const Matrix& m) {
    const double d=m[0]*(m[4]*m[8]-m[5]*m[7])-m[1]*(m[3]*m[8]-m[5]*m[6])+m[2]*(m[3]*m[7]-m[4]*m[6]);
    if(!std::isfinite(d)||std::abs(d)<1e-10)throw std::runtime_error("camera colour matrix is singular; TCA correction is unavailable");
    return {(m[4]*m[8]-m[5]*m[7])/d,(m[2]*m[7]-m[1]*m[8])/d,(m[1]*m[5]-m[2]*m[4])/d,
        (m[5]*m[6]-m[3]*m[8])/d,(m[0]*m[8]-m[2]*m[6])/d,(m[2]*m[3]-m[0]*m[5])/d,
        (m[3]*m[7]-m[4]*m[6])/d,(m[1]*m[6]-m[0]*m[7])/d,(m[0]*m[4]-m[1]*m[3])/d};
}
struct Match {
    const lensdb::Camera* camera = nullptr;
    const lensdb::Lens* lens = nullptr;
    std::string reason;
    bool manual_miss = false;
};
// WP-3I §6.2: a manual selection (decode.lens_selection) wins over EXIF, while
// the match itself still goes through the same Database lookups.
Match match(const Probe& probe) {
    if(!database)return {nullptr,nullptr,database_error};
    const auto& m=probe.metadata;
    const auto& sel=probe.lens_selection;
    const bool manual=sel.has_value();
    const std::string model=manual&&!sel->camera.empty()?sel->camera:m.model;
    const std::string lens_name=manual?sel->lens:m.lens;
    const std::optional<double> focal=manual&&sel->focal_mm?sel->focal_mm:m.focal_mm;
    if(model.empty()||lens_name.empty()||!focal)return {nullptr,nullptr,"camera, lens or focal-length metadata is missing"};
    const auto cameras=database->find_cameras(nullptr,model.c_str());
    const lensdb::Camera* camera=cameras.size()==1?cameras[0]:nullptr;
    if(!camera) {
        if(manual&&!sel->camera.empty())
            return {nullptr,nullptr,"manually selected camera is not in the lens database",true};
        return {nullptr,nullptr,"camera profile was not matched uniquely"};
    }
    const auto lenses=database->find_lenses(camera,nullptr,lens_name.c_str());
    const lensdb::Lens* lens=nullptr;
    if(!lenses.empty()&&(lenses.size()==1||lenses[0].score>lenses[1].score))lens=lenses[0].lens;
    if(!lens) {
        if(manual)return {camera,nullptr,"manually selected lens is not in the lens database",true};
        return {camera,nullptr,"lens profile was not matched uniquely"};
    }
    return {camera,lens,{}};
}
struct Correction {
    LensCorrectionInfo info;
    std::unique_ptr<lensdb::Modifier> modifier;
    bool effects_off = false;   // every lens_effects sub-switch is false
    bool manual_miss = false;
    bool skip_transform() const { return effects_off || manual_miss; }
};
Correction prepare(const Probe& probe) {
    Correction out;const auto selected=match(probe);
    // §6.3: the sub-switches only ever subtract; defaults reproduce HEAD.
    const bool want_distortion=probe.lens_effects.distortion;
    const bool want_tca=probe.lens_effects.tca;
    const bool want_vignetting=probe.lens_effects.vignetting;
    out.effects_off=!want_distortion&&!want_tca&&!want_vignetting;
    out.info.selection=probe.lens_selection?"manual":"auto";
    if(probe.lens_selection) {
        out.info.requested_camera=probe.lens_selection->camera;
        out.info.requested_lens=probe.lens_selection->lens;
        out.info.requested_focal_mm=probe.lens_selection->focal_mm;
        out.info.requested_aperture=probe.lens_selection->aperture;
    }
    if(!selected.lens) {
        out.info.reason=selected.reason;
        out.manual_miss=selected.manual_miss;
        return out;
    }
    int w=int(probe.width),h=int(probe.height);
    if(probe.metadata.orientation>=5)std::swap(w,h);
    if(w<2||h<2){out.info.reason="image is too small for lens correction";return out;}
    const double focal=probe.lens_selection&&probe.lens_selection->focal_mm
        ?*probe.lens_selection->focal_mm
        :probe.metadata.focal_mm.value_or(0.0);
    const std::optional<double> aperture=probe.lens_selection&&probe.lens_selection->aperture
        ?probe.lens_selection->aperture
        :probe.metadata.aperture;
    out.modifier=std::make_unique<lensdb::Modifier>(*selected.lens,float(focal),selected.camera->crop_factor,w,h);
    auto& mod=*out.modifier;
    out.info.distortion=want_distortion&&mod.enable_distortion();
    out.info.tca=want_tca&&mod.enable_tca();
    if(const auto it=probe.metadata.extra_exif.find(0x9206);it!=probe.metadata.extra_exif.end()) {
        const auto& v=it->second;
        if(v.type==5&&v.count==1&&v.bytes.size()==8) {
            auto u32=[&](size_t at){uint32_t n=0;for(int i=0;i<4;++i)n|=uint32_t(v.bytes[at+i])<<(8*i);return n;};
            const auto n=u32(0),d=u32(4);
            if(n&&d&&n!=UINT32_MAX) {
                const double metres=double(n)/d;
                if(std::isfinite(metres)&&metres>0&&metres<=1000000) {
                    out.info.focus_distance_m=metres;out.info.focus_distance_assumed=false;
                }
            }
        }
    }
    if(want_vignetting&&aperture)out.info.vignetting=mod.enable_vignetting(float(*aperture),float(out.info.focus_distance_m));
    // §6.3: with all three switches off the profile is still available (the
    // caller asked for it), but nothing may change: available stays true so
    // "all switches off" reads as a successful no-op, not as a failure.
    out.info.available=out.info.distortion||out.info.tca||out.info.vignetting||out.effects_off;
    out.info.profile=selected.lens->model.get();
    if(!out.info.distortion&&!out.info.tca&&!out.info.vignetting&&!out.effects_off)
        out.info.reason="profile has no calibration at this focal length and aperture";
    if(out.info.distortion||out.info.tca) {
        const float scale=mod.auto_scale();
        if(!std::isfinite(scale)||scale<=0||scale>8)throw std::runtime_error("lens profile returned an invalid automatic crop");
        mod.enable_scaling(scale);out.info.scale=scale;
    }
    return out;
}
struct PreparedTransform {
    Correction correction;
    Matrix to_camera = identity;
    Matrix to_working = identity;
};
PreparedTransform setup_correction(const Probe& probe, const spk::io::RawMetadata* raw_meta) {
    if (probe.width < 2 || probe.height < 2)
        throw std::runtime_error("invalid lens input dimensions");
    PreparedTransform pt;
    pt.correction = prepare(probe);
    // A saved manual pick outside the database is an explicit no-op (§6.2).
    // A broken database, automatic miss or unusable calibration is still an error.
    if (!pt.correction.info.available && !pt.correction.manual_miss)
        throw std::runtime_error(pt.correction.info.reason);
    if (!raw_meta || raw_meta->colour_channels != 3)
        throw std::runtime_error("lens correction requires a three-colour RAW decode");
    if (pt.correction.info.tca) {
        for (int r = 0; r < 3; ++r)
            for (int c = 0; c < 3; ++c)
                pt.to_working[r * 3 + c] = raw_meta->camera_to_output[r * 4 + c];
        pt.to_camera = inverse(pt.to_working);
    }
    return pt;
}
std::array<float,2> displayed(float x,float y,uint32_t w,uint32_t h,int orientation) {
    switch(orientation) {
        case 2:return {float(w-1)-x,y};case 3:return {float(w-1)-x,float(h-1)-y};
        case 4:return {x,float(h-1)-y};case 5:return {y,x};case 6:return {float(h-1)-y,x};
        case 7:return {float(h-1)-y,float(w-1)-x};case 8:return {y,float(w-1)-x};
        default:return {x,y};
    }
}
float cubic(float x) {
    x=std::abs(x);
    if(x<1)return ((1.5f*x-2.5f)*x)*x+1;
    if(x<2)return ((-.5f*x+2.5f)*x-4)*x+2;
    return 0;
}
float sample(const FloatImage& src,float x,float y,int channel) {
    if(!std::isfinite(x)||!std::isfinite(y))throw std::runtime_error("non-finite lens coordinate");
    x=std::clamp(x,0.f,float(src.width-1));y=std::clamp(y,0.f,float(src.height-1));
    int ix=int(std::floor(x)),iy=int(std::floor(y));float value=0;
    for(int j=-1;j<=2;++j) {
        const float wy=cubic(y-float(iy+j));
        const auto yy=uint32_t(std::clamp(iy+j,0,int(src.height)-1));
        for(int i=-1;i<=2;++i) {
            const auto xx=uint32_t(std::clamp(ix+i,0,int(src.width)-1));
            value+=src.rgb[(size_t(yy)*src.width+xx)*3+channel]*(wy*cubic(x-float(ix+i)));
        }
    }
    return value;
}
}

void lens_database(const std::filesystem::path& directory) {
    std::lock_guard lock(database_mutex);database.reset();
    auto next=std::make_unique<lensdb::Database>();
    if(!next->load_directory(directory)){database_error="bundled lens database cannot be loaded";return;}
    database=std::move(next);database_error.clear();
}
LensCorrectionInfo inspect_lens(const Probe& probe) {
    std::lock_guard lock(database_mutex);
    try{return prepare(probe).info;}catch(const std::exception& e){LensCorrectionInfo i;i.reason=e.what();return i;}
}
bool correct_lens(FloatImage& image,Probe& probe,std::string& error) {
    try {
        std::lock_guard lock(database_mutex);
        if(image.width!=probe.width||image.height!=probe.height||
           image.rgb.size()!=size_t(image.width)*image.height*3)
            throw std::runtime_error("invalid lens input dimensions");
        auto pt=setup_correction(probe,image.raw_metadata?&*image.raw_metadata:nullptr);
        auto& correction=pt.correction;
        if(correction.skip_transform()) {
            correction.info.applied=false;
            probe.metadata.lens_correction=correction.info;
            return true;
        }
        const Matrix& to_camera=pt.to_camera;
        const Matrix& to_working=pt.to_working;
        const auto orientation=probe.metadata.orientation;
        const uint32_t w=orientation>=5?image.height:image.width,h=orientation>=5?image.width:image.height;
        auto& modifier=*correction.modifier;
        // Vignetting belongs at the distorted sample position, before the
        // geometric resampling. Float RGB retains negative/highlight values.
        // Reconstruct camera channels for TCA: shifting ProPhoto primaries
        // would shift mixtures of sensor channels and create coloured edges.
        parallel_rows(h,[&](uint32_t first,uint32_t last){
            std::vector<float> gains(size_t(w)*3,1.f);
            for(uint32_t y=first;y<last;++y) {
                std::fill(gains.begin(),gains.end(),1.f);
                if(correction.info.vignetting)modifier.apply_vignetting_row(float(y),int(w),gains.data());
                for(uint32_t x=0;x<w;++x) {
                    const auto p=displayed(float(x),float(y),w,h,orientation);
                    float* pixel=image.rgb.data()+(size_t(uint32_t(p[1]))*image.width+uint32_t(p[0]))*3;
                    const std::array<float,3> v={pixel[0],pixel[1],pixel[2]};
                    for(int c=0;c<3;++c)pixel[c]=float(to_camera[c*3]*v[0]+to_camera[c*3+1]*v[1]+to_camera[c*3+2]*v[2])*gains[size_t(x)*3+c];
                }
            }
        });
        std::vector<float> output(image.rgb.size());
        std::vector<uint32_t> clipped(image.clipped_pixels.size());
        parallel_rows(h,[&](uint32_t first,uint32_t last){
            std::vector<float> coordinates(size_t(w)*6);
            for(uint32_t y=first;y<last;++y) {
                if(!modifier.apply_subpixel_geometry_row(float(y),int(w),coordinates.data()))
                    for(uint32_t x=0;x<w;++x)for(int c=0;c<3;++c){coordinates[size_t(x)*6+c*2]=float(x);coordinates[size_t(x)*6+c*2+1]=float(y);}
                for(uint32_t x=0;x<w;++x) {
                    std::array<float,3> v{};
                    bool saturated = !clipped.empty();
                    for(int c=0;c<3;++c) {
                        const auto p=displayed(coordinates[size_t(x)*6+c*2],coordinates[size_t(x)*6+c*2+1],w,h,orientation);
                        v[c]=sample(image,p[0],p[1],c);
                        saturated = saturated && image.clipped_at(p[0],p[1]);
                    }
                    const auto p=displayed(float(x),float(y),w,h,orientation);
                    float* pixel=output.data()+(size_t(uint32_t(p[1]))*image.width+uint32_t(p[0]))*3;
                    if (saturated) {
                        const size_t i=size_t(uint32_t(p[1]))*image.width+uint32_t(p[0]);
                        std::atomic_ref<uint32_t>(clipped[i/32]).fetch_or(1u<<(i%32),std::memory_order_relaxed);
                    }
                    for(int c=0;c<3;++c)pixel[c]=float(to_working[c*3]*v[0]+to_working[c*3+1]*v[1]+to_working[c*3+2]*v[2]);
                }
            }
        });
        image.clipped_pixels=std::move(clipped);
        image.rgb=std::move(output);correction.info.applied=true;probe.metadata.lens_correction=correction.info;return true;
    } catch(const std::exception& e){error=std::string(kUnsupportedPrefix)+"lens correction: "+e.what();return false;}
}
bool prepare_lens_gpu(const Probe& probe, const spk::io::RawMetadata* raw_meta,
                      GpuLensPlan& out, std::string& error) {
    try {
        std::lock_guard lock(database_mutex);
        auto pt = setup_correction(probe, raw_meta);
        if (pt.correction.skip_transform()) {
            pt.correction.info.applied = false;
            out.params = GpuLensParams{};
            out.info = pt.correction.info;
            return true;
        }
        auto& mod = *pt.correction.modifier;
        GpuLensParams p;
        p.orientation = probe.metadata.orientation;
        p.dist_model = mod.distortion_model();
        p.tca_model = mod.tca_model();
        p.vig_model = mod.vignetting_model();
        p.norm_scale = float(mod.norm_scale());
        p.norm_unscale = float(1.0 / mod.norm_scale());
        p.center_x = float(mod.center_x());
        p.center_y = float(mod.center_y());
        p.inv_scale = mod.scale_factor();
        p.dist_terms = mod.distortion_terms();
        p.tca_terms = mod.tca_terms();
        p.vig_terms = mod.vignetting_terms();
        for (size_t i = 0; i < 9; ++i) {
            p.to_camera[i] = float(pt.to_camera[i]);
            p.to_working[i] = float(pt.to_working[i]);
        }
        pt.correction.info.applied = true;
        out.params = p;
        out.info = pt.correction.info;
        return true;
    } catch (const std::exception& e) {
        error = std::string(kUnsupportedPrefix) + "lens correction: " + e.what();
        return false;
    }
}
}
