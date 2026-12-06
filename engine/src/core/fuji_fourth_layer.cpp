#include "fuji_fourth_layer.hpp"

#include <cstdlib>

namespace spk {

bool is_known_fuji_fourth_layer(const std::string& mode) {
    return mode == "auto" || mode == "off" || mode == "on";
}

FujiFourthLayerSpec fuji_fourth_layer_for_stock(const std::string& stock,
                                                const std::string& mode,
                                                bool is_bw) {
    FujiFourthLayerSpec off{};
    if (is_bw || mode == "off") return off;
    if (const char* ref = std::getenv("SPK_V2_REFERENCE_OPTICAL");
        ref && std::string(ref) != "0" && !std::string(ref).empty()) {
        return off;
    }

    // Stock-specific 4th cyan-layer specs (`estimated` interlayer inhibitor weights).
    if (stock == "fujifilm_pro_400h") return {1.00, 495.0, 22.0, 0.28, 0.06};
    if (stock == "fujifilm_pro_160s") return {0.90, 495.0, 22.0, 0.24, 0.05};
    if (stock == "fujifilm_pro_800z") return {0.95, 495.0, 23.0, 0.26, 0.06};
    if (stock == "fujifilm_xtra_400") return {1.05, 492.0, 24.0, 0.30, 0.08};
    if (stock == "fujifilm_reala_ace") return {1.00, 495.0, 21.0, 0.26, 0.05};
    if (stock == "fujifilm_c200") return {0.65, 495.0, 24.0, 0.18, 0.04};

    if (mode == "on") {
        // Explicit user override ("on"): apply nominal Superia/Reala 4th-layer model.
        return {0.85, 495.0, 22.0, 0.24, 0.05};
    }
    return off;
}

}  // namespace spk
