// Compare the original entry with the consuming entry in an isolated E overlay.
// Reset between calls. No driver, pixels or timings in this count-only probe.
#include <recorder27.hpp>
#include <tuple>

using Caps = std::vector<spk::Blur::Component>;
using spk::gpu::Recorder;
static auto one(Recorder& g, unsigned w, unsigned h, const Caps& components,
                bool early, bool alias, bool retained, double truncate) {
    if (g.live) throw std::logic_error("leaked frame");
    g = Recorder{};
    spk::Image img, out, extra;
    img.w = w;
    img.h = h;
    g.plane = img.bytes();
    std::string error;
    img.buf = g.alloc(g.plane, error);
    if (alias) out = img;
    if (retained) extra = img;
    spk::Blur blur(&g);
    const auto ok = early
        ? blur.mixture_single_fir_consume(std::move(img), components, out, error, truncate)
        : blur.mixture(img, components, out, error, truncate);
    if (!ok || !out.valid() || g.barriers != components.size() ||
        (retained && (!extra.valid() || extra.buf.get() == out.buf.get())))
        throw std::logic_error("mixture or alias");
    return std::tuple(g.calls, g.inplace, g.barriers, g.peak);
}

int main() {
    Recorder g;
    int cases = 0, reductions = 0;
    for (auto [w,h] : std::vector<std::pair<unsigned,unsigned>>{
            {6400,3072},{6528,3328},{6562,3456},{3456,6562},{6563,3072},
            {6720,3328},{6563,3456},{3456,6563},{6594,4396},{7008,4672}}) {
        spk::Components pipeline{};
        pipeline.pixel_size_um_ = 35000. / std::max(w, h);
        const auto same = pipeline.dir_coupler_diffusion_same();
        auto trial = [&](const Caps& c, bool hit, bool alias=false, bool retained=false,
                         double truncate=3.) {
            auto base = one(g,w,h,c,false,alias,retained,truncate);
            auto test = one(g,w,h,c,true,alias,retained,truncate);
            if (g.live) throw std::logic_error("leak");
            if (hit) {
                if (std::get<3>(base) != 4 || std::get<3>(test) != 3 ||
                    g.calls != std::vector<std::string>{"spk_sep_fir_v_tiled","spk_sep_fir_h_tiled"}
                    || g.inplace[0] || g.inplace[1]) throw std::logic_error("FIR");
                --std::get<3>(base);
                ++reductions;
            }
            if (base != test) throw std::logic_error("unexpected fallback");
            ++cases;
        };
        trial(same, std::max(w,h) <= 6562);
        std::cout << w << 'x' << h << ' ' << g.calls.front() << " peak=" << g.peak << '\n';
        const spk::Blur::Component fir{{.2,.3,.4},{.5,1.25,2.99999}};
        for (double truncate : {2.,3.,4.}) trial({fir},true,false,false,truncate);
        trial({fir},false,true);
        trial({fir},false,false,true);
        trial({fir,fir},false);
        trial({{{1,1,1},{1,3,0}}},false);
        trial({{{1,1,1},{0,0,0}}},false);
        trial({{{1,1,1},{3,3,3}}},false);
    }
    std::cout << cases << " paired calls, " << reductions << " reduced\n";
    return cases == 100 && reductions == 34 ? 0 : 1;
}
