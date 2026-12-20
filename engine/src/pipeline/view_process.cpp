#include "view_process.hpp"
#include "view_resize.hpp"
#include "params_schema_generated.hpp"
#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

namespace spk::view {
namespace {
using Clock = std::chrono::steady_clock;
using gpu::Arg;
double ms(Clock::time_point t) { return std::chrono::duration<double,std::milli>(Clock::now()-t).count(); }
double number(const Json& o, const char* key, double fallback, double lo, double hi) {
    const auto& v=o.at(key);
    if(v.is_null()) return fallback;
    if(!v.is_number() || !std::isfinite(v.as_double()) || v.as_double()<lo || v.as_double()>hi)
        throw std::runtime_error(std::string("view: invalid ")+key);
    return v.as_double();
}
double number(const Json& o, const param_schema::layer2::Scalar& scalar) {
    return number(o, scalar.key, scalar.fallback, scalar.minimum, scalar.maximum);
}
std::vector<std::array<double,2>> points(const Json& j) {
    if(j.is_null()) return {{0,0},{1,1}};
    const auto& a=j.at("points");
    if(!a.is_array() || a.items().size()<2 || a.items().size()>256) throw std::runtime_error("view: invalid curve points");
    std::vector<std::array<double,2>> p;
    for(const auto& q:a.items()) {
        if(!q.is_array()||q.items().size()!=2)throw std::runtime_error("view: invalid curve point");
        double x=q.items()[0].as_double(-1),y=q.items()[1].as_double(-1);
        if(!std::isfinite(x)||!std::isfinite(y)||x<0||x>1||y<0||y>1||(!p.empty()&&x<=p.back()[0]))
            throw std::runtime_error("view: curve points must increase within 0..1");
        p.push_back({x,y});
    }
    return p;
}
// Fritsch-Carlson, shared behaviour with CurveMath.swift/adjustments.ts.
double curve(const std::vector<std::array<double,2>>& p,double x) {
    size_t n=p.size(); if(x<=p.front()[0])return p.front()[1]; if(x>=p.back()[0])return p.back()[1];
    std::vector<double> d(n-1),m(n);
    for(size_t i=0;i+1<n;++i)d[i]=(p[i+1][1]-p[i][1])/std::max(p[i+1][0]-p[i][0],1e-6);
    m[0]=d[0];m[n-1]=d[n-2];
    for(size_t i=1;i+1<n;++i)m[i]=d[i-1]*d[i]<=0?0:(d[i-1]+d[i])/2;
    for(size_t i=0;i+1<n;++i)if(d[i]!=0){double a=m[i]/d[i],b=m[i+1]/d[i],s=a*a+b*b;if(s>9){double t=3/std::sqrt(s);m[i]=t*a*d[i];m[i+1]=t*b*d[i];}}
    size_t i=0;while(i<n-2&&x>p[i+1][0])++i;
    double h=std::max(p[i+1][0]-p[i][0],1e-6),t=(x-p[i][0])/h,t2=t*t,t3=t2*t;
    return std::clamp((2*t3-3*t2+1)*p[i][1]+(t3-2*t2+t)*h*m[i]+(-2*t3+3*t2)*p[i+1][1]+(t3-t2)*h*m[i+1],0.0,1.0);
}
Image allocate(gpu::Gpu* gpu,uint32_t w,uint32_t h,std::string& error) {
    Image out;out.w=w;out.h=h;out.c=3;out.buf=gpu->alloc(out.bytes(),error);return out;
}
bool resample(gpu::Gpu* gpu,Image& current,uint32_t w,uint32_t h,const float* geo,uint32_t turns,uint32_t flips,bool working_linear,std::string& error) {
    Image next=allocate(gpu,w,h,error);if(!next.valid())return false;
    uint32_t meta[]={current.w,current.h,w,h,turns,flips};
    const char* kernel=working_linear?"spk_view_geometry_linear":"spk_view_geometry";
    if(!gpu->dispatch(kernel,{Arg::buf(current.buf),Arg::inline_bytes(geo,7),Arg::inline_bytes(meta,6),Arg::buf(next.buf)},next.pixels(),error)||!gpu->node_barrier(error))return false;
    current=std::move(next);return true;
}
std::vector<float> floats(const Json& j,size_t n) {
    if(!j.is_array()||j.items().size()!=n)throw std::runtime_error("view: invalid output transform table");
    std::vector<float> v;v.reserve(n);for(const auto& x:j.items())v.push_back(float(x.as_double()));return v;
}
#if defined(SPK_VULKAN_BACKEND)
bool pointwise_fusion_enabled() {
    const char* v = std::getenv("SPEKTRAFILM_DISABLE_FUSION");
    return !v || (std::strcmp(v, "1") != 0 && std::strcmp(v, "true") != 0);
}
#endif
}

GeometryPlan prepare_geometry(uint32_t width, uint32_t height, const Request& request) {
    const auto& geom = request.geometry;
    const auto& crop = geom.at("crop");
    const double x = number(crop, "x", 0, 0, 1), y = number(crop, "y", 0, 0, 1);
    const double cw = number(crop, "width", 1, 1e-9, 1), ch = number(crop, "height", 1, 1e-9, 1);
    if (x + cw > 1.000001 || y + ch > 1.000001) throw std::runtime_error("view: crop extends outside source");
    constexpr double pi = 3.14159265358979323846;
    const double angle = number(geom, "angle", 0, -45, 45) * pi / 180;
    const int rotation = int(number(geom, "quarterTurns", 0, -1000, 1000));
    const uint32_t turns = uint32_t((rotation % 4 + 4) % 4);
    const uint32_t flips = (geom.at("flipH").as_bool() ? 1u : 0u) | (geom.at("flipV").as_bool() ? 2u : 0u);
    GeometryPlan plan{std::max(1u, uint32_t(std::lround(cw * width))),
                      std::max(1u, uint32_t(std::lround(ch * height))), {}};
    if (turns % 2) std::swap(plan.width, plan.height);
    if (x != 0 || y != 0 || cw != 1 || ch != 1 || angle != 0 || turns || flips) {
        plan.steps.push_back({plan.width, plan.height, turns, flips,
            {float(x + cw / 2), float(y + ch / 2), float(cw), float(ch),
             float(std::cos(angle)), float(std::sin(angle)), float(height) / width}});
    }
    const auto edge = std::max(plan.width, plan.height);
    if (request.long_edge && request.long_edge < edge) {
        const double scale = double(request.long_edge) / edge;
        const float aspect = float(plan.height) / plan.width;
        plan.width = std::max(1u, uint32_t(std::lround(plan.width * scale)));
        plan.height = std::max(1u, uint32_t(std::lround(plan.height * scale)));
        plan.steps.push_back({plan.width, plan.height, 0, 0, {.5f, .5f, 1, 1, 1, 0, aspect}, true});
    }
    return plan;
}

// PV2 subjects have no gradient endpoints. Slot 5 holds the number of
// non-empty strokes following this shape's SDF in the existing masks buffer.
// Each stroke is [point count, signed radius, feather width, min xy, max xy,
// xy pairs...]. Negative radius erases. Bounds are in unscaled frame UV.
static void pack_refinements(float* dst, std::vector<float>& masks,
                             const std::vector<BrushStroke>& strokes) {
    dst[5] = 0;
    if (strokes.size() > 128) throw std::runtime_error("view: too many subject strokes");
    for (const auto& stroke : strokes) {
        if (stroke.points.empty()) continue;
        constexpr size_t max_floats = (128u << 20) / sizeof(float);
        if (stroke.points.size() > 4096 || masks.size() > max_floats - 7 - 2 * stroke.points.size())
            throw std::runtime_error("view: subject stroke buffer limit");
        if (!std::isfinite(stroke.radius) || !std::isfinite(stroke.feather) ||
            stroke.radius < 0 || stroke.radius > 0.5 || stroke.feather < 0 || stroke.feather > 1)
            throw std::runtime_error("view: invalid subject stroke radius or feather");
        const float radius = std::max(float(stroke.radius), 0.0005f);
        const float feather = std::max(float(stroke.feather) * radius, 1e-4f);
        const size_t pos = masks.size();
        masks.insert(masks.end(), {float(stroke.points.size()), stroke.erase ? -radius : radius,
                                   feather, 1.f, 1.f, 0.f, 0.f});
        for (auto [x, y] : stroke.points) {
            if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1))
                throw std::runtime_error("view: invalid subject stroke point");
            masks[pos + 3] = std::min(masks[pos + 3], float(x));
            masks[pos + 4] = std::min(masks[pos + 4], float(y));
            masks[pos + 5] = std::max(masks[pos + 5], float(x));
            masks[pos + 6] = std::max(masks[pos + 6], float(y));
            masks.push_back(float(x));
            masks.push_back(float(y));
        }
        dst[5] += 1;
    }
}

PackedLocalLayers pack_local_layers(const std::vector<LocalLayer>& local_layers, bool linear) {
    // PV2 must match `layerStride` in shaders/shared/layer2_linear.slang: 32
    // floats per mask plus four boolean components of 24, each using the same
    // shape record as an encoded layer. The encoded shader still strides 24
    // floats and ignores every PV2-only field.
    const size_t kLayerStride = linear ? 128u : 24u;
    PackedLocalLayers packed;
    packed.layers.resize(local_layers.size()*kLayerStride,0.0f);
    for(size_t li=0;li<local_layers.size();++li){
        const LocalLayer& l=local_layers[li];
        if(l.kind>3)throw std::runtime_error("view: invalid local layer kind");
        if((l.kind==2||l.kind==3)&&l.mask_w>0&&l.mask_h>0&&l.mask_data.size()!=size_t(l.mask_w)*l.mask_h){
            throw std::runtime_error("view: invalid local layer mask dimensions");
        }
        const uint32_t mask_offset=uint32_t(packed.masks.size());
        if(!l.mask_data.empty()&&l.mask_w>0&&l.mask_h>0)
            packed.masks.insert(packed.masks.end(),l.mask_data.begin(),l.mask_data.end());
        float* dst=&packed.layers[li*kLayerStride];
        dst[0]=std::bit_cast<float>(l.kind);
        dst[1]=std::bit_cast<float>(l.invert?1u:0u);
        dst[2]=std::bit_cast<float>(mask_offset);
        dst[3]=std::bit_cast<float>(l.mask_w);
        dst[4]=std::bit_cast<float>(l.mask_h);
        dst[5]=l.x0;dst[6]=l.y0;dst[7]=l.x1;dst[8]=l.y1;
        dst[9]=l.cx;dst[10]=l.cy;dst[11]=l.radius;dst[12]=l.radius_y;
        dst[13]=l.feather;
        dst[14]=l.exposure_ev;dst[15]=l.contrast;dst[16]=l.saturation;
        dst[17]=l.temperature;dst[18]=l.tint;dst[19]=l.highlights;dst[20]=l.shadows;
        const double rad=double(l.angle)*(3.14159265358979323846/180.0);
        dst[21]=float(std::cos(rad));
        dst[22]=float(std::sin(rad));
        if (linear) {
            if (l.kind == 2) pack_refinements(dst, packed.masks, l.refinements);
            dst[23]=l.opacity;
            dst[24]=l.grayscale;
            dst[25]=l.luma_low;dst[26]=l.luma_high;dst[27]=l.luma_feather;
            dst[28]=l.color_hue;dst[29]=l.color_tolerance;dst[30]=l.color_saturation;
            dst[31]=l.clarity;
            for(size_t ci=0;ci<l.components.size()&&ci<4;++ci){
                const LocalComponent& c=l.components[ci];
                if(c.kind>3)throw std::runtime_error("view: invalid local mask component kind");
                if((c.kind==2||c.kind==3)&&c.mask_w>0&&c.mask_h>0&&c.mask_data.size()!=size_t(c.mask_w)*c.mask_h){
                    throw std::runtime_error("view: invalid local component mask dimensions");
                }
                const uint32_t offset=uint32_t(packed.masks.size());
                if(!c.mask_data.empty()&&c.mask_w>0&&c.mask_h>0)
                    packed.masks.insert(packed.masks.end(),c.mask_data.begin(),c.mask_data.end());
                float* cdst=dst+32+ci*24;
                // The operator rides in the high byte of the kind word.
                cdst[0]=std::bit_cast<float>((c.combine<<8)|c.kind);
                cdst[1]=std::bit_cast<float>(c.invert?1u:0u);
                cdst[2]=std::bit_cast<float>(offset);
                cdst[3]=std::bit_cast<float>(c.mask_w);
                cdst[4]=std::bit_cast<float>(c.mask_h);
                cdst[5]=c.x0;cdst[6]=c.y0;cdst[7]=c.x1;cdst[8]=c.y1;
                cdst[9]=c.cx;cdst[10]=c.cy;cdst[11]=c.radius;cdst[12]=c.radius_y;
                cdst[13]=c.feather;
                if (c.kind == 2) pack_refinements(cdst, packed.masks, c.refinements);
                const double crad=double(c.angle)*(3.14159265358979323846/180.0);
                cdst[21]=float(std::cos(crad));
                cdst[22]=float(std::sin(crad));
            }
        }
    }
    if(packed.masks.empty())packed.masks.push_back(0.0f);
    return packed;
}

bool process(gpu::Gpu* gpu,const Image& print,const Request& req,const Json& transform,
             const float* cmax,uint32_t cmax_count,Result& result,std::string& error,
             const gpu::BufferRef& di_lut,uint32_t di_lut_size,Image* device_output) {
    const auto started=Clock::now();
    try {
        const bool working_linear = req.process_version == ProcessVersion::Linear;
        if(!print.valid()||(working_linear ? print.c!=3 : (print.c!=2&&print.c!=3))){
            error="view: invalid device image for the requested process version";return false;
        }
        if(working_linear&&req.proof_local_fallback){error="view: linear proofing requires prepared GPU masks";return false;}
        if(print.c==3&&di_lut){error="view: DI lookup requires packed negative codes";return false;}
        if(req.output_channels!=3&&req.output_channels!=4){error="view: output_channels must be 3 or 4";return false;}
        if(device_output&&(!req.rgba16||req.linear_output||req.output_channels!=4||req.proof_long_edge)){error="view: device output requires RGBA16";return false;}
        if(!req.adjustments.is_object()||!req.geometry.is_object()){error="view: adjustments and geometry must be objects";return false;}
        if(req.local_layers.size()>16){error="view: local_layers supports at most 16 layers";return false;}
        // 64 floats: 0..31 are the pre-WP-3D block in its original order, 32..55
        // the eight-band mixer in band-major order, 56 the colour-balance
        // balance, 57..60 LUT, 61..63 reserved. The mixer half is what keeps an
        // all-zero mixer bit-exact: the kernel's early-out reads exactly these
        // 24 values (LAYER2_SETTINGS_FLOATS in adjustments.ts is the same
        // layout, LAYER2_BALANCE_OFFSET names slot 56).
        const Json& a=req.adjustments;std::array<float,64> u{};
        using namespace param_schema::layer2;
        u[0]=a.at("enabled").as_bool(enabled)?1.f:0.f;
        double t=number(a,temperature)/100,g=number(a,tint)/100;
        u[1]=float(1+.18*t);u[2]=float(1-.12*g);u[3]=float(1-.18*t);
        u[4]=float(std::pow(2.,number(a,exposure)));
        constexpr Scalar scalars[] = {contrast, brightness, saturation, highlights, shadows, blackPoint, whitePoint};
        for(size_t i=0;i<7;++i)u[5+i]=float(number(a,scalars[i])/100);
        u[7]+=1;u[12]=.3857f;
        u[13]=float(number(a.at("vignette"),"amount",0,-100,100)/100);
        u[14]=float(number(a.at("vignette"),"midpoint",50,0,100)/100);
        const char* zones[]={"master","shadows","midtones","highlights"};
        constexpr double pi=3.14159265358979323846;
        for(size_t z=0;z<4;++z){const Json& q=a.at("colorBalance").at(zones[z]);double hue=number(q,"hue",0,-360,360)*pi/180,s=number(q,"saturation",0,-1,1)*.25;
            for(size_t c=0;c<3;++c)u[16+z*3+c]=float(std::cos(hue-2*pi*c/3)*s);
            u[28+z]=float(number(q,"luminance",0,-1,1)*.25);
        }
        // WP-3D balance: the offset of the tone-zone split, `balance / 100` in
        // -1..1. Same wire field and range as `COLOR_BALANCE_RANGE` in
        // adjustments.ts: an absent, short or malformed value reads as zero,
        // and out of range clamps instead of failing the request, because the
        // kernel only ever wants the -1..1 the slider produces. Zero is the
        // identity — the kernel then takes its plain `tonePosition` branch — so
        // a document written before the slider keeps its pixels.
        const Json& balance=a.at("colorBalance").at("balance");
        const double balanceValue=balance.as_double(0.0);
        u[56]=std::isfinite(balanceValue)?float(std::clamp(balanceValue,-100.0,100.0)/100.0):0.0f;
        // The mixer, clamped to +-HSL_RANGE and split by 100 into -1..1, matching
        // `hslUniformValues` in adjustments.ts. An absent, short or malformed
        // band list reads as zero, so a document written before WP-3D keeps the
        // kernel's bypass instead of failing the request.
        const Json& hsl=a.at("hsl");
        const char* hslChannels[]={"hue","sat","lum"};
        for(size_t band=0;band<8;++band){
            for(size_t channel=0;channel<3;++channel){
                const auto& list=hsl.at(hslChannels[channel]).items();
                const double value=band<list.size()?list[band].as_double(0.0):0.0;
                u[32+band*3+channel]=std::isfinite(value)?float(std::clamp(value,-100.0,100.0)/100.0):0.0f;
            }
        }
        std::array<float,1280> table{};const char* channels[]={"rgb","luma","red","green","blue"};
        for(size_t row=0;row<5;++row){auto p=points(a.at("curves").at(channels[row]));
            if(p.size()!=2||p[0]!=std::array<double,2>{0,0}||p[1]!=std::array<double,2>{1,1})u[15]=1;
            for(size_t x=0;x<256;++x)table[row*256+x]=float(curve(p,double(x)/255));
        }
        std::vector<float> extended;
        const auto& look = req.look;
        if (look && look->strength != 0) {
            if (!working_linear) { error="view: a look LUT requires PV2"; return false; }
            extended=look->pack(table,u);
        }
        const auto geometry = prepare_geometry(print.w, print.h, req);
        uint32_t w = geometry.width, h = geometry.height;
        const auto& roi = req.viewport;
        if (roi.width && (device_output || req.export_intent || req.proof_long_edge || req.long_edge ||
                          req.tier != "full" || !roi.height || roi.x >= w || roi.y >= h ||
                          roi.width > w-roi.x || roi.height > h-roi.y)) {
            error = "view: viewport outside native display grid";
            return false;
        }
        // All request validation precedes any GPU operation.
        Image current=allocate(gpu,print.w,print.h,error);if(!current.valid())return false;
        {
            auto curves=extended.empty() ? gpu->upload(table.data(),sizeof(table),error)
                                        : gpu->upload(extended.data(),extended.size()*sizeof(float),error);
            if(!curves)return false;
            uint32_t gm[]={uint32_t(print.pixels()),print.w,print.h,di_lut_size};
            std::vector<Arg> grade_args={Arg::buf(print.buf),Arg::inline_bytes(u.data(),u.size()),Arg::buf(curves),Arg::inline_bytes(gm,di_lut?4:3),Arg::buf(current.buf)};
            if(di_lut)grade_args.push_back(Arg::buf(di_lut));
            const char* grade_kernel=working_linear?"spk_view_grade_linear":
                di_lut?"spk_view_grade_di":print.c==3?"spk_view_grade_float":"spk_view_grade";
            if(!gpu->dispatch(grade_kernel,grade_args,print.pixels(),error)||!gpu->node_barrier(error))return false;
            // Args borrow raw pointers; end their scope and release the curve
            // table only after the dispatch that uses them has completed.
        }
        for (const auto& step : geometry.steps) {
            const bool ok = step.resize
                ? resize_view(gpu, current, step.width, step.height, req.resize_filter, error)
                : resample(gpu, current, step.width, step.height, step.parameters.data(),
                           step.turns, step.flips, working_linear, error);
            if (!ok) return false;
        }
        auto stats=gpu->alloc_zeroed(12,error);if(!stats)return false;
        uint32_t encode_mode=4;
        auto convert=[&](const Json& transform,bool compress,bool source_linear = false)->bool {
        const bool identity=transform.at("source_color_space").as_string()==transform.at("target_color_space").as_string();
        const bool apply_gamut=compress&&transform.at("gamut_compress").at("algorithm").as_string()=="cam16ucs";
        encode_mode=4;
        if(!identity||apply_gamut||source_linear){
            encode_mode=uint32_t(transform.at("target_cctf_mode").as_int());
            if(encode_mode>3){error="view: unsupported target transfer function";return false;}
        }
        if(!identity||apply_gamut){
            auto row=floats(transform.at("matrix"),9);std::array<float,9> transpose{};
            for(size_t r=0;r<3;++r)for(size_t c=0;c<3;++c)transpose[r*3+c]=row[c*3+r];
            uint32_t count=uint32_t(current.pixels());
            Image next;
            if (source_linear) {
                if (!identity) {
                    next=allocate(gpu,w,h,error);if(!next.valid())return false;
                    if(!gpu->dispatch("spk_matmul3",{Arg::buf(current.buf),Arg::inline_bytes(transpose.data(),9),Arg::inline_bytes(&count,1),Arg::buf(next.buf)},count,error)||!gpu->node_barrier(error))return false;
                    current=std::move(next);
                }
            } else
#if defined(SPK_VULKAN_BACKEND)
            if(pointwise_fusion_enabled()){
                next=allocate(gpu,w,h,error);if(!next.valid())return false;
                uint32_t fm[]={count,uint32_t(transform.at("source_cctf_mode").as_int())};
                if(!gpu->dispatch("spk_cctf_decode_matmul3",{Arg::buf(current.buf),Arg::inline_bytes(transpose.data(),9),Arg::inline_bytes(fm,2),Arg::buf(next.buf)},count,error)||!gpu->node_barrier(error))return false;
                current=std::move(next);
            }else
#endif
            {
                next=allocate(gpu,w,h,error);if(!next.valid())return false;
                uint32_t dm[]={uint32_t(current.elements()),uint32_t(transform.at("source_cctf_mode").as_int())};
                if(!gpu->dispatch("spk_cctf_decode",{Arg::buf(current.buf),Arg::inline_bytes(dm,2),Arg::buf(next.buf)},current.elements(),error)||!gpu->node_barrier(error))return false;
                current=std::move(next);next=allocate(gpu,w,h,error);if(!next.valid())return false;
                if(!gpu->dispatch("spk_matmul3",{Arg::buf(current.buf),Arg::inline_bytes(transpose.data(),9),Arg::inline_bytes(&count,1),Arg::buf(next.buf)},count,error)||!gpu->node_barrier(error))return false;
                current=std::move(next);
            }
            const Json& gc=transform.at("gamut_compress");
            if(apply_gamut){
                uint32_t rows=uint32_t(gc.at("cmax_rows").as_int()),cols=uint32_t(gc.at("cmax_cols").as_int());
                if(!cmax||uint64_t(rows)*cols!=cmax_count||rows<2||cols<2){error="view: invalid C_max table";return false;}
                auto mx=floats(gc.at("m_to_xyz"),9),mr=floats(gc.at("m_to_rgb"),9),k=floats(gc.at("k"),22);
                auto cb=gpu->upload(cmax,size_t(cmax_count)*4,error);if(!cb)return false;
                uint32_t meta[]={count,rows,cols,gc.at("lightness_compression_active").as_bool()?1u:0u};
                next=allocate(gpu,w,h,error);if(!next.valid())return false;
                std::vector<Arg> args={Arg::buf(current.buf),Arg::inline_bytes(mx.data(),9),Arg::inline_bytes(mr.data(),9),Arg::buf(cb),Arg::inline_bytes(k.data(),22),Arg::inline_bytes(meta,4),Arg::buf(next.buf)};
                if(req.proof_long_edge)args.push_back(Arg::buf(stats));
                if(!gpu->dispatch(req.proof_long_edge?"spk_view_cam16":"spk_cam16ucs_compress",args,count,error)||!gpu->node_barrier(error))return false;
                current=std::move(next);
            }
        }
        return true;
        };
        result.file_width=w;result.file_height=h;
        uint32_t output_channels=req.output_channels,bits=req.linear_output?32u:(req.rgba16?16u:8u);
        auto linearize_target = [&]() -> bool {
            if(encode_mode!=4)return true;
            const uint32_t cctf_mode=uint32_t(transform.at("target_cctf_mode").as_int());
            if(cctf_mode>3){error="view: unsupported local-adjust transfer function";return false;}
            Image next=allocate(gpu,w,h,error);if(!next.valid())return false;
            uint32_t dm[]={uint32_t(current.elements()),cctf_mode};
            if(!gpu->dispatch("spk_cctf_decode",{Arg::buf(current.buf),Arg::inline_bytes(dm,2),Arg::buf(next.buf)},current.elements(),error)||!gpu->node_barrier(error))return false;
            current=std::move(next);
            encode_mode=cctf_mode;
            return true;
        };
        auto quantize_proof = [&](bool count_clipping) -> bool {
            uint32_t qm[7]={w*h,encode_mode,req.proof_bit_depth?req.proof_bit_depth:bits,0,count_clipping?1u:0u};
            return gpu->dispatch("spk_view_pack",{Arg::buf(current.buf),Arg::inline_bytes(qm,7),Arg::buf(current.buf),Arg::buf(stats)},current.pixels(),error)&&gpu->node_barrier(error);
        };
        auto apply_local = [&]() -> bool {
            if(req.local_layers.empty()||device_output)return true;
            const auto local_started=Clock::now();
            if(!working_linear&&!linearize_target())return false;
            const auto packed = pack_local_layers(req.local_layers, working_linear);
            auto layers_buf=gpu->upload(packed.layers.data(),packed.layers.size()*sizeof(float),error);
            if(!layers_buf)return false;
            auto masks_buf=gpu->upload(packed.masks.data(),packed.masks.size()*sizeof(float),error);
            if(!masks_buf)return false;
            // Local clarity reads a blurred luma plane at most 1024 px on the
            // long edge. Building it costs three tiny dispatches and only
            // happens when a layer actually asks for clarity.
            uint32_t grid_w=0,grid_h=0;
            gpu::BufferRef grid_buf;
            bool want_clarity=false;
            if(working_linear){
                for(const auto& layer:req.local_layers)
                    if(layer.clarity!=0.0f)want_clarity=true;
            }
            if(want_clarity){
                const uint32_t long_edge=std::max(w,h);
                const uint32_t grid_long=std::min<uint32_t>(1024u,long_edge);
                const double grid_scale=double(grid_long)/double(long_edge);
                grid_w=std::max<uint32_t>(1u,uint32_t(std::lround(double(w)*grid_scale)));
                grid_h=std::max<uint32_t>(1u,uint32_t(std::lround(double(h)*grid_scale)));
                const float sigma=std::max(0.75f,0.0015f*float(grid_long));
                const uint32_t radius=uint32_t(std::ceil(3.0*double(sigma)));
                const size_t plane_bytes=size_t(grid_w)*size_t(grid_h)*sizeof(float);
                auto plane_a=gpu->alloc(plane_bytes,error);
                auto plane_b=gpu->alloc(plane_bytes,error);
                if(!plane_a||!plane_b)return false;
                const uint32_t sigma_bits=std::bit_cast<uint32_t>(sigma);
                const auto run_grid=[&](const gpu::BufferRef& source,gpu::BufferRef& target,
                                        uint32_t src_w,uint32_t src_h,uint32_t mode)->bool{
                    uint32_t gm[]={src_w,src_h,grid_w,grid_h,mode,radius,sigma_bits,0u};
                    return gpu->dispatch("spk_clarity_grid",
                        {Arg::buf(source),Arg::inline_bytes(gm,8),Arg::buf(target)},
                        size_t(grid_w)*size_t(grid_h),error)&&gpu->node_barrier(error);
                };
                // Downsample the print, then a separable Gaussian.
                if(!run_grid(current.buf,plane_a,w,h,0))return false;
                if(!run_grid(plane_a,plane_b,grid_w,grid_h,1))return false;
                if(!run_grid(plane_b,plane_a,grid_w,grid_h,2))return false;
                grid_buf=plane_a;
            }
            if(!grid_buf){
                const float empty[1]={0.0f};
                grid_buf=gpu->upload(empty,sizeof(empty),error);
                if(!grid_buf)return false;
            }
            uint32_t lm[]={w,h,uint32_t(req.local_layers.size()),grid_w,grid_h};
            // The clarity plane only exists for the linear pipeline: the encoded
            // kernel keeps its four bindings, so pass the fifth only there.
            const std::vector<Arg> local_args = working_linear
                ? std::vector<Arg>{Arg::buf(current.buf),Arg::inline_bytes(lm,5),Arg::buf(layers_buf),
                                   Arg::buf(masks_buf),Arg::buf(grid_buf)}
                : std::vector<Arg>{Arg::buf(current.buf),Arg::inline_bytes(lm,4),Arg::buf(layers_buf),
                                   Arg::buf(masks_buf)};
            if(!gpu->dispatch(working_linear?"spk_view_local_linear":"spk_view_local_adjust",local_args,
                current.pixels(),error)||!gpu->node_barrier(error))return false;
            result.local_ms=ms(local_started);
            return true;
        };
        if(working_linear&&!apply_local())return false;
        if(!convert(transform,req.export_intent||working_linear,working_linear))return false;
        if(!working_linear&&!apply_local())return false;
        if(req.linear_output&&!linearize_target())return false;
        if(req.proof_long_edge){
            if(!req.export_intent||!transform.at("proof").is_object()){error="view: missing proof display transform";return false;}
            if(req.proof_local_fallback){
                if(!req.linear_output){
                    if(!quantize_proof(false))return false;
                    encode_mode=4;
                    if(!linearize_target())return false;
                }
                std::vector<float> pixels(current.elements());
                if(!gpu->read(current.buf.get(),0,pixels.data(),current.bytes(),error))return false;
                req.proof_local_fallback(pixels.data(),w,h);
                current.buf=gpu->upload(pixels.data(),current.bytes(),error);
                if(!current.valid())return false;
            }
            // Measure the actual export clipping in the target color space.
            // Resizing and conversion to the monitor space are display-only.
            if(!req.linear_output&&!quantize_proof(true))return false;
            if(req.proof_long_edge<std::max(w,h)){
                double scale=double(req.proof_long_edge)/std::max(w,h);
                w=std::max(1u,uint32_t(std::lround(w*scale)));h=std::max(1u,uint32_t(std::lround(h*scale)));
                const float p[]={.5f,.5f,1,1,1,0,float(current.h)/current.w};
                if(!resample(gpu,current,w,h,p,0,0,req.linear_output,error))return false;
            }
            if(!convert(transform.at("proof"),false,req.linear_output))return false;
            uint32_t counts[3]{};
            if(!gpu->read(stats.get(),0,counts,sizeof(counts),error))return false;
            result.moved_pixels=counts[0];result.clipped_pixels=counts[1];result.outside_pixels=counts[2];
            output_channels=4;bits=8;
        }
        const uint32_t stride = w;
        if (roi.width) {
            if (bits == 32 || output_channels != 4) { error="view: viewport requires RGBA"; return false; }
            w = roi.width;
            h = roi.height;
        }
        const auto pack_started = Clock::now();
        result.view_ms += ms(started);
        const size_t bytes=size_t(w)*h*output_channels*(bits/8);
        // Vulkan storage writes and buffer copies operate on complete words.
        // RGB8/RGB16 can have a partial final word; only its live bytes escape.
        const size_t padded_bytes=(bytes+3)&~size_t(3);
        gpu::BufferRef packed;
        if(bits==32){
            packed=current.buf;
        }else{
            packed=gpu->alloc(padded_bytes,error);if(!packed)return false;
            uint32_t pm[]={w*h,encode_mode,bits,output_channels,roi.width,stride,roi.y*stride+roi.x};
            const size_t jobs=output_channels==3?padded_bytes/4:size_t(w)*h;
            if(!gpu->dispatch("spk_view_pack",{Arg::buf(current.buf),Arg::inline_bytes(pm,7),Arg::buf(packed),Arg::buf(stats)},jobs,error))return false;
        }
        if(!gpu->flush(error))return false;
        // Only the packed result is needed from here. Drop the final float
        // plane before allocating its CPU output; the pool may reuse it, while
        // device_output keeps ownership of packed without a readback.
        result.pack_ms += ms(pack_started);
        const size_t finished_float_bytes=current.bytes();
        current={};stats.reset();
        result.post_ms=ms(started);
        result.width=w;result.height=h;result.source_width=print.w;result.source_height=print.h;
        if(device_output){device_output->w=w;device_output->h=h;device_output->c=2;device_output->buf=std::move(packed);return true;}
        // A large CPU readback should not overlap the now-idle float planes.
        // Keep packed (and every other live/cache handle) while returning the
        // unused scratch. Small previews retain their normal warm pool.
        if(!gpu->trim_idle_for_phase(finished_float_bytes,0,error))return false;
        result.post_ms=ms(started);
        auto read=Clock::now();
        uint8_t* sink_dst=req.pixel_sink?req.pixel_sink(req.pixel_sink_ctx,bytes,padded_bytes):nullptr;
        if(sink_dst){
            if(!gpu->read(packed.get(),0,sink_dst,padded_bytes,error))return false;
            result.used_pixel_sink=true;
        }else{
            result.pixels.resize(padded_bytes);
            if(!gpu->read(packed.get(),0,result.pixels.data(),padded_bytes,error))return false;
            result.pixels.resize(bytes);
        }
        result.pixel_bytes=bytes;
        result.readback_ms=ms(read);result.width=w;result.height=h;result.source_width=print.w;result.source_height=print.h;
        return true;
    }catch(const std::exception& e){error=e.what();return false;}
}
}
