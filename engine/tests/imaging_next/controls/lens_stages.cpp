// B2 diagnostic. The ordinary public spk_render is the reference for both
// exposures. Only this test TU needs private access to leading pipeline nodes.
#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"
#include "spektrafilm/spk_engine.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <optional>
#include <stdexcept>
#include <vector>

namespace {
using namespace spk;
using gpu::Gpu;
using gpu::Arg;
using Pixels = std::vector<float>;
using Packed = std::vector<uint16_t>;
constexpr int w = 768, h = 512, sx = int(0.88 * w), sy = h / 2;
std::string error;

void check(bool ok, const std::string& reason) {
    if (!ok) throw std::runtime_error(reason);
}

Json parse(const std::string& s) {
    Json j;
    check(Json::parse(s, j, error), error);
    return j;
}

constexpr std::array red_ca{0.0, 2.0, -2.0};

Json recipe(double red) {
    auto p = parse(R"({
        "film_stock":"kodak_portra_400","print_stock":"kodak_supra_endura",
        "auto_exposure":false,"exposure_compensation_ev":0,
        "grain_active":false,"glare_active":false,"halation_active":false,
        "input_color_space":"ProPhoto RGB","input_cctf_decoding":false,
        "output_color_space":"Display P3","output_cctf_encoding":true,"film_format_mm":12
    })");
    if (red != 0.0) {
        p.set("lens_aberrations_active", Json(true));
        p.set("lens_lateral_ca_r", Json(red));
    }
    return p;
}

Packed reference(spk_engine* engine, const Pixels& spot, const Json& delta) {
    spk_image src{spot.data(), w, h, 3};
    std::unique_ptr<spk_session, decltype(&spk_session_release)> session(
        spk_open(engine, &src, delta.dump().c_str(), nullptr), spk_session_release);
    check(bool(session), spk_last_error(engine));
    char* raw = nullptr;
    check(spk_get_params(session.get(), &raw) == SPK_OK && raw, "missing effective parameters");
    std::unique_ptr<char, decltype(&spk_string_free)> owned(raw, spk_string_free);
    const auto actual = parse(raw);
    for (const auto& [key, value] : delta.fields())
        check(actual.at(key).dump() == value.dump(), "ignored control parameter: " + key);
    spk_result out{};
    check(spk_render(session.get(), "full", &out) == SPK_OK, spk_last_error(engine));
    std::unique_ptr<spk_result, decltype(&spk_result_free)> result(&out, spk_result_free);
    check(out.rgba16 && out.width == w && out.height == h && out.row_stride_px >= w, "bad frame");
    Packed packed(4 * w * h);
    for (int y = 0; y < h; ++y)
        std::copy_n(out.rgba16 + 4 * y * out.row_stride_px, 4 * w, packed.data() + 4 * w * y);
    return packed;
}

Pixels read(Gpu& gpu, const Image& img) {
    check(img.w == w && img.h == h && img.c == 3 && img.valid(), "unexpected tap shape");
    Pixels out(img.elements());
    check(gpu.flush(error) && gpu.read(img.buf.get(), 0, out.data(), img.bytes(), error), error);
    for (float x : out) if (!std::isfinite(x)) throw std::runtime_error("nonfinite stage");
    return out;
}

bool identical(const Pixels& a, const Pixels& b) {
    return a.size() == b.size() && std::memcmp(a.data(), b.data(), a.size() * sizeof(float)) == 0;
}

Packed pack(Gpu& gpu, const Image& image) {
    const uint32_t meta[3] = {w * h, w, w};
    Packed result(4 * w * h);
    auto bytes = result.size() * sizeof(uint16_t);
    auto buf = gpu.alloc(bytes, error);
    check(bool(buf) && gpu.dispatch("spk_to_rgba16",
          {Arg::buf(image.buf), Arg::inline_bytes(meta, 3), Arg::buf(buf)}, w * h, error)
          && gpu.flush(error) && gpu.read(buf.get(), 0, result.data(), bytes, error), error);
    return result;
}

struct Tap {
    std::string name, units;
    Pixels pixels;
};

using Trace = std::vector<Tap>;
constexpr auto input = "ProPhoto RGB linear";
constexpr auto exposure = "film layer exposure";
constexpr auto density = "negative CMY density";
constexpr auto linear = "Display P3 linear";

// film_scale_and_expose can also include scene placement, curves and
// reciprocity. Check the actual boundaries before attributing any change.
void expose(Gpu& gpu, Pipeline& pipe, Image cur, Trace& taps) {
    auto node = [&](auto run, const char* label, const char* units) {
        Image next;
        check((pipe.*run)(cur, next, error), error);
        taps.push_back({label, units, read(gpu, next)});
        cur = std::move(next);
    };
    if (pipe.scene_latitude_wanted()) node(&Pipeline::node_scene_latitude, "scene_latitude", input);
    if (pipe.scene_curve_wanted()) node(&Pipeline::node_scene_curve, "scene_curve", input);
    node(&Pipeline::node_upsample_expose, "upsample_expose", exposure);
    if (pipe.reciprocity_wanted()) node(&Pipeline::node_reciprocity, "reciprocity", exposure);
}

Trace replay(Gpu& gpu, Pipeline& pipe, const Pixels& spot, const Packed& expected) {
    Image src;
    src.w = w;
    src.h = h;
    src.buf = gpu.upload(spot.data(), src.bytes(), error);
    check(bool(src.buf), error);
    pipe.set_source_shape(w, h, w, h);

    Image negative, rgb;
    check(pipe.run_film(src, negative, nullptr, error), error);
    const auto native_film = read(gpu, negative);
    check(pipe.run_print(negative, rgb, nullptr, error), error);
    const auto native_print = read(gpu, rgb);
    check(pack(gpu, rgb) == expected, "ordinary pipeline differs from spk_render");

    // The real prefix is replayed here, not skipped as in the no-lens B1 capture.
    Image lens, prefix;
    check(pipe.node_lens_aberrations(src, 12000.0 / w, lens, error), error);
    Trace taps{{"input", input, spot}, {"lens_aberrations", input, read(gpu, lens)}};
    check(pipe.film_prefix(src, FrameShape{h, w}, prefix, error), error);
    taps.push_back({"film_prefix", input, read(gpu, prefix)});
    check(identical(taps[1].pixels, taps.back().pixels), "prefix not explained by lens alone");
    expose(gpu, pipe, prefix, taps);

    Pipeline::Chain current;
    current.cur = prefix;
    auto walk = [&](const Pipeline::Stage* stages, size_t count, const auto& units) {
        check(count == units.size(), "stage table changed");
        for (size_t i = 0; i < count; ++i) {
            if (std::string(stages[i].name) == "print_output") {
                // Diagnostic branch only: reuse the exact uploaded matrix, without the OETF.
                // The regular pipeline still executes the original combined shader below.
                Image matrix;
                check(pipe.matmul3(current.cur, pipe.baked_.output_matrix, matrix, error), error);
                taps.push_back({"matrix_only_control", linear, read(gpu, matrix)});
            }
            Pipeline::Chain next;
            check((pipe.*stages[i].run)(std::move(current), next, error), error);
            auto data = read(gpu, next.cur);
            if (stages == Pipeline::kFilmStages && i == 0)
                check(identical(taps.back().pixels, data), "exposure replay differs from stage");
            taps.push_back({stages[i].name, units[i], std::move(data)});
            current = std::move(next);
        }
    };
    walk(Pipeline::kFilmStages, Pipeline::kFilmStageCount,
         std::array{exposure, exposure, exposure, exposure, density, density, density});
    check(identical(native_film, taps.back().pixels), "film replay drift");
    walk(Pipeline::kPrintStages, Pipeline::kPrintStageCount,
         std::array{"XYZ", "XYZ", linear, linear, "Display P3 encoded"});
    check(identical(native_print, taps.back().pixels), "print replay drift");
    check(pack(gpu, current.cur) == expected, "stage replay differs from spk_render");
    Pixels codes;
    codes.reserve(w * h * 3);
    for (size_t i = 0; i < expected.size(); i += 4) {
        check(expected[i + 3] == 65535, "invalid alpha");
        for (size_t c = 0; c < 3; ++c) codes.push_back(float(expected[i + c]));
    }
    taps.push_back({"spk_render_full", "Display P3 encoded u16", std::move(codes)});
    return taps;
}

// Match the original 49x49 window and median-subtracted positive weights.
// A missing positive signal is undefined, never a zero displacement.
std::optional<double> center(const Pixels& data, size_t channel) {
    std::array<double, 49 * 49> win;
    size_t n = 0;
    for (int y = sy - 24; y <= sy + 24; ++y)
        for (int x = sx - 24; x <= sx + 24; ++x)
            win[n++] = data[3 * (y * w + x) + channel];
    auto sorted = win;
    auto median = sorted.begin() + win.size() / 2;
    std::nth_element(sorted.begin(), median, sorted.end());
    double mass = 0, moment = 0;
    for (size_t i = 0; i < n; ++i) {
        const auto v = std::max(win[i] - *median, 0.0);
        mass += v;
        moment += (sx - 24 + int(i % 49)) * v;
    }
    if (!mass) return {};
    return moment / mass;
}

Json endpoint_counts(const Trace& trace) {
    const auto& encoded = trace[trace.size() - 2];
    check(encoded.name == "print_output", "missing pre-pack stage");
    const auto& codes = trace.back().pixels;
    Json counts = Json::array();
    for (int c = 0; c < 3; ++c) {
        int low = 0, high = 0, outside = 0;
        for (int y = sy - 24; y <= sy + 24; ++y)
            for (int x = sx - 24; x <= sx + 24; ++x) {
                const int i = 3 * (y * w + x) + c;
                low += codes[i] == 0;
                high += codes[i] == 65535;
                outside += encoded.pixels[i] < 0 || encoded.pixels[i] > 1;
            }
        Json item = Json::object();
        item.set("pre_pack_outside", Json(double(outside)));
        item.set("u16_zero", Json(double(low)));
        item.set("u16_max", Json(double(high)));
        counts.push(std::move(item));
    }
    return counts;
}

bool compare(const Trace& off, const Trace& on, int direction, Json& report) {
    check(!off.empty() && off.size() == on.size(), "incomplete trace");
    check(identical(off[0].pixels, off[1].pixels), "disabled lens changed input");
    Json rows = Json::array();
    for (size_t i = 0; i < off.size(); ++i) {
        const auto& a = off[i];
        const auto& b = on[i];
        check(a.name == b.name && a.units == b.units, "unpaired stages");
        Json row = Json::object(), diffs = Json::array(), shifts = Json::array();
        row.set("stage", Json(a.name));
        row.set("units", Json(a.units));
        for (size_t c = 0; c < 3; ++c) {
            int changed = 0;
            for (size_t j = c; j < a.pixels.size(); j += 3)
                changed += std::bit_cast<uint32_t>(a.pixels[j]) != std::bit_cast<uint32_t>(b.pixels[j]);
            const auto x = center(a.pixels, c), y = center(b.pixels, c);
            diffs.push(Json(double(changed)));
            shifts.push(x && y ? Json(*y - *x) : Json());
            if (i == 1) {
                if (c == 0) check(x && y && direction * (*y - *x) > .2, "wrong red displacement at lens");
                else check(!changed, "non-red change at lens");
            }
            if (c != 1 || a.name == "matrix_only_control") continue;
            auto first = [&](const char* key, bool hit) {
                if (hit && !report.has(key)) report.set(key, Json(a.name));
            };
            first("first_second_component_change", changed > 0);
            first("first_second_component_motion", x && y && std::abs(*y - *x) > 1e-6);
            first("first_output_green_change", a.units == linear && changed > 0);
            first("first_output_green_motion", a.units == linear && x && y && std::abs(*y - *x) > 1e-6);
        }
        row.set("changed", std::move(diffs));
        row.set("dx_px", std::move(shifts));
        rows.push(std::move(row));
    }
    report.set("stages", std::move(rows));
    const auto base = center(off.back().pixels, 1), red = center(on.back().pixels, 0);
    const auto green = center(on.back().pixels, 1);
    check(base && red && green, "missing final spot");
    report.set("rgba16_exact", Json(true));
    report.set(direction > 0 ? "red_outward_pass" : "red_inward_pass",
               Json(direction * (*red - *base) > .2));
    report.set("window_rgb", endpoint_counts(on));
    report.set("green_dx_px", Json(*green - *base));
    report.set("green_under_0.15", Json(std::abs(*green - *base) < .15));
    return direction * (*red - *base) > .2 && std::abs(*green - *base) < .15;
}
}  // namespace

int main(int argc, char** argv) try {
    check(argc == 3, "lens_stages <resources> <expected Vulkan API>");
    const std::string resources = argv[1], api = argv[2];
    const char* optical = std::getenv("SPK_V2_REFERENCE_OPTICAL");
    check(optical && std::string(optical) == "1" && !std::getenv("SPEKTRAFILM_DISABLE_FUSION"),
          "require reference optical and default fusion");
    Pixels spot(w * h * 3, 0.0f);
    for (int y = sy - 1; y <= sy + 1; ++y)
        for (int x = sx - 1; x <= sx + 1; ++x)
            for (int c = 0; c < 3; ++c) spot[3 * (y * w + x) + c] = 8.0f;

    Json backend;
    std::array<Packed, red_ca.size()> expected;
    {
        std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine(
            spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
        check(bool(engine), spk_last_error(nullptr));
        backend = parse(spk_capabilities(engine.get())).at("backend");
        check(backend.at("vulkan_api_version").as_string() == api &&
              backend.at("render_core").as_string() == "native-vulkan" &&
              backend.at("working_precision").as_string() == "float32", "wrong native backend");
        for (size_t i = 0; i < red_ca.size(); ++i) expected[i] = reference(engine.get(), spot, recipe(red_ca[i]));
    }

    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", error));
    check(bool(gpu), error);
    check(gpu->vulkan_api_version() && api == gpu->vulkan_api_version()
          && backend.at("gpu").as_string() == gpu->device_name(), "replay device mismatch");
    Blob blob;
    Colour colour;
    SetupCache cache;
    check(blob.open(resources + "/spektrafilm_constants.bin", error) && colour.init(blob, error)
          && cache.set_resources_dir(resources, error), error);
    std::ifstream f(resources + "/neutral_print_filters.json", std::ios::binary);
    check(bool(f), "missing neutral_print_filters.json");
    const auto db = parse(std::string(std::istreambuf_iterator<char>(f), {}));
    std::array<Trace, red_ca.size()> traces;
    for (size_t i = 0; i < red_ca.size(); ++i) {
        const Json delta = recipe(red_ca[i]);
        Params p;
        check(init_params(resources, "kodak_portra_400", "kodak_supra_endura", db, p, error), error);
        apply_delta(p, delta);
        p.settings.working_precision = "float32";
        check(digest(p, db, error), error);
        apply_stock_grain_calibration(p);
        apply_stock_grain_structure(p);
        Pipeline pipe(gpu.get(), &colour, &blob, &cache);
        check(pipe.build(p, error), error);
        check(!pipe.minilab_active() && !pipe.mask_on_ && !pipe.di_active_
              && !p.print_render.edr_enabled && pipe.output_cctf_mode_ == 0, "unexpected print path");
        gpu->begin_frame();
        traces[i] = replay(*gpu, pipe, spot, expected[i]);
        gpu->end_frame();
    }
    Json report = Json::object();
    report.set("api", Json(api));
    report.set("gpu", Json(gpu->device_name()));
    report.set("base_window_rgb", endpoint_counts(traces[0]));
    const bool pass = compare(traces[0], traces[1], +1, report);
    Json reverse = Json::object();
    compare(traces[0], traces[2], -1, reverse);
    report.set("green_reverses", Json(report.at("green_dx_px").as_double() *
                                      reverse.at("green_dx_px").as_double() < 0));
    report.set("reverse", std::move(reverse));
    std::cout << report.dump() << '\n';
    return pass ? 0 : 1;
} catch (const std::exception& ex) {
    std::cerr << "lens stage control failed: " << ex.what() << '\n';
    return 2;
}
