// Call the archived assertion unchanged. Compile against each M-derived engine.
// Forward the archived test's view::render calls with the original arguments.
// This wrapper only records the return state. It never changes the result.
#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"
#include "pipeline/view.hpp"
#include "core/curves.hpp"

namespace spk::view {
static std::string events;
static std::string invalid;
static bool counted_render(spk_session* session, const Request& req, Result& result, std::string& error) {
    bool ok=render(session,req,result,error);
    events.push_back(ok?(result.print_cached?'1':'0'):'R');
    if(!ok) invalid=error;
    return ok;
}
}
#define render counted_render
#define main archived_dodge_burn_main
#include "cache_original.inc"
#undef main
#undef render
#include <filesystem>
#include <fstream>

namespace {
namespace fs = std::filesystem;

void write_bytes(const fs::path& name, const void* p, size_t count) {
    check(!fs::exists(name) && p && count, "unsafe capture");
    std::ofstream f(name, std::ios::out | std::ios::binary);
    f.write(static_cast<const char*>(p), std::streamsize(count));
    f.close();
    check(bool(f), "capture failed");
}
void write_json(const fs::path& name, const char* data) {
    check(data && *data, "empty details");
    write_bytes(name, data, std::strlen(data));
}
void capture(const std::string& resources, const fs::path& folder, bool stale) {
    constexpr uint32_t w=96, h=64;
    const std::vector<float> scene(size_t(w)*h*3, 0.18f);
    const auto grid=block_grid(16,12,2,5,2,4,1.5f);
    auto warm=open_session(resources,scene,w,h);
    auto cold=open_session(resources,scene,w,h);
    std::string err;
    auto set=[&](Session& s, bool active){
        check(spk::view::set_print_exposure_map(s.session.get(),"live",
              active?grid.data():nullptr,active?16:0,active?12:0,err),err);
    };
    auto req=pv2_request();
    auto draw=[&](Session& s, const char* geometry, const char* label, bool hit) {
        check(spk::Json::parse(geometry,req.geometry,err),err);
        spk::view::Result frame;
        check(spk::view::render(s.session.get(),req,frame,err),err);
        check(frame.width==w && frame.height==h && frame.pixels.size()==size_t(w)*h*8,
              "invalid RGBA16 geometry");
        check(frame.print_cached==hit, std::string("unexpected cache state: ")+label);
        write_bytes(folder/(std::string(label)+".u16"),frame.pixels.data(),frame.pixels.size());
        std::printf("%s %u %u %d\n",label,frame.width,frame.height,int(frame.print_cached));
        return frame.pixels;
    };
    constexpr auto flip=R"({"flipH":true})";
    write_json(folder/"warm_device.json",spk_capabilities(warm.engine.get()));
    write_json(folder/"cold_device.json",spk_capabilities(cold.engine.get()));
    write_bytes(folder/"grid.f32",grid.data(),grid.size()*sizeof(float));
    draw(warm,"{}","blank",false);
    auto blank=draw(warm,flip,"blank_flip",true);
    set(warm,true);
    auto start=draw(warm,"{}","initial",false);
    spk::view::Result rejected;
    check(spk::Json::parse(R"({"crop":{"x":0.5,"width":1}})",req.geometry,err),err);
    check(!spk::view::render(warm.session.get(),req,rejected,err),"invalid crop accepted");
    check(err.ends_with("view: crop extends outside source"),"unrelated crop failure");
    check(draw(warm,"{}","after_invalid",true)==start,"invalid geometry polluted cache");
    set(cold,false);
    check(draw(cold,flip,"cold_blank",false)==blank,"no-grid control changed");
    set(cold,true);
    auto ref=draw(cold,flip,"cold",false);
    check(ref!=blank,"invisible grid");
    set(warm,true);
    auto observed=draw(warm,flip,"warm",stale);
    check(draw(warm,flip,"again",true)==observed,"repeat drift");
    check((observed!=ref)==stale,"pixel result and stale hypothesis disagree");
    warm.session.reset();
    cold.session.reset();
    check(!spk_device_lost(warm.engine.get()) && !spk_device_lost(cold.engine.get()),"lost device");
    write_json(folder/"warm_end.json",spk_memory_report(warm.engine.get()));
    write_json(folder/"cold_end.json",spk_memory_report(cold.engine.get()));
    std::fflush(stdout);
}
}

int main(int argc,char** argv) {
    try {
        check(argc==5,"expected <M|C> <original|pixels> <resources> <new-folder>");
        const std::string arm=argv[1], test=argv[2], resources=argv[3];
        check((arm=="M"||arm=="C")&&(test=="original"||test=="pixels"),"arm or test");
        const fs::path output=argv[4];
        check(fs::create_directory(output),"output exists");
        fusion_enabled(false);
        set_env("SPEKTRAFILM_NODE_TIMINGS","1");
        if (test=="pixels") {
            capture(resources,output,arm=="M");
        } else {
            std::string failure;
            try { composition_cache(resources); }
            catch(const std::runtime_error& e){ failure=e.what(); }
            check(arm=="M"?failure==R"(stale print: {"flipH":true})":failure.empty(),
                  "unexpected original verdict: "+failure);
            std::string seq="010R1";
            if(arm=="M") {
                seq+="001";
            } else {
                for (int i=0;i<11;++i) seq+="000111";
                seq+="1101";
            }
            check(spk::view::events==seq,"wrong call order: "+spk::view::events);
            check(spk::view::invalid.ends_with("view: crop extends outside source"),"unexpected crop result");
            std::printf("%s %s\n",arm=="M"?"stale":"passed",seq.c_str());
        }
        return 0;
    } catch(const std::exception& e){
        std::fprintf(stderr,"capture rejected: %s\n",e.what());
        return 1;
    }
}
