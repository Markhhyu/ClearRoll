#include "watermark.hpp"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
void require(bool v, const char* m) { if (!v) throw std::runtime_error(m); }

void run(const std::filesystem::path& font) {
    spkhost::WatermarkSpec spec;
    spec.text = "SPK";
    spec.position = "bottom-right";
    {
        require(std::string(spkhost::watermark_font_file("sans")) == "LiberationSans-Bold.ttf", "default font changed");
        require(std::string(spkhost::watermark_font_file("hand")) == "PatrickHand-Regular.ttf", "hand font not mapped");
        require(std::string(spkhost::watermark_font_file("cjk")) == "MaShanZheng-Regular.ttf", "CJK font not mapped");
        require(!spkhost::watermark_font_file("arbitrary.ttf"), "unregistered font was accepted");
        std::vector<std::uint8_t> sans(64 * 32 * 3, 64), hand = sans;
        require(spkhost::draw_watermark(sans, 64, 32, 3, spec, font), "sans font did not draw");
        require(spkhost::draw_watermark(hand, 64, 32, 3, spec, font.parent_path() / "PatrickHand-Regular.ttf"),
                "hand font did not draw");
        require(sans != hand, "selecting hand did not change pixels");
    }
    {
        std::vector<std::uint8_t> pixels(64 * 32 * 3, 255);
        require(spkhost::draw_watermark(pixels, 64, 32, 3, spec, font), "RGB draw failed");
        bool changed = false;
        for (std::size_t i = 0; i < pixels.size(); ++i) if (pixels[i] != 255) changed = true;
        require(changed, "RGB watermark changed no pixels");
        require(pixels[0] == 255, "RGB watermark touched the far corner");
        require(!spkhost::draw_watermark(pixels, 64, 31, 3, spec, font), "bad bounds accepted");
    }
    {
        std::vector<std::uint8_t> pixels(64 * 32 * 4, 255);
        for (std::size_t i = 3; i < pixels.size(); i += 4) pixels[i] = 42;
        require(spkhost::draw_watermark(pixels, 64, 32, 4, spec, font), "RGBA draw failed");
        for (std::size_t i = 3; i < pixels.size(); i += 4) require(pixels[i] == 42, "RGBA alpha changed");
    }
    {
        std::vector<std::uint8_t> pixels(64 * 32 * 6, 0xff);
        require(spkhost::draw_watermark(pixels, 64, 32, 6, spec, font), "RGB16 draw failed");
    }
    {
        spkhost::WatermarkSpec empty;
        empty.text = "";
        std::vector<std::uint8_t> pixels(9, 0);
        require(!spkhost::draw_watermark(pixels, 1, 1, 3, empty, font), "empty text accepted");
    }
    {
        spec.text = "\xe6\xb0\xb4\xe5\x8d\xb0";  // 水印
        spec.position = "center";
        spec.size = .15;
        std::vector<std::uint8_t> pixels(128 * 64 * 3, 64);
        const auto clean = pixels;
        const auto cjk = font.parent_path() / "MaShanZheng-Regular.ttf";
        require(spkhost::draw_watermark(pixels, 128, 64, 3, spec, cjk) && pixels != clean,
                "Chinese text did not draw with CJK font");
        pixels = clean;
        spec.text = "\xc1\x81";  // An invalid overlong encoding of 'A'.
        require(!spkhost::draw_watermark(pixels, 128, 64, 3, spec, cjk) && pixels == clean,
                "invalid UTF-8 drew pixels");
    }
    std::cout << "watermark: RGB/RGBA/RGB16, bounds, alpha, font selection and UTF-8 passed\n";
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("usage: spk_host_watermark <font.ttf>");
        run(argv[1]);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
