#include "session_handlers.hpp"
#include "rpc_handlers.hpp"

#include <algorithm>
#include <cmath>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <functional>
#include <iterator>
#include <limits>
#include <optional>
#include <thread>

#include "ai/ai_runtime.hpp"
#include "camera_profile.hpp"
#include "decode_wire.hpp"
#include "host_context.hpp"
#include "optical_dodge_burn.hpp"
#include "platform.hpp"
#include "retouch_handlers.hpp"
#include "rpc_common.hpp"
#include "white_balance.hpp"

namespace spkhost::app {

bool raw_navigation_enabled() {
    const char* value = std::getenv("CLEARROLL_DISABLE_RAW_NAVIGATION_V2");
    return !value || std::string_view(value) != "1";
}

void remember_preview_long_edge(Session& session, const Json& params) {
    const uint32_t edge = spkhost::preview_long_edge_of(params);
    if (edge > 0) session.preview_long_edge = edge;
}

void clear_print_exposure_maps(Session& session) {
    session.print_exposure_map_key = {};
    session.print_exposure_map_active = {};
}

std::string iso_datetime(const std::string& exif) {
    // "YYYY:MM:DD HH:MM:SS" -> "YYYY-MM-DDTHH:MM:SS"
    if (exif.size() >= 19 && exif[4] == ':' && exif[7] == ':') {
        std::string s = exif.substr(0, 19);
        s[4] = '-'; s[7] = '-'; s[10] = 'T';
        return s;
    }
    return exif;
}

Json metadata_json(const Metadata& m) {
    Json j = Json::object();
    if (!m.make.empty()) j.set("make", str(m.make));
    if (!m.model.empty()) j.set("model", str(m.model));
    if (!m.lens.empty()) j.set("lens", str(m.lens));
    if (m.iso) j.set("iso", number(*m.iso));
    if (m.shutter_s) j.set("shutter_s", number(*m.shutter_s));
    if (m.aperture) j.set("aperture", number(*m.aperture));
    if (m.focal_mm) j.set("focal_mm", number(*m.focal_mm));
    if(m.lens_correction) {
        const auto& lens=*m.lens_correction;Json info=Json::object();
        info.set("available",Json(lens.available));info.set("applied",Json(lens.applied));
        info.set("profile",str(lens.profile));info.set("reason",str(lens.reason));
        info.set("distortion",Json(lens.distortion));info.set("tca",Json(lens.tca));info.set("vignetting",Json(lens.vignetting));
        info.set("scale",number(lens.scale));
        info.set("focus_distance_m",number(lens.focus_distance_m));
        info.set("focus_distance_assumed",Json(lens.focus_distance_assumed));
        // WP-3I §6.2: how the profile was chosen and what the caller asked for.
        info.set("selection",str(lens.selection));
        if(lens.selection=="manual") {
            Json requested=Json::object();
            if(!lens.requested_camera.empty())requested.set("camera",str(lens.requested_camera));
            requested.set("lens",str(lens.requested_lens));
            if(lens.requested_focal_mm)requested.set("focal_mm",number(*lens.requested_focal_mm));
            if(lens.requested_aperture)requested.set("aperture",number(*lens.requested_aperture));
            info.set("requested",std::move(requested));
        }
        j.set("lens_correction",std::move(info));
    }
    if(m.profile) {
        const auto& p=*m.profile;Json info=Json::object();
        info.set("requested",Json(p.requested));info.set("applied",Json(p.applied));
        info.set("source",str(p.source));info.set("present",Json(p.present));
        if(!p.path.empty())info.set("path",str(p.path));
        if(!p.name.empty())info.set("name",str(p.name));
        if(!p.copyright.empty())info.set("copyright",str(p.copyright));
        if(!p.calibration_signature.empty())info.set("calibration_signature",str(p.calibration_signature));
        if(!p.unique_camera_model.empty())info.set("unique_camera_model",str(p.unique_camera_model));
        auto encoding_name=[](int encoding) {
            return encoding==1?std::string("sRGB"):(encoding==0?std::string("linear"):std::string("unsupported"));
        };
        if(p.has_hue_sat_map) {
            Json table=Json::object();
            table.set("hue",number(p.hue_sat_dims[0]));table.set("sat",number(p.hue_sat_dims[1]));table.set("val",number(p.hue_sat_dims[2]));
            table.set("encoding",str(encoding_name(p.hue_sat_encoding)));
            table.set("interpolated",Json(p.has_second_hue_sat_map));
            info.set("hue_sat_map",std::move(table));
        }
        if(p.has_look_table) {
            Json table=Json::object();
            table.set("hue",number(p.look_dims[0]));table.set("sat",number(p.look_dims[1]));table.set("val",number(p.look_dims[2]));
            table.set("encoding",str(encoding_name(p.look_encoding)));
            info.set("look_table",std::move(table));
        }
        info.set("encoding_ignored_for_2_5d",Json(p.encoding_ignored_for_2_5d));
        info.set("weight_g",number(p.weight_g));info.set("white_point_k",number(p.white_point_k));
        Json ignored=Json::array();for(const auto& item:p.ignored)ignored.push(str(item));
        info.set("ignored",std::move(ignored));
        if(!p.reason.empty())info.set("reason",str(p.reason));
        j.set("profile",std::move(info));
    }
    if(m.lens_opcodes) {
        const auto& o=*m.lens_opcodes;Json info=Json::object();
        info.set("requested",str(o.requested));info.set("present",Json(o.present));info.set("applied",Json(o.applied));
        Json lists=Json::object();
        lists.set("1",number(o.lists[0]));lists.set("2",number(o.lists[1]));lists.set("3",number(o.lists[2]));
        info.set("lists",std::move(lists));
        auto id_array=[](const std::vector<uint32_t>& ids) {
            Json out=Json::array();for(auto id:ids)out.push(number(double(id)));return out;
        };
        info.set("applied_ids",id_array(o.applied_ids));
        info.set("skipped_optional",id_array(o.skipped_optional));
        info.set("skipped_unsupported",id_array(o.skipped_unsupported));
        if(!o.unsupported_names.empty()) {
            Json names=Json::array();for(const auto& name:o.unsupported_names)names.push(str(name));
            info.set("unsupported_names",std::move(names));
        }
        info.set("deferred_full_size",Json(o.deferred_full_size));
        if(!o.reason.empty())info.set("reason",str(o.reason));
        j.set("lens_opcodes",std::move(info));
    }
    if(m.color_calibration) {
        const auto& c=*m.color_calibration;Json info=Json::object();
        info.set("requested",str(c.requested));info.set("available",Json(c.available));
        info.set("illuminant1_k",number(c.illuminant1_k));info.set("illuminant2_k",number(c.illuminant2_k));
        info.set("weight_g",number(c.weight_g));
        Json white=Json::object();
        white.set("temperature_k",number(c.white_temperature_k));white.set("tint",number(c.white_tint));
        info.set("white_point",std::move(white));
        if(!c.reason.empty())info.set("reason",str(c.reason));
        if(c.has_matrices) {
            // t25: read-only matrices of the decode that actually ran. Present
            // only for an applied dng-dual request, so every other metadata
            // shape is unchanged. Row-major, row i = output channel i.
            auto matrix_array=[](const std::array<double,9>& values) {
                Json out=Json::array();
                for(const double value:values)out.push(number(value));
                return out;
            };
            info.set("camera_to_output",matrix_array(c.camera_to_output));
            info.set("gain",matrix_array(c.gain));
            info.set("matrices_from",str("camera_to_output"));
        }
        j.set("color_calibration",std::move(info));
    }
    if (m.exposure_program) j.set("exposure_program", number(*m.exposure_program));
    if (m.exposure_bias_ev) j.set("exposure_bias_ev", number(*m.exposure_bias_ev));
    if (m.focal_35mm) j.set("focal_35mm", number(*m.focal_35mm));
    if (!m.datetime_original.empty()) j.set("datetime_original", str(iso_datetime(m.datetime_original)));
    j.set("orientation", number(m.orientation));
    if (m.as_shot_temperature_k && m.as_shot_tint) {
        Json a = Json::object();
        a.set("temperature_k", number(std::round(*m.as_shot_temperature_k)));
        a.set("tint", number(std::round(*m.as_shot_tint * 10) / 10));
        j.set("as_shot", std::move(a));
    }
    return j;
}

Json read_pair(const fs::path& path) {
    std::error_code ec;
    const auto size = fs::file_size(path, ec);
    if (ec) throw HostError{"not_found", "cannot read half-frame pair: " + path_utf8(path)};
    if (size > (1u << 20)) throw HostError{"bad_request", "pair recipe exceeds 1 MiB"};
    std::vector<uint8_t> bytes; std::string error;
    if (!read_file(path, bytes, error)) throw HostError{"io_error", error};
    Json pair;
    if (!Json::parse(std::string(bytes.begin(), bytes.end()), pair, error)) throw HostError{"bad_request", "invalid pair JSON: " + error};
    return pair;
}
Json pair_info(const PairSource::Description& d, const std::array<std::optional<double>,2>& metered = {}) {
    Json info = Json::object(); const char* sides[] = {"left", "right"};
    for (size_t i = 0; i < 2; ++i) {
        const auto& probe = d.probes[i]; Json hole = Json::object();
        hole.set("width", number(probe.width)); hole.set("height", number(probe.height));
        hole.set("kind", str(kind_name(probe.kind))); hole.set("metadata", metadata_json(probe.metadata));
        hole.set("available", Json(d.available[i]));
        if (!d.errors[i].empty()) hole.set("error", str(d.errors[i]));
        if (metered[i]) { hole.set("metered_ev", number(*metered[i])); hole.set("metered_for", str(d.meter_keys[i])); }
        info.set(sides[i], std::move(hole));
    }
    info.set("gates", d.gates); return info;
}
Json pair_view_recipe(const Session& session, const Json* snapshot) {
    Json recipe = snapshot ? *snapshot : session.pair;
    Json gates = Json::array();
    for (const auto& rect : session.pair_info.at("gates").items()) {
        Json gate = Json::array();
        const double x = rect.at("x").as_double(), y = rect.at("y").as_double();
        gate.push(number(x)); gate.push(number(y));
        gate.push(number(x + rect.at("width").as_double())); gate.push(number(y + rect.at("height").as_double()));
        gates.push(std::move(gate));
    }
    recipe.set("gates", std::move(gates)); return recipe;
}

Json m_probe(const Request& q) {
    Probe p;
    std::string error;
    const fs::path path = utf8_path(require_string(q.params, "path"));
    if (pair_path(path)) {
        const auto description = PairSource::describe(read_pair(path));
        Json r = Json::object(); r.set("kind", str("pair"));
        r.set("width", number(description.width)); r.set("height", number(description.height));
        const size_t first = description.available[0] ? 0 : 1;
        r.set("metadata", metadata_json(description.probes[first].metadata));
        r.set("pair_info", pair_info(description)); return r;
    }
    if (!probe_file(path, p, error)) {
        std::error_code ec;
        throw HostError{fs::exists(path, ec) ? "decode_failed" : "not_found", error};
    }
    Json r = Json::object();
    r.set("kind", str(kind_name(p.kind)));
    r.set("width", number(p.width));
    r.set("height", number(p.height));
    r.set("metadata", metadata_json(p.metadata));
    return r;
}

Json m_thumbnail(const Request& q, std::vector<uint8_t>& payload) {
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const uint32_t long_edge = uint32_t(std::max(1, q.params.at("long_edge").as_int(256)));
    if (q.params.has("embedded_only") && !q.params.at("embedded_only").is_bool())
        throw HostError{"bad_request", "embedded_only must be boolean"};
    const bool embedded_only = q.params.at("embedded_only").as_bool(false);
    Rgba8 t;
    std::string source, error;
    std::error_code ec;
    if (!fs::exists(path, ec)) throw HostError{"not_found", "not found: " + path_utf8(path)};
    if (pair_path(path)) {
        if (embedded_only) throw HostError{"unsupported", "embedded_only thumbnails require a RAW file"};
        Json recipe=read_pair(path);
        for (const char* side : {"left","right"}) if(recipe.at(side).is_object()) {
            Json hole=recipe.at(side);hole.set("autoExposure",Json(false));hole.set("exposureEV",number(0));recipe.set(side,std::move(hole));
        }
        PairSource composer;FloatImage pixels;PairSource::Description description;std::array<std::optional<double>,2> metered;
        auto decode=[&](const fs::path& file,const Json&,FloatImage& image,Probe& probe,std::string& why) {
            Rgba8 preview;std::string origin;
            if(!spkhost::thumbnail(file,std::min(8192u,long_edge*2),preview,origin,why))return false;
            if(!probe_file(file,probe,why))return false;
            image.width=preview.width;image.height=preview.height;image.rgb.resize(size_t(image.width)*image.height*3);
            for(size_t p=0;p<size_t(image.width)*image.height;++p)for(size_t c=0;c<3;++c)image.rgb[p*3+c]=preview.rgba[p*4+c]/255.f;
            return true;
        };
        if(!composer.compose(recipe,Json::object(),pixels,description,metered,decode,[](const FloatImage&,const std::string&){return 0.;},[]{},error,std::min(4096u,long_edge)))
            throw HostError{"decode_failed",error};
        t.width=pixels.width;t.height=pixels.height;t.rgba.resize(size_t(t.width)*t.height*4);
        for(size_t p=0;p<size_t(t.width)*t.height;++p){for(size_t c=0;c<3;++c)t.rgba[p*4+c]=uint8_t(std::lround(std::clamp(pixels.rgb[p*3+c],0.f,1.f)*255));t.rgba[p*4+3]=255;}
        source="pair-previews";
    } else if (!thumbnail(path, long_edge, t, source, error, embedded_only)) {
        if (error.rfind(kUnsupportedPrefix, 0) == 0)
            throw HostError{"unsupported", error.substr(std::strlen(kUnsupportedPrefix))};
        throw HostError{"decode_failed", error};
    }
    Json image = Json::object();
    image.set("width", number(t.width));
    image.set("height", number(t.height));
    image.set("format", str("rgba8"));
    image.set("color_space", str("sRGB"));
    image.set("row_bytes", number(double(t.width) * 4));
    Json r = Json::object();
    r.set("image", std::move(image));
    r.set("source", str(source));
    r.set("orientation_applied", Json(true));
    payload = std::move(t.rgba);
    return r;
}

DecodeOptions decode_options(const Json& decode) {
    DecodeOptions options;
    if (decode.is_null()) return options;
    if (!decode.is_object()) throw HostError{"bad_request", "decode must be an object"};
    options.raw_mode = optional_string(decode, "raw_mode", "compatible16");
    if (options.raw_mode != "compatible16" && options.raw_mode != "headroom")
        throw HostError{"bad_request", "decode.raw_mode must be compatible16 or headroom"};
    for (const auto& kv : decode.fields()) {
        if (kv.first == "raw_mode") continue;
        if (kv.first == "half_size") {
            if (!kv.second.is_bool()) throw HostError{"bad_request", "half_size must be boolean"};
            options.half_size = kv.second.as_bool(false);
        } else if (kv.first == "white_balance") {
            const Json& wb = kv.second;
            const std::string mode = optional_string(wb, "mode", "as_shot");
            if (mode == "as_shot") continue;
            if (mode != "custom") throw HostError{"bad_request", "white_balance.mode must be as_shot or custom"};
            const double t = wb.at("temperature_k").as_double(0);
            if (!(t >= 2000 && t <= 50000)) throw HostError{"bad_request", "white_balance.temperature_k must be 2000..50000"};
            const double tint = wb.at("tint").as_double(0);
            if (!(tint >= -150 && tint <= 150)) throw HostError{"bad_request", "white_balance.tint must be -150..150"};
            options.temperature_k = t;
            options.tint = tint;
        } else if (kv.first == "lens_correction") {
            if(!kv.second.is_bool())throw HostError{"bad_request","lens_correction must be boolean"};
            options.lens_correction=kv.second.as_bool(false);
        } else if (kv.first == "lens_effects") {
            // WP-3I §6.3: each sub-field defaults to true, i.e. HEAD behaviour.
            const Json& effects = kv.second;
            if (!effects.is_object()) throw HostError{"bad_request", "lens_effects must be an object"};
            for (const auto& f : effects.fields()) {
                bool* target = nullptr;
                if (f.first == "distortion") target = &options.lens_effects.distortion;
                else if (f.first == "tca") target = &options.lens_effects.tca;
                else if (f.first == "vignetting") target = &options.lens_effects.vignetting;
                else throw HostError{"bad_request", "decode.lens_effects." + f.first + " is not supported"};
                if (!f.second.is_bool())
                    throw HostError{"bad_request", "decode.lens_effects." + f.first + " must be boolean"};
                *target = f.second.as_bool(false);
            }
        } else if (kv.first == "lens_selection") {
            const Json& selection = kv.second;
            if (!selection.is_object()) throw HostError{"bad_request", "lens_selection must be an object"};
            LensSelection chosen;
            for (const auto& f : selection.fields()) {
                if (f.first == "camera") {
                    if (!f.second.is_string())
                        throw HostError{"bad_request", "decode.lens_selection.camera must be a string"};
                    chosen.camera = f.second.as_string();
                } else if (f.first == "lens") {
                    if (!f.second.is_string() || f.second.as_string().empty())
                        throw HostError{"bad_request", "decode.lens_selection.lens must be a non-empty string"};
                    chosen.lens = f.second.as_string();
                } else if (f.first == "focal_mm") {
                    const double v = f.second.as_double(0);
                    if (!f.second.is_number() || !std::isfinite(v) || !(v > 0 && v <= 100000))
                        throw HostError{"bad_request", "decode.lens_selection.focal_mm must be a positive number"};
                    chosen.focal_mm = v;
                } else if (f.first == "aperture") {
                    const double v = f.second.as_double(0);
                    if (!f.second.is_number() || !std::isfinite(v) || !(v > 0 && v <= 1000))
                        throw HostError{"bad_request", "decode.lens_selection.aperture must be a positive number"};
                    chosen.aperture = v;
                } else {
                    throw HostError{"bad_request", "decode.lens_selection." + f.first + " is not supported"};
                }
            }
            if (chosen.lens.empty())
                throw HostError{"bad_request", "decode.lens_selection.lens is required"};
            options.lens_selection = std::move(chosen);
        } else if (kv.first == "lens_opcodes") {
            if (!kv.second.is_string())
                throw HostError{"bad_request", "lens_opcodes must be a string"};
            const std::string mode = kv.second.as_string();
            if (mode != "ignore" && mode != "apply")
                throw HostError{"bad_request", "decode.lens_opcodes must be ignore or apply"};
            options.apply_lens_opcodes = (mode == "apply");
        } else if (kv.first == "color_calibration") {
            if (!kv.second.is_string())
                throw HostError{"bad_request", "color_calibration must be a string"};
            const std::string mode = kv.second.as_string();
            if (mode != "decoder" && mode != "dng-dual")
                throw HostError{"bad_request", "decode.color_calibration must be decoder or dng-dual"};
            options.color_calibration = mode;
        } else if (kv.first == "camera_profile") {
            // WP-3I §4: the .dcp / embedded profile tables that follow the
            // colour matrix. Off when absent; the request itself is validated
            // before any decode so a missing file is `not_found`, not a decode
            // failure deep inside LibRaw.
            const Json& profile = kv.second;
            if (!profile.is_object()) throw HostError{"bad_request", "camera_profile must be an object"};
            std::string source;
            for (const auto& f : profile.fields()) {
                if (f.first == "source") {
                    if (!f.second.is_string())
                        throw HostError{"bad_request", "decode.camera_profile.source must be a string"};
                    source = f.second.as_string();
                } else if (f.first == "path") {
                    if (!f.second.is_string())
                        throw HostError{"bad_request", "decode.camera_profile.path must be a string"};
                    options.camera_profile_path = f.second.as_string();
                } else {
                    throw HostError{"bad_request", "decode.camera_profile." + f.first + " is not supported"};
                }
            }
            if (source != "embedded" && source != "file")
                throw HostError{"bad_request", "decode.camera_profile.source must be embedded or file"};
            options.camera_profile_requested = true;
            options.camera_profile_embedded = (source == "embedded");
            if (!options.camera_profile_embedded) {
                std::string code, message;
                if (!spkhost::check_profile_file(options.camera_profile_path, code, message))
                    throw HostError{code, message};
            }
        } else if (kv.first == "input_color_space_override") {
            if (!kv.second.is_string()) throw HostError{"bad_request", "input_color_space_override must be string"};
            const std::string ov = kv.second.as_string();
            if (ov != "auto" && ov != "srgb" && ov != "display-p3" && ov != "adobe-rgb" && ov != "linear-prophoto") {
                throw HostError{"bad_request", "decode.input_color_space_override must be auto, srgb, display-p3, adobe-rgb, or linear-prophoto"};
            }
            options.input_color_space_override = ov;
        } else {
            throw HostError{"unsupported", "decode." + kv.first + " is not supported by this host"};
        }
    }
    // §2.3-1: both correct distortion and vignetting, so applying both would do
    // it twice. The panel greys one out; an Agent/CLI writing the sidecar skips
    // that, so the host refuses instead of guessing.
    if (options.lens_correction && options.apply_lens_opcodes) {
        throw HostError{"bad_request",
                        "decode.lens_correction and decode.lens_opcodes cannot both be enabled: "
                        "the lens profile and the DNG opcodes would correct distortion and vignetting twice"};
    }
    return options;
}

// A canonical key for the WP-3I decode options that can change pixels. The
// prefetch cache and redecode's "same appearance" test both compare decode
// options field by field today; a sidecar request must never alias a cached
// frame that was decoded without it.
std::string sidecar_decode_key(const DecodeOptions& options) {
    std::string key;
    key += options.color_calibration;
    key += '|';
    key += options.camera_profile_requested ? 'P' : 'p';
    key += options.camera_profile_embedded ? 'E' : 'F';
    key += options.camera_profile_path;
    key += '|';
    key += options.apply_lens_opcodes ? 'O' : 'o';
    key += '|';
    if (options.lens_selection) {
        key += 'S';
        key += options.lens_selection->camera;
        key += '\x1f';
        key += options.lens_selection->lens;
        key += '\x1f';
        if (options.lens_selection->focal_mm) key += std::to_string(*options.lens_selection->focal_mm);
        key += '\x1f';
        if (options.lens_selection->aperture) key += std::to_string(*options.lens_selection->aperture);
    } else {
        key += 'A';
    }
    key += '|';
    key += options.lens_effects.distortion ? '1' : '0';
    key += options.lens_effects.tca ? '1' : '0';
    key += options.lens_effects.vignetting ? '1' : '0';
    return key;
}

// True when the lens request differs from HEAD's "auto match, every component
// on": only then does the probe-time Lensfun match need recomputing.
bool lens_request_non_default(const DecodeOptions& options) {
    return options.lens_selection.has_value() || !options.lens_effects.distortion ||
           !options.lens_effects.tca || !options.lens_effects.vignetting;
}

Json decode_options_wire(const DecodeOptions& options) {
    Json result = Json::object();
    result.set("raw_mode", str(options.raw_mode));
    result.set("half_size", Json(options.half_size));
    result.set("lens_correction", Json(options.lens_correction));
    result.set("input_color_space_override", str(options.input_color_space_override));
    // A private proof/export session must inherit the same calibration as the editor.
    if (options.color_calibration != "decoder")
        result.set("color_calibration", str(options.color_calibration));
    if (options.camera_profile_requested) {
        Json profile = Json::object();
        profile.set("source", str(options.camera_profile_embedded ? "embedded" : "file"));
        if (!options.camera_profile_embedded) profile.set("path", str(options.camera_profile_path));
        result.set("camera_profile", std::move(profile));
    }
    if (options.apply_lens_opcodes) result.set("lens_opcodes", str("apply"));
    if (options.lens_selection) {
        const auto& selection = *options.lens_selection;
        Json lens = Json::object();
        lens.set("lens", str(selection.lens));
        if (!selection.camera.empty()) lens.set("camera", str(selection.camera));
        if (selection.focal_mm) lens.set("focal_mm", number(*selection.focal_mm));
        if (selection.aperture) lens.set("aperture", number(*selection.aperture));
        result.set("lens_selection", std::move(lens));
    }
    const auto& effects = options.lens_effects;
    if (!effects.distortion || !effects.tca || !effects.vignetting) {
        Json fields = Json::object();
        fields.set("distortion", Json(effects.distortion));
        fields.set("tca", Json(effects.tca));
        fields.set("vignetting", Json(effects.vignetting));
        result.set("lens_effects", std::move(fields));
    }
    if (options.temperature_k) {
        Json wb = Json::object();
        wb.set("mode", str("custom"));
        wb.set("temperature_k", number(*options.temperature_k));
        wb.set("tint", number(options.tint.value_or(0.0)));
        result.set("white_balance", std::move(wb));
    }
    return result;
}

bool gpu_demosaic_enabled() {
#if defined(SPK_VULKAN_BACKEND)
    const char* v = std::getenv("SPEKTRAFILM_GPU_DEMOSAIC");
    return !v || (std::strcmp(v, "0") != 0 && std::strcmp(v, "false") != 0);
#else
    return false;
#endif
}

struct BayerScaleResult {
    std::array<float, 4> wb_norm{};
    std::array<float, 4> scale{};
    double exposure_restore = 1.0;
};

BayerScaleResult compute_bayer_scale(const std::array<float, 4>& mul,
                                     const std::array<uint8_t, 4>& cfa,
                                     float inv_span, bool headroom) {
    double dmin = std::numeric_limits<double>::max();
    double dmax = 0.0;
    for (int c = 0; c < 4; ++c) {
        dmin = std::min(dmin, double(mul[c]));
        dmax = std::max(dmax, double(mul[c]));
    }
    const double norm_div = headroom ? dmax : dmin;
    BayerScaleResult r;
    r.exposure_restore = headroom ? (dmax / dmin) : 1.0;
    for (int c = 0; c < 4; ++c) r.wb_norm[c] = float(double(mul[c]) / norm_div);
    for (int slot = 0; slot < 4; ++slot)
        r.scale[slot] = float(double(r.wb_norm[cfa[slot]]) * double(inv_span));
    return r;
}

static Decoded decode_frame_cpu(const fs::path& path, const DecodeOptions& options,
                                spk_engine* trim_engine, PreparedCameraProfile* prepared) {
    // Release unused GPU scratch before LibRaw allocates the full float frame.
    if (trim_engine) spk::view::trim_idle_memory(trim_engine);
    const auto t0 = Clock::now();
    Decoded d;
    std::string error;
    if (!decode_linear_prophoto(path, options, d.frame, d.probe, error, prepared)) {
        const std::string prefix = kUnsupportedPrefix;
        if (error.rfind(prefix, 0) == 0) throw HostError{"unsupported", error.substr(prefix.size())};
        throw HostError{"decode_failed", error};
    }
    d.decode_ms = ms_since(t0);
    return d;
}

bool gpu_lens_enabled() {
#if defined(SPK_VULKAN_BACKEND)
    const char* v = std::getenv("SPEKTRAFILM_GPU_LENS");
    return !v || (std::strcmp(v, "0") != 0 && std::strcmp(v, "false") != 0);
#else
    return false;
#endif
}

// Reject an unavailable automatic match before unpacking the RAW. For manual
// picks the planner distinguishes a recoverable lookup miss from a real error.
static void check_automatic_lens(const Probe& probe) {
    if (probe.lens_selection) return;
    const auto& info = probe.metadata.lens_correction;
    if (!info || !info->available) {
        const std::string reason = info && !info->reason.empty() ? info->reason : "lens profile unavailable";
        throw HostError{"unsupported", "lens correction: " + reason};
    }
}

// A probe is sufficient to reject an oversized speculative RGB allocation.
// Foreground decoding uses the same boundaries for cooperative cancellation.
using DecodeCheckpoint = std::function<void(const Probe*, bool)>;
StagedDecode decode_frame_staged_impl(const fs::path& path, const DecodeOptions& options, spk_engine* trim_engine,
                                      const DecodeCheckpoint& checkpoint = {}) {
    std::error_code ec;
    if (!fs::exists(path, ec)) throw HostError{"not_found", "not found: " + path_utf8(path)};

    StagedDecode staged;
    // §6.3: with every lens sub-switch off there is nothing to apply, so the
    // GPU-lens fast path would only add a no-op pass (and an `applied` flag).
    const bool want_gpu_lens = options.lens_correction && gpu_lens_enabled() &&
                               !options.lens_effects_all_off();
    std::optional<PreparedCameraProfile> prepared;
    const bool try_gpu_bayer = gpu_demosaic_enabled() && (!options.lens_correction || want_gpu_lens) &&
                               !options.requires_cpu_decode();

    if (try_gpu_bayer) {
        if (trim_engine) spk::view::trim_idle_memory(trim_engine);
        Probe probe;
        std::string probe_err;
        const bool raw = probe_file(path, probe, probe_err) && probe.kind == FileKind::Raw;
        if (checkpoint && raw) checkpoint(&probe, true);
        if (raw && options.camera_profile_requested) {
            // Decide with the actual white point. A no-op profile must preserve
            // the default demosaicer. Reuse this exact snapshot on CPU fallback.
            if (!prepare_decode_profile(path, options, probe, prepared.emplace(), probe_err))
                throw HostError{"unsupported", probe_err};
        }
        if (raw && (!prepared || !prepared->changes_pixels())) {
            if (prepared) probe.metadata.profile = prepared->info;
            if (lens_request_non_default(options)) {
                probe.lens_selection = options.lens_selection;
                probe.lens_effects = options.lens_effects;
                probe.metadata.lens_correction = spkhost::inspect_lens(probe);
            }
            if (want_gpu_lens) check_automatic_lens(probe);
            const auto t_bayer = Clock::now();
            std::array<float, 4> user_mul{};
            bool have_mul = true;
            if (options.temperature_k.has_value()) {
                auto wb_raw = std::make_unique<spk::io::detail::CameraLibRaw>();
                std::string wb_err;
                if (wb_raw->open_file(path.c_str()) != 0 ||
                    !multipliers_for(*wb_raw, *options.temperature_k, options.tint.value_or(0.0), user_mul, wb_err)) {
                    throw HostError{"unsupported", wb_err.empty() ? "RAW open failed for white balance" : wb_err};
                }
            } else {
                have_mul = false;
            }
            bool supported = false;
            std::string unpack_err;
            spk::io::UnpackedBayerRaw bayer_raw;
            const bool headroom = (options.raw_mode == "headroom");
            if (checkpoint) checkpoint(nullptr, true);
            if (spk::io::unpack_bayer_raw(path, have_mul ? &user_mul : nullptr,
                                          headroom, options.half_size, supported, bayer_raw, unpack_err)) {
                staged.decoded.frame.width = bayer_raw.output_width;
                staged.decoded.frame.height = bayer_raw.output_height;
                staged.decoded.frame.raw_timings = bayer_raw.timings;
                staged.decoded.frame.raw_metadata = bayer_raw.metadata;
                staged.decoded.probe = std::move(probe);
                staged.decoded.decode_ms = ms_since(t_bayer);
                if (want_gpu_lens) {
                    Probe lens_probe = staged.decoded.probe;
                    lens_probe.width = staged.decoded.frame.width;
                    lens_probe.height = staged.decoded.frame.height;
                    spkhost::GpuLensPlan plan;
                    std::string err;
                    if (!spkhost::prepare_lens_gpu(lens_probe, &*staged.decoded.frame.raw_metadata, plan, err)) {
                        const std::string prefix = kUnsupportedPrefix;
                        if (err.rfind(prefix, 0) == 0) throw HostError{"unsupported", err.substr(prefix.size())};
                        throw HostError{"decode_failed", err};
                    }
                    staged.gpu_lens = std::move(plan);
                }
                staged.bayer = std::move(bayer_raw);
                return staged;
            } else if (!unpack_err.empty()) {
                throw HostError{"decode_failed", unpack_err};
            }
        }
    }

    if (checkpoint) checkpoint(nullptr, false);
    if (want_gpu_lens) {
        Probe probe;
        std::string err;
        if (probe_file(path, probe, err) && probe.kind == FileKind::Raw) {
            if (lens_request_non_default(options)) {
                probe.lens_selection = options.lens_selection;
                probe.lens_effects = options.lens_effects;
                probe.metadata.lens_correction = spkhost::inspect_lens(probe);
            }
            check_automatic_lens(probe);
            DecodeOptions cpu_opts = options;
            cpu_opts.lens_correction = false;
            staged.decoded = decode_frame_cpu(path, cpu_opts, trim_engine, prepared ? &*prepared : nullptr);
            Probe lens_probe = staged.decoded.probe;
            lens_probe.width = staged.decoded.frame.width;
            lens_probe.height = staged.decoded.frame.height;
            spkhost::GpuLensPlan plan;
            const auto* raw_meta = staged.decoded.frame.raw_metadata
                                       ? &*staged.decoded.frame.raw_metadata
                                       : nullptr;
            if (!spkhost::prepare_lens_gpu(lens_probe, raw_meta, plan, err)) {
                const std::string prefix = kUnsupportedPrefix;
                if (err.rfind(prefix, 0) == 0) throw HostError{"unsupported", err.substr(prefix.size())};
                throw HostError{"decode_failed", err};
            }
            staged.gpu_lens = std::move(plan);
            return staged;
        }
    }
    staged.decoded = decode_frame_cpu(path, options, trim_engine, prepared ? &*prepared : nullptr);
    return staged;
}

static StagedDecode checked_decode(const fs::path& path, const DecodeOptions& options,
                                   spk_engine* trim_engine, const DecodeCheckpoint& checkpoint) {
    auto revision = spkhost::source_file_revision(path);
    auto staged = decode_frame_staged_impl(path, options, trim_engine, checkpoint);
    // Bind the identity to the decoded pixels. A replacement during the read
    // must never let one revision populate the next revision's patch cache.
    if (!revision.empty() && revision == spkhost::source_file_revision(path))
        staged.file_revision = std::move(revision);
    return staged;
}

StagedDecode decode_frame_staged(const fs::path& path, const DecodeOptions& options, spk_engine* trim_engine) {
    return checked_decode(path, options, trim_engine, {});
}

// --- adjacent-photo background pre-decode -------------------------------------

struct PrefetchKey {
    std::string path;
    std::string raw_mode = "compatible16";
    std::optional<double> temperature_k, tint;
    bool lens_correction = false;
    std::string input_color_space_override = "auto";
    std::string sidecar;   // sidecar_decode_key(): camera profile / opcodes / lens request
    std::string file_revision;

    bool operator==(const PrefetchKey& o) const {
        return path == o.path && raw_mode == o.raw_mode &&
               temperature_k == o.temperature_k && tint == o.tint &&
               lens_correction == o.lens_correction &&
               input_color_space_override == o.input_color_space_override &&
               sidecar == o.sidecar &&
               file_revision == o.file_revision;
    }
};

bool make_prefetch_key(const fs::path& path, const DecodeOptions& opts, PrefetchKey& out) {
    out.file_revision = spkhost::source_file_revision(path);
    if (out.file_revision.empty()) return false;
    out.path = path_utf8(path);
    out.raw_mode = opts.raw_mode;
    out.temperature_k = opts.temperature_k;
    out.tint = opts.tint;
    out.lens_correction = opts.lens_correction;
    out.input_color_space_override = opts.input_color_space_override;
    out.sidecar = sidecar_decode_key(opts);
    return true;
}

class PrefetchManager {
public:
    static constexpr size_t kMaxEntries = 2;
    static constexpr size_t kMaxBytes = 220ull << 20;

    struct Target {
        fs::path path;
        DecodeOptions decode;
    };

    void start() {
        std::lock_guard<std::mutex> lock(mu_);
        if (started_) return;
        enabled_ = true;
        started_ = true;
        std::thread([this] { worker_loop(); }).detach();
    }

    size_t set_targets(std::vector<Target> targets) {
        std::lock_guard<std::mutex> lock(mu_);
        if (!enabled_) return 0;
        wanted_ = false;
        pending_.clear();
        if (targets.empty()) {
            clear_cache_locked();
            return 0;
        }
        if (memory_pressure()) {
            clear_cache_locked();
            return 0;
        }
        for (auto& t : targets) {
            if (pending_.size() >= kMaxEntries) break;
            if (pair_path(t.path)) continue;
            t.decode.half_size = false;
            PrefetchKey key;
            if (!make_prefetch_key(t.path, t.decode, key)) continue;
            // Already resident? Promote to MRU back and skip re-decoding.
            bool resident = false;
            for (auto it = cache_.begin(); it != cache_.end(); ++it) {
                if (it->key == key) {
                    Entry hit = std::move(*it);
                    cache_.erase(it);
                    cache_.push_back(std::move(hit));
                    resident = true;
                    break;
                }
            }
            if (resident) continue;
            if (has_in_flight_ && in_flight_key_ == key) {
                wanted_ = true;
                continue;
            }
            pending_.push_back(std::move(t));
        }
        const size_t queued = pending_.size();
        if (queued > 0) cv_.notify_one();
        return queued;
    }

    void clear_if_pressure() {
        std::lock_guard<std::mutex> lock(mu_);
        wanted_ = false;
        pending_.clear();
        if (!cache_.empty()) {
            clear_cache_locked();
            log_line(2, "prefetch cache cleared on memory pressure");
        }
    }

    struct TakeResult {
        bool hit = false;
        StagedDecode staged;
    };

    struct ForegroundGuard {
        PrefetchManager* mgr = nullptr;
        ~ForegroundGuard() {
            if (mgr) mgr->end_foreground();
        }
    };

    TakeResult begin_open(const fs::path& path, const DecodeOptions& options, ForegroundGuard& guard,
                          const std::atomic<bool>& cancelled) {
        std::unique_lock<std::mutex> lock(mu_);
        if (!enabled_) return {};
        PrefetchKey key;
        const bool have_key = make_prefetch_key(path, options, key);
        foreground_active_ = true;
        guard.mgr = this;
        pending_.clear();
        wanted_ = false;
        if (have_key) {
            if (auto hit = pop_cache_locked(key)) {
                ++hits_;
                return {true, std::move(*hit)};
            }
            if (has_in_flight_ && in_flight_key_ == key) {
                // Join the in-flight background decode rather than starting a duplicate LibRaw unpack.
                const auto start = Clock::now();
                ++joins_;
                joining_ = true;
                while (has_in_flight_ && !cancelled.load())
                    done_cv_.wait_for(lock, std::chrono::milliseconds(8));
                joining_ = false;
                wait_ms_ += ms_since(start);
                if (handoff_) {
                    auto hit = std::move(handoff_);
                    handoff_.reset();
                    ++hits_;
                    return {true, std::move(*hit)};
                }
            }
        }
        ++misses_;
        return {};
    }

    // Retain the immutable unpack only, never an edited GPU session. It shares
    // the same two-entry limit with speculative work and cannot outlive a
    // file revision or a change to the requested decode.
    void remember(const fs::path& path, const DecodeOptions& options, StagedDecode&& staged) {
        if (!staged.bayer || staged.gpu_lens || options.camera_profile_requested || memory_pressure()) return;
        PrefetchKey key;
        if (!make_prefetch_key(path, options, key) || staged.file_revision != key.file_revision) return;
        auto& raw = *staged.bayer;
        if (raw.half_size) {
            raw.output_width = raw.flip & 4 ? raw.height : raw.width;
            raw.output_height = raw.flip & 4 ? raw.width : raw.height;
            if (!spk::view::expand_bayer_clipping(raw.output_width, raw.output_height, raw.flip,
                                                   raw.clipped_pixels)) return;
            raw.half_size = false;
            staged.decoded.frame.width = raw.output_width;
            staged.decoded.frame.height = raw.output_height;
        }
        staged.decoded.frame.raw_metadata = raw.metadata;
        const size_t bytes = estimate_bytes(staged);
        std::lock_guard<std::mutex> lock(mu_);
        if (!enabled_ || bytes + estimated_ > kMaxBytes) return;
        store_locked(key, std::move(staged), bytes);
    }

    struct Stats {
        size_t bytes = 0;
        size_t entries = 0;
        uint64_t hits = 0;
        uint64_t misses = 0;
        size_t in_flight_bytes, pending;
        bool in_flight;
        uint64_t joins, rejected, discarded;
        double wait_ms;
    };

    Stats stats() const {
        std::lock_guard<std::mutex> lock(mu_);
        return {total_bytes_, cache_.size(), hits_, misses_, estimated_, pending_.size(), has_in_flight_,
                joins_, rejected_, discarded_, wait_ms_};
    }

private:
    struct Entry {
        PrefetchKey key;
        StagedDecode staged;
        size_t bytes = 0;
    };

    static size_t estimate_bytes(const StagedDecode& s) {
        size_t n = s.decoded.frame.rgb.size() * sizeof(float);
        if (s.bayer) {
            n += s.bayer->bayer.size() * sizeof(uint16_t);
            n += s.bayer->clipped_pixels.size() * sizeof(uint32_t);
        }
        return n;
    }

    void end_foreground() {
        std::lock_guard<std::mutex> lock(mu_);
        foreground_active_ = false;
        cv_.notify_one();
    }

    void clear_cache_locked() {
        cache_.clear();
        total_bytes_ = 0;
    }

    std::optional<StagedDecode> pop_cache_locked(const PrefetchKey& key) {
        for (auto it = cache_.begin(); it != cache_.end(); ++it) {
            if (it->key == key) {
                total_bytes_ -= it->bytes;
                StagedDecode staged = std::move(it->staged);
                cache_.erase(it);
                return staged;
            }
        }
        return std::nullopt;
    }

    void store_locked(const PrefetchKey& key, StagedDecode&& staged, size_t bytes) {
        // Remove any duplicate before inserting as MRU back.
        (void)pop_cache_locked(key);
        while (!cache_.empty() &&
               (cache_.size() >= kMaxEntries || total_bytes_ + bytes + estimated_ > kMaxBytes)) {
            total_bytes_ -= cache_.front().bytes;
            cache_.pop_front();
        }
        cache_.push_back(Entry{key, std::move(staged), bytes});
        total_bytes_ += bytes;
    }

    void worker_loop() {
        for (;;) {
            Target target;
            PrefetchKey key;
            {
                std::unique_lock<std::mutex> lock(mu_);
                cv_.wait(lock, [&] { return !foreground_active_ && !pending_.empty(); });
                target = std::move(pending_.front());
                pending_.pop_front();
                if (memory_pressure()) {
                    clear_cache_locked();
                    pending_.clear();
                    continue;
                }
                if (!make_prefetch_key(target.path, target.decode, key)) continue;
                bool already = false;
                for (const auto& e : cache_) {
                    if (e.key == key) { already = true; break; }
                }
                if (already) continue;
                has_in_flight_ = true;
                in_flight_key_ = key;
                wanted_ = true;
            }

            StagedDecode staged;
            bool ok = false;
            try {
                const auto admission = [&](const Probe* known, bool bayer) {
                    Probe probe;
                    std::string err;
                    if (!known && !bayer) {
                        if (!probe_file(target.path, probe, err)) throw HostError{"decode_failed", err};
                        known = &probe;
                    }
                    std::lock_guard<std::mutex> lock(mu_);
                    if (!joining_ && (!wanted_ || memory_pressure())) throw Skip{};
                    if (!known) return;
                    const size_t pixels = size_t(known->width) * known->height;
                    const size_t stride = bayer ? sizeof(uint16_t) : 3 * sizeof(float);
                    if (!joining_ && (!pixels || pixels > kMaxBytes / stride ||
                        pixels * stride + (pixels + 7)/8 > kMaxBytes)) {
                        ++rejected_;
                        throw Skip{};
                    }
                    estimated_ = pixels * stride + (pixels + 7)/8;
                    while (!cache_.empty() && total_bytes_ + estimated_ > kMaxBytes) {
                        total_bytes_ -= cache_.front().bytes;
                        cache_.pop_front();
                    }
                };
                staged = checked_decode(target.path, target.decode, nullptr, admission);
                ok = staged.file_revision == key.file_revision;
            } catch (const Skip&) {
            } catch (const std::exception& e) {
                log_line(2, "prefetch skipped for " + key.path + ": " + e.what());
            } catch (...) {
            }

            const size_t bytes = ok ? estimate_bytes(staged) : 0;
            {
                std::lock_guard<std::mutex> lock(mu_);
                estimated_ = 0;
                if (ok && joining_) {
                    // A waiting open owns this allocation, even if it would not fit the cache.
                    handoff_.emplace(std::move(staged));
                } else if (ok && wanted_ && !memory_pressure() && bytes > 0 && bytes <= kMaxBytes) {
                    store_locked(key, std::move(staged), bytes);
                    log_line(2, "prefetch cached " + key.path + " (" +
                                    std::to_string(bytes >> 20) + " MiB)");
                } else ++discarded_;
                has_in_flight_ = false;
                done_cv_.notify_all();
            }
        }
    }

    mutable std::mutex mu_;
    std::condition_variable cv_, done_cv_;
    bool enabled_ = false;
    bool started_ = false;
    bool foreground_active_ = false;
    bool has_in_flight_ = false;
    PrefetchKey in_flight_key_;
    struct Skip {};
    bool wanted_ = false, joining_ = false;
    std::optional<StagedDecode> handoff_;
    size_t estimated_ = 0;
    uint64_t joins_ = 0, rejected_ = 0, discarded_ = 0;
    double wait_ms_ = 0;
    std::deque<Target> pending_;
    std::deque<Entry> cache_;
    size_t total_bytes_ = 0;
    uint64_t hits_ = 0;
    uint64_t misses_ = 0;
} g_prefetch;

void start_session_prefetch() { g_prefetch.start(); }
void trim_session_prefetch() { g_prefetch.clear_if_pressure(); }

Json request_session_prefetch(const Request& q) {
    const Json& items = q.params.at("items");
    if (!items.is_array()) throw HostError{"bad_request", "items must be an array"};
    std::vector<PrefetchManager::Target> targets;
    for (const Json& item : items.items()) {
        if (!item.is_object()) throw HostError{"bad_request", "prefetch item must be an object"};
        const fs::path path = utf8_path(require_string(item, "path"));
        const DecodeOptions opts = decode_options(item.at("decode"));
        targets.push_back({path, opts});
    }
    const size_t queued = g_prefetch.set_targets(std::move(targets));
    Json res = Json::object();
    res.set("queued", number(double(queued)));
    return res;
}

// Serialized with the editor's render requests. As with the idle timer, leave
// sessions, cached prints, and the activity timestamp alone.
Json m_trim_idle_memory(HostContext& host, const Request&) {
    host.need_engine();
    Json result = Json::object();
    result.set("freed_bytes", number(double(spk::view::trim_idle_memory(host.engine))));
    if (spk_device_lost(host.engine)) throw HostError{"engine_error", "device lost during scratch trim"};
    return result;
}

Json m_memory_report(HostContext& host, const Request&) {
    host.need_engine();
    Json r = parse_json(spk_memory_report(host.engine));
    const auto st = g_prefetch.stats();
    Json pf = Json::object();
    pf.set("cache_bytes", number(double(st.bytes)));
    pf.set("cache_entries", number(double(st.entries)));
    pf.set("hits", number(double(st.hits)));
    pf.set("misses", number(double(st.misses)));
    pf.set("in_flight", Json(st.in_flight));
    pf.set("estimated_in_flight_bytes", number(double(st.in_flight_bytes)));
    pf.set("pending", number(double(st.pending)));
    pf.set("joins", number(double(st.joins)));
    pf.set("wait_ms", number(st.wait_ms));
    pf.set("rejected", number(double(st.rejected)));
    pf.set("discarded", number(double(st.discarded)));
    r.set("prefetch", std::move(pf));
    r.set("ai", spkhost::ai::AiRuntime::instance().status_json());
    return r;
}

bool apply_gpu_lens_if_requested(spk_session* handle, const spkhost::GpuLensParams& p, std::string& error) {
    spk::view::LensCorrectParams gp;
    gp.orientation = p.orientation;
    gp.dist_model = p.dist_model;
    gp.tca_model = p.tca_model;
    gp.vig_model = p.vig_model;
    gp.norm_scale = p.norm_scale;
    gp.norm_unscale = p.norm_unscale;
    gp.center_x = p.center_x;
    gp.center_y = p.center_y;
    gp.inv_scale = p.inv_scale;
    gp.dist_terms = p.dist_terms;
    gp.tca_terms = p.tca_terms;
    gp.vig_terms = p.vig_terms;
    gp.to_camera = p.to_camera;
    gp.to_working = p.to_working;
    return spk::view::correct_lens_gpu(handle, gp, error);
}

spk_session* engine_open(HostContext& host, const FloatImage& frame, const std::string& delta, Json& opened, double& open_ms) {
    const auto t1 = Clock::now();
    spk_image image{frame.rgb.data(), frame.width, frame.height, 3};
    char* reply = nullptr;
    spk_session* handle = spk_open_raw(host.engine, &image,
        frame.clipped_pixels.empty() ? nullptr : frame.clipped_pixels.data(),
        uint32_t(frame.clipped_pixels.size()), delta.empty() ? nullptr : delta.c_str(), &reply);
    if (!handle) {
        if (reply) spk_string_free(reply);
        throw HostError{"engine_error", std::string("open: ") + spk_last_error(host.engine)};
    }
    opened = take_json(reply);
    open_ms = ms_since(t1);
    return handle;
}

spk_session* engine_open_staged(HostContext& host, StagedDecode& staged, const std::string& delta,
                                Json& opened, double& open_ms, ProcessVersion process_version) {
    const auto t0 = Clock::now();
    spk_session* handle = nullptr;
    if (staged.bayer) {
        const auto& bayer_raw = *staged.bayer;
        spk::view::BayerInput input;
        input.bayer = bayer_raw.bayer.data();
        input.width = bayer_raw.width;
        input.height = bayer_raw.height;
        input.flip = bayer_raw.flip;
        input.cfa = bayer_raw.cfa;
        input.black = bayer_raw.black;
        input.white = bayer_raw.white;
        input.scale = bayer_raw.scale;
        input.camera_to_output = bayer_raw.camera_to_output;
        input.exposure_restore = float(bayer_raw.exposure_restore);
        input.headroom = bayer_raw.headroom;
        input.half_size = bayer_raw.half_size;
        input.process_version = process_version;
        input.chroma_mode = spk::view::BayerChromaMode::DenoiseAndDefringe;
        char* reply = nullptr;
        handle = spk::view::open_bayer(
            host.engine, input,
            bayer_raw.clipped_pixels.empty() ? nullptr : bayer_raw.clipped_pixels.data(),
            uint32_t(bayer_raw.clipped_pixels.size()),
            delta.empty() ? nullptr : delta.c_str(), &reply);
        if (!handle) {
            if (reply) spk_string_free(reply);
            throw HostError{"engine_error", std::string("open: ") + spk_last_error(host.engine)};
        }
        opened = take_json(reply);
    } else {
        double raw_open_ms = 0;
        handle = engine_open(host, staged.decoded.frame, delta, opened, raw_open_ms);
    }
    if (staged.gpu_lens) {
        std::string lens_err;
        if (staged.gpu_lens->info.applied &&
            !apply_gpu_lens_if_requested(handle, staged.gpu_lens->params, lens_err)) {
            spk_session_release(handle);
            throw HostError{"engine_error", "gpu lens: " + lens_err};
        }
        staged.decoded.probe.metadata.lens_correction = staged.gpu_lens->info;
    }
    open_ms = ms_since(t0);
    return handle;
}

Json open_reply(const Session& s, const Decoded& d, const Json& opened, double open_ms,
                bool prefetch_hit, bool full_resolution) {
    Json r = Json::object();
    r.set("session", str(s.id));
    r.set("process_version", number(int(s.process_version)));
    r.set("width", number(d.frame.width));
    r.set("height", number(d.frame.height));
    r.set("kind", str(kind_name(d.probe.kind)));
    r.set("metadata", metadata_json(d.probe.metadata));
    r.set("params", opened.at("params"));
    r.set("detected_input", opened.at("detected_input"));
    if (d.frame.input_profile) {
        Json ip = Json::object();
        ip.set("source", str(d.frame.input_profile->source));
        if (!d.frame.input_profile->profile_name.empty()) {
            ip.set("profile_name", str(d.frame.input_profile->profile_name));
        }
        r.set("input_profile", std::move(ip));
    }
    r.set("output_color_space", str(s.output_space));
    r.set("full_resolution", Json(full_resolution));
    // Additive (protocol 1): the DIR amount the engine's build applied, as a
    // fraction of the requested value. Absent from a host that predates it.
    if (opened.has("coupler_monotone_scale"))
        r.set("coupler_scale", opened.at("coupler_monotone_scale"));
    Json timings = Json::object();
    timings.set("decode", number(d.decode_ms));
    timings.set("open", number(open_ms));
    timings.set("prefetch_hit", Json(prefetch_hit));
    if (d.frame.raw_timings) {
        const auto& t = *d.frame.raw_timings;
        Json raw = Json::object();
        raw.set("open", number(t.open_ms)); raw.set("unpack", number(t.unpack_ms));
        raw.set("process", number(t.process_ms)); raw.set("convert", number(t.convert_ms));
        raw.set("fused_pack", Json(t.fused_pack));
        raw.set("total", number(t.total_ms));
        raw.set("openmp_enabled", Json(t.openmp_enabled)); raw.set("workers", number(t.workers));
        timings.set("raw", std::move(raw));
    }
    r.set("timings_ms", std::move(timings));
    return r;
}

Json m_open(HostContext& host, const Request& q, bool parent_running) {
    host.need_engine();
    // A nested Running would clear the export's cancellation identity when
    // the private open returns, just before rendering and writing the file.
    std::optional<Running> running;
    if (!parent_running) running.emplace(host, "", optional_string(q.params, "progress_id"));
    const auto process_version = host.request_process_version(q.params);
    // P0-3: make room before the decoder and the engine allocate the new
    // editor's device cache.
    host.suspend_excess_editors(1);
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const DecodeOptions options = decode_options(q.params.at("decode"));
    const Json& params = q.params.at("params");
    PrefetchManager::ForegroundGuard fg_guard;
    const auto before_prefetch = Clock::now();
    auto pre = g_prefetch.begin_open(path, options, fg_guard, host.running_cancelled);
    const double prefetch_ms = ms_since(before_prefetch);
    host.check_cancelled();
    const bool prefetch_hit = pre.hit;
    DecodeOptions effective_options = options;

    std::string delta;
    if (params.is_object()) delta = params.dump();

    StagedDecode staged;
    if (prefetch_hit) {
        staged = std::move(pre.staged);
        staged.decoded.decode_ms = 0.0;
        effective_options.half_size = false;
        // Clear any pending/idle scratch before creating the new GPU session.
        spk::view::trim_idle_memory(host.engine);
    } else {
        // P1-3': decoding is about a second of CPU work that leaves the GPU idle,
        // so the user's first render pays the GPU's boost-clock wake-up (measured
        // ~180 ms cold against ~20 ms warm). Overlap a single warm-up with decode
        // instead of busy-looping and competing with LibRaw OpenMP threads.
        std::string warm_film, warm_print;
        if (params.is_object()) {
            warm_film = optional_string(params, "film_stock");
            warm_print = optional_string(params, "print_stock");
        }
        std::thread warmer([&]() {
            char* reply = nullptr;
            spk_warm_up(host.engine, warm_film.empty() ? nullptr : warm_film.c_str(),
                        warm_print.empty() ? nullptr : warm_print.c_str(), &reply);
            if (reply) spk_string_free(reply);
        });
        struct JoinWarmer {
            std::thread& th;
            void finish() {
                if (th.joinable()) th.join();
            }
            ~JoinWarmer() { finish(); }
        } join_warmer{warmer};
        staged = checked_decode(path, options, host.engine, [&](const Probe*, bool) { host.check_cancelled(); });
        join_warmer.finish();
    }
    host.check_cancelled();
    Json opened;
    double open_ms = 0;
    std::string delta_with_hint = delta;
    {
        const std::string& mk = staged.decoded.probe.metadata.make;
        const std::string& md = staged.decoded.probe.metadata.model;
        if (!mk.empty() || !md.empty()) {
            Json dj = Json::object();
            if (!delta.empty()) {
                std::string perr;
                if (!Json::parse(delta, dj, perr) || !dj.is_object()) dj = Json::object();
            }
            dj.set("camera_model_hint", str(mk + " " + md));
            delta_with_hint = dj.dump();
        }
    }
    std::unique_ptr<spk_session, decltype(&spk_session_release)> opened_handle(
        engine_open_staged(host, staged, delta_with_hint, opened, open_ms, process_version), spk_session_release);
    host.check_cancelled();
    Decoded& d = staged.decoded;

    auto s = std::make_shared<Session>();
    s->handle = opened_handle.get();
    s->process_version = process_version;
    s->path = path_utf8(path);
    s->decoded_file_revision = staged.file_revision;
    s->width = d.frame.width;
    s->height = d.frame.height;
    s->metadata = d.probe.metadata;
    s->raw_metadata = std::move(d.frame.raw_metadata);
    s->decode = effective_options;
    s->output_space = output_space_of(opened.at("params"));
    remember_preview_long_edge(*s, opened.at("params"));
    if (staged.bayer) {
        s->bayer_process_version = process_version;
        s->bayer_cfa = staged.bayer->cfa;
        s->bayer_inv_span = staged.bayer->inv_span;
        s->bayer_half_size = staged.bayer->half_size;
        s->bayer_as_shot_wb = staged.bayer->as_shot_wb;
    }
    {
        std::lock_guard<std::mutex> lock(host.sessions_mutex);
        s->id = "s" + std::to_string(host.next_session++);
        host.sessions[s->id] = s;
        opened_handle.release();
    }
    std::string raw_threads;
    if (!staged.bayer && d.frame.raw_timings)
        raw_threads = " openmp " + std::string(d.frame.raw_timings->openmp_enabled ? "on" : "off") +
                      " workers " + std::to_string(d.frame.raw_timings->workers);
    const char* mode_label = staged.bayer
                                 ? (staged.gpu_lens && staged.gpu_lens->info.applied
                                        ? " gpu-bayer+gpu-lens unpack " : " gpu-bayer unpack ")
                                 : " decode ";
    log_line(1, "open " + s->id + " " + s->path + " " + std::to_string(d.frame.width) + "x" +
                    std::to_string(d.frame.height) + mode_label + std::to_string(int(d.decode_ms)) +
                    " ms, open " + std::to_string(int(open_ms)) + " ms" +
                    (prefetch_hit ? " (prefetch hit)" : "") + raw_threads);
    const bool full_resolution = staged.bayer ? !staged.bayer->half_size : !effective_options.half_size;
    Json reply = open_reply(*s, d, opened, open_ms, prefetch_hit, full_resolution);
    reply.set("prefetch_ms", number(prefetch_ms));
    if (raw_navigation_enabled() && q.params.at("retain_for_reverse").as_bool(false)) {
        // Retention is optional. Do not lose a successfully opened session on allocation failure.
        try { g_prefetch.remember(path, options, std::move(staged)); }
        catch (const std::exception&) { log_line(2, "reverse cache unavailable"); }
    }
    return reply;
}


Json m_pair(HostContext& host, const Request& q, bool updating, bool parent_running) {
    host.need_engine();
    // P0-3: a new pair builds its own session; keep the resident budget.
    if (!updating) host.suspend_excess_editors(1);
    auto s = updating ? host.find_session(q.params, false) : std::make_shared<Session>();
    if (!updating) s->process_version = host.request_process_version(q.params);
    if (updating && !s->pair_source) throw HostError{"bad_request", "update_pair requires a pair session"};
    const std::string path = updating ? s->path : require_string(q.params,"path");
    Json recipe = q.params.has("pair") ? q.params.at("pair") : read_pair(utf8_path(path));
    Json params = q.params.at("params");
    if (!params.is_object()) params = Json::object();
    // Exposure is measured/applied per hole. Film compensation still applies
    // to the entire piece in the normal pipeline, including its unexposed gap.
    params.set("auto_exposure", Json(false));
    params.set("exposure_baseline_ev", number(0));
    recipe=PairSource::carry_meter_readings(recipe,params,s->pair);
    const auto signature = PairSource::signature(recipe, params);
    if (updating && signature == s->pair_signature) {
        Json snapshot = Json::object(); snapshot.set("params", params);
        apply_snapshot(host, s, snapshot);
        s->pair=recipe;
        Json r=Json::object(); r.set("session",str(s->id));r.set("width",number(s->width));r.set("height",number(s->height));
        r.set("kind",str("pair"));r.set("metadata",metadata_json(s->metadata));r.set("pair_info",s->pair_info);
        char* current=nullptr;if(spk_get_params(s->handle,&current)!=SPK_OK)host.engine_fail(SPK_ERR_INTERNAL,"pair parameters");
        r.set("params",take_json(current));return r;
    }
    std::unique_ptr<Running> running;
    if (!parent_running) running=std::make_unique<Running>(host, updating?s->id:std::string{},optional_string(q.params,"progress_id"));
    host.check_cancelled();
    const auto started=Clock::now();
    if(!s->pair_source)s->pair_source=std::make_unique<PairSource>();
    Decoded decoded;PairSource::Description description;std::array<std::optional<double>,2> metered;
    std::string error;
    auto decode=[&](const fs::path& file,const Json& settings,FloatImage& image,Probe& probe,std::string& why) {
        host.check_cancelled();spk::view::trim_idle_memory(host.engine);
        const auto options=decode_options(pair_decode_wire(settings));
        return decode_linear_prophoto(file,options,image,probe,why);
    };
    auto meter=[&](const FloatImage& image,const std::string& method) {
        Json probe=params;probe.set("auto_exposure",Json(true));probe.set("auto_exposure_method",str(method));
        probe.set("exposure_compensation_ev",number(0));probe.set("overscan_active",Json(false));probe.set("date_imprint_active",Json(false));
        probe.set("film_format_mm",number(24));
        Json opened;double ms=0;spk_session* temporary=engine_open(host, image,probe.dump(),opened,ms);
        struct Release{spk_session* value;~Release(){spk_session_release(value);}}release{temporary};
        char* text=nullptr;const auto status=spk_solve(temporary,"exposure",&text);
        if(status!=SPK_OK){if(text)spk_string_free(text);host.engine_fail(status,"pair exposure meter");}
        const auto value=take_json(text).at("solved_params").at("exposure_compensation_ev");
        if(!value.is_number())throw HostError{"engine_error","pair meter returned no exposure"};
        return value.as_double();
    };
    if(!s->pair_source->compose(recipe,params,decoded.frame,description,metered,decode,meter,[&host] { host.check_cancelled(); },error))
        throw HostError{"decode_failed",error};
    decoded.decode_ms=ms_since(started);const size_t first=description.available[0]?0:1;
    decoded.probe.width=decoded.frame.width;decoded.probe.height=decoded.frame.height;decoded.probe.metadata=description.probes[first].metadata;
    decoded.probe.metadata.as_shot_temperature_k.reset();decoded.probe.metadata.as_shot_tint.reset();
    host.check_cancelled();Json opened;double open_ms=0;spk_session* handle=engine_open(host, decoded.frame,params.dump(),opened,open_ms);
    spk_session* old=nullptr;
    {
        std::lock_guard<std::mutex> lock(host.sessions_mutex);old=s->handle;s->handle=handle;
        if(!updating){s->id="s"+std::to_string(host.next_session++);host.sessions[s->id]=s;}
    }
    if(old)spk_session_release(old);
    // WP-3E: a new engine session has no grids; drop the host's cache so the
    // next print re-injects instead of trusting a key the engine forgot.
    clear_print_exposure_maps(*s);
    s->path=path;s->width=decoded.frame.width;s->height=decoded.frame.height;s->metadata=decoded.probe.metadata;s->raw_metadata.reset();
    // Canonical source signature includes the actual applied readings now, so
    // receiving these computed fields back from the UI does not redevelop grain.
    for (size_t i=0;i<2;++i) if(metered[i]) {
        const char* side=i?"right":"left";auto hole=recipe.at(side);
        hole.set("meteredEV",number(*metered[i]));hole.set("meteredFor",str(description.meter_keys[i]));recipe.set(side,std::move(hole));
    }
    s->output_space=output_space_of(opened.at("params"));remember_preview_long_edge(*s, opened.at("params"));s->pair=recipe;s->pair_signature=PairSource::signature(recipe,params);s->pair_info=pair_info(description,metered);
    s->pair_raw_metadata=description.raw_metadata;s->pair_gains=description.gains;
    Json r=open_reply(*s,decoded,opened,open_ms);r.set("kind",str("pair"));r.set("pair_info",s->pair_info);return r;
}

// R2: decode the session's file again with other decode settings, keeping its
// id and its params. The engine session is replaced (a new source means a new
// negative); on any failure the old one is untouched.
static Json redecode_session(HostContext& host, const std::shared_ptr<Session>& s,
                             const DecodeOptions& options, ProcessVersion process_version) {
    // Reuse the sensor upload only for an unchanged, unedited source. Preserve
    // the regular decode path for profiles, lens geometry, retouch and changes.
    const auto path = utf8_path(s->path);
    const bool promote = raw_navigation_enabled() && s->bayer_half_size && s->decode.half_size && !options.half_size &&
        s->bayer_process_version == process_version && !s->source_revision && s->retouch_ops.empty() &&
        !options.lens_correction && !s->decode.lens_correction && !options.requires_cpu_decode() &&
        !options.camera_profile_requested && !s->decode.camera_profile_requested &&
        s->decode.raw_mode == options.raw_mode && s->decode.temperature_k == options.temperature_k &&
        s->decode.tint == options.tint && s->decode.input_color_space_override == options.input_color_space_override &&
        sidecar_decode_key(s->decode) == sidecar_decode_key(options) && !s->decoded_file_revision.empty() &&
        s->decoded_file_revision == spkhost::source_file_revision(path) && gpu_demosaic_enabled();
    if (promote) {
        const auto start = Clock::now();
        char* current = nullptr;
        const auto status = spk_get_params(s->handle, &current);
        if (status != SPK_OK) host.engine_fail(status, "get_params");
        Json opened = Json::object();
        opened.set("params", take_json(current));
        Json det = Json::object();
        det.set("input_color_space", str("ProPhoto RGB"));
        det.set("input_cctf_decoding", Json(false));
        det.set("input_color_space_source", str("caller"));
        opened.set("detected_input", std::move(det));
        const bool keep_subject = std::max(s->width, s->height) >= 1024;
        std::string error;
        host.check_cancelled();
        if (spk::view::promote_bayer(s->handle, s->width, s->height, error)) {
            s->bayer_half_size = false;
            s->decode = options;
            ++s->source_revision;
            clear_print_exposure_maps(*s);
            if (!keep_subject) {
                ++s->subject_source_revision;
                std::lock_guard<std::mutex> lock(s->subject_source_mutex);
                s->subject_source_key.clear();
                s->subject_source_rgb.clear();
                s->subject_source_width = s->subject_source_height = 0;
            }
            Decoded d;
            d.probe.kind = FileKind::Raw;
            d.probe.metadata = s->metadata;
            d.frame.width = s->width;
            d.frame.height = s->height;
            d.decode_ms = 0;
            Json reply = open_reply(*s, d, opened, ms_since(start));
            reply.set("bayer_reused", Json(true));
            return reply;
        }
    }
    // P2-2 + P3-1: Real-time GPU white balance / raw_mode / lens-correction switch
    // directly on the resident Bayer buffer without reopening LibRaw or CPU decode.
    if (spk::view::has_bayer(s->handle) && !spk::view::suspended(s->handle) &&
        s->raw_metadata && (!options.lens_correction || gpu_lens_enabled()) &&
        // Re-evaluate profile tables at the new white point and clear the
        // prior profile metadata when returning to the default decoder.
        !options.requires_cpu_decode() && !options.camera_profile_requested &&
        !s->decode.camera_profile_requested &&
        options.half_size == s->bayer_half_size && gpu_demosaic_enabled()) {
        std::error_code ec;
        if (!fs::exists(utf8_path(s->path), ec))
            throw HostError{"not_found", "not found: " + s->path};

        std::optional<spkhost::GpuLensPlan> lens_plan;
        Probe lens_probe;
        lens_probe.kind = FileKind::Raw;
        lens_probe.width = s->width;
        lens_probe.height = s->height;
        lens_probe.metadata = s->metadata;
        lens_probe.lens_selection = options.lens_selection;
        lens_probe.lens_effects = options.lens_effects;
        const bool lens_active = options.lens_correction && !options.lens_effects_all_off();
        if (lens_active) {
            spkhost::GpuLensPlan plan;
            std::string lens_err;
            if (!spkhost::prepare_lens_gpu(lens_probe, &*s->raw_metadata, plan, lens_err)) {
                const std::string prefix = kUnsupportedPrefix;
                if (lens_err.rfind(prefix, 0) == 0)
                    throw HostError{"unsupported", lens_err.substr(prefix.size())};
                throw HostError{"decode_failed", lens_err};
            }
            lens_plan = std::move(plan);
        }

        std::array<float, 4> mul = s->bayer_as_shot_wb;
        if (options.temperature_k.has_value()) {
            std::string wb_err;
            if (!multipliers_for_matrix(s->raw_metadata->camera_from_xyz,
                                        *options.temperature_k, options.tint.value_or(0.0),
                                        mul, wb_err)) {
                throw HostError{"unsupported", wb_err};
            }
        }
        const bool headroom = (options.raw_mode == "headroom");
        const auto bs = compute_bayer_scale(mul, s->bayer_cfa, s->bayer_inv_span, headroom);

        const auto t1 = Clock::now();
        std::string reb_err;
        if (!spk::view::rebalance_bayer(s->handle, bs.scale, float(bs.exposure_restore),
                                        headroom, reb_err, process_version)) {
            throw HostError{"engine_error", reb_err};
        }
        if (lens_plan) {
            std::string lens_err;
            if (lens_plan->info.applied &&
                !apply_gpu_lens_if_requested(s->handle, lens_plan->params, lens_err)) {
                throw HostError{"engine_error", "gpu lens: " + lens_err};
            }
            s->metadata.lens_correction = lens_plan->info;
        } else if (lens_request_non_default(options) || lens_request_non_default(s->decode)) {
            // Manual selection / sub-switches still steer the metadata block
            // when disabled. Clearing them must restore the automatic match.
            lens_probe.width = s->width;
            lens_probe.height = s->height;
            s->metadata.lens_correction = spkhost::inspect_lens(lens_probe);
        } else if (s->metadata.lens_correction) {
            s->metadata.lens_correction->applied = false;
        }
        const double rebalance_ms = ms_since(t1);

        char* current = nullptr;
        const spk_status st = spk_get_params(s->handle, &current);
        if (st != SPK_OK) host.engine_fail(st, "get_params");
        Json params = take_json(current);
        remember_preview_long_edge(*s, params);
        Json opened = Json::object();
        opened.set("params", std::move(params));
        Json det = Json::object();
        det.set("input_color_space", str("ProPhoto RGB"));
        det.set("input_cctf_decoding", Json(false));
        det.set("input_color_space_source", str("caller"));
        opened.set("detected_input", std::move(det));

        s->raw_metadata->post_scale_pre_mul = bs.wb_norm;
        s->raw_metadata->headroom_enabled = headroom;
        s->raw_metadata->white_balance_exposure_restore = bs.exposure_restore;
        s->decode = options;
        s->bayer_process_version = process_version;
        ++s->source_revision;
        ++s->subject_source_revision;
        {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            s->subject_source_key.clear();
            s->subject_source_rgb.clear();
            s->subject_source_width = s->subject_source_height = 0;
        }
        s->retouch_subject_prob.clear();
        s->retouch_subject_rev = UINT64_MAX;
        if (!s->retouch_ops.empty()) {
            const auto existing_ops = s->retouch_ops;
            try { sync_session_retouch_ops(host, *s, existing_ops); }
            catch (const std::exception& e) {
                log_line(1, std::string("redecode retouch resync skipped: ") + e.what());
            }
        }

        Decoded d;
        d.frame.width = s->width;
        d.frame.height = s->height;
        d.frame.raw_metadata = s->raw_metadata;
        d.probe.kind = FileKind::Raw;
        d.probe.width = s->width;
        d.probe.height = s->height;
        d.probe.metadata = s->metadata;
        d.decode_ms = 0.0;
        log_line(1, "redecode " + s->id +
                        (lens_plan && lens_plan->info.applied ? " gpu-bayer rebalance+gpu-lens " : " gpu-bayer rebalance ") +
                        std::to_string(rebalance_ms) + " ms");
        return open_reply(*s, d, opened, rebalance_ms, false, !options.half_size);
    }

    host.check_cancelled();
    StagedDecode staged = checked_decode(path, options, host.engine, [&](const Probe*, bool) { host.check_cancelled(); });
    host.check_cancelled();
    char* current = nullptr;
    const spk_status st = spk_get_params(s->handle, &current);
    if (st != SPK_OK) host.engine_fail(st, "get_params");
    Json params = take_json(current);
    Json opened;
    double open_ms = 0;
    spk_session* handle = engine_open_staged(host, staged, params.dump(), opened, open_ms, process_version);
    Decoded& d = staged.decoded;
    spk_session* old = nullptr;
    {
        std::lock_guard<std::mutex> lock(host.sessions_mutex);
        old = s->handle;
        s->handle = handle;
    }
    spk_session_release(old);
    // WP-3E: the replaced engine session holds no optical grids.
    clear_print_exposure_maps(*s);
    const bool same_appearance =
        (!s->bayer_process_version || *s->bayer_process_version == process_version) &&
        s->decoded_file_revision == staged.file_revision &&
        s->decode.raw_mode == options.raw_mode &&
        s->decode.temperature_k == options.temperature_k &&
        s->decode.tint == options.tint &&
        s->decode.lens_correction == options.lens_correction &&
        s->decode.input_color_space_override == options.input_color_space_override &&
        sidecar_decode_key(s->decode) == sidecar_decode_key(options);
    // Upgrading a half-size RAW preview (>= 1024 px long edge) to full
    // resolution feeds the same 1024 px sRGB input into subject segmentation;
    // keep the cached subject matte so opening a RAW with a subject mask does
    // not run BiRefNet / ISNet a second time.
    const bool resolution_only_upgrade =
        same_appearance && s->decode.half_size && !options.half_size &&
        std::max(s->width, s->height) >= 1024;
    s->width = d.frame.width;
    s->height = d.frame.height;
    s->metadata = d.probe.metadata;
    s->raw_metadata = std::move(d.frame.raw_metadata);
    s->decode = options;
    s->output_space = output_space_of(opened.at("params"));
    remember_preview_long_edge(*s, opened.at("params"));
    s->decoded_file_revision = std::move(staged.file_revision);
    s->bayer_process_version.reset();
    if (staged.bayer) {
        s->bayer_process_version = process_version;
        s->bayer_cfa = staged.bayer->cfa;
        s->bayer_inv_span = staged.bayer->inv_span;
        s->bayer_half_size = staged.bayer->half_size;
        s->bayer_as_shot_wb = staged.bayer->as_shot_wb;
    }
    ++s->source_revision;
    if (!resolution_only_upgrade) {
        ++s->subject_source_revision;
        {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            s->subject_source_key.clear();
            s->subject_source_rgb.clear();
            s->subject_source_width = s->subject_source_height = 0;
        }
        s->retouch_subject_prob.clear();
        s->retouch_subject_rev = UINT64_MAX;
    }
    if (!s->retouch_ops.empty()) {
        const auto existing_ops = s->retouch_ops;
        try { sync_session_retouch_ops(host, *s, existing_ops); }
        catch (const std::exception& e) {
            log_line(1, std::string("redecode retouch resync skipped: ") + e.what());
        }
    }
    return open_reply(*s, d, opened, open_ms, false, !options.half_size);
}

Json m_redecode(HostContext& host, const Request& q) {
    auto session = host.find_session(q.params, false);
    Running running(host, session->id, optional_string(q.params, "progress_id"));
    const auto process_version = host.request_process_version(q.params, session->process_version);
    auto reply = redecode_session(host, session, decode_options(q.params.at("decode")), process_version);
    reply.set("process_version", number(int(process_version)));
    return reply;
}

void ensure_bayer_process_version(HostContext& host, const std::shared_ptr<Session>& session,
                                  ProcessVersion process_version) {
    if (session->bayer_process_version && *session->bayer_process_version != process_version) {
        const auto options = session->decode;
        redecode_session(host, session, options, process_version);
    }
}

Json m_close(HostContext& host, const Request& q) {
    std::shared_ptr<Session> s;
    {
        std::lock_guard<std::mutex> lock(host.sessions_mutex);
        const std::string id = q.params.at("session").as_string();
        auto it = host.sessions.find(id);
        if (it == host.sessions.end()) throw HostError{"not_found", "no session '" + id + "'"};
        s = it->second;
        host.sessions.erase(it);
    }
    spk_session_release(s->handle);
    s->handle = nullptr;
    return Json::object();
}

Json m_set_params(HostContext& host, const Request& q) {
    auto s = host.find_session(q.params);
    const Json& delta = q.params.at("delta");
    if (!delta.is_object()) throw HostError{"bad_request", "delta must be an object"};
    char* reply = nullptr;
    const spk_status st = spk_set_params(s->handle, delta.dump().c_str(), &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); host.engine_fail(st, "set_params"); }
    Json out = take_json(reply);
    s->output_space = output_space_of(out.at("params"));
    remember_preview_long_edge(*s, out.at("params"));
    Json r = Json::object();
    r.set("params", out.at("params"));
    if (out.has("invalidated")) r.set("invalidated", out.at("invalidated"));
    if (out.has("coupler_monotone_scale")) r.set("coupler_scale", out.at("coupler_monotone_scale"));
    return r;
}

Json m_get_params(HostContext& host, const Request& q) {
    auto s = host.find_session(q.params, false);
    char* reply = nullptr;
    const spk_status st = spk_get_params(s->handle, &reply);
    if (st != SPK_OK) host.engine_fail(st, "get_params");
    Json r = Json::object();
    r.set("params", take_json(reply));
    return r;
}

void apply_snapshot(HostContext& host, const std::shared_ptr<Session>& s, const Json& p, bool ignore_source_geometry) {
    if (!p.has("params") && (ignore_source_geometry || !p.has("source_geometry"))) return;
    if (p.has("params") && !p.at("params").is_object()) throw HostError{"bad_request", "params must be an object"};
    Json requested = p.has("params") ? p.at("params") : Json::object();
    const bool update_geometry = !ignore_source_geometry && p.has("source_geometry");
    if (update_geometry) {
        const Json& g = p.at("source_geometry");
        if (!g.is_object() || (g.has("crop") && !g.at("crop").is_object()))
            throw HostError{"bad_request", "source_geometry must contain a geometry object"};
        const Json& crop = g.at("crop");
        auto coordinate = [&](const Json& obj, const char* key, double fallback) {
            if (!obj.has(key)) return fallback;
            const auto& v = obj.at(key);
            if (!v.is_number() || !std::isfinite(v.as_double()))
                throw HostError{"bad_request", std::string("invalid source_geometry ") + key};
            return v.as_double();
        };
        requested.set("geometry_crop_x", number(coordinate(crop, "x", 0)));
        requested.set("geometry_crop_y", number(coordinate(crop, "y", 0)));
        requested.set("geometry_crop_w", number(coordinate(crop, "width", 1)));
        requested.set("geometry_crop_h", number(coordinate(crop, "height", 1)));
        requested.set("geometry_rotation_deg", number(coordinate(g, "angle", 0)));
        const double turns = coordinate(g, "quarterTurns", 0);
        if (turns != std::trunc(turns) || turns < -1000 || turns > 1000)
            throw HostError{"bad_request", "invalid source_geometry quarterTurns"};
        requested.set("geometry_quarter_turns", number((int(turns) % 4 + 4) % 4));
        for (const auto& pair : {std::pair{"flipH", "geometry_flip_h"}, std::pair{"flipV", "geometry_flip_v"}}) {
            if (g.has(pair.first) && !g.at(pair.first).is_bool())
                throw HostError{"bad_request", std::string("invalid source_geometry ") + pair.first};
            requested.set(pair.second, Json(g.at(pair.first).as_bool()));
        }
    }
    char* reply = nullptr;
    auto st = spk_get_params(s->handle, &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); host.engine_fail(st, "read frame snapshot"); }
    const Json current = take_json(reply);
    Json delta = Json::object();
    // A frozen full snapshot is common during export. Resending unchanged
    // stock keys would rebuild the film and regenerate stochastic grain.
    // Unknown keys still reach engine validation instead of being discarded.
    for (const auto& kv : requested.fields())
        if (!current.has(kv.first) || current.at(kv.first).dump() != kv.second.dump())
            delta.set(kv.first, kv.second);
    if (!delta.fields().empty()) {
        reply = nullptr;
        st = spk_set_params(s->handle, delta.dump().c_str(), &reply);
        if (st != SPK_OK) { if (reply) spk_string_free(reply); host.engine_fail(st, "apply frame snapshot"); }
        const Json accepted = take_json(reply);
        s->output_space = output_space_of(accepted.at("params"));
        remember_preview_long_edge(*s, accepted.at("params"));
    } else {
        remember_preview_long_edge(*s, current);
    }
    // Future frames may omit source_geometry. Publish it only after acceptance,
    // even when its projected fields already match and no engine call was needed.
    if (update_geometry) s->source_geometry = p.at("source_geometry");
}

} // namespace spkhost::app
