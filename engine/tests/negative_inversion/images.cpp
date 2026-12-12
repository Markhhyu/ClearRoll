// Offline patch sampling only. The scan is an explicitly prepared sRGB
// reference. Never use display RGB or demosaiced ProPhoto for the capture.
#include <cmath>
#include <filesystem>
#include <memory>
#include "compare.hpp"
#include "io/raw_decoder.hpp"

#define STBI_ONLY_PNG
#define STBI_NO_STDIO
#define STB_IMAGE_STATIC
#define STB_IMAGE_IMPLEMENTATION
#include "../../third_party/stb/stb_image.h"

namespace negative {
namespace {
struct Rect {
    uint32_t x, y, w, h;
};

Rect rectangle(const Json& rect, uint32_t width, uint32_t height) {
    require(rect.items().size() == 4, "expected rectangle [x,y,width,height]");
    uint32_t fields[4];
    for (int i = 0; i < 4; ++i) {
        const double n = rect.items()[i].as_double(-1);
        require(n >= 0 && n <= UINT32_MAX && n == std::floor(n), "expected integer rectangle");
        fields[i] = uint32_t(n);
    }
    const Rect r{fields[0], fields[1], fields[2], fields[3]};
    require(r.w && r.h && r.x < width && r.y < height &&
            r.w <= width - r.x && r.h <= height - r.y, "rectangle outside image");
    return r;
}

using Bayer = io::UnpackedBayerRaw;

void unpack(const std::string& path, Bayer& raw) {
    std::string error;
    bool supported = false;
    const std::array<float, 4> unity{1, 1, 1, 1};
    if (!io::unpack_bayer_raw(file_path(path), &unity, false, false, supported, raw, error))
        throw std::runtime_error(error.empty() ? "unsupported Bayer RAW" : error);
}

void check_layout(const Bayer& raw, const Bayer& flat) {
    const auto& a = raw.metadata.sizes_before_postprocess;
    const auto& b = flat.metadata.sizes_before_postprocess;
    require(raw.width == flat.width && raw.height == flat.height && raw.flip == flat.flip &&
            raw.cfa == flat.cfa && a.left_margin == b.left_margin && a.top_margin == b.top_margin &&
            a.raw_width == b.raw_width && a.raw_height == b.raw_height &&
            raw.metadata.make == flat.metadata.make && raw.metadata.model == flat.metadata.model,
            "flat-field sensor layout or camera differs from capture");
}

double linear(const Bayer& raw, size_t index, unsigned slot, const char* problem) {
    const double black = raw.black[slot], white = raw.white[slot], value = raw.bayer[index];
    require(white > black, "invalid Bayer metadata");
    require(value > black && value < white, problem);
    return (value - black) / (white - black);
}

// Relative standard error of a channel mean under independent sampling.
// Track the quantity actually averaged, including per-site flat correction.
struct Sampling {
    std::array<size_t, 3> count{};
    Triple mean{}, m2{};

    void add(unsigned c, double value) {
        const double delta = value - mean[c];
        mean[c] += delta / double(++count[c]);
        m2[c] += delta * (value - mean[c]);
    }

    Json report() const {
        Json result = Json::object(), sites = Json::array(), sem = Json::array();
        for (int c = 0; c < 3; ++c) {
            const double n = double(count[c]);
            sites.push(Json(n));
            // A single Bayer cell contains only one red and one blue site.
            if (n < 2) sem.push(Json());
            else sem.push(Json(std::sqrt(m2[c] / (n - 1) / n) / mean[c]));
        }
        result.set("sites", std::move(sites));
        result.set("relative_sem", std::move(sem));
        return result;
    }
};

struct Sample {
    Triple raw{}, divided{};
    Sampling sampling;
};

Sample capture_mean(const Bayer& raw, const Bayer* flat, const Json& area) {
    const Rect r = rectangle(area, raw.output_width, raw.output_height);
    require(r.w % 2 == 0 && r.h % 2 == 0, "use even RAW width and height for complete Bayer cells");
    Sample sample;
    for (uint32_t y = r.y; y < r.y + r.h; ++y) {
        for (uint32_t x = r.x; x < r.x + r.w; ++x) {
            // Same inverse orientation as raw_decoder.cpp::rgb16_source_index.
            auto col = x, row = y;
            if (raw.flip & 4) std::swap(row, col);
            if (raw.flip & 2) row = raw.height - 1 - row;
            if (raw.flip & 1) col = raw.width - 1 - col;
            const auto slot = 2 * (row % 2) + col % 2;
            const auto c = raw.cfa[slot];
            const size_t index = size_t(row) * raw.width + col;
            require(c < 3, "invalid Bayer metadata");
            const double signal = linear(raw, index, slot, "black or clipped sensor sample");
            sample.raw[c] += signal;
            // Divide before averaging so unequal sensitivities across the
            // two green slots or within a patch don't weight the mean.
            double value = signal;
            if (flat) {
                value /= linear(*flat, index, slot, "black or clipped flat-field sample");
                sample.divided[c] += value;
            }
            sample.sampling.add(c, value);
        }
    }
    for (int c = 0; c < 3; ++c) {
        const auto n = sample.sampling.count[c];
        require(n > 0, "missing Bayer channel");
        sample.raw[c] /= double(n);
        sample.divided[c] /= double(n);
    }
    return sample;
}

Triple relative(const Triple& signal, const Triple& base) {
    return {signal[0] / base[0], signal[1] / base[1], signal[2] / base[2]};
}

struct Scan {
    int w = 0, h = 0, bits = 0;
    std::unique_ptr<stbi_us, decltype(&stbi_image_free)> pixels{nullptr, stbi_image_free};

    explicit Scan(const std::string& path) {
        std::ifstream file(file_path(path), std::ios::binary | std::ios::ate);
        require(file.good(), "cannot open reference PNG");
        const auto n = file.tellg();
        require(n > 0 && n <= 512 * 1024 * 1024, "invalid PNG size or over 512 MiB");
        std::vector<stbi_uc> bytes(static_cast<size_t>(n));
        file.seekg(0);
        require(bool(file.read(reinterpret_cast<char*>(bytes.data()), n)), "incomplete reference");
        int channels = 0;
        require(stbi_info_from_memory(bytes.data(), int(n), &w, &h, &channels) &&
                channels == 3 && bytes.size() >= 26 && bytes[25] == 2, "expected RGB PNG");
        require(w > 0 && h > 0 && uint64_t(w) * h <= 120000000, "scan exceeds 120 MP");
        bits = bytes[24];
        pixels.reset(stbi_load_16_from_memory(bytes.data(), int(n), &w, &h, &channels, 0));
        require(pixels && channels == 3, "cannot decode RGB PNG");
    }

    Triple mean(const Json& area) const {
        const Rect r = rectangle(area, w, h);
        Triple sum{};
        for (uint32_t y = r.y; y < r.y + r.h; ++y)
            for (uint32_t x = r.x; x < r.x + r.w; ++x)
                for (int c = 0; c < 3; ++c)
                    sum[c] += pixels.get()[3 * (size_t(y) * w + x) + c];
        // stb expands 8-bit channels to 16 bits by replication.
        for (auto& x : sum) x /= 65535. * r.w * r.h;
        return sum;
    }
};

Json dimensions(double w, double h) {
    Json size = Json::array();
    size.push(Json(w));
    size.push(Json(h));
    return size;
}
} // namespace

Json sample_images(Json manifest, const std::string& capture, const std::string& scan_path,
                   const std::string& flat_path) {
    auto patches = manifest.at("patches");
    require(!patches.items().empty() && patches.items().size() <= 4096, "expected 1..4096 regions");
    // Release both sensor planes before loading the scan.
    {
        Bayer raw;
        unpack(capture, raw);
        std::unique_ptr<Bayer> flat;
        if (!flat_path.empty()) {
            require(!std::filesystem::equivalent(file_path(capture), file_path(flat_path)),
                    "capture and flat-field must be different files");
            flat = std::make_unique<Bayer>();
            unpack(flat_path, *flat);
            check_layout(raw, *flat);
        }
        manifest.set("flat_field", Json(bool(flat)));
        manifest.set("capture_size", dimensions(raw.output_width, raw.output_height));
        const auto base = capture_mean(raw, flat.get(), manifest.at("base_rect"));
        manifest.set("base", array(base.raw));
        manifest.set("base_sampling", base.sampling.report());
        if (manifest.has("check_base_rect")) {
            const auto& check = manifest.at("check_base_rect");
            const auto a = rectangle(manifest.at("base_rect"), raw.output_width, raw.output_height);
            const auto b = rectangle(check, raw.output_width, raw.output_height);
            require(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y,
                    "check_base_rect must not overlap base_rect");
            const auto edge = capture_mean(raw, flat.get(), check);
            manifest.set("check_base_sampling", edge.sampling.report());
            // Use the second edge only as a diagnostic, never to fit the data.
            manifest.set("check_base_relative", array(flat ? relative(edge.divided, base.divided)
                                                           : relative(edge.raw, base.raw)));
        }
        size_t i = 0;
        for (auto& patch : patches.items()) {
            ++i;
            try {
                const auto sample = capture_mean(raw, flat.get(), patch.at("raw_rect"));
                patch.set("raw", array(sample.raw));
                patch.set("sampling", sample.sampling.report());
                if (flat) {
                    // An unknown per-channel exposure scale on the reference
                    // cancels against the unexposed border of this same frame.
                    patch.set("relative_transmission", array(relative(sample.divided, base.divided)));
                }
            } catch (const std::runtime_error& e) {
                throw std::runtime_error("RAW patch " + std::to_string(i) + ": " + e.what());
            }
        }
    }
    const Scan scan(scan_path);
    manifest.set("scan_size", dimensions(scan.w, scan.h));
    manifest.set("scan_bits", Json(double(scan.bits)));
    for (size_t i = 0; i < patches.items().size(); ++i) {
        auto& patch = patches.items()[i];
        try {
            patch.set("scan_srgb", array(scan.mean(patch.at("scan_rect"))));
        } catch (const std::runtime_error& e) {
            throw std::runtime_error("scan patch " + std::to_string(i + 1) + ": " + e.what());
        }
    }
    manifest.set("patches", std::move(patches));
    return manifest;
}
} // namespace negative
