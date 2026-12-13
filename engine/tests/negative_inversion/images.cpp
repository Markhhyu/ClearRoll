// Offline patch sampling only. Scan patches are compared in sRGB.
// Never use display RGB or demosaiced ProPhoto for the capture.
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <memory>
#include <optional>
#include "compare.hpp"
#include "scan_color.hpp"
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

void check_layout(const Bayer& raw, const Bayer& flat, const std::string& name) {
    const auto& a = raw.metadata.sizes_before_postprocess;
    const auto& b = flat.metadata.sizes_before_postprocess;
    require(raw.width == flat.width && raw.height == flat.height && raw.flip == flat.flip &&
            raw.cfa == flat.cfa && a.left_margin == b.left_margin && a.top_margin == b.top_margin &&
            a.raw_width == b.raw_width && a.raw_height == b.raw_height &&
            raw.metadata.make == flat.metadata.make && raw.metadata.model == flat.metadata.model,
            name + " sensor layout or camera differs from capture");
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
    std::array<Triple, 4> sums{};
    std::array<std::array<size_t, 3>, 4> quadrant_count{};
    std::optional<Triple> relative_range;
    Triple between{};
    // Green sites are identified in the unrotated sensor mosaic. The two
    // groups have equal size because rectangles contain complete CFA cells.
    std::array<double, 2> green_mean{};
    std::array<size_t, 2> green_count{};

    void add(unsigned c, double value, unsigned quadrant, unsigned neighbor) {
        if (c == 1) {
            require(neighbor == 0 || neighbor == 2, "invalid green Bayer row");
            const unsigned group = neighbor / 2;
            green_mean[group] += (value - green_mean[group]) / double(++green_count[group]);
        }
        sums[quadrant][c] += value;
        ++quadrant_count[quadrant][c];
        const double delta = value - mean[c];
        mean[c] += delta / double(++count[c]);
        m2[c] += delta * (value - mean[c]);
    }

    void finish(Rect r) {
        if (r.w < 4 || r.h < 4) return;
        Triple spread{};
        for (int c = 0; c < 3; ++c) {
            std::array<double, 4> averages{};
            for (int q = 0; q < 4; ++q) {
                const double n = double(quadrant_count[q][c]);
                require(n > 0, "missing quadrant channel");
                averages[q] = sums[q][c] / n;
                const double delta = averages[q] - mean[c];
                between[c] += n * delta * delta;
            }
            const auto [lo, hi] = std::minmax_element(averages.begin(), averages.end());
            // Use the full channel mean: the quadrants can have unequal areas.
            spread[c] = (*hi - *lo) / mean[c];
        }
        relative_range = spread;
    }

    std::optional<double> relative_sem(int c) const {
        const double n = double(count[c]);
        if (n < 2) return std::nullopt;
        return std::sqrt(m2[c] / (n - 1) / n) / mean[c];
    }

    Json report() const {
        Json result = Json::object(), sites = Json::array(), sem = Json::array();
        for (int c = 0; c < 3; ++c) {
            const double n = double(count[c]);
            sites.push(Json(n));
            // A single Bayer cell contains only one red and one blue site.
            const auto error = relative_sem(c);
            sem.push(error ? Json(*error) : Json());
        }
        result.set("sites", std::move(sites));
        result.set("relative_sem", std::move(sem));
        require(green_count[0] == green_count[1] && green_count[0] > 0, "unbalanced green Bayer rows");
        const double gap = green_mean[0] - green_mean[1];
        Json rows = Json::object();
        rows.set("red_row_mean", Json(green_mean[0]));
        rows.set("blue_row_mean", Json(green_mean[1]));
        rows.set("relative_difference", Json(gap / mean[1]));
        // Each group mean is half the signed gap from the pooled mean.
        // A lone pair cannot show whether the difference repeats.
        Json share;
        if (green_count[0] > 1 && m2[1] > 0)
            share = Json(std::clamp(double(count[1]) * gap * gap / (4 * m2[1]), 0., 1.));
        rows.set("variance_fraction", std::move(share));
        result.set("green_rows", std::move(rows));
        result.set("quadrant_relative_range", relative_range ? array(*relative_range) : Json());
        // Between-quadrant sum of squares / total sum of squares. A constant
        // channel has no variance to explain. Clamp only for roundoff.
        Json fraction;
        if (relative_range) {
            fraction = Json::array();
            for (int c = 0; c < 3; ++c)
                fraction.push(m2[c] > 0 ? Json(std::clamp(between[c] / m2[c], 0., 1.)) : Json());
        }
        result.set("quadrant_variance_fraction", std::move(fraction));
        return result;
    }
};

void check_cells(Rect r) {
    require(r.w % 2 == 0 && r.h % 2 == 0, "use even RAW width and height for complete Bayer cells");
}

template<class Visitor>
void for_sites(const Bayer& raw, Rect r, Visitor visit) {
    check_cells(r);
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
            visit(index, slot, c, x, y);
        }
    }
}

bool separate(Rect a, Rect b) {
    return a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;
}

struct Offset {
    using Slots = std::array<double, 4>;
    std::array<Slots, 4> levels{};
    std::array<Rect, 4> corners{};
    bool spatial = false;
    const Bayer* dark = nullptr;

    // The centre of the sites of the requested parity, in displayed coordinates.
    // Even-sized rectangles have equal counts but distinct centres per parity.
    static double centre(uint32_t start, uint32_t size, uint32_t site) {
        return start + size/2 - 1 + ((site ^ start) & 1u);
    }

    double at(size_t index, unsigned slot, uint32_t x, uint32_t y) const {
        if (dark) {
            // Keep negative residuals around metadata black. Clamping them
            // would bias the mean even for a zero-mean readout fluctuation.
            const double black = dark->black[slot], white = dark->white[slot];
            const double code = dark->bayer[index];
            require(white > black, "invalid dark Bayer metadata");
            require(code > 0 && code < white, "clipped dark reference sample");
            return (code - black) / (white - black);
        }
        if (!spatial) return levels[0][slot];
        const auto& tl = corners[0];
        const auto& tr = corners[1];
        const auto& bl = corners[2];
        const double left = centre(tl.x, tl.w, x), right = centre(tr.x, tr.w, x);
        const double top = centre(tl.y, tl.h, y), bottom = centre(bl.y, bl.h, y);
        require(x >= left && x <= right && y >= top && y <= bottom,
                "sample outside opaque grid");
        const double u = (x - left) / (right - left), v = (y - top) / (bottom - top);
        return std::lerp(std::lerp(levels[0][slot], levels[1][slot], u),
                         std::lerp(levels[2][slot], levels[3][slot], u), v);
    }

    static Json read_area(const Bayer& raw, const Json& manifest, const std::string& key,
                          Rect area, Slots& level) {
        // Reject a misplaced reference before its offset can spoil a different region.
        auto check = [&](const Json& region) {
            require(separate(area, rectangle(region, raw.output_width, raw.output_height)),
                    key + " must not overlap sampled regions");
        };
        check(manifest.at("base_rect"));
        if (manifest.has("check_base_rect")) check(manifest.at("check_base_rect"));
        for (const auto& patch : manifest.at("patches").items()) check(patch.at("raw_rect"));
        // Average in sensor codes before normalising to keep an exact tie
        // with a sample at the cutoff, even for nonzero metadata black.
        std::array<uint64_t, 4> sum{};
        for_sites(raw, area, [&](size_t index, unsigned slot, unsigned, uint32_t, uint32_t) {
            linear(raw, index, slot, "black or clipped opaque reference");
            sum[slot] += raw.bayer[index];
        });
        const double n = double(area.w / 2) * (area.h / 2);
        Json values = Json::array();
        for (int i = 0; i < 4; ++i) {
            const double black = raw.black[i];
            level[i] = (double(sum[i]) / n - black) / (raw.white[i] - black);
            values.push(Json(level[i]));
        }
        return values;
    }

    void measure(const Bayer& raw, Json& manifest, const std::string& prefix) {
        const auto single = prefix + "opaque_rect", grid = prefix + "opaque_grid";
        require(!dark || (!manifest.has(single) && !manifest.has(grid)),
                "dark frame conflicts with " + single + " or " + grid);
        spatial = manifest.has(grid);
        auto rect = [&](const Json& area) {
            return rectangle(area, raw.output_width, raw.output_height);
        };
        if (!spatial) {
            if (manifest.has(single))
                manifest.set(prefix + "opaque_offset",
                             read_area(raw, manifest, single, rect(manifest.at(single)), levels[0]));
            return;
        }
        require(!manifest.has(single), "choose one of " + single + " and " + grid);
        const auto& areas = manifest.at(grid).items();
        require(areas.size() == 4, grid + " requires four rectangles");
        for (size_t i = 0; i < corners.size(); ++i) {
            const auto r = rect(areas[i]);
            check_cells(r);
            corners[i] = r;
        }
        const auto& [tl, tr, bl, br] = corners;
        require(tl.x == bl.x && tl.w == bl.w && tr.x == br.x && tr.w == br.w &&
                tl.y == tr.y && tl.h == tr.h && bl.y == br.y && bl.h == br.h &&
                tl.x + tl.w <= tr.x && tl.y + tl.h <= bl.y,
                grid + " must be aligned and ordered TL, TR, BL, BR");
        Json offsets = Json::array();
        for (size_t i = 0; i < corners.size(); ++i)
            offsets.push(read_area(raw, manifest, grid, corners[i], levels[i]));
        manifest.set(prefix + "opaque_offsets", std::move(offsets));
    }
};

struct Sample {
    Rect area;
    Triple raw{}, corrected{};
    Sampling sampling;

    Json report_against(const Sample& base) const {
        auto result = sampling.report();
        Json errors = Json::array(), shares = Json::array();
        const bool disjoint = separate(area, base.area);
        for (int c = 0; c < 3; ++c) {
            const auto patch = sampling.relative_sem(c), border = base.sampling.relative_sem(c);
            if (!disjoint || !patch || !border) {
                errors.push(Json());
                shares.push(Json());
                continue;
            }
            // For T = P/B, dT/T ≈ dP/P - dB/B. Under independent sampling,
            // the border term is common to every ratio using this same B.
            const double error = std::hypot(*patch, *border);
            errors.push(Json(error));
            if (error == 0) shares.push(Json());
            else {
                const double fraction = *border / error;
                shares.push(Json(fraction * fraction));
            }
        }
        result.set("transmission_relative_sem", std::move(errors));
        result.set("base_variance_fraction", std::move(shares));
        return result;
    }
};

struct Calibration {
    Offset capture, light;
    const Bayer* flat;

    Sample sample(const Bayer& raw, const Json& area) const {
        const Rect r = rectangle(area, raw.output_width, raw.output_height);
        Sample result{};
        result.area = r;
        // Split only at complete 2x2 cell boundaries in the oriented rectangle.
        const auto mid_x = r.x + 2 * (r.w / 4), mid_y = r.y + 2 * (r.h / 4);
        for_sites(raw, r, [&](size_t index, unsigned slot, unsigned c, uint32_t x, uint32_t y) {
            const double signal = linear(raw, index, slot, "black or clipped sensor sample");
            result.raw[c] += signal;
            // Remove each residual pedestal before dividing. The two green
            // slots can have different offsets and flat-field intensities.
            double value = signal - capture.at(index, slot, x, y);
            require(value > 0, "non-positive capture after offset subtraction");
            if (flat) {
                const double reference = linear(*flat, index, slot, "black or clipped flat-field sample")
                                       - light.at(index, slot, x, y);
                require(reference > 0, "non-positive flat after offset subtraction");
                value /= reference;
            }
            result.corrected[c] += value;
            // Flip the column bit to get the horizontal neighbor in this CFA cell.
            result.sampling.add(c, value, 2 * (y >= mid_y) + (x >= mid_x), raw.cfa[slot ^ 1u]);
        });
        for (int c = 0; c < 3; ++c) {
            const auto n = result.sampling.count[c];
            require(n > 0, "missing Bayer channel");
            result.raw[c] /= double(n);
            result.corrected[c] /= double(n);
        }
        result.sampling.finish(r);
        return result;
    }
};

Triple relative(const Triple& signal, const Triple& base) {
    return {signal[0] / base[0], signal[1] / base[1], signal[2] / base[2]};
}

struct Scan {
    std::string color;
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
        color = scan_color(bytes, pixels.get(), size_t(w) * h);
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
                   const ImageReferences& refs) {
    auto patches = manifest.at("patches");
    require(!patches.items().empty() && patches.items().size() <= 4096, "expected 1..4096 regions");
    // Release all sensor planes before loading the scan.
    {
        Bayer raw;
        unpack(capture, raw);
        std::unique_ptr<Bayer> flat;
        if (!refs.flat.empty()) {
            require(!std::filesystem::equivalent(file_path(capture), file_path(refs.flat)),
                    "capture and flat-field must be different files");
            flat = std::make_unique<Bayer>();
            unpack(refs.flat, *flat);
            check_layout(raw, *flat, "flat-field");
        }
        require(flat || !manifest.has("flat_opaque_rect"), "flat_opaque_rect requires --flat-field");
        require(flat || !manifest.has("flat_opaque_grid"), "flat_opaque_grid requires --flat-field");
        Calibration calibration{{}, {}, flat.get()};
        auto load_dark = [&](const std::string& path) -> std::unique_ptr<Bayer> {
            if (path.empty()) return {};
            const auto file = file_path(path);
            require(!std::filesystem::equivalent(file, file_path(capture)) &&
                    (!flat || !std::filesystem::equivalent(file, file_path(refs.flat))),
                    "dark reference and signal must be different files");
            auto dark = std::make_unique<Bayer>();
            unpack(path, *dark);
            check_layout(raw, *dark, "dark reference");
            return dark;
        };
        const auto dark = load_dark(refs.dark);
        const auto flat_dark = load_dark(refs.flat_dark);
        calibration.capture.dark = dark.get();
        calibration.light.dark = flat_dark.get();
        manifest.set("dark_frame", Json(bool(dark)));
        manifest.set("flat_dark_frame", Json(bool(flat_dark)));
        calibration.capture.measure(raw, manifest, "");
        if (flat) calibration.light.measure(*flat, manifest, "flat_");
        manifest.set("flat_field", Json(bool(flat)));
        manifest.set("capture_size", dimensions(raw.output_width, raw.output_height));
        const auto base = calibration.sample(raw, manifest.at("base_rect"));
        manifest.set("base", array(base.raw));
        manifest.set("base_sampling", base.sampling.report());
        if (manifest.has("check_base_rect")) {
            const auto& check = manifest.at("check_base_rect");
            const auto a = rectangle(manifest.at("base_rect"), raw.output_width, raw.output_height);
            const auto b = rectangle(check, raw.output_width, raw.output_height);
            require(separate(a, b),
                    "check_base_rect must not overlap base_rect");
            const auto edge = calibration.sample(raw, check);
            manifest.set("check_base_sampling", edge.report_against(base));
            // Use the second edge only as a diagnostic, never to fit the data.
            manifest.set("check_base_relative", array(relative(edge.corrected, base.corrected)));
        }
        size_t i = 0, eligible = 0, worst = 0;
        double peak = 0;
        for (auto& patch : patches.items()) {
            ++i;
            try {
                const auto sample = calibration.sample(raw, patch.at("raw_rect"));
                patch.set("raw", array(sample.raw));
                patch.set("sampling", sample.report_against(base));
                if (const auto& range = sample.sampling.relative_range) {
                    const double score = *std::max_element(range->begin(), range->end());
                    if (!eligible || score > peak) {
                        peak = score;
                        worst = i;
                    }
                    ++eligible;
                }
                if (flat || dark || manifest.has("opaque_rect") || calibration.capture.spatial) {
                    // An unknown per-channel exposure scale on the reference
                    // cancels against the unexposed border of this same frame.
                    patch.set("relative_transmission", array(relative(sample.corrected, base.corrected)));
                }
            } catch (const std::runtime_error& e) {
                throw std::runtime_error("RAW patch " + std::to_string(i) + ": " + e.what());
            }
        }
        Json uniformity = Json::object();
        uniformity.set("eligible", Json(double(eligible)));
        uniformity.set("max_relative_range", eligible ? Json(peak) : Json());
        uniformity.set("worst_patch", eligible ? Json(double(worst)) : Json());
        manifest.set("patch_uniformity", std::move(uniformity));
    }
    const Scan scan(scan_path);
    manifest.set("scan_size", dimensions(scan.w, scan.h));
    manifest.set("scan_bits", Json(double(scan.bits)));
    manifest.set("scan_color", Json(scan.color));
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
