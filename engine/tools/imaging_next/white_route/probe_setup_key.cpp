// CR396-STAGE2 #404 WHITE-CACHE reachability: exercise the fixed mainline
// setup_cache.cpp key function on two loaded profiles.  It does NOT build a
// table, measure density or render pixels; it only compares key strings.
// The three stubbed symbols are unrelated methods of the same translation
// unit (CAM16 table, LUT build, minilab catalog); tc_lut_key itself is the
// verbatim mainline implementation included below.
#include "setup_cache.cpp"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace spk {

// Unused by tc_lut_key(); present only so the translation unit links.
bool cam16_setup_for(const Colour&, const std::string&, Cam16Setup&, std::string& error) {
    error = "stub: cam16 setup not used by key probe";
    return false;
}

bool build_tc_lut(const Colour&, const Blob&, const Profile&,
                  const SettingsParams&, const GamutCompressSpec&, const Vec&,
                  Vec&, size_t&, std::string& error, const std::string&) {
    error = "stub: table build not used by key probe";
    return false;
}

bool MinilabCatalog::init(const std::string&, std::string& error) {
    error = "stub: minilab catalog not used by key probe";
    return false;
}

std::string key_for(const Profile& film, const SettingsParams& settings,
                    const GamutCompressSpec& compress, const Vec& sensitivity) {
    return tc_lut_key(film, settings, compress, sensitivity, "auto");
}

}  // namespace spk

static std::string esc(const std::string& value) {
    std::string out;
    for (char c : value) {
        if (c == '"' || c == '\\') out += '\\';
        out += c;
    }
    return out;
}

static bool same_vec_bits(const spk::Vec& left, const spk::Vec& right) {
    return left.size() == right.size() &&
           (left.empty() || std::memcmp(left.data(), right.data(), left.size() * sizeof(double)) == 0);
}

static spk::Vec default_sensitivity(const spk::Profile& film) {
    spk::Vec out(film.data.log_sensitivity.size(), 0.0);
    for (size_t i = 0; i < out.size(); ++i) {
        const double v = std::pow(10.0, film.data.log_sensitivity[i]);
        out[i] = std::isnan(v) ? 0.0 : v;
    }
    return out;
}

int main(int argc, char** argv) {
    if (argc < 5) {
        std::printf("{\"ok\":false,\"error\":\"usage: resources rootA rootB stock\"}\n");
        return 2;
    }
    const std::string resources = argv[1];
    const std::string rootA = argv[2];
    const std::string rootB = argv[3];
    const std::string stock = argv[4];
    spk::Profile a, b;
    std::string error;
    std::vector<std::string> rootsA{rootA}, rootsB{rootB};
    if (!spk::load_profile(resources, stock, a, error, &rootsA)) {
        std::printf("{\"ok\":false,\"error\":\"A: %s\"}\n", esc(error).c_str());
        return 0;
    }
    if (!spk::load_profile(resources, stock, b, error, &rootsB)) {
        std::printf("{\"ok\":false,\"error\":\"B: %s\"}\n", esc(error).c_str());
        return 0;
    }
    spk::SettingsParams settings;
    const spk::GamutCompressSpec compress = spk::GamutCompressSpec::input_default();
    const spk::Vec sensitivity = default_sensitivity(a);
    const spk::Vec sensitivityB = default_sensitivity(b);
    const bool same_data = same_vec_bits(a.data.wavelengths, b.data.wavelengths) &&
                           same_vec_bits(a.data.log_sensitivity, b.data.log_sensitivity) &&
                           same_vec_bits(a.data.channel_density, b.data.channel_density) &&
                           same_vec_bits(a.data.base_density, b.data.base_density) &&
                           same_vec_bits(a.data.midscale_neutral_density, b.data.midscale_neutral_density) &&
                           same_vec_bits(a.data.log_exposure, b.data.log_exposure) &&
                           same_vec_bits(a.data.density_curves, b.data.density_curves) &&
                           same_vec_bits(a.data.density_curves_layers, b.data.density_curves_layers) &&
                           same_vec_bits(a.data.adaptation_window_params, b.data.adaptation_window_params) &&
                           same_vec_bits(a.data.adaptation_surface_params, b.data.adaptation_surface_params);
    const std::string keyA = spk::key_for(a, settings, compress, sensitivity);
    const std::string keyB = spk::key_for(b, settings, compress, sensitivityB);

    spk::Profile aRef = a;
    aRef.info.reference_illuminant = "D65";
    const std::string keyARef = spk::key_for(aRef, settings, compress, sensitivity);

    spk::SettingsParams windowOff = settings;
    windowOff.apply_hanatos2025_adaptation_window = false;
    const std::string keyWindowOff = spk::key_for(a, windowOff, compress, sensitivity);

    spk::SettingsParams surfaceOn = settings;
    surfaceOn.apply_hanatos2025_adaptation_surface = true;
    const std::string keySurfaceOn = spk::key_for(a, surfaceOn, compress, sensitivity);

    spk::SettingsParams blurred = settings;
    blurred.spectral_gaussian_blur = 0.5;
    const std::string keyBlurred = spk::key_for(a, blurred, compress, sensitivity);

    spk::GamutCompressSpec compressOff = compress;
    compressOff.active = false;
    const std::string keyCompressOff = spk::key_for(a, settings, compressOff, sensitivity);

    spk::Vec perturbed = sensitivity;
    if (!perturbed.empty()) perturbed[0] += 0.001;
    const std::string keyPerturbed = spk::key_for(a, settings, compress, perturbed);

    spk::Profile windowParams = a;
    const bool has_window_params = !windowParams.data.adaptation_window_params.empty();
    if (has_window_params) windowParams.data.adaptation_window_params[0] += 1.0;
    const std::string keyWindowParams =
        spk::key_for(windowParams, settings, compress, sensitivity);

    spk::Profile surfaceParams = a;
    surfaceParams.data.adaptation_surface_params = {1.0, 2.0, 3.0};
    const std::string keySurfaceParams =
        spk::key_for(surfaceParams, settings, compress, sensitivity);

    spk::Profile renamed = a;
    renamed.info.stock = "custom_other";
    const std::string keyRenamed = spk::key_for(renamed, settings, compress, sensitivity);

    const bool only_ref_differs =
        a.info.stock == b.info.stock && a.info.reference_illuminant != b.info.reference_illuminant &&
        same_data && sensitivity == sensitivityB;

    std::printf(
        "{\"ok\":true,"
        "\"stock\":\"%s\",\"reference_A\":\"%s\",\"reference_B\":\"%s\","
        "\"same_data\":%s,\"same_sensitivity\":%s,\"only_reference_differs\":%s,"
        "\"has_window_params\":%s,"
        "\"key_A\":\"%s\",\"key_B\":\"%s\",\"key_A_reference_changed\":\"%s\","
        "\"key_window_off\":\"%s\",\"key_surface_on\":\"%s\",\"key_blurred\":\"%s\","
        "\"key_compress_off\":\"%s\",\"key_sensitivity_perturbed\":\"%s\","
        "\"key_window_params_changed\":\"%s\",\"key_surface_params_changed\":\"%s\","
        "\"key_stock_renamed\":\"%s\","
        "\"same_key_when_only_reference_differs\":%s,"
        "\"same_key_when_reference_changed_in_memory\":%s,"
        "\"key_differs_window_flag\":%s,"
        "\"key_differs_surface_flag\":%s,"
        "\"key_differs_blur\":%s,"
        "\"key_differs_compress\":%s,"
        "\"key_differs_sensitivity\":%s,"
        "\"key_differs_window_params\":%s,"
        "\"key_differs_surface_params\":%s,"
        "\"key_differs_stock\":%s}\n",
        esc(a.info.stock).c_str(),
        esc(a.info.reference_illuminant).c_str(),
        esc(b.info.reference_illuminant).c_str(),
        same_data ? "true" : "false",
        (sensitivity == sensitivityB) ? "true" : "false",
        only_ref_differs ? "true" : "false",
        has_window_params ? "true" : "false",
        esc(keyA).c_str(), esc(keyB).c_str(), esc(keyARef).c_str(),
        esc(keyWindowOff).c_str(), esc(keySurfaceOn).c_str(), esc(keyBlurred).c_str(),
        esc(keyCompressOff).c_str(), esc(keyPerturbed).c_str(),
        esc(keyWindowParams).c_str(), esc(keySurfaceParams).c_str(), esc(keyRenamed).c_str(),
        (keyA == keyB) ? "true" : "false",
        (keyA == keyARef) ? "true" : "false",
        (keyA != keyWindowOff) ? "true" : "false",
        (keyA != keySurfaceOn) ? "true" : "false",
        (keyA != keyBlurred) ? "true" : "false",
        (keyA != keyCompressOff) ? "true" : "false",
        (keyA != keyPerturbed) ? "true" : "false",
        (!has_window_params || keyA != keyWindowParams) ? "true" : "false",
        (keyA != keySurfaceParams) ? "true" : "false",
        (keyA != keyRenamed) ? "true" : "false");
    return 0;
}
