// Desktop postprocess: exhaustive UNORM16 identity, independent numeric
// oracles, geometry orientation, and the actual session cache contract.
#include "pipeline/view_process.hpp"
#include "core/colour.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <memory>
#include <optional>
#include <stdexcept>
#ifdef _WIN32
#include <process.h>
#endif

using namespace spk;
namespace {
void check(bool ok,const std::string& why){if(!ok)throw std::runtime_error(why);}
Json json(const char* s){Json v;std::string e;check(Json::parse(s,v,e),e);return v;}
uint16_t value(const view::Result& r,size_t i){return uint16_t(r.pixels[2*i])|uint16_t(r.pixels[2*i+1])<<8;}
uint16_t quant(double x){return uint16_t(std::lround(std::clamp(x,0.,1.)*65535));}
void check_rgb(gpu::Gpu* gpu,const Image& packed,view::Request q,const Json& transform,const view::Result& rgba){
 std::string e;q.output_channels=3;
 for(bool sixteen:{true,false}){
  q.rgba16=sixteen;view::Result rgb;check(view::process(gpu,packed,q,transform,nullptr,0,rgb,e),e);
  const size_t n=size_t(rgba.width)*rgba.height;
  check(rgb.width==rgba.width&&rgb.height==rgba.height&&rgb.pixels.size()==n*3*(sixteen?2:1),"RGB packing exposed padding or changed dimensions");
  for(size_t p=0;p<n;++p)for(size_t c=0;c<3;++c){
   const uint16_t expected=value(rgba,p*4+c);
   if(sixteen)check(value(rgb,p*3+c)==expected,"RGB16 differs from RGBA16 with alpha removed");
   else check(rgb.pixels[p*3+c]==uint8_t((uint32_t(expected)*255u+32767u)/65535u),"RGB8 differs from exact RGBA16-to-8 rounding");
  }
 }
}
void cineon_tests(const std::string& resources){
 std::string e;std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(resources+"/vulkan",e));check(bool(gpu),e);
 constexpr uint32_t n=1024;std::vector<float> input(n*3),actual(n*3);std::array<float,42> p{};
 for(unsigned c=0;c<3;++c){p[3*c+c]=1;p[12+3*c+c]=1;p[21+3*c+c]=1;}
 p[9]=.1f;p[10]=-.05f;p[11]=.03f;p[31]=-17;p[32]=.78f;p[33]=280;p[34]=55;p[35]=.02f;p[36]=.08f;
 p[37]=685;p[38]=300;p[39]=1023;p[40]=.002f;p[41]=float(std::pow(10.,(95.-685)/300));
 for(unsigned i=0;i<n;++i)for(unsigned c=0;c<3;++c)input[3*i+c]=-4.f+float((i*(37+19*c))%1024)*7.f/1023;
 auto source=gpu->upload(input.data(),input.size()*4,e),out=gpu->alloc(input.size()*4,e);check(source&&out,e);
 size_t changed=0;
 for(bool compensate:{false,true}){
  p[30]=compensate?1.f:0.f;auto uniforms=gpu->upload(p.data(),sizeof(p),e);check(bool(uniforms),e);
  check(gpu->dispatch("spk_di_encode",{gpu::Arg::buf(source),gpu::Arg::buf(uniforms),gpu::Arg::inline_bytes(&n,1),gpu::Arg::buf(out)},n,e)&&gpu->flush(e)&&gpu->read(out.get(),0,actual.data(),actual.size()*4,e),e);
  for(unsigned i=0;i<n;++i){
   std::array<double,3> linear{},lms{};
   for(unsigned c=0;c<3;++c)linear[c]=(std::pow(10.,double(input[3*i+c]))-p[40])*std::pow(10.,p[9+c]);
   if(compensate){
    for(unsigned c=0;c<3;++c)lms[c]=std::cbrt(std::max(0.,linear[c]));
    double L=.2104542553*lms[0]+.793617785*lms[1]-.0040720468*lms[2];
    double a=1.9779984951*lms[0]-2.428592205*lms[1]+.4505937099*lms[2];
    double b=.0259040371*lms[0]+.7827717662*lms[1]-.808675766*lms[2];
    double C=std::hypot(a,b),h=std::atan2(b,a)*180/3.141592653589793,d=std::fmod(h-p[33]+540,360)-180;
    double w=std::abs(d)<p[34]?(1+std::cos(3.141592653589793*d/p[34]))*.5:0;
    double g=std::clamp((C-p[35])/(p[36]-p[35]),0.,1.);w*=g*g*(3-2*g);
    if(w>0){++changed;double h2=(h+w*p[31])*3.141592653589793/180,C2=C*(1+w*(p[32]-1));a=C2*std::cos(h2);b=C2*std::sin(h2);
     linear={L+.3963377774*a+.2158037573*b,L-.1055613458*a-.0638541728*b,L-.0894841775*a-1.291485548*b};
     for(auto& v:linear)v=v*v*v;
    }
   }
   for(unsigned c=0;c<3;++c){double expected=std::clamp((685+300*std::log10(std::max(0.,linear[c])*(1-p[41])+p[41]))/1023,0.,1.);
    check(std::abs(actual[3*i+c]-expected)<2e-5,"Cineon shader differs from double precision scalar reference");}
  }
 }
 check(changed>20,"Cineon test failed to exercise blue-sector compensation");source.reset();out.reset();gpu.reset();
 using Engine=std::unique_ptr<spk_engine,decltype(&spk_engine_destroy)>;using Session=std::unique_ptr<spk_session,decltype(&spk_session_release)>;
 Engine engine(spk_engine_create(resources.c_str(),nullptr),spk_engine_destroy);check(bool(engine),spk_last_error(nullptr));
 std::vector<float> pixels(17*11*3);for(size_t i=0;i<pixels.size();++i)pixels[i]=.015f+float(i%73)/97;
 spk_image image{pixels.data(),17,11,3};Session s(spk_open(engine.get(),&image,"{\"grain_active\":false,\"halation_active\":false,\"glare_active\":false,\"auto_exposure\":false}",nullptr),spk_session_release);check(bool(s),spk_last_error(engine.get()));
 view::Request q;q.target_space="ProPhoto RGB";q.rgba16=true;q.output_channels=3;view::Result before,after,raw;
 check(view::render(s.get(),q,before,e),e);q.cineon=true;q.adjustments=json("{\"exposure\":4,\"saturation\":80}");check(view::render(s.get(),q,raw,e),e);
 spk_result c{};char* meta=nullptr;check(spk_render_digital_intermediate(s.get(),&c,&meta)==SPK_OK,spk_last_error(engine.get()));
 check(c.width==raw.width&&c.height==raw.height&&raw.preview_width&&raw.preview_height,"DI dimensions/preview missing");
 for(unsigned y=0;y<c.height;++y)for(unsigned x=0;x<c.width;++x)for(unsigned k=0;k<3;++k)
  check(c.rgba16[(size_t(y)*c.row_stride_px+x)*4+k]==value(raw,(size_t(y)*c.width+x)*3+k),"direct Cineon export differs from C API or included Post-Dev");
 spk_result_free(&c);spk_string_free(meta);
 q.cineon=false;q.adjustments=Json::object();check(view::render(s.get(),q,after,e)&&after.print_cached&&after.pixels==before.pixels,"DI export changed editor print");
 check(spk_set_params(s.get(),"{\"digital_intermediate\":true}",nullptr)==SPK_OK,spk_last_error(engine.get()));
 check(view::render(s.get(),q,after,e),e);check(after.pixels!=raw.pixels,"DI canvas displayed raw log without shipped view LUT");
 std::ifstream cube(std::filesystem::path(resources)/"DI"/"SpektraLab DI view, Cineon to ProPhoto RGB.cube");std::string line;std::vector<std::array<double,3>> lut;
 while(std::getline(cube,line)){std::istringstream row(line);std::array<double,3> v;if(!(row>>v[0]>>v[1]>>v[2]))continue;
  for(auto& x:v){int exp;std::frexp(x,&exp);double step=std::ldexp(1.,std::max(-24,exp-11));x=std::nearbyint(x/step)*step;}lut.push_back(v);}
 check(lut.size()==65*65*65,"test could not load shipped DI cube");
 for(unsigned i=0;i<raw.width*raw.height;++i){unsigned lower[3];double fraction[3];
  for(unsigned c=0;c<3;++c){double coordinate=double(value(raw,3*i+c))/65535*64;lower[c]=unsigned(std::floor(coordinate));fraction[c]=coordinate-lower[c];}
  for(unsigned c=0;c<3;++c){double expected=0;
   for(unsigned corner=0;corner<8;++corner){unsigned ix[3];double weight=1;
    for(unsigned axis=0;axis<3;++axis){bool high=(corner>>axis)&1;ix[axis]=std::min(64u,lower[axis]+unsigned(high));weight*=high?fraction[axis]:1-fraction[axis];}
    expected+=lut[(ix[2]*65+ix[1])*65+ix[0]][c]*weight;}
   check(std::abs(int(value(after,3*i+c))-int(quant(expected)))<=2,"DI view differs from independently interpolated shipped half-float cube");
  }
 }
 std::puts("Cineon shader: 2048 reference pixels, blue compensation, dedicated raw codes, unmodified editor cache and DI view passed");
}
// Exercise the actual view path, comparing the fused look against the
// engine's double precision colour transforms rather than shader constants.
void look_tests(const std::string& resources) {
    std::string e;
    Blob blob; Colour colour;
    check(blob.open(resources+"/spektrafilm_constants.bin",e) && colour.init(blob,e),e);
    std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(resources+"/vulkan",e));
    check(bool(gpu),e);
    constexpr unsigned n = 17;
    std::vector<float> table;
    for (unsigned b=0;b<n;++b) for (unsigned g=0;g<n;++g) for (unsigned r=0;r<n;++r) {
        table.push_back(b/8.f-.5f);
        table.push_back(r/16.f);
        table.push_back(g/8.f);
    }
    std::vector<float> src(437*3);
    for (size_t i=0;i<src.size();++i) src[i]=float(int((i*17)%97)-20)/54.f;
    Image print;
    print.w=23; print.h=19; print.c=3;
    print.buf=gpu->upload_persistent(src.data(),src.size()*sizeof(float),e);
    check(bool(print.buf),e);
    const auto transform=json(R"({"source_color_space":"ProPhoto RGB","target_color_space":"ProPhoto RGB","target_cctf_mode":1})");
    view::Request q;
    q.process_version=view::ProcessVersion::Linear;
    q.output_channels=3; q.linear_output=true;
    q.adjustments=json(R"({"enabled":true})");
    view::Lut3DNode look{n,"linear","linear",{-1,0,-2},{2,1,2},table,0};
    view::Result out;
    auto run=[&](const view::Lut3DNode* lut) {
        q.look = lut ? std::make_shared<view::Lut3DNode>(*lut) : nullptr;
        return view::process(gpu.get(),print,q,transform,nullptr,0,out,e);
    };
    check(run(nullptr),e);
    const auto original=out.pixels;
    check(run(&look) && original==out.pixels,"0% LUT changed the output");
    check(original.size()==src.size()*4 && !std::memcmp(original.data(),src.data(),original.size()),"neutral PV2 changed pixels");

    const char* names[]={"linear","prophoto","srgb","display-p3"};
    const char* spaces[]={"ProPhoto RGB","ProPhoto RGB","sRGB","Display P3"};
    double worst=0;
    for (unsigned in=0;in<4;++in) for (unsigned dst=0;dst<4;++dst) {
        look.input=names[in]; look.output=names[dst]; look.strength=in==dst?37.f:100.f;
        Mat3 to_input, from_output;
        if (in>=2) check(colour.matrix_RGB_to_RGB(spaces[0],spaces[in],"CAT02",to_input,e),e);
        if (dst>=2) check(colour.matrix_RGB_to_RGB(spaces[dst],spaces[0],"CAT02",from_output,e),e);
        check(run(&look),e);
        std::vector<float> actual(src.size());
        check(out.pixels.size()==actual.size()*4,"LUT shape");
        std::memcpy(actual.data(),out.pixels.data(),out.pixels.size());
        for (size_t i=0;i<actual.size();i+=3) {
            double base[]={src[i],src[i+1],src[i+2]}, v[3], mapped[3];
            to_input.apply(base,v);
            for (int c=0;c<3;++c) {
                if (in) v[c]=colour.cctf_encode(v[c],spaces[in]);
                v[c]=std::clamp((v[c]-look.domain_min[c])/(look.domain_max[c]-look.domain_min[c]),0.,1.);
            }
            double code[]={2*v[2]-.5,v[0],2*v[1]};
            if (dst) for (auto& x:code) x=colour.cctf_decode(x,spaces[dst]);
            from_output.apply(code,mapped);
            for (int c=0;c<3;++c) {
                const double expected=base[c]+(mapped[c]-base[c])*look.strength/100;
                const double delta=std::abs(actual[i+c]-expected);
                check(delta<1e-4,"look LUT colour or domain mismatch");
                worst=std::max(worst,delta);
            }
        }
    }
    std::printf("PV2 LUT 16 encoding pairs x 437 pixels, peak %.9g\n",worst);
    look.input="cineon"; check(!run(&look),"ambiguous log input accepted");
    look.input="linear"; look.output="log3"; check(!run(&look),"ambiguous log output accepted");
    look.output="linear"; look.strength=101; check(!run(&look),"invalid strength accepted");
    look.strength=100; look.size=33; check(!run(&look),"short LUT accepted");
    look.size=n; look.domain_max[0]=-1; check(!run(&look),"collapsed domain accepted");
    look.domain_max[0]=2;
    q.process_version=view::ProcessVersion::Encoded;
    check(!run(&look),"PV1 accepted an active LUT");
}

void process_tests(const std::string& resources){
 std::string e;std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(resources+"/vulkan",e));check(bool(gpu),e);
 const uint32_t W=256,H=256;std::vector<uint16_t> px(size_t(W)*H*4);
 for(uint32_t i=0;i<W*H;++i){px[4*i]=uint16_t(i);px[4*i+1]=uint16_t(65535-i);px[4*i+2]=uint16_t((i*7919u)&65535u);px[4*i+3]=65535;}
 Image packed;packed.w=W;packed.h=H;packed.c=2;packed.buf=gpu->upload_persistent(px.data(),px.size()*2,e);check(bool(packed.buf),e);
 Json identity=json("{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"ProPhoto RGB\"}");
 view::Request q;q.rgba16=true;q.target_space="ProPhoto RGB";view::Result r;
 check(view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),e);
 check(r.pixels.size()==px.size()*2&&std::memcmp(r.pixels.data(),px.data(),r.pixels.size())==0,"all 65536 code values must survive neutral processing exactly");
 check_rgb(gpu.get(),packed,q,identity,r);
 // RGB8/RGB16 end mid-word for odd pixel counts; test every byte-tail class
 // and ensure the last live channel survives while padding remains private.
 for(uint32_t n:{1u,2u,3u,5u,7u,257u}){
  Image tiny; tiny.w=n;tiny.h=1;tiny.c=2;tiny.buf=gpu->upload_persistent(px.data(),size_t(n)*8,e);check(bool(tiny.buf),e);
  view::Result base;check(view::process(gpu.get(),tiny,q,identity,nullptr,0,base,e),e);
  check_rgb(gpu.get(),tiny,q,identity,base);
 }
 q.output_channels=2;check(!view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),"unsupported output channel count accepted");q.output_channels=4;
 q.adjustments=json("{\"exposure\":1}");
 check(view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),e);
 int maxerr=0;
 for(size_t i=0;i<px.size();++i)if(i%4!=3){double x=double(px[i])/65535;auto want=quant(std::pow(std::pow(x,2.2)*2,1/2.2));maxerr=std::max(maxerr,std::abs(int(value(r,i))-want));}
 check(maxerr<=3,"ProPhoto exposure CPU oracle exceeds 3 UNORM16 codes: "+std::to_string(maxerr));
 q.adjustments=json("{\"curves\":{\"rgb\":{\"points\":[[0,0.1],[1,0.9]]}}}");
 check(view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),e);maxerr=0;
 for(size_t i=0;i<px.size();++i)if(i%4!=3)maxerr=std::max(maxerr,std::abs(int(value(r,i))-quant(.1+.8*double(px[i])/65535)));
 check(maxerr<=2,"curve LUT interpolation exceeds 2 UNORM16 codes");
 q.adjustments=Json::object();q.geometry=json("{\"quarterTurns\":1}");
 check(view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),e);
 for(uint32_t y=0;y<H;++y)for(uint32_t x=0;x<W;++x)for(uint32_t c=0;c<4;++c)
   check(value(r,(y*W+x)*4+c)==px[((H-1-x)*W+y)*4+c],"quarter turn must preserve each source code");
 q.geometry=json("{\"crop\":{\"x\":0.25,\"y\":0,\"width\":0.5,\"height\":1}}");q.long_edge=128;
 check(view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),e);check(r.width==64&&r.height==128,"crop dimensions must precede long-edge resize");
 q.geometry=json("{\"crop\":{\"x\":0.9,\"width\":0.5}}");
 check(!view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),"invalid crop accepted");
 q.geometry=Json::object();q.long_edge=0;q.adjustments=json("{\"curves\":{\"red\":{\"points\":[[0.5,0],[0.4,1]]}}}");
 check(!view::process(gpu.get(),packed,q,identity,nullptr,0,r,e),"unordered curve accepted");
 q.adjustments=Json::object();
 Json transfer=json("{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"sRGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[1,0,0,0,1,0,0,0,1]}");
 check(view::process(gpu.get(),packed,q,transfer,nullptr,0,r,e),e);maxerr=0;
 for(size_t i=0;i<px.size();++i)if(i%4!=3){double x=double(px[i])/65535;double l=x<.03125?x/16:std::pow(x,1.8);double enc=l<=.0031308?12.92*l:1.055*std::pow(l,1/2.4)-.055;maxerr=std::max(maxerr,std::abs(int(value(r,i))-quant(enc)));}
 check(maxerr<=3,"GPU transfer functions differ from independent CPU oracle");
 transfer.set("matrix",json("[0,1,0,0,0,1,1,0,0]"));
 check(view::process(gpu.get(),packed,q,transfer,nullptr,0,r,e),e);maxerr=0;
 for(size_t i=0;i<px.size();++i)if(i%4!=3){size_t input=i-i%4+(i%4+1)%3;double x=double(px[input])/65535;double l=x<.03125?x/16:std::pow(x,1.8);double enc=l<=.0031308?12.92*l:1.055*std::pow(l,1/2.4)-.055;maxerr=std::max(maxerr,std::abs(int(value(r,i))-quant(enc)));}
 check(maxerr<=3,"asymmetric RGB transform matrix was transposed");
 check_rgb(gpu.get(),packed,q,transfer,r);
 q.adjustments=json("{\"exposure\":0.7,\"contrast\":13,\"saturation\":-27}");
 q.geometry=json("{\"crop\":{\"x\":0.2,\"y\":0.1,\"width\":0.6,\"height\":0.7},\"quarterTurns\":1}");q.long_edge=73;
 check(view::process(gpu.get(),packed,q,transfer,nullptr,0,r,e),e);
 check_rgb(gpu.get(),packed,q,transfer,r);
 std::puts("view pixels: exhaustive identity/RGB8/RGB16 packing, odd tails, grade, curves, geometry, validation, transfer passed");
}
void cache_tests(const std::string& resources){
 using Engine=std::unique_ptr<spk_engine,decltype(&spk_engine_destroy)>;Engine engine(spk_engine_create(resources.c_str(),nullptr),spk_engine_destroy);check(bool(engine),spk_last_error(nullptr));
 std::vector<float> px(32*24*3);for(size_t i=0;i<px.size();++i)px[i]=float(.01+.5*double(i%211)/211);
 spk_image image{px.data(),32,24,3};using Session=std::unique_ptr<spk_session,decltype(&spk_session_release)>;
 Session s(spk_open(engine.get(),&image,"{\"grain_active\":false,\"halation_active\":false,\"glare_active\":false,\"auto_exposure\":false}",nullptr),spk_session_release);check(bool(s),spk_last_error(engine.get()));
 view::Request q;q.rgba16=true;q.target_space="ProPhoto RGB";view::Result first,second;std::string e;
 check(view::render(s.get(),q,first,e),e);check(!first.print_cached,"first view unexpectedly cached");
 check(view::render(s.get(),q,second,e),e);check(second.print_cached&&first.pixels==second.pixels,"repeat did not preserve cached print");
 // WP-3D: Layer 2's white-balance eyedropper samples this same cached live
 // print -- one patch, not the frame -- so it has to agree with the capture
 // it reuses and must never redevelop the film for a click.
 view::Request eyepiece;eyepiece.process_version=view::ProcessVersion::Linear;eyepiece.tier="live";
 eyepiece.target_space="ProPhoto RGB";eyepiece.capture_linear_print=true;eyepiece.long_edge=0;
 view::Result print;check(view::render(s.get(),eyepiece,print,e),e);
 check(print.width>8&&print.height>8&&print.pixels.size()==size_t(print.width)*print.height*12,
       "live linear print is not packed RGB32F");
 check(view::render(s.get(),eyepiece,print,e)&&print.print_cached,"the second capture redeveloped the print");
 eyepiece.capture_linear_print=false;eyepiece.sample_linear_print=true;
 eyepiece.sample_x=.5;eyepiece.sample_y=.4;eyepiece.sample_radius=2;
 view::Result patch;check(view::render(s.get(),eyepiece,patch,e),e);
 check(patch.print_cached,"the eyedropper redeveloped a cached print");
 check(patch.width==print.width&&patch.height==print.height&&patch.sample_radius==2,
       "the eyedropper sampled another print than the viewport holds");
 {
  const float* whole=reinterpret_cast<const float*>(print.pixels.data());
  const int cx=std::min(int(patch.width)-1,int(.5*patch.width)),cy=std::min(int(patch.height)-1,int(.4*patch.height));
  double sum[3]{},pixels=0;
  for(int y=std::max(0,cy-2);y<=std::min(int(patch.height)-1,cy+2);++y)
   for(int x=std::max(0,cx-2);x<=std::min(int(patch.width)-1,cx+2);++x,++pixels)
    for(size_t c=0;c<3;++c)sum[c]+=whole[(size_t(y)*patch.width+size_t(x))*3+c];
  for(size_t c=0;c<3;++c)
   check(std::fabs(patch.sample_rgb[c]-sum[c]/pixels)<1e-6,"eyedropper patch mean differs from the captured print");
 }
 {
  view::Request encoded;encoded.sample_linear_print=true;encoded.target_space="ProPhoto RGB";
  view::Result refused;check(!view::render(s.get(),encoded,refused,e)&&e.find("live tier")!=std::string::npos,
        "encoded process-version sampling was not refused at the tier gate");
 }
 // Cold display switches must not build the export-only CAM16 tables.
 // Check the actual cache count rather than a hardware-dependent time limit.
 auto cam16_count=[&](){return json(spk_capabilities(engine.get())).at("backend").at("session_cache").at("setup_cam16").as_int();};
 const int tables_before=cam16_count();
 view::Result display[2];const char* spaces[]={"sRGB","Display P3"};
 for(size_t i=0;i<2;++i){q.target_space=spaces[i];check(view::render(s.get(),q,display[i],e),e);check(display[i].print_cached,"display switch redeveloped film");}
 check(cam16_count()==tables_before,"preview created an unused CAM16 setup table");
 // The lightweight metadata must yield exactly the old public off transform.
 // This separate upload is test-only; production keeps the source on its GPU.
 std::unique_ptr<gpu::Gpu> reference_gpu(gpu::Gpu::create_vulkan(resources+"/vulkan",e));check(bool(reference_gpu),e);
 Image packed;packed.w=first.width;packed.h=first.height;packed.c=2;
 packed.buf=reference_gpu->upload_persistent(first.pixels.data(),first.pixels.size(),e);check(bool(packed.buf),e);
 for(size_t i=0;i<2;++i){
  char* text=nullptr;const float* cmax=nullptr;uint32_t count=0;
  check(spk_output_transform(engine.get(),"ProPhoto RGB",spaces[i],"{\"algorithm\":\"off\"}",&text,&cmax,&count)==SPK_OK,spk_last_error(engine.get()));
  Json transform=json(text);spk_string_free(text);check(cmax&&count>0,"public off transform no longer supplies its promised CAM16 table");
  q.target_space=spaces[i];view::Result reference;
  check(view::process(reference_gpu.get(),packed,q,transform,cmax,count,reference,e),e);
  check(reference.pixels==display[i].pixels,"lightweight display transform differs from public off transform");
 }
 q.target_space="ProPhoto RGB";
 q.adjustments=json("{\"exposure\":0.5}");check(view::render(s.get(),q,second,e),e);check(second.print_cached&&first.pixels!=second.pixels,"grade should reuse print but alter pixels");
 q.adjustments=Json::object();spk_result legacy{};check(spk_reprint(s.get(),"full",&legacy)==SPK_OK,spk_last_error(engine.get()));
 check(view::render(s.get(),q,second,e),e);check(!second.print_cached,"legacy rendering did not invalidate view cache");
 check(second.pixels.size()==size_t(legacy.width)*legacy.height*8,"legacy dimensions differ");
 check(std::memcmp(second.pixels.data(),legacy.rgba16,second.pixels.size())==0,"neutral view differs from existing RGBA16 engine result");spk_result_free(&legacy);
 check(spk_set_params(s.get(),"{\"print_exposure\":0.5}",nullptr)==SPK_OK,spk_last_error(engine.get()));
 check(view::render(s.get(),q,second,e),e);check(!second.print_cached,"engine parameter change retained stale print");
 s.reset();engine.reset();check(!first.pixels.empty(),"CPU result lifetime lost");
 std::puts("view cache: reuse, display without CAM16 setup, exact public-transform parity, grade, legacy invalidation, byte parity, parameter invalidation and ownership passed");
}

void proof_tests(const std::string& resources){
 using Engine=std::unique_ptr<spk_engine,decltype(&spk_engine_destroy)>;Engine engine(spk_engine_create(resources.c_str(),nullptr),spk_engine_destroy);check(bool(engine),spk_last_error(nullptr));
 std::vector<float> px(37*29*3);for(size_t i=0;i<px.size();++i)px[i]=float(.001+.9*double((i*71)%251)/251);
 spk_image image{px.data(),37,29,3};using Session=std::unique_ptr<spk_session,decltype(&spk_session_release)>;
 Session s(spk_open(engine.get(),&image,"{\"grain_active\":false,\"halation_active\":false,\"glare_active\":false,\"auto_exposure\":false}",nullptr),spk_session_release);check(bool(s),spk_last_error(engine.get()));
 std::string e;Blob blob;Colour colour;check(blob.open(resources+"/spektrafilm_constants.bin",e)&&colour.init(blob,e),e);
 for(const char* space:{"sRGB","Display P3","ProPhoto RGB","Adobe RGB (1998)","ITU-R BT.2020"})for(bool sixteen:{false,true}){
  view::Request q;q.export_intent=true;q.output_channels=3;q.rgba16=sixteen;q.target_space=space;q.long_edge=23;
  q.adjustments=json("{\"exposure\":0.7,\"saturation\":35}");q.geometry=json("{\"quarterTurns\":1,\"crop\":{\"x\":0.1,\"y\":0.1,\"width\":0.8,\"height\":0.8}}");
  view::Result file,proof,repeat;check(view::render(s.get(),q,file,e),e);
  q.proof_long_edge=11;q.proof_display="sRGB";check(view::render(s.get(),q,proof,e),e);
  check(proof.print_cached&&proof.file_width==file.width&&proof.file_height==file.height,"proof changed full-tier film or recipe dimensions");
  check(std::max(proof.width,proof.height)==11&&proof.pixels.size()==size_t(proof.width)*proof.height*4,"proof exposed full-file pixel payload");
  check(proof.moved_pixels>=proof.outside_pixels&&proof.moved_pixels<=file.width*file.height&&proof.clipped_pixels<=file.width*file.height,"invalid full-file gamut statistics");
  Mat3 matrix;check(colour.matrix_RGB_to_RGB(space,"sRGB","CAT02",matrix,e),e);double m[9];matrix.to_row_major(m);
  auto sample=[&](uint32_t x,uint32_t y,int c){size_t i=(size_t(y)*file.width+x)*3+c;return sixteen?double(value(file,i))/65535:double(file.pixels[i])/255;};
  int worst=0;
  for(uint32_t y=0;y<proof.height;++y)for(uint32_t x=0;x<proof.width;++x){
   double fx=std::clamp((x+.5)*file.width/proof.width-.5,0.,double(file.width-1)),fy=std::clamp((y+.5)*file.height/proof.height-.5,0.,double(file.height-1));
   uint32_t x0=uint32_t(fx),y0=uint32_t(fy),x1=std::min(x0+1,file.width-1),y1=std::min(y0+1,file.height-1);double tx=fx-x0,ty=fy-y0,enc[3],linear[3];
   for(int c=0;c<3;++c){enc[c]=double(quant((sample(x0,y0,c)*(1-tx)+sample(x1,y0,c)*tx)*(1-ty)+(sample(x0,y1,c)*(1-tx)+sample(x1,y1,c)*tx)*ty))/65535;linear[c]=colour.cctf_decode(enc[c],space);}
   for(int c=0;c<3;++c){double out=std::string(space)=="sRGB"?enc[c]:colour.cctf_encode(m[c*3]*linear[0]+m[c*3+1]*linear[1]+m[c*3+2]*linear[2],"sRGB");
    auto expected=uint8_t((uint32_t(quant(out))*255+32767)/65535);worst=std::max(worst,std::abs(int(expected)-int(proof.pixels[(y*proof.width+x)*4+c])));}
  }
  check(worst<=2,std::string("proof differs from actual file pixel CPU oracle in ")+space+": "+std::to_string(worst));
  check(view::render(s.get(),q,repeat,e)&&repeat.pixels==proof.pixels&&repeat.moved_pixels==proof.moved_pixels&&repeat.outside_pixels==proof.outside_pixels,"repeat proof changed cached file or stats");
  q.proof_long_edge=7;check(view::render(s.get(),q,repeat,e),e);
  check(repeat.moved_pixels==proof.moved_pixels&&repeat.outside_pixels==proof.outside_pixels&&repeat.clipped_pixels==proof.clipped_pixels,"stats measured proof pixels instead of file pixels");
 }
 // A direct process oracle locks down export's lightness-disabled contract,
 // including same-space ProPhoto's chroma knee, separately from host proofing.
 view::Request neutral;neutral.rgba16=true;neutral.target_space="ProPhoto RGB";view::Result original;
 check(view::render(s.get(),neutral,original,e),e);
 std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(resources+"/vulkan",e));check(bool(gpu),e);
 Image packed;packed.w=original.width;packed.h=original.height;packed.c=2;packed.buf=gpu->upload_persistent(original.pixels.data(),original.pixels.size(),e);check(bool(packed.buf),e);
 for(const char* space:{"sRGB","ProPhoto RGB"}){
  char* text=nullptr;const float* cmax=nullptr;uint32_t n=0;
  check(spk_output_transform(engine.get(),"ProPhoto RGB",space,"{\"lightness_compression_active\":false}",&text,&cmax,&n)==SPK_OK,spk_last_error(engine.get()));Json transform=json(text);spk_string_free(text);
  view::Request q;q.rgba16=true;q.export_intent=true;q.target_space=space;view::Result reference,actual;
  check(view::process(gpu.get(),packed,q,transform,cmax,n,reference,e),e);check(view::render(s.get(),q,actual,e),e);
  check(actual.pixels==reference.pixels,"export applied a second lightness shoulder or skipped same-space chroma mapping");
 }
 std::puts("proof: five spaces, 8/16-bit actual-file CPU oracle, crop/resize order, tiny payload, cache, full-file stats and Mac export transform passed");
}

struct ScopedEnvironment {
 std::string name; std::optional<std::string> previous;
 ScopedEnvironment(const char* key,const std::string& value):name(key){
  if(const char* p=std::getenv(key))previous=p;
  set(value.c_str());
 }
 void set(const char* value){
#ifdef _WIN32
  _putenv_s(name.c_str(),value?value:"");
#else
  if(value)setenv(name.c_str(),value,1);else unsetenv(name.c_str());
#endif
 }
 ~ScopedEnvironment(){set(previous?previous->c_str():nullptr);}
};

size_t residency_files(){
#ifdef _WIN32
 const std::string prefix="clearroll-residency-"+std::to_string(_getpid())+"-";
 size_t n=0;
 for(const auto& entry:std::filesystem::directory_iterator(std::filesystem::temp_directory_path()))
  if(entry.path().filename().string().starts_with(prefix))++n;
 return n;
#else
 // tmpfile() unlinks immediately on POSIX; closure still owns its lifetime.
 return 0;
#endif
}

void residency_tests(const std::string& resources){
 using Engine=std::unique_ptr<spk_engine,decltype(&spk_engine_destroy)>;
 using Session=std::unique_ptr<spk_session,decltype(&spk_session_release)>;
 Engine engine(spk_engine_create(resources.c_str(),nullptr),spk_engine_destroy);check(bool(engine),spk_last_error(nullptr));
 const uint32_t w=960,h=640;std::vector<float> px(size_t(w)*h*3);
 for(size_t i=0;i<px.size();++i)px[i]=float(.02+.7*double((i*313)%997)/997);
 spk_image image{px.data(),w,h,3};
 // Keep the default random effects enabled: regeneration cannot satisfy the
 // byte comparison merely because the material parameters stayed identical.
 const char* params="{\"auto_exposure\":false,\"preview_long_edge\":800}";
 Session s(spk_open(engine.get(),&image,params,nullptr),spk_session_release);check(bool(s),spk_last_error(engine.get()));
 std::string e;view::Request q;q.rgba16=true;q.target_space="ProPhoto RGB";
 view::Result full_before,live_before,after;
 check(view::render(s.get(),q,full_before,e),e);q.tier="live";
 check(view::render(s.get(),q,live_before,e),e);
 auto ledger=[&](){return json(spk_memory_report(engine.get()));};
 const auto resident=ledger();
 const auto gpu_before=resident.at("persistent").at("bytes").as_double();
 const auto files_before=residency_files();
 // A mid-write error must leave all original GPU holdings and cached pixels.
 {
  ScopedEnvironment fail("SPK_TEST_RESIDENCY_FAILURE","write");
  check(!view::suspend(s.get(),e),"injected temporary-file write unexpectedly succeeded");
 }
 check(!view::suspended(s.get()),"failed suspend removed resident session");
 check(ledger().at("persistent").at("bytes").as_double()==gpu_before,"failed suspend leaked or dropped GPU data");
 check(residency_files()==files_before,"failed suspend leaked temporary file");
 check(view::render(s.get(),q,after,e)&&after.print_cached&&after.pixels==live_before.pixels,"failed suspend changed cached print");
#ifdef _WIN32
 {
  const auto missing=std::filesystem::temp_directory_path()/"spektralab-nonexistent-residency-test"/"missing";
  ScopedEnvironment temp("TMP",missing.string());
  check(!view::suspend(s.get(),e),"invalid temporary directory accepted");
 }
 check(!view::suspended(s.get())&&residency_files()==files_before,"temporary-directory failure damaged session");
#endif
 check(view::suspend(s.get(),e),e);check(view::suspend(s.get(),e),"suspend is not idempotent");
 check(view::suspended(s.get()),"suspended state not recorded");
 const auto on_disk=ledger();
 check(on_disk.at("suspended_bytes").as_double()>0,"disk bytes absent from memory ledger");
 check(on_disk.at("persistent").at("source_bytes").as_double()==0&&
       on_disk.at("persistent").at("cached_negative_bytes").as_double()==0&&
       on_disk.at("persistent").at("cached_view_bytes").as_double()==0,"image GPU references survived suspension");
 const auto gpu_suspended=on_disk.at("persistent").at("bytes").as_double();
 check(gpu_before-gpu_suspended==on_disk.at("suspended_bytes").as_double(),"source/full-tier alias duplicated or disk bytes counted as GPU bytes");
#ifdef _WIN32
 check(residency_files()==files_before+1,"suspend did not own exactly one temporary file");
#endif
 // A partial restore allocates/uploads one plane, then fails. It must free
 // those GPU allocations and leave the only exact snapshot available to retry.
 {
  ScopedEnvironment fail("SPK_TEST_RESIDENCY_FAILURE","read");
  check(!view::resume(s.get(),e),"injected restore read unexpectedly succeeded");
 }
 check(view::suspended(s.get()),"failed restore discarded disk snapshot");
 check(ledger().at("persistent").at("bytes").as_double()==gpu_suspended,"partial restore leaked GPU allocation");
 // No RAW source exists: restoration is entirely from the exact disk bytes.
 check(view::render(s.get(),q,after,e)&&after.print_cached&&after.pixels==live_before.pixels,"live random print changed across automatic restore");
 q.tier="full";
 check(view::render(s.get(),q,after,e)&&after.print_cached&&after.pixels==full_before.pixels,"full random print changed across restore");
 check(!view::suspended(s.get())&&view::resume(s.get(),e),"resume is not idempotent");
 check(residency_files()==files_before&&ledger().at("suspended_bytes").as_double()==0,"restored snapshot was not cleaned up");
 check(ledger().at("persistent").at("bytes").as_double()==gpu_before,"restore did not preserve source aliases/allocation sizes");
 // Retaining each pipeline must also preserve the next random realization.
 // A second session took the same full/live route and is the unchanged control.
 Session control(spk_open(engine.get(),&image,params,nullptr),spk_session_release);check(bool(control),spk_last_error(engine.get()));
 view::Result reference;q.tier="full";check(view::render(control.get(),q,reference,e),e);
 q.tier="live";check(view::render(control.get(),q,reference,e),e);
 spk_result next{},next_control{};
 check(spk_reprint(s.get(),"full",&next)==SPK_OK,spk_last_error(engine.get()));
 check(spk_reprint(control.get(),"full",&next_control)==SPK_OK,spk_last_error(engine.get()));
 const bool same=next.width==next_control.width&&next.height==next_control.height&&
  next.row_stride_px==next_control.row_stride_px&&
  std::memcmp(next.rgba16,next_control.rgba16,size_t(next.row_stride_px)*next.height*8)==0;
 spk_result_free(&next);spk_result_free(&next_control);
 check(same,"pipeline state/RNG changed across residency cycle");
 control.reset();check(view::suspend(s.get(),e),e);s.reset();
 check(residency_files()==files_before&&ledger().at("suspended_bytes").as_double()==0,"closing suspended session leaked temporary file");
 std::puts("view residency: exact random pixels, aliases, rollback, automatic restore, RNG continuation and suspended-close cleanup passed");
}

void local_adjust_tests(const std::string& resources){
 std::string e;std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(resources+"/vulkan",e));check(bool(gpu),e);
 Blob blob;Colour colour;check(blob.open(resources+"/spektrafilm_constants.bin",e)&&colour.init(blob,e),e);
 const uint32_t W=96,H=64;std::vector<uint16_t> px(size_t(W)*H*4);
 for(uint32_t y=0;y<H;++y)for(uint32_t x=0;x<W;++x){
  size_t i=size_t(y)*W+x;
  px[4*i]=uint16_t(((x*701+y*331)%65535));
  px[4*i+1]=uint16_t(((x*419+y*887)%65535));
  px[4*i+2]=uint16_t(((x*173+y*599)%65535));
  px[4*i+3]=65535;
 }
 Image packed;packed.w=W;packed.h=H;packed.c=2;
 packed.buf=gpu->upload_persistent(px.data(),px.size()*2,e);check(bool(packed.buf),e);

 auto cpu_ref_grade=[&](const std::vector<float>& lin_in,const std::vector<view::LocalLayer>& layers){
  auto clamp01=[](double v){return v<0.?0.:(v>1.?1.:v);};
  auto smooth01=[&](double v){double t=clamp01(v);return t*t*(3.-2.*t);};
  auto sample_grid=[&](const view::LocalLayer& l,double nx,double ny){
   if(l.mask_w==0||l.mask_h==0||l.mask_data.empty())return 0.0;
   double px_c=std::clamp(nx*double(l.mask_w)-0.5,0.0,double(l.mask_w-1));
   double py_c=std::clamp(ny*double(l.mask_h)-0.5,0.0,double(l.mask_h-1));
   uint32_t x0=uint32_t(px_c),y0=uint32_t(py_c);
   uint32_t x1=x0+1<l.mask_w?x0+1:x0,y1=y0+1<l.mask_h?y0+1:y0;
   double fx=px_c-double(x0),fy=py_c-double(y0);
   auto at=[&](uint32_t xx,uint32_t yy){return double(l.mask_data[size_t(yy)*l.mask_w+xx]);};
   return (at(x0,y0)*(1.-fx)+at(x1,y0)*fx)*(1.-fy)+(at(x0,y1)*(1.-fx)+at(x1,y1)*fx)*fy;
  };
  std::vector<float> out=lin_in;
  double aspect=double(W)/double(H);
  for(uint32_t y=0;y<H;++y)for(uint32_t x=0;x<W;++x){
   float* p=&out[(size_t(y)*W+x)*3];
   double nx=(double(x)+0.5)/double(W),ny=(double(y)+0.5)/double(H);
   for(const auto& l:layers){
    double weight=0.0;
    if(l.kind==0){
     double dx=l.x1-l.x0,dy=l.y1-l.y0,len2=dx*dx+dy*dy;
     double t=len2<1e-9?(nx>=l.x0?1.:0.):((nx-l.x0)*dx+(ny-l.y0)*dy)/len2;
     double fe=std::min(1.,std::max(double(l.feather),0.02));
     weight=smooth01((t-(1.-fe)/2.)/fe);
    }else if(l.kind==1){
     double safe_aspect=std::max(aspect,1e-4);
     double rx=std::max(double(l.radius),1e-3);
     double eff_ry=l.radius_y>0.f?std::max(double(l.radius_y),1e-3):rx/safe_aspect;
     double ry=std::max(eff_ry/safe_aspect,1e-5);
     double vx=nx-double(l.cx),vy=(ny-double(l.cy))/safe_aspect;
     double rad=double(l.angle)*(3.14159265358979323846/180.0);
     double cos_a=std::cos(rad),sin_a=std::sin(rad);
     double lx=vx*cos_a+vy*sin_a,ly=-vx*sin_a+vy*cos_a;
     double d=std::hypot(lx/rx,ly/ry);
     double edge=std::max(double(l.feather)*0.5,1e-3);
     weight=smooth01((1.-d)/edge);
    }else if(l.kind==2){
     double edge=std::max(double(l.feather),1e-3)*0.25;
     weight=smooth01(0.5+sample_grid(l,nx,ny)/(2.*edge));
    }else{
     weight=sample_grid(l,nx,ny);
    }
    if(l.invert)weight=1.-weight;
    if(weight<=1e-6)continue;
    if(l.exposure_ev!=0.f){float g=float(std::exp2(double(l.exposure_ev)*weight));p[0]*=g;p[1]*=g;p[2]*=g;}
    if(l.temperature!=0.f||l.tint!=0.f){
     double t=double(l.temperature)/100.*weight,g=double(l.tint)/100.*weight;
     p[0]=float(double(p[0])*(1.+0.25*t)*(1.+0.05*g));
     p[1]=float(double(p[1])*(1.-0.20*g));
     p[2]=float(double(p[2])*(1.-0.25*t)*(1.+0.05*g));
    }
    if(l.contrast!=0.f){
     double f=1.+double(l.contrast)/100.*weight;
     for(int c=0;c<3;++c)p[c]=float(0.18+(double(p[c])-0.18)*f);
    }
    if(l.highlights!=0.f||l.shadows!=0.f){
     double luma=0.2627*p[0]+0.6780*p[1]+0.0593*p[2];
     double hi=clamp01((luma-0.18)/(1.-0.18)),sh=1.-clamp01(luma/0.18);
     double f=(1.+double(l.highlights)/100.*weight*hi)*(1.+double(l.shadows)/100.*weight*sh);
     for(int c=0;c<3;++c)p[c]=float(double(p[c])*f);
    }
    if(l.saturation!=0.f){
     double luma=0.2627*p[0]+0.6780*p[1]+0.0593*p[2];
     double f=1.+double(l.saturation)/100.*weight;
     for(int c=0;c<3;++c)p[c]=float(luma+(double(p[c])-luma)*f);
    }
    for(int c=0;c<3;++c)if(p[c]<0.f)p[c]=0.f;
   }
  }
  return out;
 };

 std::vector<view::LocalLayer> layers(4);
 layers[0].kind=0;layers[0].x0=0.1f;layers[0].y0=0.15f;layers[0].x1=0.9f;layers[0].y1=0.85f;
 layers[0].feather=0.4f;layers[0].exposure_ev=0.65f;layers[0].temperature=22.f;layers[0].tint=-14.f;
 layers[1].kind=1;layers[1].cx=0.45f;layers[1].cy=0.55f;layers[1].radius=0.35f;layers[1].radius_y=0.22f;layers[1].angle=35.f;
 layers[1].feather=0.5f;layers[1].invert=true;layers[1].contrast=18.f;layers[1].saturation=-25.f;
 layers[2].kind=2;layers[2].feather=0.35f;layers[2].mask_w=24;layers[2].mask_h=16;
 layers[2].mask_data.resize(24*16);
 for(uint32_t y=0;y<16;++y)for(uint32_t x=0;x<24;++x){
  double dx=(x+0.5)/24.-0.5,dy=(y+0.5)/16.-0.5;
  layers[2].mask_data[y*24+x]=float(0.18-std::hypot(dx,dy));
 }
 layers[2].highlights=-30.f;layers[2].shadows=35.f;
 layers[3].kind=3;layers[3].invert=false;layers[3].mask_w=32;layers[3].mask_h=24;
 layers[3].mask_data.resize(32*24);
 for(uint32_t y=0;y<24;++y)for(uint32_t x=0;x<32;++x)
  layers[3].mask_data[y*32+x]=float(std::clamp(1.-std::hypot((x+0.5)/32.-0.3,(y+0.5)/24.-0.7)*2.5,0.,1.));
 layers[3].exposure_ev=-0.4f;layers[3].saturation=30.f;

 // Invalid >16 layers rejected.
 {
  view::Request bad;bad.local_layers.resize(17);bad.target_space="sRGB";
  Json tf=json("{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"sRGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[1,0,0,0,1,0,0,0,1]}");
  view::Result br;
  check(!view::process(gpu.get(),packed,bad,tf,nullptr,0,br,e),"more than 16 local layers accepted");
 }

 struct Case{const char* space;const char* tf;bool rgba16;uint32_t ch;};
 const Case cases[]={
  {"sRGB","{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"sRGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[1,0,0,0,1,0,0,0,1]}",false,4},
  {"sRGB","{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"sRGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[1,0,0,0,1,0,0,0,1]}",true,4},
  {"Display P3","{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"Display P3\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[0.8225,0.0332,0.0171,0.1774,0.9669,0.0724,0.0001,-0.0001,0.9105]}",true,4},
  {"ProPhoto RGB","{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"ProPhoto RGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":1,\"matrix\":[1,0,0,0,1,0,0,0,1]}",true,4},
  {"ProPhoto RGB","{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"ProPhoto RGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":1,\"matrix\":[1,0,0,0,1,0,0,0,1]}",true,3},
 };
 for(const auto& c:cases){
  Json tf=json(c.tf);
  view::Request base_q;base_q.target_space=c.space;base_q.rgba16=c.rgba16;base_q.output_channels=c.ch;
  view::Request ref_q=base_q;ref_q.rgba16=true;
  view::Request gpu_q=base_q;gpu_q.local_layers=layers;
  view::Result base_r,ref_r,gpu_r,bypass_r;
  check(view::process(gpu.get(),packed,base_q,tf,nullptr,0,base_r,e),e);
  check(view::process(gpu.get(),packed,ref_q,tf,nullptr,0,ref_r,e),e);
  check(view::process(gpu.get(),packed,base_q,tf,nullptr,0,bypass_r,e),e);
  check(base_r.pixels==bypass_r.pixels,"empty local_layers changed output");
  check(view::process(gpu.get(),packed,gpu_q,tf,nullptr,0,gpu_r,e),e);

  // Build CPU reference from 16-bit pre-pack pixels -> linear -> cpu_ref_grade -> encode.
  const size_t n=size_t(W)*H;
  std::vector<float> lin(n*3);
  for(size_t p=0;p<n;++p)for(uint32_t ch=0;ch<3;++ch){
   size_t idx=p*c.ch+ch;
   double enc=double(value(ref_r,idx))/65535.;
   lin[p*3+ch]=float(colour.cctf_decode(enc,c.space));
  }
  std::vector<float> graded=cpu_ref_grade(lin,layers);
  int maxerr=0;
  for(size_t p=0;p<n;++p)for(uint32_t ch=0;ch<3;++ch){
   double enc=colour.cctf_encode(double(graded[p*3+ch]),c.space);
   if(c.rgba16){
    int got=int(value(gpu_r,p*c.ch+ch));
    int want=int(quant(enc));
    maxerr=std::max(maxerr,std::abs(got-want));
   }else{
    int got=int(gpu_r.pixels[p*c.ch+ch]);
    int want=int(uint8_t((uint32_t(quant(enc))*255u+32767u)/65535u));
    maxerr=std::max(maxerr,std::abs(got-want));
   }
  }
  std::printf("local_adjust parity [%s %s ch=%u]: maxerr=%d\n",c.space,c.rgba16?"16b":"8b",c.ch,maxerr);
  const int limit=c.rgba16?3:1;
  check(maxerr<=limit,std::string("GPU local_adjust parity exceeded ")+std::to_string(limit)+" in "+c.space+": "+std::to_string(maxerr));
 }

 if(const char* bench=std::getenv("SPEKTRALAB_BENCH_LOCAL");bench&&std::strcmp(bench,"1")==0){
  const uint32_t BW=7028,BH=4688;
  std::vector<uint16_t> big(size_t(BW)*BH*4,32768);
  Image big_img;big_img.w=BW;big_img.h=BH;big_img.c=2;
  big_img.buf=gpu->upload_persistent(big.data(),big.size()*2,e);check(bool(big_img.buf),e);
  Json tf=json("{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"sRGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[1,0,0,0,1,0,0,0,1]}");
  view::Request q;q.target_space="sRGB";q.rgba16=true;q.output_channels=3;
  q.local_layers={layers[0],layers[1]};
  view::Result warm,timed;
  check(view::process(gpu.get(),big_img,q,tf,nullptr,0,warm,e),e);
  check(view::process(gpu.get(),big_img,q,tf,nullptr,0,timed,e),e);
  std::printf("BENCH 33MP (7028x4688, 2 layers): gpu_local_ms=%.2f ms (post_ms=%.2f ms)\n",timed.local_ms,timed.post_ms);
 }
 std::puts("local_adjust GPU shader: 4 layer kinds, sRGB/P3/ProPhoto identity, 8/16-bit RGB/RGBA parity and validation passed");
}

void pixel_sink_tests(const std::string& res){
 std::string e;
 std::unique_ptr<gpu::Gpu> gpu(gpu::Gpu::create_vulkan(res+"/vulkan",e));
 check(bool(gpu),e);
 const uint32_t W=63,H=47; // odd dimensions -> 3-channel RGB8 payload tests padded_bytes vs bytes!
 std::vector<uint16_t> px(size_t(W)*H*4);
 for(uint32_t y=0;y<H;++y)for(uint32_t x=0;x<W;++x){
  size_t i=size_t(y)*W+x;
  px[4*i]=uint16_t((x*701+y*331)%65535);
  px[4*i+1]=uint16_t((x*419+y*887)%65535);
  px[4*i+2]=uint16_t((x*173+y*599)%65535);
  px[4*i+3]=65535;
 }
 Image packed; packed.w=W; packed.h=H; packed.c=2;
 packed.buf=gpu->upload_persistent(px.data(),px.size()*2,e); check(bool(packed.buf),e);
 Json tf=json("{\"source_color_space\":\"ProPhoto RGB\",\"target_color_space\":\"sRGB\",\"source_cctf_mode\":1,\"target_cctf_mode\":0,\"matrix\":[1,0,0,0,1,0,0,0,1]}");

 struct SinkState {
  size_t bytes=0,padded=0;
  std::vector<uint8_t> buf;
  bool allow=true;
 };
 view::Request ref_q; ref_q.target_space="sRGB"; ref_q.output_channels=3; ref_q.rgba16=false;
 view::Result ref_r;
 check(view::process(gpu.get(),packed,ref_q,tf,nullptr,0,ref_r,e),e);

 SinkState st;
 view::Request sink_q=ref_q;
 sink_q.pixel_sink=[](void* ctx,size_t bytes,size_t padded)->uint8_t*{
  auto* state=static_cast<SinkState*>(ctx);
  state->bytes=bytes; state->padded=padded;
  if(!state->allow)return nullptr;
  state->buf.assign(padded,0xA5u);
  return state->buf.data();
 };
 sink_q.pixel_sink_ctx=&st;
 view::Result sink_r;
 check(view::process(gpu.get(),packed,sink_q,tf,nullptr,0,sink_r,e),e);
 check(sink_r.used_pixel_sink,"pixel_sink should be marked used");
 check(sink_r.pixels.empty(),"used pixel_sink should avoid Result::pixels allocation");
 check(st.bytes==ref_r.pixels.size(),"pixel_sink byte count mismatch");
 check(sink_r.pixel_bytes==ref_r.pixels.size(),"pixel_bytes mismatch");
 check(st.padded==((st.bytes+3u)&~size_t(3u)),"padded bytes mismatch");
 check(std::memcmp(st.buf.data(),ref_r.pixels.data(),st.bytes)==0,"pixel_sink bytes differ from CPU vector readback");

 SinkState fallback_st; fallback_st.allow=false;
 sink_q.pixel_sink_ctx=&fallback_st;
 view::Result fb_r;
 check(view::process(gpu.get(),packed,sink_q,tf,nullptr,0,fb_r,e),e);
 check(!fb_r.used_pixel_sink,"null pixel_sink must fall back cleanly");
 check(fb_r.pixels==ref_r.pixels,"fallback pixels differ");
 std::puts("view pixel_sink: direct readback bit parity and null fallback passed");
}
}
int main(int argc,char** argv){try{check(argc==2,"resource directory required");process_tests(argv[1]);look_tests(argv[1]);cache_tests(argv[1]);proof_tests(argv[1]);cineon_tests(argv[1]);residency_tests(argv[1]);local_adjust_tests(argv[1]);pixel_sink_tests(argv[1]);return 0;}catch(const std::exception& e){std::fprintf(stderr,"%s\n",e.what());return 1;}}
