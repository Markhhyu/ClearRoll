// fuji_fourth_layer.hpp -- Phase 3 Fujifilm 4th cyan-sensitive (~495 nm) layer modeling.
//
// Models Fujifilm's Superia Reala / Pro 400H / X-TRA 400 "4th Color Layer" architecture
// (US Patent 5,508,153; Fujifilm AF3-035E Pro 400H & AF3-147E X-TRA 400 datasheets).
// A ~495 nm cyan-sensitive silver halide emulsion releases an interlayer inhibitor into the
// red-sensitive (cyan dye) and green-sensitive (magenta dye) layers proportional to excess
// 480-520 nm exposure relative to neutral grey, cleaning up fluorescent / mercury-vapor green
// casts and improving cyan/teal & skin separation without shifting neutral grey balance.
//
// Note (`AGENTS.md` §1.1): Interlayer inhibitor strength weights (`k_red`, `k_green`, `sigma_nm`)
// are marked `estimated` from published spectral dye sensitivity & patent architecture.
#pragma once
#include <string>

namespace spk {

struct FujiFourthLayerSpec {
    double strength = 0.0;   // 0 = disabled
    double peak_nm = 495.0;  // Peak sensitivity wavelength in nm (~490-500 nm cyan band)
    double sigma_nm = 22.0;  // Gaussian half-width in nm (`estimated`)
    double k_red = 0.28;     // Interlayer inhibition weight into red-sensitive layer (`estimated`)
    double k_green = 0.06;   // Interlayer inhibition weight into green-sensitive layer (`estimated`)
};

bool is_known_fuji_fourth_layer(const std::string& mode);

// Returns the active specification for `(stock, mode)` where `mode` is "auto", "off", or "on".
// Respects `SPK_V2_REFERENCE_OPTICAL=1` by returning `strength = 0.0` so reference parity holds.
FujiFourthLayerSpec fuji_fourth_layer_for_stock(const std::string& stock,
                                                const std::string& mode,
                                                bool is_bw);

}  // namespace spk
