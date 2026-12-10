// The mathematical contract is independent of LibRaw's demosaicing. Real RAW
// colour/orientation comparisons are run separately against rawpy camera RGB.
#include "io/raw_decoder.hpp"
#include "io/raw_headroom.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using Matrix = std::array<float, 12>;
constexpr Matrix identity{1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
unsigned checked = 0;

void require(bool condition, const char* message) {
    ++checked;
    if (!condition) throw std::runtime_error(message);
}

void near(float actual, double expected, const char* message) {
    require(std::isfinite(actual) && std::abs(actual - expected) < 2e-7, message);
}

void orientations() {
    // Explicit expected grids avoid using the implementation's coordinate
    // formula as the oracle. R identifies the pixel; G/B distinguish channels.
    constexpr std::array<std::array<int, 6>, 8> expected{{
        {{1, 2, 3, 4, 5, 6}}, {{3, 2, 1, 6, 5, 4}},
        {{4, 5, 6, 1, 2, 3}}, {{6, 5, 4, 3, 2, 1}},
        {{1, 4, 2, 5, 3, 6}}, {{3, 6, 2, 5, 1, 4}},
        {{4, 1, 5, 2, 6, 3}}, {{6, 3, 5, 2, 4, 1}}
    }};
    std::array<std::uint16_t, 24> camera{};
    for (unsigned pixel = 0; pixel < 6; ++pixel) {
        camera[pixel * 4] = static_cast<std::uint16_t>((pixel + 1) * 1000);
        camera[pixel * 4 + 1] = static_cast<std::uint16_t>((pixel + 1) * 1000 + 100);
        camera[pixel * 4 + 2] = static_cast<std::uint16_t>((pixel + 1) * 1000 + 200);
        camera[pixel * 4 + 3] = 65535;
    }
    for (int flip = 0; flip < 8; ++flip) {
        std::vector<float> out;
        std::uint32_t width = 0, height = 0;
        std::string error;
        require(spk::io::detail::convert_camera_rgb_headroom(camera.data(), 6, 3, 2,
            flip, identity, 1.0, out, width, height, error), "orientation conversion failed");
        require(width == (flip < 4 ? 3u : 2u) && height == (flip < 4 ? 2u : 3u),
                "orientation dimensions");
        for (unsigned pixel = 0; pixel < 6; ++pixel)
            for (unsigned channel = 0; channel < 3; ++channel)
                near(out[pixel * 3 + channel],
                     (expected[flip][pixel] * 1000.0 + channel * 100.0) / 65535.0,
                     "orientation or channel order");
    }
}

void colour_and_scale() {
    constexpr Matrix matrix{1.25f, -0.5f, 0.25f, 0,
                            -0.25f, 1.5f, -0.25f, 0,
                            0.125f, -0.375f, 1.25f, 0};
    constexpr std::array<std::uint16_t, 20> camera{
        0, 65535, 0, 1234,
        65535, 65535, 65535, 1,
        0, 0, 0, 65535,
        16384, 16384, 16384, 4000,
        3, 2, 1, 60000};
    std::vector<float> out;
    std::uint32_t width = 0, height = 0;
    std::string error;
    require(spk::io::detail::convert_camera_rgb_headroom(camera.data(), 5, 5, 1, 0,
            matrix, 2.0, out, width, height, error), "colour conversion failed");
    near(out[0], -1, "negative red clipped");
    near(out[1], 3, "headroom clipped");
    near(out[2], -0.75, "negative blue clipped");
    for (unsigned c = 0; c < 3; ++c) {
        near(out[3 + c], 2, "white neutrality or exposure scale");
        near(out[6 + c], 0, "black neutrality");
        near(out[9 + c], 32768.0 / 65535.0, "mid-gray neutrality or scale");
    }
    near(out[12], 6.0 / 65535.0, "fractional matrix result red");
    near(out[13], 4.0 / 65535.0, "fractional matrix result green");
    near(out[14], 1.75 / 65535.0, "fractional matrix result was truncated");

    double restore = 99;
    require(spk::io::detail::headroom_exposure_restore({1, 0.5f, 0.75f, 0.25f}, restore, error)
            && restore == 4, "WB restore ignored the second green minimum");
    require(spk::io::detail::headroom_exposure_restore({0.5f, 0.25f, 0.75f, 1}, restore, error)
            && restore == 4, "WB restore ignored the second green maximum");
    require(spk::io::detail::headroom_exposure_restore({1, 1, 1, 1}, restore, error)
            && restore == 1, "unity WB changes exposure");
    for (const auto invalid : std::array<std::array<float, 4>, 5>{{
             {{0, 1, 1, 1}}, {{-1, 1, 1, 1}}, {{2, 1, 1, 1}},
             {{0.5f, 0.5f, 0.5f, 0.5f}},
             {{1, 1, 1, std::numeric_limits<float>::quiet_NaN()}}}}) {
        restore = 99;
        require(!spk::io::detail::headroom_exposure_restore(invalid, restore, error)
                && !error.empty() && restore == 99, "invalid WB or output mutation");
    }
}

void rejection() {
    const std::uint16_t pixel[4]{1, 2, 3, 4};
    for (unsigned variant = 0; variant < 13; ++variant) {
        const std::uint16_t* camera = pixel;
        std::size_t camera_pixels = 1;
        std::uint32_t width = 1, height = 1;
        int flip = 0;
        double restore = 1;
        Matrix matrix = identity;
        switch (variant) {
        case 0: camera = nullptr; break;
        case 1: width = 0; break;
        case 2: height = 0; break;
        case 3: camera_pixels = 2; break;
        case 4: flip = -1; break;
        case 5: flip = 8; break;
        case 6: restore = 0.5; break;
        case 7: restore = std::numeric_limits<double>::infinity(); break;
        case 8: matrix[0] = std::numeric_limits<float>::quiet_NaN(); break;
        case 9: matrix[7] = 1; break;
        case 10: matrix[1] = std::numeric_limits<float>::max(); restore = 2; break;
        case 11: restore = std::numeric_limits<double>::max(); break;
        case 12: width = height = std::numeric_limits<std::uint32_t>::max(); break;
        }
        std::vector<float> out{9, 8, 7};
        std::uint32_t out_width = 17, out_height = 19;
        std::string error = "stale error";
        require(!spk::io::detail::convert_camera_rgb_headroom(camera, camera_pixels,
            width, height, flip, matrix, restore, out, out_width, out_height, error),
            "invalid transform accepted");
        require(error != "stale error" && !error.empty(), "invalid transform lacks error");
        require(out == std::vector<float>({9, 8, 7}) && out_width == 17 && out_height == 19,
                "failed transform changed prior result");
    }

    spk::io::DecodedRaw previous;
    previous.width = 17;
    previous.height = 19;
    previous.rgb = {9, 8, 7};
    previous.metadata.headroom_enabled = true;
    previous.metadata.white_balance_exposure_restore = 2;
    std::string error;
    require(!spk::io::decode_raw_headroom({}, previous, error) && !error.empty(),
            "empty headroom source accepted");
    require(previous.width == 17 && previous.height == 19 &&
            previous.rgb == std::vector<float>({9, 8, 7}) &&
            previous.metadata.headroom_enabled && previous.metadata.white_balance_exposure_restore == 2,
            "failed decoder changed previous result");
}

void highlight_reconstruction() {
    // 3x3 camera planes, identity matrix.  A clipped R at the centre has a
    // neighbour whose R/ref ratio is 1, so it reconstructs to the reference
    // 30000; a clipped G below uses the neighbour's G/R ratio of 4.
    {
        std::array<std::uint16_t, 36> camera{};
        for (unsigned i = 0; i < 9; ++i) {
            camera[i * 4] = 30000;
            camera[i * 4 + 1] = 30000;
            camera[i * 4 + 2] = 20000;
        }
        camera[(1 * 3 + 1) * 4] = 65535;
        std::vector<float> out;
        std::uint32_t width = 0, height = 0;
        std::string error;
        require(spk::io::detail::convert_camera_rgb_headroom(camera.data(), 9, 3, 3, 0,
                identity, 1.0, out, width, height, error), "R reconstruction failed");
        near(out[(1 * 3 + 1) * 3], 30000.0 / 65535.0, "clipped R was not reconstructed");
    }
    {
        std::array<std::uint16_t, 36> camera{};
        for (unsigned i = 0; i < 9; ++i) {
            camera[i * 4] = 10000;
            camera[i * 4 + 1] = 40000;
            camera[i * 4 + 2] = 8000;
        }
        camera[(1 * 3 + 1) * 4 + 1] = 65535;
        std::vector<float> out;
        std::uint32_t width = 0, height = 0;
        std::string error;
        require(spk::io::detail::convert_camera_rgb_headroom(camera.data(), 9, 3, 3, 0,
                identity, 1.0, out, width, height, error), "G reconstruction failed");
        near(out[(1 * 3 + 1) * 3 + 1], 40000.0 / 65535.0, "clipped G was not reconstructed");
    }
    {
        // No unclipped reference: leave the pixel alone rather than invent one.
        std::array<std::uint16_t, 36> camera{};
        for (unsigned i = 0; i < 9; ++i) {
            camera[i * 4] = 0;
            camera[i * 4 + 1] = 30000;
            camera[i * 4 + 2] = 0;
        }
        camera[(1 * 3 + 1) * 4 + 1] = 65535;
        std::vector<float> out;
        std::uint32_t width = 0, height = 0;
        std::string error;
        require(spk::io::detail::convert_camera_rgb_headroom(camera.data(), 9, 3, 3, 0,
                identity, 1.0, out, width, height, error), "no-reference case failed");
        near(out[(1 * 3 + 1) * 3 + 1], 1.0, "no-reference pixel was changed");
    }
}

void parallel_bit_exact() {
    // 128x96 = 12288 pixels (>= 4096 OpenMP threshold) with scattered clipped
    // R/G/B highlights, non-identity matrix, and flip=5: verify bit-exact
    // equivalence against an independent scalar reference.
    constexpr std::uint32_t W = 128;
    constexpr std::uint32_t H = 96;
    constexpr std::size_t N = std::size_t(W) * H;
    constexpr Matrix mat{1.15f, -0.20f, 0.05f, 0.0f,
                         -0.10f, 1.25f, -0.15f, 0.0f,
                         0.05f, -0.15f, 1.10f, 0.0f};
    constexpr double restore = 1.75;
    constexpr int flip = 5;

    std::vector<std::uint16_t> camera(N * 4);
    for (std::uint32_t y = 0; y < H; ++y) {
        for (std::uint32_t x = 0; x < W; ++x) {
            const std::size_t i = (std::size_t(y) * W + x) * 4;
            std::uint16_t r = static_cast<std::uint16_t>(8000 + ((x * 251 + y * 131) % 40000));
            std::uint16_t g = static_cast<std::uint16_t>(10000 + ((x * 173 + y * 211) % 38000));
            std::uint16_t b = static_cast<std::uint16_t>(6000 + ((x * 197 + y * 157) % 36000));
            if ((x % 17 == 3) && (y % 11 == 5)) r = 65535;
            if ((x % 19 == 7) && (y % 13 == 4)) g = 65535;
            if ((x % 23 == 9) && (y % 7 == 2)) { r = 65535; b = 65535; }
            camera[i + 0] = r;
            camera[i + 1] = g;
            camera[i + 2] = b;
            camera[i + 3] = 0;
        }
    }

    // Independent serial oracle mirroring the original std::vector algorithm.
    std::vector<float> oracle_f(N * 4);
    for (std::size_t i = 0; i < N * 4; ++i) oracle_f[i] = camera[i];
    for (std::uint32_t row = 0; row < H; ++row) {
        for (std::uint32_t col = 0; col < W; ++col) {
            const auto* src = camera.data() + (std::size_t(row) * W + col) * 4;
            float* dst = oracle_f.data() + (std::size_t(row) * W + col) * 4;
            int clipped = 0, ref = -1;
            float ref_val = 0.0f;
            for (int c = 0; c < 3; ++c) {
                if (src[c] >= 65535.0f) ++clipped;
                else if (src[c] > ref_val) { ref_val = src[c]; ref = c; }
            }
            if (clipped == 0 || clipped == 3 || ref < 0 || !(ref_val > 0.0f)) continue;
            for (int c = 0; c < 3; ++c) {
                if (src[c] < 65535.0f) continue;
                std::vector<float> ratios;
                for (int dy = -2; dy <= 2; ++dy) {
                    const int yy = int(row) + dy;
                    if (yy < 0 || yy >= int(H)) continue;
                    for (int dx = -2; dx <= 2; ++dx) {
                        if (dx == 0 && dy == 0) continue;
                        const int xx = int(col) + dx;
                        if (xx < 0 || xx >= int(W)) continue;
                        const auto* nb = camera.data() + (std::size_t(yy) * W + std::size_t(xx)) * 4;
                        if (nb[c] >= 65535.0f || !(nb[ref] > 0.0f) || nb[ref] >= 65535.0f) continue;
                        ratios.push_back(nb[c] / nb[ref]);
                    }
                }
                if (ratios.empty()) continue;
                auto mid = ratios.begin() + ratios.size() / 2;
                std::nth_element(ratios.begin(), mid, ratios.end());
                dst[c] = ref_val * *mid;
            }
        }
    }
    const std::uint32_t ow = H, oh = W;
    std::vector<float> oracle_rgb(N * 3);
    const double scale = restore / 65535.0;
    for (std::uint32_t row = 0; row < oh; ++row) {
        for (std::uint32_t col = 0; col < ow; ++col) {
            std::uint32_t sr = col;
            std::uint32_t sc = W - 1 - row;
            const auto* px = oracle_f.data() + (std::size_t(sr) * W + sc) * 4;
            auto* dst = oracle_rgb.data() + (std::size_t(row) * ow + col) * 3;
            for (unsigned ch = 0; ch < 3; ++ch) {
                const float v = mat[ch * 4] * px[0] + mat[ch * 4 + 1] * px[1] + mat[ch * 4 + 2] * px[2];
                dst[ch] = static_cast<float>(static_cast<double>(v) * scale);
            }
        }
    }

    std::vector<float> actual;
    std::uint32_t actual_w = 0, actual_h = 0;
    std::string error;
    require(spk::io::detail::convert_camera_rgb_headroom(camera.data(), N, W, H, flip, mat, restore,
            actual, actual_w, actual_h, error), "parallel headroom conversion failed");
    require(actual_w == ow && actual_h == oh, "parallel headroom dimensions");
    require(actual.size() == oracle_rgb.size(), "parallel headroom size");
    for (std::size_t i = 0; i < actual.size(); ++i) {
        require(actual[i] == oracle_rgb[i], "parallel headroom bit-exact mismatch");
    }
}

}  // namespace

int main(int argc, char** argv) {
    try {
        orientations();
        colour_and_scale();
        highlight_reconstruction();
        parallel_bit_exact();
        rejection();
        if (argc == 2) {
            // The fixture is 128x96, displayed 90 degrees clockwise. Only
            // the 2x2 cell at source (12,20) was saturated in all colours.
            for (bool expanded : {false,true}) for (bool half : {false,true}) {
                spk::io::DecodedRaw image;
                std::string error;
                bool ok = expanded ? spk::io::decode_raw_headroom(argv[1],image,error,half)
                                   : spk::io::decode_raw_compatible(argv[1],image,error,half);
                if (!ok) throw std::runtime_error(error);
                const unsigned scale=half ? 2 : 1;
                require(image.width==96/scale && image.height==128/scale,"rotated RAW dimensions");
                require(image.clipped_pixels.size()==(size_t(image.width)*image.height+31)/32,"mask length");
                for (unsigned y=0;y<image.height;++y) for (unsigned x=0;x<image.width;++x) {
                    const size_t i=size_t(y)*image.width+x;
                    const bool bit=bool(image.clipped_pixels[i/32] & (1u<<(i%32)));
                    const bool expected=x>=74/scale && x<76/scale && y>=12/scale && y<14/scale;
                    require(bit==expected,"RAW clipping mask coordinates or white levels");
                }
            }
        }
        std::cout << "RAW headroom mathematical contract: " << checked << " checks passed\n";
        return 0;
    } catch (const std::exception& exception) {
        std::cerr << exception.what() << '\n';
        return 1;
    }
}
