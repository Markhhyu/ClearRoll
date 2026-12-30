// P527 standalone PV2 probe. stderr brackets the native hit markers by arm and edit.
#include "pipeline/view.hpp"
#include <cmath>
#include <cstdio>
#include <memory>
#include <stdexcept>

static void require(bool ok, const char* stage) {
    if (!ok) throw std::runtime_error(stage);
}

int main(int argc, char** argv) try {
    require(argc == 2, "expected engine resource directory");
    std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine(
        spk_engine_create(argv[1], nullptr), spk_engine_destroy);
    require(bool(engine), "engine");
    constexpr uint32_t w = 768, h = 512;
    std::vector<float> rgb(size_t(w)*h*3);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x)
            for (int c = 0; c < 3; ++c)
                rgb[(size_t(y)*w+x)*3+c] =
                    float(.18*std::exp2(-7.+13.*x/(w-1))*(1.-.12*c));
    spk_image input{rgb.data(), w, h, 3};
    const char* look = R"({
        "film_stock":"kodak_vision3_50d","print_stock":"kodak_2383",
        "input_color_space":"ProPhoto RGB","input_cctf_decoding":false,
        "output_color_space":"ProPhoto RGB","output_cctf_encoding":true,
        "auto_exposure":false,"exposure_baseline_ev":0.25,"print_exposure":1.12,
        "grain_active":false,"print_grain_amount":0,"glare_active":false,"halation_active":false,
        "contrast_mask_active":true,"contrast_mask_highlights":1,"contrast_mask_shadows":1,
        "contrast_mask_scale":0.02,"preview_long_edge":2400})";
    spk::view::Request request;
    request.process_version = spk::view::ProcessVersion::Linear;
    request.tier = "live";
    auto run = [&](bool query) {
        std::unique_ptr<spk_session, decltype(&spk_session_release)> session(
            spk_open(engine.get(), &input, look, nullptr), spk_session_release);
        require(bool(session), "open");
        std::vector<std::vector<uint8_t>> frames;
        auto live = [&](int step, const char* delta) {
            std::fprintf(stderr, "P527 mask query=%d step=%d\n", int(query), step);
            if (delta) require(spk_set_params(session.get(), delta, nullptr) == SPK_OK, "EV");
            spk::view::Result r;
            std::string error;
            require(spk::view::render(session.get(), request, r, error), "PV2 view");
            require(!r.print_cached && r.width == w && r.height == h &&
                    r.pixels.size() == size_t(w)*h*4, "unfresh or invalid frame");
            frames.push_back(std::move(r.pixels));
        };
        live(0, nullptr);
        if (query) {
            const float* field = nullptr;
            uint32_t gw = 0, gh = 0;
            require(spk_contrast_mask_field(session.get(), "live", &field, &gw, &gh) == SPK_OK &&
                    field && gw && gh, "empty mask");
            size_t nonzero = 0;
            for (size_t i = 0; i < size_t(gw)*gh; ++i) {
                require(std::isfinite(field[i]), "nonfinite mask");
                nonzero += field[i] != 0;
            }
            require(nonzero > 0, "zero mask");
            std::printf("mask cells=%zu nonzero=%zu\n", size_t(gw)*gh, nonzero);
        }
        live(1, R"({"exposure_baseline_ev":0})");
        live(2, R"({"exposure_baseline_ev":-0.5})");
        require(frames[0] != frames[1] && frames[1] != frames[2], "unchanged EV");
        return frames;
    };
    const auto control = run(false);
    require(control == run(true), "mask query changed pixels");
    std::puts("PASS 3 equal PV2 frame pairs (count native markers separately)");
    return 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "STOP %s\n", e.what());
    return 1;
}
