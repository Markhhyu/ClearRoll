#include "export_handlers.hpp"
#include "rpc_handlers.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iterator>
#include <limits>

#include "export_pipeline.hpp"
#include "host_context.hpp"
#include "instant_caption.hpp"
#include "instant_finish.hpp"
#include "instant_mtf.hpp"
#include "local_grade.hpp"
#include "mask_handlers.hpp"
#include "params_schema_generated.hpp"
#include "platform.hpp"
#include "retouch_handlers.hpp"
#include "rpc_common.hpp"
#include "subject_rpc.hpp"
#include "rpc_router.hpp"
#include "session_handlers.hpp"
#include "view_request.hpp"
#include "watermark.hpp"

namespace spkhost::app {

Exif exif_of(const Metadata& m) {
    Exif e;
    e.make = m.make;
    e.model = m.model;
    e.lens = m.lens;
    e.datetime_original = m.datetime_original;
    e.iso = m.iso.value_or(0);
    e.shutter_s = m.shutter_s.value_or(0);
    e.aperture = m.aperture.value_or(0);
    e.focal_mm = m.focal_mm.value_or(0);
    e.exposure_program = m.exposure_program; e.exposure_bias_ev = m.exposure_bias_ev; e.focal_35mm = m.focal_35mm;
    e.extra = m.extra_exif;
    return e;
}

// --- export ---------------------------------------------------------------------

struct Encoded {
    std::vector<uint8_t> bytes;
};

// Linear target RGB -> file bytes in `format`.
void encode_file(const OutputTransform& t, std::vector<float>& lin, uint32_t w, uint32_t h,
                 const std::string& format, int quality, const std::vector<uint8_t>& icc, std::vector<uint8_t>& out,
                 const Exif* exif) {
    std::string error;
    if (format == "tiff16" || format == "png16" || format == "avif" || format == "jxl") {
        std::vector<uint16_t> rgba;
        t.encode_rgba16(lin, rgba);
        std::vector<uint16_t> rgb(size_t(w) * h * 3);
        for (size_t p = 0; p < size_t(w) * h; ++p) for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = rgba[p * 4 + c];
        const bool encoded = format == "jxl"
            ? encode_jxl(reinterpret_cast<const uint8_t*>(rgb.data()), w, h, icc, out, error, exif)
            : format == "avif" ? encode_avif(reinterpret_cast<const uint8_t*>(rgb.data()), w, h, icc, out, error, exif)
            : format == "png16" ? encode_png16(reinterpret_cast<const uint8_t*>(rgb.data()), w, h, icc, out, error, exif)
            : encode_tiff(rgb.data(), w, h, 16, icc, out, error, exif);
        if (!encoded) throw HostError{"io_error", error};
        return;
    }
    std::vector<uint8_t> rgba;
    t.encode_rgba8(lin, rgba);
    std::vector<uint8_t> rgb(size_t(w) * h * 3);
    for (size_t p = 0; p < size_t(w) * h; ++p) for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = rgba[p * 4 + c];
    bool ok = false;
    if (format == "tiff8") ok = encode_tiff(rgb.data(), w, h, 8, icc, out, error, exif);
    else if (format == "png") ok = encode_png8(rgb.data(), w, h, icc, out, error, exif);
    else if (format == "jpeg") ok = encode_jpeg(rgb.data(), w, h, quality, icc, out, error, exif);
    else if (format == "webp") ok = encode_webp(rgb.data(), w, h, icc, out, error, exif);
    else throw HostError{"bad_request", "unsupported raster export format"};
    if (!ok) throw HostError{"io_error", error};
}

void check_format(const std::string& format) {
    const auto& formats = spk::param_schema::outputFormat;
    if (std::find(formats.begin(), formats.end(), format) == formats.end())
        throw HostError{"bad_request", "unsupported raster export format"};
}

void shrink_to(std::vector<float>& lin, uint32_t& w, uint32_t& h, uint32_t long_edge) {
    const uint32_t l = std::max(w, h);
    if (!long_edge || l <= long_edge) return;
    const double scale = double(long_edge) / l;
    const uint32_t dw = std::max(1u, uint32_t(std::lround(w * scale)));
    const uint32_t dh = std::max(1u, uint32_t(std::lround(h * scale)));
    std::vector<float> out;
    resize_area(lin.data(), w, h, 3, dw, dh, out);
    lin.swap(out);
    w = dw; h = dh;
}

Json written(const fs::path& path, uint32_t w, uint32_t h, size_t bytes, const std::string& space) {
    Json r = Json::object();
    r.set("path", str(path_utf8(path)));
    r.set("width", number(w));
    r.set("height", number(h));
    r.set("bytes", number(double(bytes)));
    if (!space.empty()) r.set("color_space", str(space));
    return r;
}

struct ExportPrepared {
    fs::path path;
    std::string format;
    bool cineon = false;
    TiffOptions tiff_options;
    spkhost::InstantFrameFamily instant_frame;
    bool instant_frame_active = false;
    spkhost::InstantPaperStyle instant_paper;
    std::string instant_caption;
    double instant_development = 1.0;
    double instant_gloss = 0.0;
    spkhost::WatermarkSpec watermark;
    const char* watermark_font = nullptr;
    bool watermark_active = false;
    spk::view::Request req;
    std::vector<spkhost::LocalLayer> local_layers;
    bool overwrite = false;
    int quality = 92;
    bool has_generation = false;
    Json generation;
    std::string progress;
    std::string source_path;
};

struct ExportRendered {
    ExportSubject subject;
    uint32_t id = 0;
    std::string method;
    std::chrono::steady_clock::time_point started;
    ExportPrepared prep;
    std::string session_id;
    bool private_session = false;
    Json open_timings;
    Metadata metadata;
    spk::view::Result v;
    bool gpu_local = false;
    LocalPassTiming pre_local;
    // WP-3E: what this export injected into the print for optical dodge/burn.
    OpticalPrintExposureReport optical;
    OutputTransform local_transform;
    std::string mask_key;
    std::vector<float> subject_source_rgb;
    uint32_t subject_source_w = 0;
    uint32_t subject_source_h = 0;
};

ExportPrepared parse_export_request(HostContext& host, const Request& q, bool has_proof, bool cineon) {
    ExportPrepared prep;
    prep.path = has_proof ? fs::path{} : utf8_path(require_string(q.params, "path"));
    prep.format = optional_string(q.params, "format", "tiff16");
    prep.cineon = cineon || (has_proof && prep.format == "di");
    if (!prep.cineon) check_format(prep.format);
    const auto compression = optional_string(q.params, "tiff_compression", "none");
    if (compression != "none" && compression != "lzw" && compression != "deflate")
        throw HostError{"bad_request", "tiff_compression must be none, lzw or deflate"};
    if (!q.params.at("embed_preview").is_null() && !q.params.at("embed_preview").is_bool())
        throw HostError{"bad_request", "embed_preview must be a boolean"};
    prep.tiff_options = TiffOptions{compression == "lzw", q.params.at("embed_preview").as_bool(false), compression == "deflate"};
    if (!prep.cineon && prep.format != "tiff8" && prep.format != "tiff16" &&
        (prep.tiff_options.lzw || prep.tiff_options.deflate || prep.tiff_options.embed_preview))
        throw HostError{"bad_request", "TIFF options require a TIFF format"};
    prep.instant_paper.auto_paper = true;
    {
        const Json& spec = q.params.at("instant_frame");
        if (!spec.is_null()) {
            if (!spec.is_object()) throw HostError{"bad_request", "instant_frame must be an object"};
            if (!spkhost::instant_frame_family(require_string(spec, "family"), prep.instant_frame))
                throw HostError{"bad_request", "unknown instant_frame family"};
            const Json& paper = spec.at("paper");
            if (!paper.is_null()) {
                if (!paper.is_string()) throw HostError{"bad_request", "instant_frame.paper must be a string"};
                if (!spkhost::instant_paper_style(paper.as_string(), prep.instant_paper))
                    throw HostError{"bad_request", "unknown instant_frame paper"};
            }
            const Json& custom = spec.at("paper_style");
            if (!custom.is_null()) {
                if (!custom.is_object()) throw HostError{"bad_request", "instant_frame.paper_style must be an object"};
                const auto colour = [&](const char* key, uint8_t out[3]) {
                    const Json& a = custom.at(key);
                    if (!a.is_array() || a.items().size() != 3)
                        throw HostError{"bad_request", std::string("instant_frame.paper_style.") + key + " must be three numbers"};
                    const auto items = a.items();
                    for (int c = 0; c < 3; ++c) {
                        const Json& n = items.at(size_t(c));
                        if (!n.is_number()) throw HostError{"bad_request", "instant_frame.paper_style colours must be numbers"};
                        out[c] = static_cast<uint8_t>(std::clamp(n.as_double(), 0.0, 255.0));
                    }
                };
                colour("base", prep.instant_paper.base);
                colour("accent", prep.instant_paper.accent);
                colour("ink", prep.instant_paper.ink);
                const std::string pattern = require_string(custom, "pattern");
                static const char* const kPatterns[] = {"solid", "gradient", "stripes", "rainbow", "dots", "checker", "pinstripe"};
                bool known = false;
                for (size_t i = 0; i < sizeof(kPatterns) / sizeof(kPatterns[0]); ++i) {
                    if (pattern == kPatterns[i]) {
                        prep.instant_paper.pattern = static_cast<spkhost::InstantPaperPattern>(i);
                        known = true;
                        break;
                    }
                }
                if (!known) throw HostError{"bad_request", "instant_frame.paper_style.pattern is unknown"};
                const Json& frequency = custom.at("frequency");
                const Json& duty = custom.at("duty");
                if (!frequency.is_null()) {
                    if (!frequency.is_number()) throw HostError{"bad_request", "instant_frame.paper_style.frequency must be a number"};
                    prep.instant_paper.frequency = frequency.as_double();
                }
                if (!duty.is_null()) {
                    if (!duty.is_number()) throw HostError{"bad_request", "instant_frame.paper_style.duty must be a number"};
                    prep.instant_paper.duty = duty.as_double();
                }
                prep.instant_paper.auto_paper = false;
            }
            const Json& caption = spec.at("caption");
            if (!caption.is_null()) {
                if (!caption.is_string()) throw HostError{"bad_request", "instant_frame.caption must be a string"};
                prep.instant_caption = caption.as_string();
                if (prep.instant_caption.size() > 200)
                    throw HostError{"bad_request", "instant_frame.caption is too long"};
            }
            const Json& development = spec.at("development");
            if (!development.is_null()) {
                if (!development.is_number() || development.as_double() < 0 || development.as_double() > 1)
                    throw HostError{"bad_request", "instant_frame.development must be a number in 0..1"};
                prep.instant_development = development.as_double();
            }
            const Json& gloss = spec.at("gloss");
            if (!gloss.is_null()) {
                if (!gloss.is_number() || gloss.as_double() < 0 || gloss.as_double() > 1)
                    throw HostError{"bad_request", "instant_frame.gloss must be a number in 0..1"};
                prep.instant_gloss = gloss.as_double();
            }
            prep.instant_frame_active = true;
        }
    }
    if (prep.cineon && prep.instant_frame_active)
        throw HostError{"bad_request", "instant_frame cannot be written into a Digital Intermediate"};
    prep.watermark_font = spkhost::watermark_font_file("sans");
    {
        const Json& spec = q.params.at("watermark");
        if (!spec.is_null()) {
            if (!spec.is_object()) throw HostError{"bad_request", "watermark must be an object"};
            if (!spec.at("text").is_string()) throw HostError{"bad_request", "watermark.text must be a string"};
            prep.watermark.text = spec.at("text").as_string();
            if (prep.watermark.text.empty() || prep.watermark.text.size() > 800)
                throw HostError{"bad_request", "watermark.text must be nonempty UTF-8 (up to 200 characters)"};
            if (spec.has("font")) {
                if (!spec.at("font").is_string()) throw HostError{"bad_request", "watermark.font must be a string"};
                prep.watermark_font = spkhost::watermark_font_file(spec.at("font").as_string());
                if (!prep.watermark_font) throw HostError{"bad_request", "unknown watermark.font"};
            }
            if (spec.has("position")) {
                if (!spec.at("position").is_string()) throw HostError{"bad_request", "watermark.position must be a string"};
                prep.watermark.position = spec.at("position").as_string();
                if (prep.watermark.position != "bottom-right" && prep.watermark.position != "bottom-left" &&
                    prep.watermark.position != "top-right" && prep.watermark.position != "top-left" &&
                    prep.watermark.position != "center")
                    throw HostError{"bad_request", "unknown watermark.position"};
            }
            if (!spec.at("opacity").is_null()) {
                if (!spec.at("opacity").is_number()) throw HostError{"bad_request", "watermark.opacity must be a number"};
                prep.watermark.opacity = spec.at("opacity").as_double();
                if (prep.watermark.opacity < 0.05 || prep.watermark.opacity > 1.0)
                    throw HostError{"bad_request", "watermark.opacity must be 0.05..1"};
            }
            if (!spec.at("size").is_null()) {
                if (!spec.at("size").is_number()) throw HostError{"bad_request", "watermark.size must be a number"};
                prep.watermark.size = spec.at("size").as_double();
                if (prep.watermark.size < 0.01 || prep.watermark.size > 0.20)
                    throw HostError{"bad_request", "watermark.size must be 0.01..0.20"};
            }
            prep.watermark_active = true;
        }
    }
    if (prep.cineon && prep.watermark_active)
        throw HostError{"bad_request", "watermark cannot be written into a Digital Intermediate"};
    Json view_params = q.params;
    if (prep.cineon) { view_params.set("color_space", str("prophoto")); view_params.set("long_edge", number(0)); }
    prep.req = view_request(host, view_params, true);
    prep.req.cineon = prep.cineon;
    bind_look_lut(prep.req, q.params, q.payload);
    if (prep.cineon && prep.req.no_film) throw HostError{"bad_request", "no_film cannot write a Digital Intermediate"};
    if (prep.req.no_film && (q.params.has("pair") || q.params.at("params").at("overscan_pair").as_bool()))
        throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
    prep.req.output_channels = 3;
    prep.req.rgba16 = prep.cineon || prep.format == "tiff16" || prep.format == "png16" || prep.format == "avif" || prep.format == "jxl";
    prep.req.linear_output = !prep.cineon && prep.format == "exr";
    prep.req.proof_bit_depth = prep.req.linear_output ? 32 : (!prep.cineon && prep.format == "avif" ? 12 : 0);
    if (prep.req.linear_output && (prep.instant_frame_active || prep.watermark_active))
        throw HostError{"bad_request", "OpenEXR requires the instant frame and watermark to be disabled"};
    prep.local_layers = local_layers_or_throw(q.params);
    if (prep.cineon && !prep.local_layers.empty())
        throw HostError{"bad_request", "local adjustments are unavailable for a Digital Intermediate export"};
    if (has_proof) {
        const auto& edge = q.params.at("proof_long_edge");
        if (!edge.is_number() || edge.as_double() < 1 || edge.as_double() > 4096 || edge.as_double() != edge.as_int())
            throw HostError{"bad_request", "proof_long_edge must be an integer between 1 and 4096"};
        prep.req.proof_long_edge = uint32_t(edge.as_int());
        prep.req.proof_display = engine_space_name(optional_string(q.params, "display", "srgb"));
        if (prep.req.proof_display != "sRGB" && prep.req.proof_display != "Display P3")
            throw HostError{"bad_request", "proof display must be srgb or display-p3"};
    }
    prep.overwrite = q.params.at("overwrite").as_bool(false);
    prep.quality = q.params.at("quality").as_int(92);
    if (q.params.has("generation")) {
        prep.has_generation = true;
        prep.generation = q.params.at("generation");
    }
    std::error_code ec;
    if (!has_proof && !prep.overwrite && fs::exists(prep.path, ec))
        throw HostError{"destination_exists", "destination exists: " + path_utf8(prep.path)};
    prep.progress = optional_string(q.params, "progress_id");
    return prep;
}

Json finish_export_write(HostContext& host, ExportRendered& job, bool pipelined) {
    auto cancel_check = [&]() {
        if (pipelined) host.check_progress_cancelled(job.prep.progress);
        else host.check_cancelled();
    };
    cancel_check();
    const auto& prep = job.prep;
    auto& v = job.v;
    std::string error;
    std::vector<uint8_t> icc;
    ExrColor exr_color;
    const bool has_profile = prep.req.linear_output
        ? exr_color_for(prep.req.target_space, host.resources, exr_color, error)
        : icc_for(prep.cineon ? "sRGB" : prep.req.target_space, host.resources, icc, error);
    if (!has_profile) throw HostError{"io_error", error};
    const auto exif = exif_of(job.metadata);
    const size_t rgb_bytes = prep.req.linear_output ? 3 * sizeof(float) : (prep.req.rgba16 ? 6 : 3);
    if (v.pixels.size() != size_t(v.width) * v.height * rgb_bytes)
        throw HostError{"internal", "GPU export returned invalid RGB size"};
    LocalPassTiming export_local;
    if (!prep.local_layers.empty()) {
        if (job.gpu_local) {
            export_local.mask_ms = job.pre_local.mask_ms;
            export_local.grade_ms = v.local_ms;
        } else {
            spkhost::SubjectSource src;
            if (!job.subject_source_rgb.empty()) {
                src.rgb = job.subject_source_rgb.data();
                src.width = job.subject_source_w;
                src.height = job.subject_source_h;
            }
            if (prep.req.linear_output) {
                std::vector<float> linear(v.pixels.size() / sizeof(float));
                std::memcpy(linear.data(), v.pixels.data(), v.pixels.size());
                spkhost::LocalGradeTiming timing;
                spkhost::apply_local_layers(linear.data(), v.width, v.height, prep.local_layers,
                    job.mask_key, src.rgb ? &src : nullptr, &timing);
                std::memcpy(v.pixels.data(), linear.data(), v.pixels.size());
                export_local.mask_ms = timing.mask_ms;
                export_local.grade_ms = timing.grade_ms;
            } else {
                grade_rgb_pixels(job.local_transform, prep.local_layers, v.width, v.height,
                                 prep.req.rgba16, v.pixels, job.mask_key,
                                 src.rgb ? &src : nullptr, &export_local);
            }
        }
    }
    if (prep.instant_frame_active) {
        const uint32_t foot = spkhost::instant_frame_foot(v.width, v.height, prep.instant_frame);
        uint8_t paper_rgb[3], ink[3];
        spkhost::apply_instant_mtf(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.instant_frame.short_mm);
        spkhost::instant_paper_base(prep.instant_paper, prep.instant_frame, paper_rgb);
        spkhost::instant_paper_ink(prep.instant_paper, prep.instant_frame, ink);
        spkhost::apply_instant_development(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, paper_rgb, prep.instant_development);
        spkhost::compose_instant_frame(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.instant_frame, prep.instant_paper);
        if (!prep.instant_caption.empty())
            spkhost::draw_instant_caption(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, foot, prep.instant_caption,
                                          ink, host.resources / "fonts" / "PatrickHand-Regular.ttf",
                                          host.resources / "fonts" / "MaShanZheng-Regular.ttf");
        spkhost::apply_instant_gloss(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.instant_gloss);
    }
    std::vector<uint8_t> corner_alpha;
    if (prep.instant_frame_active && (prep.format == "png" || prep.format == "png16" || prep.format == "webp" || prep.format == "avif" || prep.format == "jxl"))
        corner_alpha = spkhost::instant_corner_alpha(v.width, v.height);
    if (prep.watermark_active && !spkhost::draw_watermark(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.watermark,
                                                          host.resources / "fonts" / prep.watermark_font))
        throw HostError{"watermark_error", "watermark text cannot be drawn with the selected font"};
    Json lut_paths = Json::array();
    std::error_code ec;
    if (prep.cineon) {
        if (v.preview_rgb.size() != size_t(v.preview_width) * v.preview_height * 3)
            throw HostError{"internal", "Cineon preview returned invalid RGB size"};
        for (const char* name : {"SpektraLab DI view, Cineon to ProPhoto RGB.cube", "SpektraLab DI view, Cineon to Rec709.cube"}) {
            cancel_check();
            const auto source = host.resources / "DI" / name, target = prep.path.parent_path() / name;
            std::ifstream input(source, std::ios::binary);
            if (!input) throw HostError{"io_error", "missing DI view LUT: " + path_utf8(source)};
            std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(input)), {});
            bool check_existing = fs::exists(target, ec);
            if (!check_existing && !write_file_atomic(target, bytes, false, error, &check_existing) && !check_existing)
                throw HostError{"io_error", error};
            if (check_existing) {
                std::ifstream existing(target, std::ios::binary);
                if (fs::file_size(target, ec) != bytes.size() || ec || !existing ||
                    std::vector<uint8_t>((std::istreambuf_iterator<char>(existing)), {}) != bytes)
                    throw HostError{"io_error", "existing DI view LUT differs; choose another export folder: " + path_utf8(target)};
            }
            lut_paths.push(str(path_utf8(target)));
        }
    }
    const auto encode_start = Clock::now();
    progress_event_id(job.session_id, prep.progress, 0.8, "encode");
    bool destination_exists = false;
    const bool ok = write_file_atomic(prep.path, [&](std::FILE* file, std::string& why) {
        cancel_check();
        bool encoded = false;
        if (prep.cineon) encoded = encode_cineon_file(file, v.pixels.data(), v.width, v.height,
            v.preview_rgb.data(), v.preview_width, v.preview_height, icc, why, &exif, prep.tiff_options.lzw, prep.tiff_options.deflate);
        else if (prep.format == "jpeg") encoded = encode_jpeg_file(file, v.pixels.data(), v.width, v.height,
            prep.quality, icc, why, &exif);
        else if (prep.format == "png") encoded = encode_png8_file(file, v.pixels.data(), v.width, v.height, icc, why, &exif,
            corner_alpha.empty() ? nullptr : corner_alpha.data());
        else if (prep.format == "png16") encoded = encode_png16_file(file, v.pixels.data(), v.width, v.height, icc, why, &exif,
            corner_alpha.empty() ? nullptr : corner_alpha.data());
        else if (prep.req.linear_output)
            encoded = encode_exr_file(file, v.pixels.data(), v.width, v.height, exr_color, why, &exif);
        else if (prep.format == "jxl") encoded = encode_jxl_file(file, v.pixels.data(), v.width, v.height, icc, why, &exif,
            corner_alpha.empty() ? nullptr : corner_alpha.data());
        else if (prep.format == "avif") encoded = encode_avif_file(file, v.pixels.data(), v.width, v.height, icc, why, &exif,
            corner_alpha.empty() ? nullptr : corner_alpha.data());
        else if (prep.format == "webp") encoded = encode_webp_file(file, v.pixels.data(), v.width, v.height, icc, why, &exif,
            corner_alpha.empty() ? nullptr : corner_alpha.data());
        else encoded = encode_tiff_file(file, v.pixels.data(),
            v.width, v.height, prep.format == "tiff16" ? 16 : 8, icc, prep.tiff_options, why, &exif);
        cancel_check(); // cancellation during compression never commits a partial file
        return encoded;
    }, prep.overwrite, error, &destination_exists);
    if (!ok) throw HostError{destination_exists ? "destination_exists" : "io_error", error};
    const auto bytes = fs::file_size(prep.path, ec);
    if (ec) throw HostError{"io_error", "cannot stat written file: " + path_utf8(prep.path)};
    Json r = written(prep.path, v.width, v.height, size_t(bytes), prep.req.target_space);
    auto timings = view_timings(v, ms_since(job.started));
    note_local_timings(timings, export_local);
    timings.set("encode_write", number(ms_since(encode_start)));
    timings.set("optical_dodge_burn", number(job.optical.ms));
    if (job.private_session) timings.set("source", std::move(job.open_timings));
    r.set("timings_ms", std::move(timings)); r.set("print_cached", Json(v.print_cached));
    r.set("optical_dodge_burn", optical_print_exposure_json(job.optical));
    if (prep.has_generation) r.set("generation", prep.generation);
    r.set("exif_copied", Json(true));
    if (prep.req.linear_output) r.set("encoding", str("linear"));
    if (prep.cineon) {
        r.set("encoding", str("cineon")); r.set("primaries", str("ProPhoto RGB"));
        r.set("color_space", str("untagged Cineon")); r.set("view_luts", std::move(lut_paths));
    }
    progress_event_id(job.session_id, prep.progress, 1, "done");
    return r;
}

void suspend_editor_caches_for_export(HostContext& host) {
    std::vector<std::shared_ptr<Session>> editors;
    {
        std::lock_guard<std::mutex> lock(host.sessions_mutex);
        for (const auto& entry : host.sessions) editors.push_back(entry.second);
    }
    // Preserve the exact random film result. Re-decoding/re-rendering an
    // editor to save memory would change its grain after batch export.
    for (const auto& editor : editors) {
        host.check_cancelled();
        std::string why;
        if (!spk::view::suspend(editor->handle, why))
            throw HostError{"io_error", "cannot suspend editor cache: " + why};
    }
    spk::view::trim_idle_memory(host.engine);
    host.check_cancelled();
}

struct ScopedExportSession {
    HostContext& host;
    std::shared_ptr<Session> session;
    bool owned;
    ~ScopedExportSession() {
        if (!owned) return;
        std::lock_guard<std::mutex> lock(host.sessions_mutex);
        if (session->handle) spk_session_release(session->handle);
        session->handle = nullptr;
        host.sessions.erase(session->id);
    }
};

void render_export_view(HostContext& host, const std::shared_ptr<Session>& s, const Json& params, ExportRendered& rendered,
                        LocalPassTiming* proof_timing, bool transfer_subject_source) {
    auto& prep = rendered.prep;
    auto& req = prep.req;
    const auto& local_layers = prep.local_layers;
    const auto& progress = prep.progress;
    // Bypass exports must not apply dormant film params to a resident editor.
    if (!req.no_film) apply_snapshot(host, s, params);
    if (rendered.private_session && params.has("retouch")) {
        std::vector<spkhost::RetouchOp> retouch_ops;
        std::string rerr;
        if (!spkhost::parse_retouch_ops(params.at("retouch"), retouch_ops, rerr))
            throw HostError{"bad_request", rerr};
        if (!retouch_ops.empty()) sync_session_retouch_ops(host, *s, retouch_ops, progress);
    }
    const Json* explicit_src_geom = params.has("source_geometry") ? &params.at("source_geometry") : nullptr;
    const SubjectFrameLayout subject_layout = resolve_subject_frame_layout(*s, req, explicit_src_geom);
    spkhost::SubjectSource subject_source;
    bool want_subject_source = false;
    bool fresh_subject_source = false;
    for (const auto& layer : local_layers) if (layer.kind == 2) want_subject_source = true;
    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        if (fresh_subject_source && host.engine) spk::view::trim_idle_memory(host.engine);
    }
    if (s->pair_source) {
        if (!s->pair_info.at("left").at("available").as_bool() || !s->pair_info.at("right").at("available").as_bool())
            throw HostError{"bad_request", "fill both half-frame holes with readable photographs before exporting"};
        req.pair = pair_view_recipe(*s, &params.at("pair"));
    }
    progress_event(*s, progress, 0, "render");
    if (!req.no_film && params.has("scene_placement")) {
        const auto& intent = params.at("scene_placement");
        if (!intent.is_object()) throw HostError{"bad_request", "scene_placement must be an object"};
        char* text = nullptr;
        const auto status = spk_scene_latitude(s->handle, intent.dump().c_str(), &text);
        if (status != SPK_OK) { if (text) spk_string_free(text); host.engine_fail(status, "fit export scene placement"); }
        const Json fit = take_json(text).at("fit");
        const Json& delta = fit.at("params_delta");
        if (!fit.at("valid").as_bool() || !delta.is_object())
            throw HostError{"bad_request", "scene placement cannot be fitted to this photograph: " + fit.at("issues").dump()};
        if (!delta.at("scene_latitude_active").is_bool() || !delta.at("scene_latitude_norm").is_string())
            throw HostError{"engine_error", "incomplete scene placement fit"};
        for (const char* key : {"scene_latitude_highlight_knee", "scene_latitude_highlight_room", "scene_latitude_shadow_knee",
                               "scene_latitude_shadow_room", "scene_latitude_rolloff", "scene_latitude_max_lift"})
            if (!delta.at(key).is_number() || !std::isfinite(delta.at(key).as_double()))
                throw HostError{"engine_error", "incomplete scene placement fit"};
        Json fitted = delta;
        if (params.has("scene_placement_side")) {
            if (!s->pair_source || optional_string(params, "scene_placement_side") != "right")
                throw HostError{"bad_request", "scene_placement_side must be right on a half-frame pair"};
            fitted = Json::object();
            for (const auto& kv : delta.fields()) {
                std::string key = kv.first;
                for (const char* suffix : {"active", "highlight_knee", "highlight_room", "shadow_knee", "shadow_room"})
                    if (key == std::string("scene_latitude_") + suffix) { key = std::string("scene_latitude_b_") + suffix; break; }
                fitted.set(key, kv.second);
            }
        }
        Json snapshot = Json::object(); snapshot.set("params", fitted); apply_snapshot(host, s, snapshot);
    }
    if (!local_layers.empty() && !prep.cineon) {
        uint32_t approx_w = 0, approx_h = 0;
        approx_view_dimensions(*s, subject_layout, subject_source.rgb ? &subject_source : nullptr,
                               req.long_edge ? req.long_edge : 4096u, approx_w, approx_h);
        rendered.gpu_local = spkhost::prepare_gpu_local_layers(
            local_layers, approx_w, approx_h, subject_mask_cache_key(*s, subject_layout),
            subject_source.rgb ? &subject_source : nullptr, req.local_layers, &rendered.pre_local.mask_ms, req.process_version);
        if (!rendered.gpu_local && req.process_version == ProcessVersion::Linear)
            throw HostError{"engine_error", "could not prepare local masks for process_version 2"};
        if (proof_timing && !rendered.gpu_local) {
            req.proof_local_fallback = [&](float* linear, uint32_t width, uint32_t height) {
                spkhost::LocalGradeTiming timing;
                spkhost::apply_local_layers(linear, width, height, local_layers,
                    subject_mask_cache_key(*s, subject_layout), subject_source.rgb ? &subject_source : nullptr, &timing);
                proof_timing->mask_ms = timing.mask_ms;
                proof_timing->grade_ms = timing.grade_ms;
            };
        }
    }
    // WP-3E: inject the print-side optical dodge/burn map before the print.
    // A Cineon/DI export rejects an active layer set here (no paper curve), and
    // a PV1 export is a structural no-op, exactly as in render_view.
    sync_optical_print_exposure(host, *s, req, subject_layout, &rendered.optical);
    host.check_cancelled();
    std::string error;
    if (!spk::view::render(s->handle, req, rendered.v, error)) {
        host.check_cancelled(); throw HostError{"engine_error", error};
    }
    req.proof_local_fallback = {};
    log_node_timings(s->handle);
    host.check_cancelled();
    if (!local_layers.empty() && !rendered.gpu_local && !proof_timing) {
        if (!req.linear_output)
            rendered.local_transform = host.transform(req.target_space, req.target_space);
        rendered.mask_key = subject_mask_cache_key(*s, subject_layout);
        if (subject_source.rgb) {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            if (transfer_subject_source) rendered.subject_source_rgb = std::move(s->subject_source_rgb);
            else rendered.subject_source_rgb = s->subject_source_rgb;
            rendered.subject_source_w = s->subject_source_width;
            rendered.subject_source_h = s->subject_source_height;
        }
    }
}

// A batch frame can open a private session without changing the editor's
// selection or producing a preview. Its immutable snapshot is the export.
Json m_export_frame(HostContext& host, const Request& q, std::vector<uint8_t>* proof_payload, bool cineon) {
    const auto started = Clock::now();
    ExportPrepared prep = parse_export_request(host, q, proof_payload != nullptr, cineon);
    auto& req = prep.req;
    const auto& progress = prep.progress;
    Running running(host, optional_string(q.params, "session"), progress);
    std::shared_ptr<Session> s;
    bool private_session = false;
    std::string source_path;
    Json private_decode, current_params, current_geometry;
    std::vector<spkhost::RetouchOp> current_retouch;
    if (!optional_string(q.params, "session").empty()) {
        // A different decode snapshot needs a private source. Inspect only
        // metadata first, so an already suspended editor stays on disk.
        s = host.find_session(q.params, false);
        req.process_version = host.request_process_version(q.params, s->process_version);
        if (req.no_film && s->pair_source)
            throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
        if (q.params.has("decode")) {
            const auto requested = decode_options(q.params.at("decode"));
            if (requested.raw_mode != s->decode.raw_mode || requested.temperature_k != s->decode.temperature_k ||
                requested.tint != s->decode.tint || requested.lens_correction != s->decode.lens_correction ||
                requested.input_color_space_override != s->decode.input_color_space_override) {
                // A pending UI redecode must not silently export older white balance.
                // Keep the editor's session intact and render the frozen decode privately.
                source_path = s->path;
                s.reset();
            }
        }
        if (s && s->bayer_process_version && *s->bayer_process_version != req.process_version) {
            // The frozen proof/export must not change the editor's demosaic.
            source_path = s->path;
            private_decode = decode_options_wire(s->decode);
            char* params = nullptr;
            const auto status = spk_get_params(s->handle, &params);
            if (status != SPK_OK) host.engine_fail(status, "get export session params");
            current_params = take_json(params);
            current_geometry = s->source_geometry;
            if (!q.params.has("retouch")) current_retouch = s->retouch_ops;
            s.reset();
        }
        if (s && (s->pair_source || q.params.has("pair"))) {
            if (!q.params.at("pair").is_object()) throw HostError{"bad_request", "pair export requires an immutable pair snapshot"};
            if (!s->pair_source || PairSource::signature(q.params.at("pair"), q.params.at("params"),s->pair) != s->pair_signature) {
                source_path = s->path; s.reset();
            }
        }
    } else source_path = require_string(q.params, "source_path");
    if (req.no_film && !s && pair_path(utf8_path(source_path)))
        throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
    if (!s && pair_path(utf8_path(source_path)) && !q.params.at("pair").is_object())
        throw HostError{"bad_request", "pair export requires an immutable pair snapshot"};
    Json open_timings;
    if (!s) {
        suspend_editor_caches_for_export(host);
        Request open = q;
        open.params.set("path", str(source_path));
        open.params.set("process_version", number(int(req.process_version)));
        if (!open.params.has("decode") && private_decode.is_object())
            open.params.set("decode", std::move(private_decode));
        if (current_params.is_object()) open.params.set("params", std::move(current_params));
        const auto opened = q.params.has("pair") ? m_pair(host, open, false, true) : m_open(host, open);
        open_timings = opened.at("timings_ms");
        Json identity = Json::object(); identity.set("session", opened.at("session"));
        s = host.find_session(identity); private_session = true;
    }
    ScopedExportSession close{host, s, private_session};
    running.bind(s->id);
    host.check_cancelled();
    if (current_geometry.is_object()) s->source_geometry = std::move(current_geometry);
    if (!current_retouch.empty()) sync_session_retouch_ops(host, *s, current_retouch, progress);
    std::string error;
    if (!spk::view::resume(s->handle, error))
        throw HostError{"io_error", "cannot restore editor cache: " + error};
    host.check_cancelled();
    ExportRendered rendered;
    rendered.prep = std::move(prep);
    rendered.private_session = private_session;
    LocalPassTiming proof_local;
    render_export_view(host, s, q.params, rendered, proof_payload ? &proof_local : nullptr, false);
    auto& v = rendered.v;
    if (proof_payload) {
        const auto& instant_frame = rendered.prep.instant_frame;
        const bool instant_frame_active = rendered.prep.instant_frame_active;
        const auto& instant_paper = rendered.prep.instant_paper;
        const auto& instant_caption = rendered.prep.instant_caption;
        const double instant_development = rendered.prep.instant_development;
        const double instant_gloss = rendered.prep.instant_gloss;
        const auto& watermark = rendered.prep.watermark;
        const char* watermark_font = rendered.prep.watermark_font;
        const bool watermark_active = rendered.prep.watermark_active;
        const auto& proof_request = rendered.prep.req;
        *proof_payload = std::move(v.pixels);
        if (rendered.gpu_local) {
            proof_local.mask_ms = rendered.pre_local.mask_ms;
            proof_local.grade_ms = v.local_ms;
        }
        // The proof is the export's own pixels, so the card shown here is the
        // card the file gets.
        if (instant_frame_active) {
            const uint32_t foot = spkhost::instant_frame_foot(v.width, v.height, instant_frame);
            uint8_t paper_rgb[3], ink[3];
            spkhost::apply_instant_mtf(*proof_payload, v.width, v.height, 4, instant_frame.short_mm);
            spkhost::instant_paper_base(instant_paper, instant_frame, paper_rgb);
            spkhost::instant_paper_ink(instant_paper, instant_frame, ink);
            spkhost::apply_instant_development(*proof_payload, v.width, v.height, 4, paper_rgb, instant_development);
            spkhost::compose_instant_frame(*proof_payload, v.width, v.height, 4, instant_frame, instant_paper);
            if (!instant_caption.empty())
                spkhost::draw_instant_caption(*proof_payload, v.width, v.height, 4, foot, instant_caption,
                                              ink, host.resources / "fonts" / "PatrickHand-Regular.ttf",
                                              host.resources / "fonts" / "MaShanZheng-Regular.ttf");
            spkhost::apply_instant_gloss(*proof_payload, v.width, v.height, 4, instant_gloss);
            spkhost::round_instant_corners(*proof_payload, v.width, v.height, 4);
        }
        if (watermark_active && !spkhost::draw_watermark(*proof_payload, v.width, v.height, 4, watermark,
                                                        host.resources / "fonts" / watermark_font))
            throw HostError{"watermark_error", "watermark text cannot be drawn with the selected font"};
        Json image = Json::object();
        image.set("width", number(v.width)); image.set("height", number(v.height));
        image.set("row_bytes", number(double(v.width) * 4)); image.set("format", str("rgba8"));
        image.set("color_space", str(proof_request.proof_display));
        Json stats = Json::object();
        const double count = double(v.file_width) * v.file_height;
        stats.set("pixels", number(count));
        stats.set("moved_fraction", number(v.moved_pixels / count));
        stats.set("clipped_fraction", number(v.clipped_pixels / count));
        stats.set("outside_fraction", number(v.outside_pixels / count));
        Json r = Json::object(); r.set("image", std::move(image)); r.set("stats", std::move(stats));
        r.set("file_width", number(v.file_width)); r.set("file_height", number(v.file_height));
        r.set("color_space", str(proof_request.target_space)); r.set("bit_depth", number(proof_request.proof_bit_depth
            ? proof_request.proof_bit_depth : (proof_request.rgba16 ? 16 : 8)));
        r.set("compression_simulated", Json(false)); r.set("print_cached", Json(v.print_cached));
        r.set("optical_dodge_burn", optical_print_exposure_json(rendered.optical));
        if (rendered.prep.cineon) r.set("encoding", str("cineon"));
        if (proof_request.linear_output) r.set("encoding", str("linear"));
        r.set("generation", q.params.at("generation"));
        Json proof_timings = view_timings(v, ms_since(started));
        note_local_timings(proof_timings, proof_local);
        r.set("timings_ms", std::move(proof_timings));
        return r;
    }
    rendered.id = q.id;
    rendered.method = q.method;
    rendered.started = started;
    rendered.session_id = s->id;
    rendered.open_timings = std::move(open_timings);
    rendered.metadata = s->metadata;
    return finish_export_write(host, rendered, false);
}

// P1-6: export_image now shares the one GPU render+encode path with
// export_frame. The old implementation re-rendered through spk_render and ran
// the OutputTransform on the CPU (full frame: ~2.1 s vs ~0.3 s, and a second
// colour path that could disagree with render_view). Long-edge shrinking and
// the requested target space are handled by the view request, so the pixels
// arrive already transformed and no redundant copy is made.
Json m_export_image(HostContext& host, const Request& q) {
    const std::string format = optional_string(q.params, "format", "tiff16");
    check_format(format);
    const std::string space = engine_space_name(optional_string(q.params, "color_space", "sRGB"));
    if (space != "sRGB" && space != "Display P3" && space != "ProPhoto RGB")
        throw HostError{"bad_request", "color_space must be sRGB, display-p3 or prophoto"};
    if (!q.params.at("quality").is_null() && !q.params.at("quality").is_number())
        throw HostError{"bad_request", "quality must be a number"};
    Json params = q.params;
    params.set("format", str(format));
    params.set("color_space", str(space));
    params.set("long_edge", number(double(std::max(0, q.params.at("long_edge").as_int(0)))));
    Request frame = q;
    frame.method = "export_frame";
    frame.params = std::move(params);
    try {
        return m_export_frame(host, frame);
    } catch (const HostError& error) {
        // Legacy clients use io_error for output conflicts. Only the complete
        // frame endpoints expose the retryable destination_exists code.
        if (error.code == "destination_exists") throw HostError{"io_error", error.message};
        throw;
    }
}

// R1: the app renders, applies geometry and Layer 2, and hands the host the
// finished pixels (rgba16 LE, top row first, encoded in `color_space`).
Json m_write_image(HostContext& host, const Request& q) {
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const std::string format = optional_string(q.params, "format", "tiff16");
    check_format(format);
    const std::string space = engine_space_name(require_string(q.params, "color_space"));
    if (space.empty()) throw HostError{"bad_request", "color_space must be sRGB, display-p3 or prophoto"};
    const int w = q.params.at("width").as_int(0), h = q.params.at("height").as_int(0);
    if (w <= 0 || h <= 0) throw HostError{"bad_request", "width and height are required"};
    if (q.payload.size() != size_t(w) * size_t(h) * 8)
        throw HostError{"bad_request", "payload must be width*height*8 bytes of rgba16"};
    const bool overwrite = q.params.at("overwrite").as_bool(false);
    const int quality = q.params.at("quality").as_int(92);
    std::vector<uint8_t> icc, bytes;
    std::string error;
    if (format != "exr" && !icc_for(space, host.resources, icc, error)) throw HostError{"io_error", error};
    // R1: the shooting data of the photograph the pixels came from.
    std::optional<Exif> exif;
    const std::string source = optional_string(q.params, "source_path");
    if (!source.empty()) {
        Probe probe;
        std::string why;
        if (probe_file(utf8_path(source), probe, why)) exif = exif_of(probe.metadata);
        else log_line(1, "write_image: no EXIF from " + source + ": " + why);
    }
    const Exif* ex = exif ? &*exif : nullptr;
    const size_t pixels = size_t(w) * h;
    auto sample = [&](size_t i) { return uint16_t(q.payload[2 * i] | (q.payload[2 * i + 1] << 8)); };
    if (format == "exr") {
        ExrColor color;
        if (!exr_color_for(space, host.resources, color, error)) throw HostError{"io_error", error};
        const uint32_t cctf = space == "ProPhoto RGB" ? 1u : space == "Adobe RGB (1998)" ? 2u
            : space == "ITU-R BT.2020" ? 3u : 0u;
        std::vector<float> linear(pixels * 3);
        for (size_t p = 0; p < pixels; ++p)
            for (size_t c = 0; c < 3; ++c)
                linear[p * 3 + c] = cctf_decode_mode(float(sample(p * 4 + c)) / 65535.0f, cctf);
        const bool saved = write_file_atomic(path, [&](std::FILE* file, std::string& why) {
            return encode_exr_file(file, linear.data(), uint32_t(w), uint32_t(h), color, why, ex);
        }, overwrite, error);
        if (!saved) throw HostError{"io_error", error};
        std::error_code ec;
        const auto size = fs::file_size(path, ec);
        if (ec) throw HostError{"io_error", "cannot stat written OpenEXR"};
        Json result = written(path, uint32_t(w), uint32_t(h), size_t(size), space);
        result.set("encoding", str("linear")); result.set("exif_copied", Json(ex != nullptr));
        return result;
    }
    bool ok;
    if (format == "tiff16" || format == "png16" || format == "avif" || format == "jxl") {
        std::vector<uint16_t> rgb(pixels * 3);
        for (size_t p = 0; p < pixels; ++p) for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = sample(p * 4 + c);
        ok = format == "jxl"
            ? encode_jxl(reinterpret_cast<const uint8_t*>(rgb.data()), uint32_t(w), uint32_t(h), icc, bytes, error, ex)
            : format == "avif" ? encode_avif(reinterpret_cast<const uint8_t*>(rgb.data()), uint32_t(w), uint32_t(h), icc, bytes, error, ex)
            : format == "png16" ? encode_png16(reinterpret_cast<const uint8_t*>(rgb.data()), uint32_t(w), uint32_t(h), icc, bytes, error, ex)
            : encode_tiff(rgb.data(), uint32_t(w), uint32_t(h), 16, icc, bytes, error, ex);
    } else {
        std::vector<uint8_t> rgb(pixels * 3);
        for (size_t p = 0; p < pixels; ++p)
            for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = uint8_t((uint32_t(sample(p * 4 + c)) * 255 + 32767) / 65535);
        if (format == "tiff8") ok = encode_tiff(rgb.data(), uint32_t(w), uint32_t(h), 8, icc, bytes, error, ex);
        else if (format == "png") ok = encode_png8(rgb.data(), uint32_t(w), uint32_t(h), icc, bytes, error, ex);
        else if (format == "webp") ok = encode_webp(rgb.data(), uint32_t(w), uint32_t(h), icc, bytes, error, ex);
        else ok = encode_jpeg(rgb.data(), uint32_t(w), uint32_t(h), quality, icc, bytes, error, ex);
    }
    if (!ok) throw HostError{"io_error", error};
    if (!write_file_atomic(path, bytes, overwrite, error)) throw HostError{"io_error", error};
    Json r = written(path, uint32_t(w), uint32_t(h), bytes.size(), space);
    r.set("exif_copied", Json(ex != nullptr));
    return r;
}

std::string fnv1a_hex(const void* data, size_t count) {
    const auto* bytes = static_cast<const unsigned char*>(data);
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < count; ++i) h = (h ^ bytes[i]) * 1099511628211ULL;
    char out[17];
    std::snprintf(out, sizeof(out), "%016llx", static_cast<unsigned long long>(h));
    return out;
}

Json m_export_cube(HostContext& host, const Request& q) {
    host.need_engine();
    const std::string stock = require_string(q.params, "print_stock");
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const float* table = nullptr;
    uint32_t size = 0;
    const spk_status st = spk_print_lut_table(host.engine, stock.c_str(), &table, &size);
    if (st != SPK_OK) host.engine_fail(st, "print_lut_table");
    const std::string text = cube_text(table, size, "ClearRoll print LUT " + stock);
    std::string error;
    if (!write_file_atomic(path, std::vector<uint8_t>(text.begin(), text.end()), q.params.at("overwrite").as_bool(false), error))
        throw HostError{"io_error", error};
    // P1-11a: a cube without its identity is not deliverable data.  Record the
    // print profile bytes and the exact LUT payload with the same FNV-1a 64
    // the minilab catalog uses; do not invent an OCIO interpretation here.
    fs::path manifest_path = path;
    manifest_path.replace_extension(".manifest.json");
    fs::path ocio_path = path;
    ocio_path.replace_extension(".ocio");
    std::vector<char> profile_bytes;
    const fs::path profile_path = host.resources / "profiles" / (stock + ".json");
    {
        std::ifstream profile(profile_path, std::ios::binary | std::ios::ate);
        if (profile && profile.tellg() >= 0) {
            profile_bytes.resize(size_t(profile.tellg()));
            profile.seekg(0);
            profile.read(profile_bytes.data(), std::streamsize(profile_bytes.size()));
        }
    }
    Json manifest = Json::object();
    manifest.set("schema", number(1));
    manifest.set("host_version", str(kHostVersion));
    manifest.set("print_stock", str(stock));
    manifest.set("lut_size", number(size));
    manifest.set("lut_format", str("cube"));
    manifest.set("lut_fnv1a64", str(fnv1a_hex(text.data(), text.size())));
    manifest.set("profile", str(path_utf8(profile_path.lexically_relative(host.resources))));
    manifest.set("profile_fnv1a64", str(profile_bytes.empty()
        ? "unavailable" : fnv1a_hex(profile_bytes.data(), profile_bytes.size())));
    std::string output_space = "Display P3";
    bool output_cctf = true;
    {
        const char* catalog_text = spk_print_lut_catalog(host.engine);
        Json catalog;
        std::string parse_error;
        if (catalog_text && Json::parse(catalog_text, catalog, parse_error)) {
            const Json& entry = catalog.at(stock);
            if (entry.is_object()) {
                if (entry.at("output_color_space").is_string())
                    output_space = entry.at("output_color_space").as_string();
                if (entry.at("output_cctf_encoding").is_bool())
                    output_cctf = entry.at("output_cctf_encoding").as_bool();
            }
        }
    }
    manifest.set("output_color_space", str(output_space));
    manifest.set("output_cctf_encoding", Json(output_cctf));
    manifest.set("ocio", str(path_utf8(ocio_path.filename())));
    manifest.set("input_domain", str("normalised negative density 0..1"));
    manifest.set("note", str("FNV-1a 64-bit identity; OCIO is a NamedTransform over normalised density, not a scene-linear RGB space"));
    const std::string manifest_text = manifest.dump();
    if (!write_file_atomic(manifest_path, std::vector<uint8_t>(manifest_text.begin(), manifest_text.end()),
                           q.params.at("overwrite").as_bool(false), error))
        throw HostError{"io_error", error};
    // P1-11b: a utility OCIO named transform, not a scene-linear colour space.
    // The LUT's input is normalised negative density; its output is the
    // catalog's encoded display space.  Keep this a NamedTransform so OCIO
    // never claims the density axes are RGB.
    const std::string output_name = output_space + (output_cctf ? " (encoded)" : " (linear)");
    const std::string cube_name = path_utf8(path.filename());
    const std::string transform_name = "ClearRoll Print " + stock;
    std::string ocio =
        "ocio_profile_version: 2\n"
        "name: ClearRoll Print LUT " + stock + "\n"
        "description: Normalised negative density to " + output_name + "; see the sibling manifest.\n"
        "roles:\n"
        "  default: ClearRoll Negative Density\n"
        "  data: ClearRoll Negative Density\n"
        "colorspaces:\n"
        "  - !<ColorSpace>\n"
        "    name: ClearRoll Negative Density\n"
        "    family: ClearRoll\n"
        "    isdata: true\n"
        "    bitdepth: 32f\n"
        "  - !<ColorSpace>\n"
        "    name: " + output_name + "\n"
        "    family: ClearRoll\n"
        "    isdata: false\n"
        "    bitdepth: 10\n"
        "named_transforms:\n"
        "  - !<NamedTransform>\n"
        "    name: " + transform_name + "\n"
        "    family: ClearRoll\n"
        "    description: Normalised negative density to " + output_name + ".\n"
        "    transform: !<FileTransform> {src: \"" + cube_name + "\", interpolation: tetrahedral}\n";
    if (!write_file_atomic(ocio_path, std::vector<uint8_t>(ocio.begin(), ocio.end()),
                           q.params.at("overwrite").as_bool(false), error))
        throw HostError{"io_error", error};
    Json r = Json::object();
    r.set("path", str(path_utf8(path)));
    r.set("manifest_path", str(path_utf8(manifest_path)));
    r.set("ocio_path", str(path_utf8(ocio_path)));
    r.set("size", number(size));
    return r;
}

Json m_export_di(HostContext& host, const Request& q) {
    auto s = host.find_session(q.params);
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const std::string stock = optional_string(q.params, "print_stock");
    ensure_bayer_process_version(host, s, ProcessVersion::Encoded);
    EngineRenderResult result;
    char* reply = nullptr;
    const spk_status st = spk_export_di(s->handle, stock.empty() ? nullptr : stock.c_str(), &result.r, &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); host.engine_fail(st, "export_di"); }
    Json info = take_json(reply);
    const uint32_t w = result.r.width, h = result.r.height, stride = result.r.row_stride_px ? result.r.row_stride_px : w;
    std::vector<uint16_t> rgb(size_t(w) * h * 3);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x)
            for (int c = 0; c < 3; ++c) rgb[(size_t(y) * w + x) * 3 + c] = result.r.rgba16[(size_t(y) * stride + x) * 4 + c];
    std::vector<uint8_t> bytes;
    std::string error;
    // Normalised negative density, not a colour space: no ICC profile.
    if (!encode_tiff(rgb.data(), w, h, 16, {}, bytes, error)) throw HostError{"io_error", error};
    if (!write_file_atomic(path, bytes, q.params.at("overwrite").as_bool(false), error)) throw HostError{"io_error", error};
    Json r = written(path, w, h, bytes.size(), "");
    r.set("di", std::move(info));
    return r;
}

struct ExportStage2Item {
    Request q;
    ExportPrepared prep;
    StagedDecode staged;
    std::chrono::steady_clock::time_point started;
};

using BatchExportPipeline = spkhost::ExportPipeline<Request, ExportStage2Item, ExportRendered>;
std::unique_ptr<BatchExportPipeline> g_export_pipeline;

ExportStage2Item pipeline_decode_export(HostContext& host, Request& q) {
    const auto started = Clock::now();
    ExportPrepared prep = parse_export_request(host, q, false, find_rpc_method(q.method).lane == RpcLane::ExportCineon);
    prep.source_path = require_string(q.params, "source_path");
    host.check_progress_cancelled(prep.progress);
    const DecodeOptions opts = decode_options(q.params.at("decode"));
    StagedDecode staged = decode_frame_staged(utf8_path(prep.source_path), opts);
    return ExportStage2Item{std::move(q), std::move(prep), std::move(staged), started};
}

ExportRendered pipeline_gpu_export(HostContext& host, ExportStage2Item& item) {
    std::lock_guard<std::timed_mutex> gpu_lock(host.gpu_mutex);
    host.need_engine();
    host.apply_profile_roots(item.q.params);
    Running running(host, "", item.prep.progress);

    suspend_editor_caches_for_export(host);

    const Json& params = item.q.params.at("params");
    const std::string delta = params.is_object() ? params.dump() : std::string{};
    Json opened;
    double open_ms = 0;
    spk_session* handle = engine_open_staged(host, item.staged, delta, opened, open_ms,
                                              item.prep.req.process_version);
    Decoded& decoded_ref = item.staged.decoded;
    std::vector<float>().swap(decoded_ref.frame.rgb);
    item.staged.bayer.reset();

    auto s = std::make_shared<Session>();
    s->handle = handle;
    s->process_version = item.prep.req.process_version;
    s->path = item.prep.source_path;
    s->decoded_file_revision = std::move(item.staged.file_revision);
    s->decode = decode_options(item.q.params.at("decode"));
    s->width = decoded_ref.frame.width;
    s->height = decoded_ref.frame.height;
    s->metadata = decoded_ref.probe.metadata;
    s->raw_metadata = std::move(decoded_ref.frame.raw_metadata);
    s->output_space = output_space_of(opened.at("params"));
    remember_preview_long_edge(*s, opened.at("params"));
    {
        std::lock_guard<std::mutex> lock(host.sessions_mutex);
        s->id = "s" + std::to_string(host.next_session++);
        host.sessions[s->id] = s;
    }
    ScopedExportSession close{host, s, true};
    running.bind(s->id);
    host.check_cancelled();

    ExportRendered rendered;
    rendered.id = item.q.id;
    rendered.method = item.q.method;
    rendered.started = item.started;
    rendered.prep = std::move(item.prep);
    rendered.session_id = s->id;
    rendered.private_session = true;
    rendered.open_timings = open_reply(*s, decoded_ref, opened, open_ms).at("timings_ms");
    rendered.metadata = s->metadata;

    SubjectRequest subject;
    render_export_view(host, s, item.q.params, rendered, nullptr, true);
    rendered.subject.capture(subject);
    return rendered;
}

void pipeline_encode_export(HostContext& host, ExportRendered& rendered, ExportReply reply) {
    SubjectRequest subject;
    rendered.subject.resume();
    Json r = finish_export_write(host, rendered, true);
    if (!subject.outcome().source.empty()) r.set("subject_ai", subject_result(subject.outcome()));
    subject.commit();
    reply(rendered.id, std::move(r));
    log_line(2, "request #" + std::to_string(rendered.id) + " " + rendered.method + " " +
                    std::to_string(ms_since(rendered.started)) + " ms (pipelined)");
}

void start_batch_export(HostContext& host, ExportReply reply, ExportError report_error) {
    g_export_pipeline = std::make_unique<BatchExportPipeline>(
        2, 2, 2,
        [&host](Request& q) { return pipeline_decode_export(host, q); },
        [&host](ExportStage2Item& item) { return pipeline_gpu_export(host, item); },
        [&host, reply](ExportRendered& rendered) { pipeline_encode_export(host, rendered, reply); },
        report_error);
}

bool batch_export_available() { return bool(g_export_pipeline); }

void submit_batch_export(Request request) {
    const auto id = request.id;
    g_export_pipeline->submit(id, std::move(request));
}

} // namespace spkhost::app
