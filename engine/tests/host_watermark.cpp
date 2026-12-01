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
    std::cout << "watermark: RGB/RGBA/RGB16, bounds, alpha and empty text passed\n";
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
