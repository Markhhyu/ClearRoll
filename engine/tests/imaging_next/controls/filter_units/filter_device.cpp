// B2, archived release libraries only. C computes native constants.
// U calls the ordinary public API. W records dispatch inputs from a separate
// stage walk. Compare W to U at every packed pixel before attributing a change.
#include <spektrafilm/spk_engine.h>
#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"

#include <bit>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <map>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
using namespace spk;
using gpu::Arg;
using gpu::Buffer;
using gpu::BufferRef;
using gpu::Gpu;
using gpu::PoolStats;
constexpr uint32_t w = 64, h = 64, n = w * h;
std::string error;

void require(bool ok, const std::string& what) {
    if (!ok) throw std::runtime_error(what);
}
std::string input(const std::string& file) {
    std::ifstream f(file, std::ios::binary);
    require(bool(f), "missing input");
    return {std::istreambuf_iterator<char>(f), {}};
}
Json parse(const std::string& text) {
    Json j;
    require(!text.empty() && text.find('\0') == std::string::npos &&
            Json::parse(text, j, error), error);
    return j;
}
void save(const std::string& dest, const void* ptr, size_t bytes) {
    require(ptr && bytes, "empty");
    auto* f = std::fopen(dest.c_str(), "wbx");
    require(f != nullptr, "exclusive output");
    size_t count = std::fwrite(ptr, 1, bytes, f);
    require(std::fclose(f) == 0 && count == bytes, "short write");
}
void save(const std::string& dest, const std::string& text) {
    save(dest, text.data(), text.size());
}
void vec(const std::string& dest, const Vec& data, size_t count) {
    require(data.size() == count, "wavelength grid");
    save(dest, data.data(), sizeof(double) * count);
}

struct Stock {
    Colour colour;
    Blob blob;
    SetupCache cache;
    std::string dir;
    Json db;
    explicit Stock(const std::string& resources) : dir(resources) {
        require(blob.open(dir + "/spektrafilm_constants.bin", error) &&
                colour.init(blob, error) && cache.set_resources_dir(dir, error), error);
        db = parse(input(dir + "/neutral_print_filters.json"));
    }
    void load(Params& p, const std::string& text, const std::string& folder) {
        const auto delta = parse(text);
        std::string field;
        require(validate_delta(delta, error, field), error);
        require(init_params(dir, delta.at("film_stock").as_string(),
                            delta.at("print_stock").as_string(), db, p, error), error);
        apply_delta(p, delta);
        p.settings.working_precision = "float32";
        require(digest(p, db, error), error);
        apply_stock_grain_calibration(p);
        apply_stock_grain_structure(p);
        const auto& a = p.enlarger;
        require(p.film.info.stock == "kodak_vision3_50d" && p.print.info.stock == "kodak_2383" &&
                p.settings.rgb_to_raw_method == "hanatos2025" && p.camera.ssf_profile == "off" &&
                p.camera.exposure_compensation_ev == 0 && a.illuminant == "TH-KG3" &&
                a.print_exposure_compensation && a.normalize_print_exposure &&
                p.settings.neutral_print_filters_from_database && a.print_exposure == 1 &&
                a.preflash_exposure == 0, "assumptions");
        save(folder+"params.json", read_params(p).dump());
    }
    void constants(const Params& p, const std::string& d) {
        Vec sensitivity, lamp, head;
        require(film_sensitivity(colour, blob, p.film, p.camera, sensitivity, error), error);
        std::shared_ptr<const Vec> lut;
        size_t side = 0;
        require(cache.tc_lut(colour, blob, p.film, p.settings, p.io.input_gamut_compress,
                             sensitivity, lut, side, error, p.film_render.fuji_fourth_layer), error);
        const auto& a = p.enlarger;
        PrintConstants pc;
        require(std::string(kMidgrayProbeColourSpace) == "sRGB" &&
                print_constants(colour, blob, p, *lut, side, pc, error) && pc.has_comp, error);
        require(standard_illuminant(colour, blob, a.illuminant, lamp, error), error);
        dichroic_filters(a.dichroics, colour.wavelengths(), head);
        double neutral[3] = {a.c_filter_neutral, a.m_filter_neutral, a.y_filter_neutral};
        save(d+"neutral.f64",neutral,sizeof(neutral));
        vec(d+"white.f64",lamp,81);
        vec(d+"head.f64",head,243);
        vec(d+"light.f64",pc.print_illuminant,81);
        vec(d+"density.f64",pc.density_spectral_midgray,81);
        vec(d+"comp.f64",pc.density_spectral_midgray_comp,81);
        vec(d+"paper.f64",pc.paper_sensitivity,243);
        vec(d+"ixs.f64",pc.spectral.illum_x_sens,243);
        save(d+"gain.f64",pc.gain,sizeof(pc.gain));
        save(d+"offset.f64",pc.offset,sizeof(pc.offset));
    }
};

struct Result {
    spk_result r{};
    ~Result() { spk_result_free(&r); }
};
void render(spk_engine* engine, std::vector<float>& scene, const std::string& recipe,
            const std::string& d) {
    spk_image im{scene.data(), w, h, 3};
    char* raw = nullptr;
    auto record = [&](bool ok, const char* name) {
        std::unique_ptr<char, decltype(&spk_string_free)> text(raw, spk_string_free);
        raw = nullptr;
        require(ok && text, name);
        save(d+name, std::string(text.get()));
    };
    std::unique_ptr<spk_session, decltype(&spk_session_release)> s(
        spk_open(engine, &im, recipe.c_str(), &raw), spk_session_release);
    record(bool(s), "open.json");
    record(spk_get_params(s.get(), &raw) == SPK_OK, "params.json");
    Result frame;
    auto& r = frame.r;
    require(spk_render(s.get(), "full", &r) == SPK_OK && r.texture && r.rgba16 &&
            r.width == w && r.height == h && r.row_stride_px == w &&
            !r.negative_was_cached && !r.reprint && r.progress_id[0] == 'p', "frame");
    record(spk_progress(s.get(), r.progress_id, &raw) == SPK_OK, "progress.json");
    record(spk_get_params(s.get(), &raw) == SPK_OK, "after.json");
    save(d+"pixel.u16",r.rgba16,n*4*sizeof(uint16_t));
    require(!spk_device_lost(engine), "device lost");
}

// No allocation is retained. Match each inline constant or host-side upload
// to the actual input argument of this print dispatch. No read of a pending
// GPU buffer and no extra flush inside the pipeline.
struct Observer final : Gpu {
    Gpu& out;
    std::string d;
    bool mini;
    unsigned prints = 0;
    std::map<Buffer*, std::vector<float>> exposure, ixs;
    Observer(Gpu& gpu, const std::string& folder, bool tab) : out(gpu), d(folder), mini(tab) {}
#include "filter_forward.inc"
    BufferRef upload(const void* data, size_t bytes, std::string& err) override {
        auto b = out.upload(data, bytes, err);
        if (b) {
            exposure.erase(b.get());
            if (data && bytes == 9 * sizeof(float)) {
                auto& v = exposure[b.get()];
                v.resize(9);
                std::memcpy(v.data(), data, bytes);
            }
        }
        return b;
    }
    BufferRef upload_persistent_f32(const double* data, size_t count, std::string& err) override {
        auto b = out.upload_persistent_f32(data, count, err);
        if (b) {
            ixs.erase(b.get());
            if (count == 243 && data) ixs[b.get()] = std::vector<float>(data, data+count);
        }
        return b;
    }
    bool dispatch(const char* name, const std::vector<Arg>& a, size_t threads,
                  std::string& err) override {
        const std::string key(name);
        bool lut = key=="spk_minilab_image" || key=="spk_minilab";
        if (lut || key=="spk_print_expose_develop") {
            require(lut==mini && ++prints==1 && threads==n && a.size()==(mini?13:10),
                    "unexpected print node");
            const auto& meta = a[mini?5:8];
            uint32_t data[4]{};
            require(meta.bytes && !meta.buffer && meta.size==sizeof(uint32_t)*(mini?4:3),
                    "metadata");
            std::memcpy(data,meta.bytes,meta.size);
            require(data[0]==n && data[1]==81 && data[2]>1 && (!mini || data[3]==65), "grid");
            save(d+"kernel",key);
            save(d+"meta.u32",data,meta.size);
            if (lut) {
                require(a[4].bytes && !a[4].buffer && a[4].size==6*sizeof(float),"table ratio");
                save(d+"ep.f32",a[4].bytes,a[4].size);
            } else {
                require(a[4].buffer && a[3].buffer && !a[4].bytes && !a[3].bytes &&
                        exposure.count(a[4].buffer) && ixs.count(a[3].buffer), "optical inputs");
                const auto& t = exposure.at(a[4].buffer);
                save(d+"ep.f32",t.data(),6*sizeof(float));
                save(d+"k.f32",t.data()+6,3*sizeof(float));
                save(d+"ixs.f32",ixs.at(a[3].buffer).data(),243*sizeof(float));
            }
        }
        return out.dispatch(name,a,threads,err);
    }
};

void observe(Stock& stock, Gpu& gpu, const Params& p, const std::string& d,
             const std::vector<float>& scene, bool mini) {
    Observer spy(gpu,d,mini);
    Pipeline pipe(&spy,&stock.colour,&stock.blob,&stock.cache);
    require(pipe.build(p,error) && pipe.minilab_active()==mini, "print setup");
    gpu.begin_frame();
    Image source, neg, rgb;
    source.w=w; source.h=h; source.c=3;
    source.buf=gpu.upload(scene.data(),source.bytes(),error);
    require(bool(source.buf),error);
    pipe.set_source_shape(w,h,w,h);
    require(pipe.run_film(source,neg,nullptr,error) && pipe.run_print(neg,rgb,nullptr,error),error);
    require(spy.prints==1, "no print");
    const uint32_t meta[3] = {n,w,w};
    std::vector<uint16_t> pixels(n*4);
    size_t bytes=pixels.size()*sizeof(uint16_t);
    auto packed=gpu.alloc(bytes,error);
    require(bool(packed) && gpu.dispatch("spk_to_rgba16",
            {Arg::buf(rgb.buf),Arg::inline_bytes(meta,3),Arg::buf(packed)},n,error) &&
            gpu.flush(error) && gpu.read(packed.get(),0,pixels.data(),bytes,error),error);
    save(d+"pixel.u16",pixels.data(),bytes);
    auto plane=[&](const Image& im,const char* file) {
        require(im.w==w && im.h==h && im.c==3 && im.buf,"plane");
        std::vector<float> data(im.elements());
        require(gpu.read(im.buf.get(),0,data.data(),im.bytes(),error),error);
        save(d+file,data.data(),im.bytes());
    };
    plane(neg,"neg.f32");
    plane(rgb,"rgb.f32");
    gpu.end_frame();
}
} // namespace

int main(int argc,char** argv) try {
    static_assert(std::endian::native==std::endian::little && sizeof(float)==4 && sizeof(double)==8);
    require(argc==4, "filter_device <resources> <role> <nonce> inside prepared directory");
    const std::string role=argv[2], nonce=argv[3], dir=argv[1];
    const bool constants=role=="C", walk=role=="WO" || role=="WM";
    const bool api=role.size()==3 && role[0]=='U' && role[1]>='0' && role[1]<='5' &&
                   (role[2]=='M'||role[2]=='O');
    require((constants||api||walk) && nonce.size()==32, "role");
    const bool mini=role.back()!='O';
    const auto* ot=std::getenv("SPK_V2_REFERENCE_OPTICAL");
    const auto* timing=std::getenv("SPEKTRAFILM_NODE_TIMINGS");
    require((mini?!ot:(ot && std::string(ot)=="1")) && timing && std::string(timing)=="1","path");
    std::unique_ptr<spk_engine,decltype(&spk_engine_destroy)> engine(nullptr,spk_engine_destroy);
    std::unique_ptr<Gpu> gpu;
    std::unique_ptr<Stock> stock;
    std::vector<float> scene(n*3);
    if (!constants) {
        const auto bytes=input("scene.f32");
        require(bytes.size()==scene.size()*sizeof(float),"scene");
        std::memcpy(scene.data(),bytes.data(),bytes.size());
    }
    if (api) {
        engine.reset(spk_engine_create(dir.c_str(),nullptr));
        require(bool(engine),"engine");
        const auto* info=spk_capabilities(engine.get());
        require(info,"device info");
        save("backend.json",std::string(info));
    } else {
        stock=std::make_unique<Stock>(dir);
        if (walk) {
            gpu.reset(Gpu::create_vulkan(dir+"/vulkan",error));
            require(gpu && gpu->vulkan_api_version(),error);
            Json info=Json::object();
            info.set("api",Json(std::string(gpu->vulkan_api_version())));
            info.set("gpu",Json(gpu->device_name()));
            save("backend.json",info.dump());
        }
    }
    std::string order;
    const int count=constants?112:48;
    for (int i=0;i<count;++i) {
        const int id=api && role[1]=='5'?47-i:i;
        if (api && role[1]!='0' && role[1]!='5' && id>=8 && (id<28||id>=40)) continue;
        char sub[12];
        std::snprintf(sub,sizeof(sub),"%03d/",id);
        const std::string d=sub;
        const auto text=input(d+"in.json");
        if (api) {
            render(engine.get(),scene,text,d);
            require(!spk_device_lost(engine.get()),"close");
        } else {
            Params p;
            stock->load(p,text,d);
            if (walk) observe(*stock,*gpu,p,d,scene,mini);
            else stock->constants(p,d);
        }
        order+=d+"\n";
    }
    stock.reset();
    gpu.reset();
    engine.reset();
    save("sequence",order);
    std::cout << role << " " << nonce << '\n';
    return 0;
} catch (const std::exception& ex) {
    std::cerr << "filter harness failed: " << ex.what() << '\n';
    return 1;
}
