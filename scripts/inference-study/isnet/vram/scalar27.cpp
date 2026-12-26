// CPU-only interpretation of two FIR commands. No Vulkan execution, driver
// allocation, asynchronous queue or product cache is represented here.
#include <recorder27.hpp>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <map>
#include <set>

namespace {
using namespace spk;
using namespace spk::gpu;
using Words = std::vector<float>;
using Passes = std::array<Words, 2>;
constexpr double sigma[] = {0.5, 1.25, 2.99999};
constexpr float mix[] = {.2f, .3f, .4f};

void require(bool ok) {
    if (!ok) throw std::logic_error("FIR recorder");
}
bool equal(const Words& a, const Words& b) {
    return a.size() == b.size() && !a.empty()
        && std::memcmp(a.data(), b.data(), a.size()*sizeof(float)) == 0;
}
void parity(const Passes& a, const Passes& b) {
    for (const auto& words : a)
        require(std::all_of(words.begin(), words.end(), [](float v) { return std::isfinite(v); }));
    require(equal(a[0], b[0]) && equal(a[1], b[1]));
}

Words coefficients() {
    Words table(57, 0);
    constexpr int radii[] = {2, 4, 9};
    for (int c = 0; c < 3; ++c) {
        double total = 0, taps[19]{};
        for (int i = -radii[c]; i <= radii[c]; ++i) {
            const double u = i / sigma[c];
            taps[9+i] = std::exp(-.5 * u * u);
            total += taps[9+i];
        }
        for (int i = 0; i < 19; ++i) table[19*c+i] = float(taps[i]/total);
    }
    return table;
}

Words pattern(int w, int h) {
    Words image(3*w*h);
    for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x)
        for (int c = 0; c < 3; ++c) {
            const auto v = float((x*(3+c) - y*(9-c) + 7*c) % 31) * .03125f;
            image[3*(y*w+x)+c] = v + ((x == 0 || x == w-1) && (y == 0 || y == h-1)
                ? float(1+x+2*y+c) : 0.f);
        }
    return image;
}

// Independent direct convolution, with one edge reflection sufficient for
// these sizes. All comparisons use the exact binary32 words.
Passes reference(int w, int h, bool mirror=false, bool changeWeight=false) {
    Words image = pattern(w,h), taps = coefficients();
    Passes result;
    for (int axis = 0; axis < 2; ++axis) {
        Words& dst = result[axis];
        dst.resize(image.size());
        for (int c = 0; c < 3; ++c) for (int k = -9; k <= 9; ++k) {
            for (int x = 0; x < w; ++x) for (int y = 0; y < h; ++y) {
                const int length = axis ? w : h;
                int z = (axis ? x : y) + k;
                if (z < 0) z = -z - !mirror;
                if (z >= length) z = 2*length - z - 1 - mirror;
                int source = axis ? y*w + z : z*w + x;
                dst[3*(y*w+x)+c] += taps[19*c+k+9] * image[3*source+c];
            }
        }
        if (axis) for (size_t i = 0; i < dst.size(); ++i)
            dst[i] = 0.f + dst[i] * (changeWeight ? 1.f : mix[i%3]);
        image = dst;
    }
    return result;
}

// Each allocation has a distinct logical loan even if new returns an old address.
struct Scalar final : Recorder {
    struct Slot { int id; Words values; };
    std::map<Buffer*, Slot> slots;
    Passes passes;
    std::vector<int> reads;
    int id = 0, input = 0, temp = 0, zero = 0;
    int releaseAfter = -1, expectedW = 0, expectedH = 0, output = 0;
    bool flush(std::string& err) override {
        require(calls.size() == 2 && barriers == 0);
        return Recorder::flush(err);
    }
    bool expectDrop = false;
    BufferRef alloc(size_t n, std::string& err) override {
        require(n % 4 == 0);
        if (n == plane && calls.size() == 1)
            require((releaseAfter == 1) == expectDrop);
        auto result = Recorder::alloc(n,err);
        require(slots.emplace(result.get(), Slot{++id, Words(n/4, NAN)}).second);
        return result;
    }
    BufferRef alloc_zeroed(size_t n, std::string& err) override {
        auto b = alloc(n,err);
        auto& slot = slots.at(b.get());
        zero = slot.id;
        slot.values.assign(n/4, 0.f);
        return b;
    }
    BufferRef upload(const void* data, size_t n, std::string& err) override {
        auto b = alloc(n,err);
        std::memcpy(slots.at(b.get()).values.data(), data, n);
        return b;
    }
    void release(Buffer* b) override {
        if (b->refs == 1) {
            if (slots.at(b).id == input) releaseAfter = int(calls.size());
            slots.erase(b);
        }
        Recorder::release(b);
    }
    bool dispatch(const char* name, const std::vector<Arg>& args,
                  size_t threads, std::string& err) override {
        const size_t axis = calls.size();
        require(axis < 2 && args.size() == 6 && args[4].bytes && args[4].size == 24);
        uint32_t meta[6];
        std::memcpy(meta,args[4].bytes,sizeof meta);
        const int h = int(meta[0]), w = int(meta[1]);
        require(h == expectedH && w == expectedW);
        require(meta[2] == 9 && meta[3] == axis && meta[4] == axis && !meta[5]);
        const size_t expected = axis ? ((w+255)/256)*h*256 : ((w+15)/16)*((h+15)/16)*256;
        require(threads == expected && std::string(name) ==
                (axis ? "spk_sep_fir_h_tiled" : "spk_sep_fir_v_tiled"));
        auto at = [&](int i) -> Slot& { return slots.at(args[i].buffer); };
        std::set<int> ids{at(0).id,at(1).id,at(2).id,at(3).id,at(5).id};
        require(ids.size() == 5 && at(0).id == (axis ? temp : input) && at(2).id == zero);
        require(equal(at(1).values,coefficients()) && equal(at(2).values,Words(w*h*3,0.f))
                && equal(at(3).values,Words(mix,mix+3)));
        const auto& src = at(0).values;
        auto& dst = at(5).values;
        require(src.size() == size_t(w*h*3) && dst.size() == src.size());
        if (at(0).id == input) reads.push_back(int(axis));
        if (!axis) temp = at(5).id;
        else {
            output = at(5).id;
            require(output != input);
        }
        for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
            for (int c = 0; c < 3; ++c) {
                float sum = 0.f;
                for (int k = -9; k <= 9; ++k) {
                    const int dim = axis ? w : h;
                    int t = (axis ? x : y) + k;
                    int j = (t < 0 ? -t-1 : t) % (2*dim);
                    if (j >= dim) j = 2*dim - 1 - j;
                    const int index = axis ? y*w+j : j*w+x;
                    sum += src[3*index+c] * at(1).values[c*19+k+9];
                }
                const int pixel = 3*(y*w+x)+c;
                dst[pixel] = axis ? at(2).values[pixel] + sum*at(3).values[c] : sum;
                require(std::isfinite(dst[pixel]));
            }
        }
        passes[axis] = dst;
        return Recorder::dispatch(name,args,threads,err);
    }
};

void order(bool expectDrop, int released, const std::vector<int>& reads) {
    require(released == (expectDrop ? 1 : 2) && reads == std::vector<int>{0});
}

Passes run(int w, int h, bool early, bool keep) {
    Scalar gpu;
    gpu.expectedW = w;
    gpu.expectedH = h;
    gpu.expectDrop = early && !keep;
    {
        Image img, out, retained;
        img.w=w; img.h=h;
        gpu.plane = img.bytes();
        std::string err;
        Words data = pattern(w,h);
        img.buf = gpu.upload(data.data(),gpu.plane,err);
        gpu.input = gpu.id;
        if (keep) retained = img;
        Blur blur(&gpu);
        Blur::Component component{{.2,.3,.4},{sigma[0],sigma[1],sigma[2]}};
        require(early ? blur.mixture_single_fir_consume(std::move(img),{component},out,err)
                      : blur.mixture(img,{component},out,err));
        require(gpu.calls.size()==2 && gpu.barriers==1 && gpu.peak==(gpu.expectDrop ? 3u : 4u));
        if (keep) require(equal(data,gpu.slots.at(retained.buf.get()).values));
        require(out.valid() && int(out.w) == w && int(out.h) == h && out.c == 3);
        require(gpu.slots.at(out.buf.get()).id == gpu.output);
        require(equal(gpu.passes[1],gpu.slots.at(out.buf.get()).values));
    }
    require(gpu.slots.empty() && gpu.live==0);
    order(gpu.expectDrop,gpu.releaseAfter,gpu.reads);
    return gpu.passes;
}

template<class F> void reject(F test) {
    try { test(); } catch (const std::logic_error&) { return; }
    throw std::runtime_error("accepted mutation");
}
} // namespace

int main() {
    Passes first;
    size_t words=0;
    for (auto [w,h] : std::vector<std::pair<int,int>>{{19,17},{257,33},{33,257},{19,17}}) {
        auto ref=reference(w,h);
        parity(ref,run(w,h,false,false));
        parity(ref,run(w,h,true,false));
        parity(ref,run(w,h,true,true));
        words+=ref[0].size();
        if (!first[0].empty() && w==19) parity(first,ref);
        if (first[0].empty()) first=ref;
    }
    reject([&] { parity(first,reference(19,17,true)); });
    reject([&] { parity(first,reference(19,17,false,true)); });
    reject([] { order(true,0,{0}); });
    reject([] { order(true,1,{0,1}); });
    reject([] { require(equal(Words{0.f},Words{-0.f})); });
    reject([&] { auto bad=first; bad[0].pop_back(); parity(first,bad); });
    reject([&] { auto bad=first; bad[1][0]=NAN; parity(bad,bad); });
    reject([] { order(false,1,{0}); });
    reject([] { Scalar g; std::string err; g.calls={"V"}; g.flush(err); });
    require(words==52824);
    std::cout << words << " words per axis, three ownership cases, nine mutations rejected\n";
}
