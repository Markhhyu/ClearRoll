// Test-only include for a generated copy of pipeline.cpp.
// No path argument. Observation is off without the local fixture marker.
// The controller supplies a fresh working directory for each isolated process.
#pragma once
#include <array>
#include <bit>
#include <cstdio>
#include <cstring>
#include <map>
#include <mutex>
#include <vector>

namespace spk::scan_b2 {
static_assert(std::endian::native == std::endian::little && sizeof(float) == 4 && sizeof(double) == 8);

struct Setup {
    std::array<double,9> matrix;
    std::string scan, view, output;
};
static std::mutex lock;
static std::map<const void*,Setup> bindings;
static unsigned counter = 0;

bool enabled() {
    static const bool on = []() {
        auto* f = std::fopen("scan.active", "rb");
        if (!f) return false;
        char bytes[8]{};
        const auto n = std::fread(bytes, 1, sizeof(bytes), f);
        return std::fclose(f) == 0 && n == 7 && std::memcmp(bytes, "B2-READ", 7) == 0;
    }();
    return on;
}

void bind(const void* key, const double* packed, const std::string& scan,
          const std::string& view, const std::string& output) {
    if (!enabled()) return;
    std::lock_guard<std::mutex> guard(lock);
    auto& s = bindings[key];
    // The upload stores the transpose of the mathematical matrix.
    for (unsigned i=0;i<3;++i)
        for (unsigned j=0;j<3;++j) s.matrix[3*i+j]=packed[3*j+i];
    s.scan=scan;
    s.view=view;
    s.output=output;
}

bool sample(gpu::Gpu* gpu, const Image& im, const void* key, unsigned phase,
            unsigned flags, std::string& error) {
    if (!enabled()) return true;
    std::lock_guard<std::mutex> guard(lock);
    auto fail=[&](const char* why) {error=why;return false;};
    const bool chart=im.w==512 && im.h==480;
    if ((!chart && !(im.w==128 && im.h==128)) || im.c!=3 || !im.buf)
        return fail("scan dimensions");
    auto entry=bindings.find(key);
    if (entry==bindings.end() || counter>=16*8 || counter%8!=phase)
        return fail("scan matrix or stage order");
    const auto& s=entry->second;
    unsigned illum=s.scan=="D50"?50:s.scan=="D65"?65:0;
    unsigned view=s.view=="D50"?50:s.view=="D65"?65:s.view=="A"?1:0;
    if (!illum || !view || s.output!="ProPhoto RGB") return fail("scan pair or working space");
    std::vector<float> plane(im.elements());
    if (!gpu->flush(error) || !gpu->read(im.buf.get(),0,plane.data(),im.bytes(),error)) return false;

    std::vector<uint32_t> xy;
    std::vector<float> points;
    auto pick=[&](unsigned x,unsigned y) {
        xy.push_back(x); xy.push_back(y);
        auto offset=size_t(3)*(im.w*y+x);
        points.insert(points.end(),plane.data()+offset,plane.data()+offset+3);
    };
    if (chart) {
        for (unsigned dy:{0u,336u})
            for (unsigned y=24;y<144;y+=48)
                for (unsigned x=32;x<512;x+=64) pick(x,y+dy);
        pick(256,240);
    } else {
        pick(64,64);
    }
    const uint32_t header[]={counter/8,phase,im.w,im.h,flags,illum,view,uint32_t(points.size()/3)};
    char name[36];
    std::snprintf(name,sizeof(name),"scan-%03u-%u.dat",counter/8,phase);
    auto* f=std::fopen(name,"wbx");
    if (!f) return fail("scan exclusive output");
    const bool ok=std::fwrite(header,1,sizeof(header),f)==sizeof(header) &&
                  std::fwrite(s.matrix.data(),sizeof(double),9,f)==9 &&
                  std::fwrite(xy.data(),sizeof(uint32_t),xy.size(),f)==xy.size() &&
                  std::fwrite(points.data(),sizeof(float),points.size(),f)==points.size();
    if (std::fclose(f)!=0 || !ok) return fail("scan short write");
    ++counter;
    return true;
}
} // namespace spk::scan_b2
