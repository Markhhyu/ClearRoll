// silver_spectra.hpp -- Phase 3 B&W silver halide print image tone absorption spectra.
//
// Models physical wavelength-dependent spectral absorption of developed metallic
// silver filament morphologies and toning complexes across the 380..780 nm (5 nm)
// CIE grid without altering any measured JSON stock profile:
//   - "neutral":           Reference neutral bromide/RC silver spectrum (no-op).
//   - "warm_chlorobromide": Fine silver/chlorobromide filamentary Rayleigh/Mie
//                          short-wavelength blue-absorbing tail (warm brown-black).
//   - "cool_chloride":     Cl-/benzotriazole coarse silver chloride filament shift
//                          toward long-wavelength absorption (cool blue-black).
//   - "selenium_split":    Silver selenide (Ag2Se) archival toning shift lifting
//                          520-590 nm extinction for eggplant-black / cool shadows.
//
// References (spectral shape curves are marked `estimated` against descriptive theory):
//   - Mees & James, "The Theory of the Photographic Process", 3rd/4th ed.
//   - Hunt, "The Reproduction of Colour", Ch. 16 (Monochrome silver tones).
//   - Ilford / Kodak silver halide paper toning & image-tone technical bulletins.
#pragma once
#include <string>

#include "numeric.hpp"

namespace spk {

bool is_known_bw_silver_tone(const std::string& tone);

// Applies luminance-normalised spectral absorption weighting + subtle paper base tint
// in place on `(81, 3)` `channel_density` and `(81)` `base_density`.
// When `tone == "neutral"` or `tone.empty()`, returns immediately without modifying inputs.
void apply_bw_silver_tone(const std::string& tone, const Vec& illuminant, const Vec& cmfs,
                          Vec& channel_density, Vec& base_density);

}  // namespace spk
