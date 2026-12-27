// RAW-08. Existing host objects and the two guarded Vulkan calls from
// gpu_vulkan_lens_correct.cpp. Only linear synthetic planes are accepted.
#include "lens_kernels.hpp"
#include "lens_correction.hpp"
#include <bit>
#include <fstream>
#include <iomanip>
#include <iostream>

namespace {
using namespace spkhost;
static_assert(std::endian::native == std::endian::little && sizeof(float)==4 && sizeof(double)==8);
constexpr uint32_t W=384,H=256,N=W*H;
constexpr const char* glass[]={"Anchor 50mm f/4","Echo 50mm f/4","Delta 50mm f/4"};
constexpr const char* body="Fixture Body";
using Vec=std::vector<float>;
using Bits=std::vector<uint32_t>;

void check_status(bool ok,const char* what) {
    if (!ok) throw std::runtime_error(what);
}

Probe setup(int kind,int option,int orientation) {
    Probe p;
    p.kind=FileKind::Raw;
    p.width=orientation>=5 ? H:W;
    p.height=orientation>=5 ? W:H;
    p.metadata.orientation=orientation;
    p.metadata.model=body;
    p.metadata.lens=glass[0];
    p.metadata.focal_mm=50;
    p.metadata.aperture=4;
    if (option>=2) p.lens_selection=LensSelection{body,glass[option-2],50,4};
    p.lens_effects={option!=0&&(kind==1||kind==3),option!=0&&(kind==2||kind==3),
                    option!=0&&(kind==0||kind==3)};
    return p;
}

FloatImage read_plane(int kind,int orientation) {
    Vec original(3*N);
    std::ifstream f("scene-"+std::to_string(kind)+".bin",std::ios::binary);
    f.read(reinterpret_cast<char*>(original.data()),std::streamsize(original.size()*4));
    check_status(f.good() && f.peek()==EOF,"plane size");
    FloatImage a;
    a.width=orientation>=5?H:W;
    a.height=orientation>=5?W:H;
    a.raw_metadata.emplace();
    a.raw_metadata->colour_channels=3;
    a.raw_metadata->camera_to_output={1.25f,-.125f,-.125f,0,-.125f,1.25f,-.125f,0,-.125f,-.125f,1.25f,0};
    a.rgb.resize(N*3);
    a.clipped_pixels.assign(N/32,0);
    for(uint32_t y=0;y<H;++y) for(uint32_t x=0;x<W;++x) {
        auto q=displayed_d(x,y,W,H,orientation);
        auto idx=uint32_t(q[1])*a.width+uint32_t(q[0]);
        check_status(q[0]>=0 && q[0]<a.width && q[1]>=0 && q[1]<a.height,"permutation");
        for(uint32_t c=0;c<3;++c) {
            const float v=original[(y*W+x)*3+c];
            check_status(std::isfinite(v),"input");
            a.rgb[idx*3+c]=v;
        }
        if (kind==3 && ((47<=x&&x<=126&&32<=y&&y<=91)||(229<=x&&x<=299&&135<=y&&y<=203)))
            a.clipped_pixels[idx/32]|=uint32_t(1)<<(idx%32);
    }
    return a;
}

spk::view::LensCorrectParams parameters(const GpuLensParams& p) {
    spk::view::LensCorrectParams out;
    out.orientation=p.orientation;
    out.dist_model=p.dist_model;
    out.tca_model=p.tca_model;
    out.vig_model=p.vig_model;
    out.norm_scale=p.norm_scale;
    out.norm_unscale=p.norm_unscale;
    out.center_x=p.center_x;
    out.center_y=p.center_y;
    out.inv_scale=p.inv_scale;
    out.dist_terms=p.dist_terms;
    out.tca_terms=p.tca_terms;
    out.vig_terms=p.vig_terms;
    out.to_camera=p.to_camera;
    out.to_working=p.to_working;
    return out;
}

void negatives() {
    const auto input=read_plane(3,1);
    for(int i=0;i<4;++i) {
        auto p=setup(3,1,1);
        if(i==0)p.metadata.model="Outside Body";
        if(i==1)p.metadata.lens="Uncatalogued";
        if(i==2)p.metadata.model="Incompatible Body";
        if(i==3)p.metadata.focal_mm.reset();
        const auto info=inspect_lens(p);
        auto copy=input;
        std::string why;
        GpuLensPlan unused;
        check_status(!info.available && !info.applied && !info.reason.empty(),"invalid combination accepted");
        check_status(!correct_lens(copy,p,why) && !why.empty() && copy.rgb==input.rgb &&
                     copy.clipped_pixels==input.clipped_pixels,"unsafe refusal");
        why.clear();
        check_status(!prepare_lens_gpu(p,&*input.raw_metadata,unused,why) && !why.empty(),"invalid GPU plan");
    }
}

// Read public database control names or a local summary, never image files.
void catalog(const char* resources) {
    lens_database(std::filesystem::path(resources)/"lensfun"/"version_2");
    std::string camera,lens;
    double focal,aperture;
    int n=0;
    while(std::cin>>std::quoted(camera)>>std::quoted(lens)>>focal>>aperture) {
        check_status(++n<=256 && focal>0 && aperture>0,"catalog row");
        Probe p=setup(3,1,1);
        p.metadata.model=camera;
        p.metadata.lens=lens;
        p.metadata.focal_mm=focal;
        p.metadata.aperture=aperture;
        auto spec=inspect_lens(p);
        std::cout<<n<<'\t'<<spec.available<<'\t'<<spec.distortion<<'\t'<<spec.tca<<'\t'
                 <<spec.vignetting<<'\t'<<spec.applied<<'\t'<<spec.scale<<'\t'<<spec.profile
                 <<'\t'<<spec.reason<<'\n';
    }
    check_status(std::cin.eof() && n>0,"catalog coverage");
}

uint32_t flags(const LensCorrectionInfo& i) {
    return unsigned(i.distortion) | unsigned(i.tca)*2u | unsigned(i.vignetting)*4u;
}

void produce(int index,int kind,int option,int o,spk::gpu::Gpu* gpu,const std::string& nonce) {
    Probe request=setup(kind,option,o);
    auto input=read_plane(kind,o);
    auto info=inspect_lens(request);
    const int profile=option>=2 ? option-2:0;
    const auto mask=option==0?0u:(kind==0?4u:kind==1?1u:kind==2?2u:7u);
    check_status(info.available && !info.applied && info.profile==glass[profile] &&
              info.selection==(option>=2?"manual":"auto") && flags(info)==mask &&
              info.focus_distance_assumed && info.focus_distance_m==1000,"profile");
    if(option>=2) check_status(info.requested_camera==body && info.requested_lens==glass[profile] &&
        info.requested_aperture==4 && info.requested_focal_mm==50,"manual request");
    std::string why;
    GpuLensPlan plan;
    check_status(prepare_lens_gpu(request,&*input.raw_metadata,plan,why),"plan");
    const auto p=parameters(plan.params);
    check_status(plan.info.applied==(option!=0) && flags(plan.info)==mask &&
              plan.info.profile==info.profile && plan.info.scale==info.scale &&
              std::isfinite(info.scale) && info.scale>0,"GPU status");
    check_status(p.dist_model==((mask&1)?2u:0u) && p.tca_model==((mask&2)?1u:0u) &&
              p.vig_model==((mask&4)?1u:0u) && (!option||p.orientation==o) &&
              std::abs(p.inv_scale*info.scale-1.)<2.e-7,"payload");

    auto output=input;
    double peak=0;
    int calls=0;
    if(!gpu) {
        check_status(correct_lens(output,request,why) && request.metadata.lens_correction.has_value(),"CPU");
        const auto& status=*request.metadata.lens_correction;
        check_status(status.applied==(option!=0) && flags(status)==mask && status.profile==info.profile &&
                     status.scale==info.scale && status.selection==info.selection,"CPU status");
    } else if(option) {
        Vec ref; Bits marks;
        cpu_lens_oracle(input.rgb,input.clipped_pixels,input.width,input.height,p,ref,marks);
        output.rgb.clear();
        output.clipped_pixels.clear();
        run_gpu_passes(gpu,input.rgb,input.clipped_pixels,input.width,input.height,p,
                       output.rgb,output.clipped_pixels);
        calls=int(p.vig_model||p.tca_model)+int(p.dist_model||p.tca_model||p.inv_scale!=1.f);
        check_status(ref.size()==3*N && output.rgb.size()==ref.size() && marks==output.clipped_pixels,
                     "GPU mask or size");
        for(size_t i=0;i<ref.size();++i) {
            check_status(std::isfinite(ref[i]),"reference");
            peak=std::max(peak,std::abs(double(output.rgb[i])-ref[i]));
        }
        check_status(peak<=2e-5 && !gpu->device_lost(),"GPU oracle");
    }
    check_status(output.rgb.size()==3*N && output.clipped_pixels.size()==N/32 &&
                 output.width==input.width && output.height==input.height,"frame size");
    check_status(option ? output.rgb!=input.rgb :
         (std::memcmp(output.rgb.data(),input.rgb.data(),3*N*4)==0 && output.clipped_pixels==input.clipped_pixels),
         "bypass or active identity");
    for(float v:output.rgb)check_status(std::isfinite(v),"frame nonfinite");
    uint32_t hdr[]={0x3830494c,1u,uint32_t(gpu!=nullptr),uint32_t(index),uint32_t(kind),
         uint32_t(option),uint32_t(o),output.width,output.height,flags(info),uint32_t(calls),
         uint32_t(profile),uint32_t(option>=2),p.dist_model,p.tca_model,p.vig_model};
    double real[]={info.scale,peak,p.inv_scale,p.norm_scale,p.center_x,p.center_y};
    auto name="lens-"+std::to_string(index)+".bin";
    auto* file=std::fopen(name.c_str(),"wbx");
    check_status(file!=nullptr,"exclusive");
    const bool ok=std::fwrite(hdr,1,sizeof(hdr),file)==sizeof(hdr) &&
        std::fwrite(real,1,sizeof(real),file)==sizeof(real) && std::fwrite(nonce.data(),1,32,file)==32 &&
        std::fwrite(output.rgb.data(),4,N*3,file)==N*3 &&
        std::fwrite(output.clipped_pixels.data(),4,N/32,file)==N/32;
    check_status(std::fclose(file)==0 && ok,"write");
    std::cout<<"frame "<<index<<" "<<kind<<" "<<option<<" "<<o<<" "<<calls<<"\n"<<std::flush;
}

} // namespace

int main(int argc,char** argv) try {
    std::cout<<std::setprecision(17);
    check_status(argc==4,"mode resources receipt");
    const std::string mode=argv[1],nonce=argv[3];
    check_status(nonce.size()==32 && nonce.find_first_not_of("0123456789abcdef")==std::string::npos,"nonce");
    if(mode=="catalog") {catalog(argv[2]);return 0;}
    check_status(mode=="cpu"||mode=="gpu","mode");
    lens_database("db");
    negatives();
    std::cout<<"begin "<<mode<<" "<<nonce<<" reject 4\n";
    std::unique_ptr<spk::gpu::Gpu> device;
    if(mode=="gpu") {
        std::string err;
        device.reset(spk::gpu::Gpu::create_vulkan(std::string(argv[2])+"/vulkan",err));
        check_status(device && !device->device_lost() && device->vulkan_api_version() &&
                     std::string(device->vulkan_api_version())=="1.2" && device->check_math_mode(err),
                     "device");
        std::cout<<"Vulkan 1.2 "<<device->device_name()<<"\n";
    }
    int index=0;
    for(int s=0;s<3;++s) {
        for(int m=0;m<5;++m)produce(index++,s,m,1,device.get(),nonce);
        for(int o=2;o<=8;++o)produce(index++,s,1,o,device.get(),nonce);
    }
    for(int o=1;o<=8;++o)produce(index++,3,1,o,device.get(),nonce);
    if(device) {
        auto audit=device->pool_stats().audit;
        check_status(!audit.pending_held && !audit.over_releases && !audit.reclaim_while_encoding &&
                     !audit.live_underflows && !device->device_lost(),"pool");
        device.reset();
    }
    check_status(index==44,"count");
    std::cout<<"end "<<index<<" "<<nonce<<"\n";
    return 0;
} catch(const std::exception& error) {
    std::cerr<<"stopped "<<error.what()<<"\n";
    return 2;
}
