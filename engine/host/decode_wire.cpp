#include "decode_wire.hpp"

namespace spkhost::app {
namespace {

// Rename the camelCase keys of one nested decode object to the wire names.
// Every other field is copied through unchanged: an option this host does not
// know must reach `decode_options()` and fail there instead of vanishing.
spk::Json rename_fields(const spk::Json& source, const char* const* camel,
                        const char* const* snake, std::size_t count) {
    spk::Json out = spk::Json::object();
    for (const auto& field : source.fields()) {
        const char* name = field.first.c_str();
        for (std::size_t i = 0; i < count; ++i) {
            if (field.first == camel[i]) {
                name = snake[i];
                break;
            }
        }
        out.set(name, field.second);
    }
    return out;
}

}  // namespace

spk::Json pair_decode_wire(const spk::Json& settings) {
    spk::Json wire = spk::Json::object();
    if (settings.has("rawMode")) wire.set("raw_mode", settings.at("rawMode"));
    if (settings.has("lensCorrection")) wire.set("lens_correction", settings.at("lensCorrection"));
    if (settings.has("lensOpcodes")) wire.set("lens_opcodes", settings.at("lensOpcodes"));
    if (settings.has("colorCalibration")) wire.set("color_calibration", settings.at("colorCalibration"));
    if (settings.has("lensEffects") && settings.at("lensEffects").is_object()) {
        static const char* const camel[] = {"distortion", "tca", "vignetting"};
        static const char* const snake[] = {"distortion", "tca", "vignetting"};
        wire.set("lens_effects", rename_fields(settings.at("lensEffects"), camel, snake, 3));
    }
    if (settings.has("lensSelection") && settings.at("lensSelection").is_object()) {
        static const char* const camel[] = {"camera", "lens", "focalMm", "aperture"};
        static const char* const snake[] = {"camera", "lens", "focal_mm", "aperture"};
        wire.set("lens_selection", rename_fields(settings.at("lensSelection"), camel, snake, 4));
    }
    if (settings.has("cameraProfile") && settings.at("cameraProfile").is_object()) {
        static const char* const camel[] = {"source", "path"};
        static const char* const snake[] = {"source", "path"};
        wire.set("camera_profile", rename_fields(settings.at("cameraProfile"), camel, snake, 2));
    }
    if (settings.has("inputColorSpaceOverride") && settings.at("inputColorSpaceOverride").is_string()) {
        wire.set("input_color_space_override", settings.at("inputColorSpaceOverride"));
    }
    const std::string mode = optional_string(settings, "whiteBalance", "As Shot");
    spk::Json wb = spk::Json::object();
    wb.set("mode", spk::Json(std::string(mode == "As Shot" ? "as_shot" : "custom")));
    if (mode != "As Shot") {
        wb.set("temperature_k", settings.at("temperature"));
        wb.set("tint", settings.at("tint"));
    }
    wire.set("white_balance", std::move(wb));
    return wire;
}

}  // namespace spkhost::app
