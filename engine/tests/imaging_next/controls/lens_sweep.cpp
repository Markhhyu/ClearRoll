// Standalone diagnostic. Compile this translation unit alone. Share R2's
// unchanged recipe, public API, taps, bitwise checks and historical gate.
#define main lens_stages_previous_main
#include "lens_stages.cpp"
#undef main

namespace {
using Triplet = std::array<Trace, red_ca.size()>;
using Frames = std::array<Packed, red_ca.size()>;

Pixels scene(float gray, float level) {
    Pixels image(w * h * 3, gray);
    for (int y = sy - 1; y <= sy + 1; ++y)
        for (int x = sx - 1; x <= sx + 1; ++x)
            std::fill_n(image.begin() + 3 * (y * w + x), 3, level);
    return image;
}

struct Moment {
    double mass = 0, moment = 0;
    std::optional<double> x() const {
        if (!mass) return {};
        return moment / mass;
    }
};

// Red lens magnification includes a spatially varying Jacobian even on gray.
// Subtract the matching flat field AFTER each stage, with the same lens sign.
Moment measure(const Pixels& signal, const Pixels& flat, int c, int radius, bool clip = false) {
    Moment m;
    for (int y = sy - radius; y <= sy + radius; ++y)
        for (int x = sx - radius; x <= sx + radius; ++x) {
            const int i = 3 * (y * w + x) + c;
            auto v = [clip](double a) { return clip ? std::clamp(a, 0., 1.) : a; };
            const double weight = std::max(0., v(signal[i]) - v(flat[i]));
            m.mass += weight;
            m.moment += weight * x;
        }
    return m;
}

Json delta_x(std::optional<double> a, std::optional<double> b) {
    return a && b ? Json(*b - *a) : Json();
}

int differences(const Pixels& a, const Pixels& b, int c) {
    int changed = 0;
    for (size_t i = c; i < a.size(); i += 3)
        changed += std::bit_cast<uint32_t>(a[i]) != std::bit_cast<uint32_t>(b[i]);
    return changed;
}

void verify_lens(const Trace& off, const Trace& trace) {
    check(off.size() == trace.size() && off.size() > 2 && off[1].name == "lens_aberrations",
          "incomplete lens trace");
    check(identical(off[0].pixels, off[1].pixels) && identical(off[0].pixels, trace[0].pixels),
          "different inputs or disabled lens drift");
    for (int c : {1, 2})
        check(!differences(off[1].pixels, trace[1].pixels, c), "non-red change at lens");
}

Json frame(const Trace& trace, double red, bool& interior) {
    Json row = Json::object(), channels = Json::array();
    row.set("red_per_mille", Json(red));
    row.set("rgba16_exact", Json(true)); // replay() already compared BOTH full images
    row.set("window_rgb", endpoint_counts(trace));
    const auto& encoded = trace[trace.size() - 2].pixels;
    const auto& codes = trace.back().pixels;
    for (int c = 0; c < 3; ++c) {
        int low = 0, high = 0, zero = 0, full = 0;
        float lo = encoded[c], hi = encoded[c];
        for (size_t i = c; i < encoded.size(); i += 3) {
            lo = std::min(lo, encoded[i]);
            hi = std::max(hi, encoded[i]);
            low += encoded[i] < 0;
            high += encoded[i] > 1;
            zero += codes[i] == 0;
            full += codes[i] == 65535;
        }
        Json channel = Json::object();
        channel.set("min", Json(double(lo)));
        channel.set("max", Json(double(hi)));
        channel.set("below", Json(double(low)));
        channel.set("above", Json(double(high)));
        channel.set("u16_zero", Json(double(zero)));
        channel.set("u16_max", Json(double(full)));
        channels.push(std::move(channel));
        interior &= !low && !high && !zero && !full;
    }
    row.set("frame_rgb", std::move(channels));
    return row;
}

Json window_sweep(const Pixels& off, const Pixels& on, const Pixels& flat_off, const Pixels& flat_on) {
    Json windows = Json::array();
    const auto original = delta_x(measure(off, flat_off, 1, 24).x(), measure(on, flat_on, 1, 24).x());
    for (int radius : {1, 24, 32}) {
        Json item = Json::object();
        item.set("radius", Json(double(radius)));
        const auto a = measure(off, flat_off, 1, radius);
        const auto b = measure(on, flat_on, 1, radius);
        item.set("mass_off", Json(a.mass));
        item.set("mass_on", Json(b.mass));
        const auto dx = delta_x(a.x(), b.x());
        item.set("dx_px", dx);
        item.set("abs_dx_px", dx.is_number() ? Json(std::abs(dx.as_double())) : Json());
        item.set("delta_vs_49_px", dx.is_number() && original.is_number()
                 ? Json(dx.as_double() - original.as_double()) : Json());
        windows.push(std::move(item));
    }
    return windows;
}

Json stages(const Trace& off, const Trace& on, const Trace& flat_off, const Trace& flat_on,
            double red, bool empty) {
    verify_lens(off, on);
    check(off.size() == flat_off.size() && on.size() == flat_on.size(), "flat trace size mismatch");
    Json rows = Json::array();
    for (size_t i = 0; i < on.size(); ++i) {
        const auto& a = off[i];
        const auto& b = on[i];
        for (const auto* t : {&a, &flat_off[i], &flat_on[i]})
            check(t->name == b.name && t->units == b.units, "stage mismatch");
        const auto& fa = flat_off[i].pixels;
        const auto& fb = flat_on[i].pixels;
        Json row = Json::object(), changed = Json::array(), legacy = Json::array();
        Json shifts = Json::array(), masses = Json::array(), xs = Json::array(), old_xs = Json::array();
        row.set("stage", Json(b.name));
        row.set("units", Json(b.units));
        for (int c = 0; c < 3; ++c) {
            changed.push(Json(double(differences(a.pixels, b.pixels, c))));
            const auto old_x = center(b.pixels, c);
            old_xs.push(old_x ? Json(*old_x) : Json());
            legacy.push(delta_x(center(a.pixels, c), old_x));
            const auto base = measure(a.pixels, fa, c, 24);
            const auto moved = measure(b.pixels, fb, c, 24);
            auto dx = delta_x(base.x(), moved.x());
            if (i == 1 && !empty && red && c == 0)
                check(dx.is_number() && std::copysign(1., red) * dx.as_double() > .2,
                      "wrong red displacement at lens after flat subtraction");
            if (i + 1 == on.size() && !empty && c < 2)
                check(dx.is_number(), "missing final spot");
            shifts.push(std::move(dx));
            masses.push(Json(moved.mass));
            xs.push(moved.x() ? Json(*moved.x()) : Json());
        }
        row.set("changed", std::move(changed));
        row.set("median_dx_px", std::move(legacy));
        row.set("flat_dx_px", std::move(shifts));
        row.set("flat_mass", std::move(masses));
        row.set("flat_x_px", std::move(xs));
        row.set("median_x_px", std::move(old_xs));
        if (!empty && (b.units == linear || b.name == "print_output" || i + 1 == on.size()))
            row.set("green_windows", window_sweep(a.pixels, b.pixels, fa, fb));
        if (!empty && b.name == "print_output")
            row.set("clamp_only_green_dx_px", delta_x(measure(a.pixels, fa, 1, 24, true).x(),
                                                      measure(b.pixels, fb, 1, 24, true).x()));
        rows.push(std::move(row));
    }
    return rows;
}

struct Case {
    float gray;
    float level;
    bool extra = false;
    bool empty() const { return gray == level; }
};

constexpr std::array<Case, 19> conditions{{
    {0, 0}, {0, .25f}, {0, 1}, {0, 2.5f}, {0, 8},
    {.18f, .18f}, {.18f, .36f}, {.18f, .9f}, {.18f, 2.2f},
    {.18f, .225f, true}, {.18f, .27f, true}, {.18f, .45f, true}, {.18f, .54f, true},
    {.05f, .05f}, {.05f, .2f},
    {.05f, .06f, true}, {.05f, .065f, true}, {.05f, .075f, true}, {.05f, .09f, true}
}};

void self_test() {
    auto flat = scene(.18f, .18f);
    auto signal = scene(.18f, .36f);
    check(!center(flat, 1) && !measure(flat, flat, 1, 24).x(), "empty field reported signal");
    check(measure(signal, flat, 1, 24).x() == sx, "incorrect reference window");
    const auto i = 3 * (sy * w + sx + 25) + 1;
    signal[i] = 2;
    auto windows = window_sweep(scene(.18f, .36f), signal, flat, flat).items();
    check(windows[1].at("dx_px").as_double(-1) == 0 &&
          windows[2].at("delta_vs_49_px").as_double() > 0, "failed to detect truncation");
    check(measure(signal, flat, 1, 32, true).mass < measure(signal, flat, 1, 32).mass,
          "clamping control not sensitive");
    Trace off{{"input", input, flat}, {"lens_aberrations", input, flat}, {}};
    auto broken = off;
    broken[1].pixels[i] = 0;
    bool refused = false;
    try { verify_lens(off, broken); } catch (const std::runtime_error&) { refused = true; }
    check(refused, "missed green change at lens outside the original window");
}

int sweep(const std::string& resources, const std::string& api, bool extended) {
    const char* optical = std::getenv("SPK_V2_REFERENCE_OPTICAL");
    check(optical && std::string(optical) == "1" && !std::getenv("SPEKTRAFILM_DISABLE_FUSION"),
          "require reference optical and default fusion");
    Json backend;
    std::vector<Case> matrix;
    for (auto test : conditions)
        if (extended || !test.extra) matrix.push_back(test);
    check(matrix.size() == (extended ? 19 : 11), "unexpected matrix size");
    std::vector<Frames> expected(matrix.size());
    {
        std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine(
            spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
        check(bool(engine), spk_last_error(nullptr));
        backend = parse(spk_capabilities(engine.get())).at("backend");
        check(backend.at("vulkan_api_version").as_string() == api &&
              backend.at("render_core").as_string() == "native-vulkan" &&
              backend.at("working_precision").as_string() == "float32", "wrong native backend");
        for (size_t k = 0; k < matrix.size(); ++k) {
            const auto spot = scene(matrix[k].gray, matrix[k].level);
            for (size_t j = 0; j < red_ca.size(); ++j)
                expected[k][j] = reference(engine.get(), spot, recipe(red_ca[j]));
        }
    }
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", error));
    check(bool(gpu), error);
    check(gpu->vulkan_api_version() && api == gpu->vulkan_api_version() &&
          backend.at("gpu").as_string() == gpu->device_name(), "replay device mismatch");
    Blob blob;
    Colour colour;
    SetupCache cache;
    check(blob.open(resources + "/spektrafilm_constants.bin", error) && colour.init(blob, error)
          && cache.set_resources_dir(resources, error), error);
    std::ifstream f(resources + "/neutral_print_filters.json", std::ios::binary);
    check(bool(f), "missing neutral_print_filters.json");
    const auto db = parse(std::string(std::istreambuf_iterator<char>(f), {}));

    auto run = [&](const Pixels& spot, double red, const Packed& full) {
        Params p;
        check(init_params(resources, "kodak_portra_400", "kodak_supra_endura", db, p, error), error);
        apply_delta(p, recipe(red));
        p.settings.working_precision = "float32";
        check(digest(p, db, error), error);
        apply_stock_grain_calibration(p);
        apply_stock_grain_structure(p);
        Pipeline pipe(gpu.get(), &colour, &blob, &cache);
        check(pipe.build(p, error), error);
        check(!pipe.minilab_active() && !pipe.mask_on_ && !pipe.di_active_ &&
              !p.print_render.edr_enabled && pipe.output_cctf_mode_ == 0, "unexpected print path");
        gpu->begin_frame();
        auto trace = replay(*gpu, pipe, spot, full);
        gpu->end_frame();
        return trace;
    };

    Json report = Json::object(), cases = Json::array();
    report.set("api", Json(api));
    report.set("plan", Json(std::string(extended ? "R3-04-B" : "R3-04-A")));
    report.set("gpu", Json(gpu->device_name()));
    Triplet flats;
    float flat_gray = -1;
    bool flat_interior = false;
    std::optional<bool> original;
    int gray18 = 0, gray05 = 0;
    for (size_t k = 0; k < matrix.size(); ++k) {
        const auto test = matrix[k];
        const auto spot = scene(test.gray, test.level);
        const bool historic = test.gray == 0 && test.level == 8;
        Json item = Json::object(), frames = Json::array();
        item.set("gray", Json(double(test.gray)));
        item.set("level", Json(double(test.level)));
        item.set("empty", Json(test.empty()));
        item.set("historical", Json(historic));
        if (test.empty()) {
            flat_gray = test.gray;
            flats = {};
        }
        check(test.gray == flat_gray, "flat must precede its spots");
        bool interior = true;
        Trace baseline;
        for (size_t j = 0; j < red_ca.size(); ++j) {
            auto trace = run(spot, red_ca[j], expected[k][j]);
            if (test.empty()) flats[j] = std::move(trace);
            else if (!j) baseline = std::move(trace);
            const auto& off = test.empty() ? flats[0] : baseline;
            const auto& current = test.empty() ? flats[j] : (!j ? baseline : trace);
            auto row = frame(current, red_ca[j], interior);
            row.set("stages", stages(off, current, flats[0], flats[j], red_ca[j], test.empty()));
            if (historic && j) {
                Json legacy = Json::object();
                const bool pass = compare(off, current, j == 1 ? +1 : -1, legacy);
                if (j == 1) original = pass;
                report.set(j == 1 ? "original_positive" : "reverse_control", std::move(legacy));
            }
            frames.push(std::move(row));
        }
        if (test.empty()) flat_interior = interior;
        const bool clean = !test.empty() && interior && flat_interior;
        if (clean && test.gray == .18f) ++gray18;
        if (clean && test.gray == .05f) ++gray05;
        item.set("all_frames_interior", Json(interior));
        item.set("unclipped_pair", Json(clean));
        item.set("frames", std::move(frames));
        cases.push(std::move(item));
    }
    check(original.has_value(), "missing original condition");
    const bool coverage = gray18 >= 2 && gray05 >= 1;
    report.set("cases", std::move(cases));
    report.set("unclipped_coverage", Json(coverage));
    report.set("original_pass", Json(*original));
    std::cout << report.dump() << '\n';
    if (!coverage) return 3;
    return *original ? 0 : 1;
}
}  // namespace

int main(int argc, char** argv) try {
    if (argc == 2 && std::string(argv[1]) == "--self-test") {
        self_test();
        std::cout << "CPU controls OK\n";
        return 0;
    }
    const bool extended = argc == 4 && std::string(argv[3]) == "--extended";
    check(argc == 3 || extended, "lens_sweep <resources> <expected Vulkan API> [--extended] | --self-test");
    return sweep(argv[1], argv[2], extended);
} catch (const std::exception& ex) {
    std::cerr << "lens sweep failed: " << ex.what() << '\n';
    return 2;
}
