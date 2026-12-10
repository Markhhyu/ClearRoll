#include "params.hpp"

#include "camera_filters.hpp"
#include "camera_ssf.hpp"
#include "fuji_fourth_layer.hpp"
#include "halation_psf.hpp"
#include "silver_spectra.hpp"
#include "spectral.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <unordered_map>

namespace spk {

namespace {

constexpr FieldType F = FieldType::Float;
constexpr FieldType B = FieldType::Bool;
constexpr FieldType S = FieldType::Str;
constexpr FieldType I = FieldType::Int;
constexpr Layer SHOOT = Layer::Shoot;
constexpr Layer PRINT = Layer::Print;

constexpr Layer schema_layer(std::string_view name) { return name == "print" ? PRINT : SHOOT; }

// service/schema.py::LIVE_MUTABLE -- deliberately short. API-SPEC §1 verified
// these three specifically; everything else gets a rebuild, which measured
// 18.8 ms against a 190 ms reprint, so the conservative default is nearly free.
bool is_live(const char* name) {
    // RFC-020 §4's three execution fields, and they belong here for the same
    // reason the others do: a change that cannot move a pixel must not cost a
    // pipeline rebuild. This is also what `parity_render`'s strip axis leans
    // on -- it flips `strip_rows` between renders in one session, so a field
    // that quietly needed a rebuild would show up as that loop slowing down
    // rather than as a failure.
    if (std::strcmp(name, "striped") == 0 || std::strcmp(name, "strip_rows") == 0 ||
        std::strcmp(name, "strip_budget_bytes") == 0) return true;
    return std::strcmp(name, "print_exposure") == 0 || std::strcmp(name, "m_filter_shift") == 0 ||
           std::strcmp(name, "y_filter_shift") == 0 || std::strcmp(name, "preflash_exposure") == 0 ||
           std::strcmp(name, "filter_shift_scale") == 0;
}

const SchemaField kFields[] = {
    {param_schema::filmStockWire, param_schema::filmStockPath, S, schema_layer(param_schema::filmStockLayer), false, 0, 0, false},
    {param_schema::printStockWire, param_schema::printStockPath, S, schema_layer(param_schema::printStockLayer), false, 0, 0, false},
    {"exposure_compensation_ev", "camera.exposure_compensation_ev",       F, SHOOT, true, -8.0, 8.0, false},
    {"exposure_time_s",          "camera.exposure_time_s",                F, SHOOT, true, 0.0, 3600.0, false},
    {"auto_exposure",            "camera.auto_exposure",                  B, SHOOT, false, 0, 0, false},
    // RFC-015 §3. Immediately after `auto_exposure`, which is where the Python
    // schema declares it too — `parity_schema.py` compares the two tables in
    // order, not as sets.
    {"auto_exposure_method",     "camera.auto_exposure_method",           S, SHOOT, false, 0, 0, false},
    {"exposure_baseline_ev",     "camera.exposure_baseline_ev",           F, SHOOT, true, -64.0, 64.0, false},
    {"film_format_mm",           "camera.film_format_mm",                 F, SHOOT, true, 4.0, 200.0, false},
    {param_schema::lensBlurUmWire, param_schema::lensBlurUmPath, F, schema_layer(param_schema::lensBlurUmLayer), true, param_schema::lensBlurUmRange[0], param_schema::lensBlurUmRange[1], false},
    {"halation_active",          "film_render.halation.active",           B, SHOOT, false, 0, 0, false},
    {"halation_amount",          "film_render.halation.halation_amount",  F, SHOOT, true, 0.0, 4.0, false},
    {"halation_boost_ev",        "film_render.halation.boost_ev",         F, SHOOT, true, 0.0, 8.0, false},
    // The audit's H-2: with renormalize on (the reference default), the halo
    // is `(raw + a*halo)/(1+a)` and the source's highlights are darkened --
    // measured 23 % on CineStill's red at the default strength, against about
    // 6 % on a real RAW. Exposed so the product can turn the darkening off
    // while the engine keeps the reference default (parity unchanged).
    {"halation_renormalize",     "film_render.halation.halation_renormalize", B, SHOOT, false, 0, 0, false},
    {"grain_active",             "film_render.grain.active",              B, SHOOT, false, 0, 0, false},
    {"grain_sublayers_active",   "film_render.grain.sublayers_active",    B, SHOOT, false, 0, 0, false},
    {"dir_couplers_active",      "film_render.dir_couplers.active",       B, SHOOT, false, 0, 0, false},
{"dir_couplers_amount",      "film_render.dir_couplers.amount",       F, SHOOT, true, 0.0, kMaxDirCouplersAmount, false},
    {param_schema::densityCurveGammaWire, param_schema::densityCurveGammaPath, F, schema_layer(param_schema::densityCurveGammaLayer), true, param_schema::densityCurveGammaRange[0], param_schema::densityCurveGammaRange[1], false},
    {"input_color_space",        "io.input_color_space",                  S, SHOOT, false, 0, 0, false},
    {"input_cctf_decoding",      "io.input_cctf_decoding",                B, SHOOT, false, 0, 0, false},
    {"geometry_crop_x",          "io.geometry.crop_x",                    F, SHOOT, true, 0.0, 1.0, false},
    {"geometry_crop_y",          "io.geometry.crop_y",                    F, SHOOT, true, 0.0, 1.0, false},
    {"geometry_crop_w",          "io.geometry.crop_w",                    F, SHOOT, true, 1e-4, 1.0, false},
    {"geometry_crop_h",          "io.geometry.crop_h",                    F, SHOOT, true, 1e-4, 1.0, false},
    {"geometry_rotation_deg",    "io.geometry.rotation_deg",              F, SHOOT, true, -45.0, 45.0, false},
    {"geometry_quarter_turns",   "io.geometry.quarter_turns",             I, SHOOT, true, 0, 3, false},
    {"geometry_flip_h",          "io.geometry.flip_h",                    B, SHOOT, false, 0, 0, false},
    {"geometry_flip_v",          "io.geometry.flip_v",                    B, SHOOT, false, 0, 0, false},
    {"print_exposure",           "enlarger.print_exposure",               F, PRINT, true, 0.05, 20.0, true},
    {"m_filter_shift",           "enlarger.m_filter_shift",               F, PRINT, true, -1.0, 1.0, true},
    {"y_filter_shift",           "enlarger.y_filter_shift",               F, PRINT, true, -1.0, 1.0, true},
    {"c_filter_neutral",         "enlarger.c_filter_neutral",             F, PRINT, true, 0.0, 200.0, false},
    {"m_filter_neutral",         "enlarger.m_filter_neutral",             F, PRINT, true, 0.0, 200.0, false},
    {"y_filter_neutral",         "enlarger.y_filter_neutral",             F, PRINT, true, 0.0, 200.0, false},
    {"preflash_exposure",        "enlarger.preflash_exposure",            F, PRINT, true, 0.0, 1.0, true},
    {"enlarger_illuminant",      "enlarger.illuminant",                   S, PRINT, false, 0, 0, false},
    {"glare_active",             "print_render.glare.active",             B, PRINT, false, 0, 0, false},
    {"scanner_white_correction", "scanner.white_correction",              B, PRINT, false, 0, 0, false},
    {"scanner_black_correction", "scanner.black_correction",              B, PRINT, false, 0, 0, false},
    {param_schema::scannerLensBlurWire, param_schema::scannerLensBlurPath, F, schema_layer(param_schema::scannerLensBlurLayer), true, param_schema::scannerLensBlurRange[0], param_schema::scannerLensBlurRange[1], false},
    // The scan's unsharp mask, made visible (the audit's M-3). The engine keeps
    // the reference's defaults (0.7 px, 0.7), so parity is unchanged; the
    // product sends 0 by default (no hidden digital sharpening) and the UI
    // raises it. Native extension: the reference has no such fields.
    {"scanner_unsharp_sigma",    "scanner.unsharp_mask.sigma",             F, PRINT, true, 0.0, 5.0, false},
    {"scanner_unsharp_amount",   "scanner.unsharp_mask.amount",            F, PRINT, true, 0.0, 2.0, false},
    {"output_color_space",       "io.output_color_space",                 S, PRINT, false, 0, 0, false},
    {"output_cctf_encoding",     "io.output_cctf_encoding",               B, PRINT, false, 0, 0, false},
    {"scan_film",                "io.scan_film",                          B, PRINT, false, 0, 0, false},
    {"extended_dynamic_range",   "print_render.edr_enabled",              B, PRINT, false, 0, 0, false},
    // RFC-020 §4's striped execution -- three fields, and the split is the
    // point: `striped` is the switch, `strip_rows` the height (0 = the engine's
    // policy decides, §7), and the budget is accepted and varied by nothing
    // yet. They sit here, between `extended_dynamic_range` and
    // `preview_long_edge`, because that is where `parity_schema.py` inserts
    // every entry of its NATIVE_ONLY table -- the oracle's own last field is
    // `preview_long_edge`, and the native extensions go immediately before it
    // in that table's order. Appending them after it is a FAIL there, and it
    // is a FAIL that reads as a rename or a moved path.
    // `SchemaField` is positional: has_range, lo, hi, live. All three are
    // `live` -- switching modes cannot move a pixel, so requiring a rebuild
    // would be the schema lying -- and `striped` is the one row whose range is
    // absent rather than zero-width.
    {"striped",                  "settings.striped",                     B, PRINT, false, 0, 0, true},
    {"strip_rows",               "settings.strip_rows",                  I, PRINT, true, 0.0, 16384.0, true},
    {"strip_budget_bytes",       "settings.strip_budget_bytes",          I, PRINT, true, 0.0, 8e9, true},
    // RFC-024's virtual contrast mask. Native-only like the strip fields, so
    // they sit in the same place for the same reason -- before
    // `preview_long_edge`, in `parity_schema.py`'s NATIVE_ONLY order. PRINT
    // layer: a mask edit reprints the cached negative and never re-develops it
    // (RFC-024 §8). Not live, because the analysis is prepared per run and a
    // rebuild is the cheap, honest default.
    {"contrast_mask_active",     "print_render.contrast_mask.active",     B, PRINT, false, 0, 0, false},
    {"contrast_mask_highlights", "print_render.contrast_mask.highlights", F, PRINT, true, 0.0, 3.0, false},
    {"contrast_mask_shadows",    "print_render.contrast_mask.shadows",    F, PRINT, true, 0.0, 3.0, false},
    {"contrast_mask_core",       "print_render.contrast_mask.core",       F, PRINT, true, 0.0, 3.0, false},
    // Scale 0.002-0.12, the user's decision of 2026-09-24: below ~4/preview
    // long edge the live tier caps the analysis grid and the canvas stops
    // matching the export, and 0.25 cost 161 ms per live edit (host Gaussian).
    {"contrast_mask_scale",      "print_render.contrast_mask.scale",      F, PRINT, true, 0.002, 0.12, false},
    {"contrast_mask_scheme",     "print_render.contrast_mask.scheme",     S, PRINT, false, 0, 0, false},
    // RFC-023's Scene Latitude Mapping, native-only and in the same place for
    // the same reason. SHOOT layer: the gain sits before the film, so an edit
    // re-develops the negative. The knees and rooms are the *resolved* curve
    // (RFC-023 §8.3) -- `spk_scene_latitude` solves them from the UI's
    // pull-backs -- and a room of 0 turns that side off exactly.
    {"scene_latitude_active",         "camera.scene_latitude.active",         B, SHOOT, false, 0, 0, false},
    {"scene_latitude_norm",           "camera.scene_latitude.norm",           S, SHOOT, false, 0, 0, false},
    // macOS 2.x (ported), API-SPEC §17: the Decode curve's table, 5n numbers in
    // 0..1 (rgb, luma, r, g, b), "" = off. SHOOT: it shapes what the film sees.
    {"scene_curve",              "camera.scene_curve",                    S, SHOOT, false, 0, 0, false},
    {"scene_latitude_highlight_knee", "camera.scene_latitude.highlight_knee", F, SHOOT, true, -24.0, 24.0, false},
    {"scene_latitude_highlight_room", "camera.scene_latitude.highlight_room", F, SHOOT, true, 0.0, 24.0, false},
    {"scene_latitude_shadow_knee",    "camera.scene_latitude.shadow_knee",    F, SHOOT, true, -24.0, 24.0, false},
    {"scene_latitude_shadow_room",    "camera.scene_latitude.shadow_room",    F, SHOOT, true, 0.0, 24.0, false},
    {"scene_latitude_rolloff",        "camera.scene_latitude.rolloff",        F, SHOOT, true, 1.0, 4.0, false},
    {"scene_latitude_max_lift",       "camera.scene_latitude.max_lift",       F, SHOOT, true, 0.25, 12.0, false},
    // RFC-025's decoupled effect strengths, native-only and placed like the
    // rest. `halation_amount` and `dir_couplers_amount` were on the wire
    // already; these are the three the switches could not reach. Scatter is
    // `HalationParams::scatter_amount`, which `halation_active` used to be the
    // only way to turn off -- and it is a mix weight, so above 1 it sharpens.
    {"halation_scatter_amount",  "film_render.halation.scatter_amount",   F, SHOOT, true, 0.0, 1.0, false},
    {"grain_amount",             "film_render.grain.amount",              F, SHOOT, true, 0.0, 2.0, false},
    // macOS 2.x (ported), the audit's G-4: 0 = a fresh grain per render, a
    // positive value holds one realisation across renders.
    {"grain_seed",               "settings.film_seed",                    I, SHOOT, true, 0.0, 2147483647.0, false},
    // RFC-034: the range is the *veil's* range, not halation's. The paper's own
    // glare is 0.03 percent of the illuminant before the field's own /100 --
    // the reference's calibration sweep never asks for more than 0.4 percent --
    // so a ceiling of 4 is a whisper and a slider that ends there cannot be
    // seen at all. 30 is 0.9 percent: a veil that lifts the frame by about 4
    // counts out of 255 and moves a third of its pixels by more than 4.
    {"glare_amount",             "print_render.glare.amount",             F, PRINT, true, 0.0, 30.0, false},
    // RFC-028's Digital Intermediate, native-only and placed like the rest.
    // PRINT layer: it replaces the paper and reads the cached negative.
    {"digital_intermediate",     "io.digital_intermediate",               B, PRINT, false, 0, 0, false},
    {"digital_intermediate_blue_compensation", "io.digital_intermediate_blue_compensation",
                                                                          B, PRINT, false, 0, 0, false},
    // RFC-032/031: overscan and the date back. Native-only, placed
    // before `preview_long_edge` like every native field. SHOOT layer: both
    // are exposure on the negative, so an edit re-develops it.
    {"overscan_active",          "film_render.overscan.active",           B, SHOOT, false, 0, 0, false},
    {"overscan_format",          "film_render.overscan.format",           S, SHOOT, false, 0, 0, false},
    {"overscan_mode",            "film_render.overscan.mode",             S, SHOOT, false, 0, 0, false},
    {"overscan_camera_seed",     "film_render.overscan.camera_seed",      I, SHOOT, true, 0.0, 2147483647.0, false},
    {"overscan_frame_seed",      "film_render.overscan.frame_seed",       I, SHOOT, true, 0.0, 2147483647.0, false},
    {"overscan_fog",             "film_render.overscan.fog",              F, SHOOT, true, 0.0, 4.0, false},
    {"overscan_falloff",         "film_render.overscan.falloff",          F, SHOOT, true, 0.0, 1.5, false},
    {"overscan_leaks",           "film_render.overscan.leaks",            F, SHOOT, true, 0.0, 4.0, false},
    {"overscan_edge_text",       "film_render.overscan.edge_text",        S, SHOOT, false, 0, 0, false},
    {"overscan_f_number",        "film_render.overscan.f_number",         F, SHOOT, true, 0.0, 64.0, false},
    {"overscan_gate",            "film_render.overscan.gate",             S, SHOOT, false, 0, 0, false},
    {"overscan_holes",           "film_render.overscan.holes",            S, SHOOT, false, 0, 0, false},
    {"date_imprint_active",      "film_render.date_imprint.active",       B, SHOOT, false, 0, 0, false},
    {"date_imprint_text",        "film_render.date_imprint.text",         S, SHOOT, false, 0, 0, false},
    {"date_imprint_placement",   "film_render.date_imprint.placement",    S, SHOOT, false, 0, 0, false},
    {"date_imprint_ev",          "film_render.date_imprint.exposure_ev",  F, SHOOT, true, -2.0, 8.0, false},
    {"date_imprint_style",       "film_render.date_imprint.style",        S, SHOOT, false, 0, 0, false},
    {"date_imprint_size",        "film_render.date_imprint.size",         F, SHOOT, true, 0.4, 3.0, false},
    {"date_imprint_corner",      "film_render.date_imprint.corner",       S, SHOOT, false, 0, 0, false},
    {"date_imprint_inset_x",     "film_render.date_imprint.inset_x",      F, SHOOT, true, 0.0, 30.0, false},
    {"date_imprint_inset_y",     "film_render.date_imprint.inset_y",      F, SHOOT, true, 0.0, 30.0, false},
    // The film with its anti-halation layer taken off (a cine negative with
    // the remjet removed is the case that has a name). Native-only, placed like
    // the rest. It overrides the profile's `antihalation` tag with `no`, the
    // preset no stock in the catalogue carries; false is the film's own layer,
    // exactly. SHOOT: the halo is exposure on the negative.
    {"antihalation_removed",     "film_render.halation.antihalation_removed", B, SHOOT, false, 0, 0, false},
    // The frame number the edge print carries; 0 = the frame seed's draw.
    // Native-only, SHOOT, after `antihalation_removed` (parity_schema reads
    // the two tables in order).
    {"overscan_frame_number",    "film_render.overscan.frame_number",     I, SHOOT, true, 0.0, 99.0, false},
    // What a strip scan shows past the film's long edges. Native-only, SHOOT,
    // after `overscan_frame_number`.
    {"overscan_carrier",         "film_render.overscan.carrier",          S, SHOOT, false, 0, 0, false},
    // A half-frame pair on one strip, and its second frame's date. Native-only,
    // SHOOT, after `overscan_carrier`.
    {"overscan_pair",            "film_render.overscan.pair",             B, SHOOT, false, 0, 0, false},
    {"date_imprint_text_b",      "film_render.date_imprint.text_b",       S, SHOOT, false, 0, 0, false},
    // The shooting data printed beside the frame as well as the date (1.3.1).
    // Native-only, SHOOT, after `date_imprint_text_b`.
    {"date_imprint_data_text",   "film_render.date_imprint.data_text",    S, SHOOT, false, 0, 0, false},
    // A pair's second frame's Scene Placement (RFC-023 on a pair). Native-only,
    // SHOOT, after `date_imprint_text_b`.
    {"scene_latitude_split",            "camera.scene_latitude.split",            F, SHOOT, true, 0.0, 1.0, false},
    {"scene_latitude_b_active",         "camera.scene_latitude.b_active",         B, SHOOT, false, 0, 0, false},
    {"scene_latitude_b_highlight_knee", "camera.scene_latitude.b_highlight_knee", F, SHOOT, true, -24.0, 24.0, false},
    {"scene_latitude_b_highlight_room", "camera.scene_latitude.b_highlight_room", F, SHOOT, true, 0.0, 24.0, false},
    {"scene_latitude_b_shadow_knee",    "camera.scene_latitude.b_shadow_knee",    F, SHOOT, true, -24.0, 24.0, false},
    {"scene_latitude_b_shadow_room",    "camera.scene_latitude.b_shadow_room",    F, SHOOT, true, 0.0, 24.0, false},
    // The CC a unit of `y_filter_shift` / `m_filter_shift` is. Native-only:
    // the two shifts are the oracle's fields and keep its -1..1, which on a
    // pack of ~55/65 CC is a twentieth of a stop end to end. Default 1, so a
    // request that does not name it renders exactly as the reference does.
    // Live, as the shifts are: it changes the print's light and nothing else.
    {"filter_shift_scale",     "enlarger.filter_shift_scale",          F, PRINT, true, 1.0, 60.0, true},
    // The lens's colour filter (B&W research, 2026-10-07). Native only. SHOOT:
    // it changes the light the negative is made of.
    {"camera_filter",            "camera.filter",                         S, SHOOT, false, 0, 0, false},
    // API-SPEC §21.5, macOS 2.x (ported): the diffusion filter (柔光镜) in front
    // of the lens. Four families (glimmerglass, black_pro_mist, pro_mist,
    // cinebloom), strength 0..2 in commercial filter stops, and the energy-
    // conserving per-channel "halo warmth" the oracle redistributes the halo's
    // sub-components with. SHOOT: it changes the light the film is made of.
    {"diffusion_filter_active",          "camera.diffusion_filter.active",          B, SHOOT, false, 0, 0, false},
    {"diffusion_filter_family",          "camera.diffusion_filter.filter_family",   S, SHOOT, false, 0, 0, false},
    {"diffusion_filter_strength",        "camera.diffusion_filter.strength",        F, SHOOT, true, 0.0, 2.0, false},
    {"diffusion_filter_spatial_scale",   "camera.diffusion_filter.spatial_scale",   F, SHOOT, true, 0.25, 4.0, false},
    {"diffusion_filter_halo_warmth",     "camera.diffusion_filter.halo_warmth",     F, SHOOT, true, -1.5, 1.5, false},
    {"diffusion_filter_core_intensity",  "camera.diffusion_filter.core_intensity",  F, SHOOT, true, 0.0, 4.0, false},
    {"diffusion_filter_core_size",       "camera.diffusion_filter.core_size",       F, SHOOT, true, 0.25, 4.0, false},
    {"diffusion_filter_halo_intensity",  "camera.diffusion_filter.halo_intensity",  F, SHOOT, true, 0.0, 4.0, false},
    {"diffusion_filter_halo_size",       "camera.diffusion_filter.halo_size",       F, SHOOT, true, 0.25, 4.0, false},
    {"diffusion_filter_bloom_intensity", "camera.diffusion_filter.bloom_intensity", F, SHOOT, true, 0.0, 4.0, false},
    {"diffusion_filter_bloom_size",      "camera.diffusion_filter.bloom_size",      F, SHOOT, true, 0.25, 4.0, false},
    // API-SPEC §21.6, macOS 2.x (ported): the taking lens's aberrations.
    {"lens_aberrations_active",  "camera.lens_aberrations.active",              B, SHOOT, false, 0, 0, false},
    {"lens_field_curvature_um",  "camera.lens_aberrations.field_curvature_um",  F, SHOOT, true, 0.0, 120.0, false},
    {"lens_astigmatism_um",      "camera.lens_aberrations.astigmatism_um",      F, SHOOT, true, -120.0, 120.0, false},
    {"lens_field_exponent",      "camera.lens_aberrations.field_exponent",      F, SHOOT, true, 1.0, 4.0, false},
    {"lens_sharp_radius",        "camera.lens_aberrations.sharp_radius",        F, SHOOT, true, 0.0, 0.8, false},
    {"lens_coma_um",             "camera.lens_aberrations.coma_um",             F, SHOOT, true, -150.0, 150.0, false},
    {"lens_spherical_amount",    "camera.lens_aberrations.spherical_amount",    F, SHOOT, true, 0.0, 0.6, false},
    {"lens_spherical_um",        "camera.lens_aberrations.spherical_um",        F, SHOOT, true, 10.0, 400.0, false},
    {"lens_lateral_ca_r",        "camera.lens_aberrations.lateral_ca_r",        F, SHOOT, true, -3.0, 3.0, false},
    {"lens_lateral_ca_b",        "camera.lens_aberrations.lateral_ca_b",        F, SHOOT, true, -3.0, 3.0, false},
    {"lens_loca_um",             "camera.lens_aberrations.loca_um",             F, SHOOT, true, 0.0, 30.0, false},
    {"lens_loca_sign",           "camera.lens_aberrations.loca_sign",           S, SHOOT, false, 0, 0, false},
    {"lens_loca_highlight_gate", "camera.lens_aberrations.loca_highlight_gate", F, SHOOT, true, 0.0, 1.0, false},
    // The stops a recorded highlight is taken to have been clipped by, for the
    // back-reflection halo only (a film with no anti-halation layer). Native
    // only, SHOOT, after `camera_filter`. Every film with a layer ignores it.
    {"halation_headroom_ev",     "film_render.halation.headroom_ev",      F, SHOOT, true, 0.0, 8.0, false},
    // P1-7: development push/pull and developer temperature. Native-only,
    // SHOOT (it sits between the film and the negative), before the app's
    // preview resolution like every extension. `active = false` is the exact
    // bypass; the two numbers are meaningful only when it is on.
    {"trix_d76_minutes",         "film_render.development.trix_d76_minutes", I, SHOOT, true, 0, 12, false},
    {"development_active",       "film_render.development.active",        B, SHOOT, false, 0, 0, false},
    {"development_push_stops",   "film_render.development.push_stops",    F, SHOOT, true, -3.0, 3.0, false},
    {"development_temperature_c","film_render.development.temperature_c", F, SHOOT, true, 18.0, 24.0, false},
    // P1-8: the light the print is scanned under, and the light it is viewed
    // under. PRINT layer (they belong to the print-and-scan side), native
    // only. Empty strings mean "the stock profile's own illuminant", which is
    // what every earlier build baked; naming a light bakes different scanner
    // constants, and a different viewing light adapts the result before it is
    // encoded. Both are rebuilds (the scanner constants are baked per run).
    {"scan_illuminant",          "io.scan_illuminant",                    S, PRINT, false, 0, 0, false},
    {"viewing_illuminant",       "io.viewing_illuminant",                 S, PRINT, false, 0, 0, false},
    {"enlarger_lens_blur",       "enlarger.lens_blur",                    F, PRINT, true, 0.0, 10.0, false},
    {"enlarger_dichroics",       "enlarger.dichroics",                    S, PRINT, false, 0, 0, false},
    // Phase 2 micro-texture & optics fields (placed immediately before preview_long_edge).
    {"paper_surface",            "print_render.paper_surface",            S, PRINT, false, 0, 0, false},
    {"glare_model",              "print_render.glare.model",              S, PRINT, false, 0, 0, false},
    {"print_grain_amount",       "print_render.print_grain.amount",       F, PRINT, true, 0.0, 2.0, false},
    {"halation_base_material",   "film_render.halation.base_material",    S, SHOOT, false, 0, 0, false},
    // Phase 3 industry-ceiling physics & calibration fields (immediately before preview_long_edge).
    {"enlarger_callier_q",       "enlarger.callier_q",                    F, PRINT, true, 1.0, 1.6, false},
    {"bw_silver_tone",           "print_render.bw_silver_tone",           S, PRINT, false, 0, 0, false},
    {param_schema::cameraSsfProfileWire, param_schema::cameraSsfProfilePath, S, schema_layer(param_schema::cameraSsfProfileLayer), false, 0, 0, false},
    {"fuji_fourth_layer",        "film_render.fuji_fourth_layer",         S, SHOOT, false, 0, 0, false},
    {"grain_model",              "film_render.grain.model",               S, SHOOT, false, 0, 0, false},
    {param_schema::scannerModelWire, param_schema::scannerModelPath, S, schema_layer(param_schema::scannerModelLayer), false, 0, 0, false},
    {param_schema::scannerAmountWire, param_schema::scannerAmountPath, F, schema_layer(param_schema::scannerAmountLayer), true, param_schema::scannerAmountRange[0], param_schema::scannerAmountRange[1], false},
    // The app's *preview resolution*: the `live` tier's long edge, and so the
    // size every interactive edit renders at. PRINT layer, because it is a
    // decision about the canvas rather than about the film -- but it is one of
    // the few print-layer fields that still invalidates a cached negative: the
    // live tier's was made at the old size, and `spk_set_params` drops that
    // tier's state when this changes.
    {"preview_long_edge",        "io.preview_long_edge",                  I, PRINT, true, 800.0, 8192.0, false},};

const SchemaField* find_field(const std::string& name) {
    for (const SchemaField& f : kFields) if (name == f.name) return &f;
    return nullptr;
}

// --- the dotted-path binding -------------------------------------------
// One switch over the 39 declared paths, rather than reflection. It is more
// typing than a field-offset table and it is what makes `parity_schema.py`
// able to prove the two sides agree: a path this does not know is a build
// error here and a test failure there, never a silently ignored slider.

double* float_slot(Params& p, const std::string& path) {
    if (path == "camera.exposure_compensation_ev") return &p.camera.exposure_compensation_ev;
    if (path == "camera.exposure_time_s") return &p.camera.exposure_time_s;
    if (path == "camera.exposure_baseline_ev") return &p.camera.exposure_baseline_ev;
    if (path == "camera.film_format_mm") return &p.camera.film_format_mm;
    if (path == "camera.lens_blur_um") return &p.camera.lens_blur_um;
    if (path == "camera.diffusion_filter.strength") return &p.camera.diffusion_filter.strength;
    if (path == "camera.diffusion_filter.spatial_scale") return &p.camera.diffusion_filter.spatial_scale;
    if (path == "camera.diffusion_filter.halo_warmth") return &p.camera.diffusion_filter.halo_warmth;
    if (path == "camera.diffusion_filter.core_intensity") return &p.camera.diffusion_filter.core_intensity;
    if (path == "camera.diffusion_filter.core_size") return &p.camera.diffusion_filter.core_size;
    if (path == "camera.diffusion_filter.halo_intensity") return &p.camera.diffusion_filter.halo_intensity;
    if (path == "camera.diffusion_filter.halo_size") return &p.camera.diffusion_filter.halo_size;
    if (path == "camera.diffusion_filter.bloom_intensity") return &p.camera.diffusion_filter.bloom_intensity;
    if (path == "camera.diffusion_filter.bloom_size") return &p.camera.diffusion_filter.bloom_size;
    if (path == "camera.lens_aberrations.field_curvature_um") return &p.camera.lens_aberrations.field_curvature_um;
    if (path == "camera.lens_aberrations.astigmatism_um") return &p.camera.lens_aberrations.astigmatism_um;
    if (path == "camera.lens_aberrations.field_exponent") return &p.camera.lens_aberrations.field_exponent;
    if (path == "camera.lens_aberrations.sharp_radius") return &p.camera.lens_aberrations.sharp_radius;
    if (path == "camera.lens_aberrations.coma_um") return &p.camera.lens_aberrations.coma_um;
    if (path == "camera.lens_aberrations.spherical_amount") return &p.camera.lens_aberrations.spherical_amount;
    if (path == "camera.lens_aberrations.spherical_um") return &p.camera.lens_aberrations.spherical_um;
    if (path == "camera.lens_aberrations.lateral_ca_r") return &p.camera.lens_aberrations.lateral_ca_r;
    if (path == "camera.lens_aberrations.lateral_ca_b") return &p.camera.lens_aberrations.lateral_ca_b;
    if (path == "camera.lens_aberrations.loca_um") return &p.camera.lens_aberrations.loca_um;
    if (path == "camera.lens_aberrations.loca_highlight_gate") return &p.camera.lens_aberrations.loca_highlight_gate;
    if (path == "film_render.halation.halation_amount") return &p.film_render.halation.halation_amount;
    if (path == "film_render.halation.boost_ev") return &p.film_render.halation.boost_ev;
    if (path == "film_render.halation.headroom_ev") return &p.film_render.halation.headroom_ev;
    if (path == "film_render.dir_couplers.amount") return &p.film_render.dir_couplers.amount;
    if (path == "film_render.density_curve_gamma") return &p.film_render.density_curve_gamma;
    if (path == "film_render.development.push_stops") return &p.film_render.development.push_stops;
    if (path == "film_render.development.temperature_c")
        return &p.film_render.development.temperature_c;
    if (path == "io.geometry.crop_x") return &p.io.geometry.crop_x;
    if (path == "io.geometry.crop_y") return &p.io.geometry.crop_y;
    if (path == "io.geometry.crop_w") return &p.io.geometry.crop_w;
    if (path == "io.geometry.crop_h") return &p.io.geometry.crop_h;
    if (path == "io.geometry.rotation_deg") return &p.io.geometry.rotation_deg;
    if (path == "enlarger.print_exposure") return &p.enlarger.print_exposure;
    if (path == "enlarger.m_filter_shift") return &p.enlarger.m_filter_shift;
    if (path == "enlarger.y_filter_shift") return &p.enlarger.y_filter_shift;
    if (path == "enlarger.filter_shift_scale") return &p.enlarger.filter_shift_scale;
    if (path == "enlarger.c_filter_neutral") return &p.enlarger.c_filter_neutral;
    if (path == "enlarger.m_filter_neutral") return &p.enlarger.m_filter_neutral;
    if (path == "enlarger.y_filter_neutral") return &p.enlarger.y_filter_neutral;
    if (path == "enlarger.preflash_exposure") return &p.enlarger.preflash_exposure;
    if (path == "enlarger.lens_blur") return &p.enlarger.lens_blur;
    if (path == "enlarger.callier_q") return &p.enlarger.callier_q;
    if (path == "scanner.lens_blur") return &p.scanner.lens_blur;
    if (path == "scanner.amount") return &p.scanner.amount;
    if (path == "scanner.unsharp_mask.sigma") return &p.scanner.unsharp_mask[0];
    if (path == "scanner.unsharp_mask.amount") return &p.scanner.unsharp_mask[1];
    if (path == "print_render.contrast_mask.highlights") return &p.print_render.contrast_mask.highlights;
    if (path == "print_render.contrast_mask.shadows") return &p.print_render.contrast_mask.shadows;
    if (path == "print_render.contrast_mask.core") return &p.print_render.contrast_mask.core;
    if (path == "print_render.contrast_mask.scale") return &p.print_render.contrast_mask.scale;
    if (path == "camera.scene_latitude.highlight_knee") return &p.camera.scene_latitude.highlight_knee;
    if (path == "camera.scene_latitude.highlight_room") return &p.camera.scene_latitude.highlight_room;
    if (path == "camera.scene_latitude.shadow_knee") return &p.camera.scene_latitude.shadow_knee;
    if (path == "camera.scene_latitude.shadow_room") return &p.camera.scene_latitude.shadow_room;
    if (path == "camera.scene_latitude.rolloff") return &p.camera.scene_latitude.rolloff;
    if (path == "camera.scene_latitude.max_lift") return &p.camera.scene_latitude.max_lift;
    if (path == "camera.scene_latitude.split") return &p.camera.scene_latitude.split;
    if (path == "camera.scene_latitude.b_highlight_knee") return &p.camera.scene_latitude.b_highlight_knee;
    if (path == "camera.scene_latitude.b_highlight_room") return &p.camera.scene_latitude.b_highlight_room;
    if (path == "camera.scene_latitude.b_shadow_knee") return &p.camera.scene_latitude.b_shadow_knee;
    if (path == "camera.scene_latitude.b_shadow_room") return &p.camera.scene_latitude.b_shadow_room;
    if (path == "film_render.halation.scatter_amount") return &p.film_render.halation.scatter_amount;
    if (path == "film_render.grain.amount") return &p.film_render.grain.amount;
    if (path == "film_render.overscan.fog") return &p.film_render.overscan.fog;
    if (path == "film_render.overscan.falloff") return &p.film_render.overscan.falloff;
    if (path == "film_render.overscan.leaks") return &p.film_render.overscan.leaks;
    if (path == "film_render.overscan.f_number") return &p.film_render.overscan.f_number;
    if (path == "film_render.date_imprint.exposure_ev") return &p.film_render.date_imprint.exposure_ev;
    if (path == "film_render.date_imprint.size") return &p.film_render.date_imprint.size;
    if (path == "film_render.date_imprint.inset_x") return &p.film_render.date_imprint.inset_x;
    if (path == "film_render.date_imprint.inset_y") return &p.film_render.date_imprint.inset_y;
    if (path == "print_render.glare.amount") return &p.print_render.glare.amount;
    if (path == "print_render.print_grain.amount") return &p.print_render.print_grain.amount;
    return nullptr;
}

bool* bool_slot(Params& p, const std::string& path) {
    if (path == "camera.auto_exposure") return &p.camera.auto_exposure;
    if (path == "camera.diffusion_filter.active") return &p.camera.diffusion_filter.active;
    if (path == "camera.lens_aberrations.active") return &p.camera.lens_aberrations.active;
    if (path == "film_render.halation.active") return &p.film_render.halation.active;
    if (path == "film_render.halation.halation_renormalize")
        return &p.film_render.halation.halation_renormalize;
    if (path == "film_render.halation.antihalation_removed")
        return &p.film_render.halation.antihalation_removed;
    if (path == "film_render.grain.active") return &p.film_render.grain.active;
    if (path == "film_render.development.active") return &p.film_render.development.active;
    if (path == "film_render.grain.sublayers_active") return &p.film_render.grain.sublayers_active;
    if (path == "film_render.dir_couplers.active") return &p.film_render.dir_couplers.active;
    if (path == "io.input_cctf_decoding") return &p.io.input_cctf_decoding;
    if (path == "io.geometry.flip_h") return &p.io.geometry.flip_h;
    if (path == "io.geometry.flip_v") return &p.io.geometry.flip_v;
    if (path == "print_render.glare.active") return &p.print_render.glare.active;
    if (path == "print_render.edr_enabled") return &p.print_render.edr_enabled;
    if (path == "scanner.white_correction") return &p.scanner.white_correction;
    if (path == "scanner.black_correction") return &p.scanner.black_correction;
    if (path == "io.output_cctf_encoding") return &p.io.output_cctf_encoding;
    if (path == "io.scan_film") return &p.io.scan_film;
    if (path == "io.digital_intermediate") return &p.io.digital_intermediate;
    if (path == "io.digital_intermediate_blue_compensation")
        return &p.io.digital_intermediate_blue_compensation;
    if (path == "settings.striped") return &p.settings.striped;
    if (path == "print_render.contrast_mask.active") return &p.print_render.contrast_mask.active;
    if (path == "camera.scene_latitude.active") return &p.camera.scene_latitude.active;
    if (path == "camera.scene_latitude.b_active") return &p.camera.scene_latitude.b_active;
    if (path == "film_render.overscan.active") return &p.film_render.overscan.active;
    if (path == "film_render.overscan.pair") return &p.film_render.overscan.pair;
    if (path == "film_render.date_imprint.active") return &p.film_render.date_imprint.active;
    return nullptr;
}

std::string* str_slot(Params& p, const std::string& path) {
    if (path == "film.info.stock") return &p.film_stock;
    if (path == "print.info.stock") return &p.print_stock;
    if (path == "io.input_color_space") return &p.io.input_color_space;
    if (path == "enlarger.illuminant") return &p.enlarger.illuminant;
    if (path == "io.output_color_space") return &p.io.output_color_space;
    if (path == "io.scan_illuminant") return &p.io.scan_illuminant;
    if (path == "io.viewing_illuminant") return &p.io.viewing_illuminant;
    if (path == "camera.auto_exposure_method") return &p.camera.auto_exposure_method;
    if (path == "camera.filter") return &p.camera.filter;
    if (path == "camera.ssf_profile") return &p.camera.ssf_profile;
    if (path == "film_render.fuji_fourth_layer") return &p.film_render.fuji_fourth_layer;
    if (path == "film_render.grain.model") return &p.film_render.grain.model;
    if (path == "scanner.model") return &p.scanner.model;
    if (path == "camera.diffusion_filter.filter_family") return &p.camera.diffusion_filter.filter_family;
    if (path == "camera.lens_aberrations.loca_sign") return &p.camera.lens_aberrations.loca_sign;
    if (path == "camera.scene_latitude.norm") return &p.camera.scene_latitude.norm;
    if (path == "camera.scene_curve") return &p.camera.scene_curve;
    if (path == "enlarger.dichroics") return &p.enlarger.dichroics;
    if (path == "print_render.paper_surface") return &p.print_render.paper_surface;
    if (path == "print_render.bw_silver_tone") return &p.print_render.bw_silver_tone;
    if (path == "print_render.glare.model") return &p.print_render.glare.model;
    if (path == "film_render.halation.base_material") return &p.film_render.halation.base_material;
    if (path == "print_render.contrast_mask.scheme") return &p.print_render.contrast_mask.scheme;
    if (path == "film_render.overscan.format") return &p.film_render.overscan.format;
    if (path == "film_render.overscan.mode") return &p.film_render.overscan.mode;
    if (path == "film_render.overscan.edge_text") return &p.film_render.overscan.edge_text;
    if (path == "film_render.date_imprint.text") return &p.film_render.date_imprint.text;
    if (path == "film_render.date_imprint.text_b") return &p.film_render.date_imprint.text_b;
    if (path == "film_render.date_imprint.data_text") return &p.film_render.date_imprint.data_text;
    if (path == "film_render.date_imprint.placement") return &p.film_render.date_imprint.placement;
    if (path == "film_render.date_imprint.style") return &p.film_render.date_imprint.style;
    if (path == "film_render.date_imprint.corner") return &p.film_render.date_imprint.corner;
    if (path == "film_render.overscan.gate") return &p.film_render.overscan.gate;
    if (path == "film_render.overscan.holes") return &p.film_render.overscan.holes;
    if (path == "film_render.overscan.carrier") return &p.film_render.overscan.carrier;
    return nullptr;
}

int* int_slot(Params& p, const std::string& path) {
    if (path == "film_render.development.trix_d76_minutes") return &p.film_render.development.trix_d76_minutes;
    if (path == "settings.film_seed") return &p.settings.film_seed;
    if (path == "io.geometry.quarter_turns") return &p.io.geometry.quarter_turns;
    if (path == "io.preview_long_edge") return &p.io.preview_long_edge;
    if (path == "settings.strip_rows") return &p.settings.strip_rows;
    if (path == "settings.strip_budget_bytes") return &p.settings.strip_budget_bytes;
    if (path == "film_render.overscan.camera_seed") return &p.film_render.overscan.camera_seed;
    if (path == "film_render.overscan.frame_seed") return &p.film_render.overscan.frame_seed;
    if (path == "film_render.overscan.frame_number") return &p.film_render.overscan.frame_number;
    return nullptr;
}

const char* type_name(FieldType t) {
    switch (t) {
        case FieldType::Float: return "float";
        case FieldType::Bool: return "bool";
        case FieldType::Str: return "str";
        case FieldType::Int: return "int";
    }
    return "?";
}

}  // namespace

bool is_known_exposure_method(const std::string& method) {
    // The three legacy meters are the Python reference's own and their
    // arithmetic does not change (RFC-015 §3); the four intents are §2.3.
    return method == "center_weighted" || method == "average" || method == "median" ||
           method == "balanced" || method == "center" ||
           method == "protect_highlights" || method == "protect_shadows";
}

bool is_known_contrast_mask_scheme(const std::string& scheme) { return scheme == "gaussian"; }

bool is_known_paper_surface(const std::string& surface) {
    return surface == "off" || surface == "glossy" || surface == "baryta" ||
           surface == "lustre" || surface == "matte";
}

bool is_known_glare_model(const std::string& model) {
    return model == "veiling_psf" || model == "legacy";
}

bool is_known_halation_base_material(const std::string& material) {
    return material == "auto" || material == "cta" || material == "pet";
}

bool is_known_grain_model(const std::string& model) {
    return model == "physical_layers" || model == "boolean_disc";
}

bool is_known_scanner_model(const std::string& model) {
    const auto& models = param_schema::scannerModel;
    return std::find(models.begin(), models.end(), model) != models.end();
}

bool is_known_scene_latitude_norm(const std::string& norm) {
    return norm == "power" || norm == "y" || norm == "max";
}

bool is_known_camera_filter(const std::string& name) {
    if (name.empty()) return true;
    for (const CameraFilter& f : kCameraFilters) if (name == f.name) return true;
    return false;
}

bool parse_scene_curve(const std::string& text, std::vector<float>& table, size_t& n,
                       std::string& error) {
    table.clear();
    n = 0;
    if (text.empty()) return true;
    const char* p = text.c_str();
    while (*p) {
        char* end = nullptr;
        const double v = std::strtod(p, &end);
        if (end == p || !std::isfinite(v) || v < 0.0 || v > 1.0) {
            error = "'scene_curve' must be comma-separated numbers in 0..1";
            table.clear();
            return false;
        }
        table.push_back(float(v));
        p = end;
        if (*p == ',') ++p;
        else if (*p) {
            error = "'scene_curve' must be comma-separated numbers in 0..1";
            table.clear();
            return false;
        }
    }
    if (table.size() % kSceneCurveRows != 0 || table.size() / kSceneCurveRows < 2) {
        error = "'scene_curve' must hold five rows of at least two samples (rgb, luma, r, g, b)";
        table.clear();
        return false;
    }
    n = table.size() / kSceneCurveRows;
    return true;
}

namespace {
// P1-8's two illuminant fields. The baked table is the authority
// (`colour/sd_illuminant/*` plus the two light sources), and the three aliases
// are what `standard_illuminant` understands on top of it: a blackbody by
// kelvin. `""` means "use the stock profile's own illuminant", the old
// behaviour, and is always accepted.
bool is_known_illuminant_name(const std::string& name) {
    if (name.empty()) return true;
    static const char* kBaked[] = {"A", "D50", "D55", "D65", "D75", "E",
                                   "Incandescent", "Kinoton 75P"};
    for (const char* baked : kBaked) if (name == baked) return true;
    if (name == "T" || name == "K75P" || name == "TH-KG3" || name == "TH-KG3-L") return true;
    if (name.size() > 2 && name[0] == 'B' && name[1] == 'B') {
        char* end = nullptr;
        const double kelvin = std::strtod(name.c_str() + 2, &end);
        return end != nullptr && *end == '\0' && kelvin >= 1000.0 && kelvin <= 100000.0;
    }
    return false;
}
}  // namespace

const std::vector<SchemaField>& schema_fields() {
    static const std::vector<SchemaField> v(std::begin(kFields), std::end(kFields));
    return v;
}

Json transport_schema() {
    // A default tree, so the schema's default annotation *is* the engine's
    // default rather than being re-decided here (API-SPEC §4).
    Params defaults;
    Json fields = Json::array();
    for (const SchemaField& f : kFields) {
        Json entry = Json::object();
        entry.set("name", Json(std::string(f.name)));
        entry.set("path", Json(std::string(f.path)));
        entry.set("type", Json(std::string(type_name(f.type))));
        entry.set("layer", Json(std::string(f.layer == Layer::Shoot ? "shoot" : "print")));
        switch (f.type) {
            case FieldType::Float: entry.set("default", Json(*float_slot(defaults, f.path))); break;
            case FieldType::Bool: entry.set("default", Json(*bool_slot(defaults, f.path))); break;
            case FieldType::Str: entry.set("default", Json(*str_slot(defaults, f.path))); break;
            case FieldType::Int: entry.set("default", Json(double(*int_slot(defaults, f.path)))); break;
        }
        entry.set("live", Json(is_live(f.name)));
        if (f.has_range) {
            Json r = Json::array();
            r.push(Json(f.lo));
            r.push(Json(f.hi));
            entry.set("range", std::move(r));
        }
        fields.push(std::move(entry));
    }
    Json out = Json::object();
    out.set("schema_version", Json(double(1)));
    out.set("fields", std::move(fields));
    return out;
}

bool validate_delta(const Json& delta, std::string& error, std::string& param) {
    if (!delta.is_object()) { error = "params_delta must be an object"; param.clear(); return false; }
    for (const auto& kv : delta.fields()) {
        const SchemaField* f = find_field(kv.first);
        if (!f) { error = "unknown parameter '" + kv.first + "'"; param = kv.first; return false; }
        const Json& v = kv.second;
        // A JSON bool is not a number, and the reference rejects it explicitly
        // for a float field rather than letting `true` become 1.0.
        const bool wrong =
            (f->type == FieldType::Float && !v.is_number()) ||
            (f->type == FieldType::Int && !v.is_number()) ||
            (f->type == FieldType::Bool && !v.is_bool()) ||
            (f->type == FieldType::Str && !v.is_string());
        if (wrong) {
            error = "'" + kv.first + "' expects " + type_name(f->type);
            param = kv.first;
            return false;
        }
        // A closed set of names is not a range, so `has_range` cannot express
        // it; this, `contrast_mask_scheme` and `scene_latitude_norm` are the enumerated strings.
        if (kv.first == "trix_d76_minutes") {
            const double m = v.as_double();
            if (m != 0 && m != 6 && m != 8 && m != 10 && m != 12) {
                param = kv.first;
                error = "trix_d76_minutes must be 0, 6, 8, 10 or 12";
                return false;
            }
        }
        if (kv.first == "camera_filter" && !is_known_camera_filter(v.as_string())) {
            error = "'camera_filter' = '" + v.as_string() +
                    "' is not a camera filter ('' for none, w8, w11, w12, w15, w21, w25, w47, w58)";
            param = kv.first;
            return false;
        }
        if (kv.first == "lens_loca_sign" &&
            !(v.as_string() == "purple" || v.as_string() == "green")) {
            error = "'lens_loca_sign' = '" + v.as_string() +
                    "' is not a LoCA sign (purple: R and B soft; green: G soft)";
            param = kv.first;
            return false;
        }
        if (kv.first == "scene_curve") {
            std::vector<float> table;
            size_t samples = 0;
            if (!parse_scene_curve(v.as_string(), table, samples, error)) {
                param = kv.first;
                return false;
            }
        }
        if (kv.first == "auto_exposure_method" && !is_known_exposure_method(v.as_string())) {
            error = "'auto_exposure_method' = '" + v.as_string() +
                    "' is not an exposure method (balanced, center, protect_highlights, "
                    "protect_shadows, center_weighted, average, median)";
            param = kv.first;
            return false;
        }
        if (kv.first == "contrast_mask_scheme" && !is_known_contrast_mask_scheme(v.as_string())) {
            error = "'contrast_mask_scheme' = '" + v.as_string() + "' is not a scheme (gaussian)";
            param = kv.first;
            return false;
        }
        if (kv.first == "scene_latitude_norm" && !is_known_scene_latitude_norm(v.as_string())) {
            error = "'scene_latitude_norm' = '" + v.as_string() +
                    "' is not a norm (power, y, max)";
            param = kv.first;
            return false;
        }
        if ((kv.first == "scan_illuminant" || kv.first == "viewing_illuminant") &&
            !is_known_illuminant_name(v.as_string())) {
            error = "'" + kv.first + "' = '" + v.as_string() +
                    "' is not an illuminant ('' for the stock profile's own; A, D50, D55, "
                    "D65, D75, E, Incandescent, Kinoton 75P, T, K75P, TH-KG3, BB<kelvin>)";
            param = kv.first;
            return false;
        }
        if (kv.first == "enlarger_dichroics" && !is_known_enlarger_dichroics(v.as_string())) {
            error = "'enlarger_dichroics' = '" + v.as_string() +
                    "' is not a known dichroic set (custom, durst_digital_light, edmund_optics, thorlabs)";
            param = kv.first;
            return false;
        }
        if (kv.first == "paper_surface" && !is_known_paper_surface(v.as_string())) {
            error = "'paper_surface' = '" + v.as_string() +
                    "' is not a known paper surface (off, glossy, baryta, lustre, matte)";
            param = kv.first;
            return false;
        }
        if (kv.first == "glare_model" && !is_known_glare_model(v.as_string())) {
            error = "'glare_model' = '" + v.as_string() +
                    "' is not a known glare model (veiling_psf, legacy)";
            param = kv.first;
            return false;
        }
        if (kv.first == "halation_base_material" && !is_known_halation_base_material(v.as_string())) {
            error = "'halation_base_material' = '" + v.as_string() +
                    "' is not a known base material (auto, cta, pet)";
            param = kv.first;
            return false;
        }
        if (kv.first == "bw_silver_tone" && !is_known_bw_silver_tone(v.as_string())) {
            error = "'bw_silver_tone' = '" + v.as_string() +
                    "' is not a known B&W silver tone (neutral, warm_chlorobromide, cool_chloride, selenium_split)";
            param = kv.first;
            return false;
        }
        if (kv.first == "camera_ssf_profile" && !is_known_camera_ssf_profile(v.as_string())) {
            error = "'camera_ssf_profile' = '" + v.as_string() +
                    "' is not a known camera SSF profile";
            param = kv.first;
            return false;
        }
        if (kv.first == "fuji_fourth_layer" && !is_known_fuji_fourth_layer(v.as_string())) {
            error = "'fuji_fourth_layer' = '" + v.as_string() +
                    "' is not a known Fujifilm 4th-layer mode (auto, off, on)";
            param = kv.first;
            return false;
        }
        if (kv.first == "grain_model" && !is_known_grain_model(v.as_string())) {
            error = "'grain_model' = '" + v.as_string() +
                    "' is not a known grain model (physical_layers, boolean_disc)";
            param = kv.first;
            return false;
        }
        if (kv.first == "scanner_model" && !is_known_scanner_model(v.as_string())) {
            error = "'scanner_model' = '" + v.as_string() +
                    "' is not a known scanner model (off, noritsu_hs1800, frontier_sp3000)";
            param = kv.first;
            return false;
        }
        if (f->has_range) {
            const double d = v.as_double();
            if (!(d >= f->lo && d <= f->hi)) {
                error = "'" + kv.first + "'=" + std::to_string(d) + " is outside [" +
                        std::to_string(f->lo) + ", " + std::to_string(f->hi) + "]";
                param = kv.first;
                return false;
            }
        }
    }
    return true;
}

bool delta_needs_rebuild(const Json& delta) {
    for (const auto& kv : delta.fields()) if (!is_live(kv.first.c_str())) return true;
    return false;
}

bool delta_touches_shoot(const Json& delta) {
    for (const auto& kv : delta.fields()) {
        const SchemaField* f = find_field(kv.first);
        if (f && f->layer == Layer::Shoot) return true;
    }
    return false;
}

void apply_delta(Params& params, const Json& delta) {
    for (const auto& kv : delta.fields()) {
        const SchemaField* f = find_field(kv.first);
        if (!f) continue;
        if (kv.first == "film_stock" || kv.first == "print_stock") continue;  // the caller loads profiles
        switch (f->type) {
            case FieldType::Float: if (double* s = float_slot(params, f->path)) *s = kv.second.as_double(); break;
            case FieldType::Bool: if (bool* s = bool_slot(params, f->path)) *s = kv.second.as_bool(); break;
            case FieldType::Str: if (std::string* s = str_slot(params, f->path)) *s = kv.second.as_string(); break;
            case FieldType::Int: if (int* s = int_slot(params, f->path)) *s = kv.second.as_int(); break;
        }
    }
}

Json read_params(const Params& params) {
    Params& p = const_cast<Params&>(params);   // the slot lookups are read-only here
    Json out = Json::object();
    for (const SchemaField& f : kFields) {
        switch (f.type) {
            case FieldType::Float: out.set(f.name, Json(*float_slot(p, f.path))); break;
            case FieldType::Bool: out.set(f.name, Json(*bool_slot(p, f.path))); break;
            case FieldType::Str: out.set(f.name, Json(*str_slot(p, f.path))); break;
            case FieldType::Int: out.set(f.name, Json(double(*int_slot(p, f.path)))); break;
        }
    }
    return out;
}

// --- digest ------------------------------------------------------------

namespace {

void set3(double dst[3], double a, double b, double c) { dst[0] = a; dst[1] = b; dst[2] = c; }
void set2(double dst[2], double a, double b) { dst[0] = a; dst[1] = b; }

}  // namespace

// `params_builder._HALATION_PRESETS`, keyed by (use, antihalation). sigma_h is
// set by the base material and halation_strength by the antihalation layer;
// the user-facing amounts stay at 1.0 on top.
//
// Not in the anonymous namespace: `spk_set_params` applies a delta without a
// fresh digest, so a session that flips `antihalation_removed` has to run this
// again. That is also why it starts from the struct's own defaults -- an
// unknown tag "leaves the defaults", and on a second call the defaults would
// otherwise be whatever the first call wrote.
// The halo's per-channel **geometric width**, from the back-reflection kernel
// in `halation_psf.hpp`: the red record is the deepest and its halo the
// widest, blue the shallowest -- the layer geometry every real halation has
// and the audit measured on CineStill (360/120/100 um to 25 %). A film with an
// anti-halation layer shows that geometry only in the residual return, so `t`
// pulls the ratio toward isotropic: 0.25 for a strong layer (measured strong
// Ektar 130/110/100 um), 0.5 for a weak one, 1 for a layer that is not there.
void halation_channel_shape(double t, int base_idx, int ah_idx, double out[3]) {
    double mean[kBackReflectionComponents][3] = {};
    for (int k = 0; k < kBackReflectionComponents; ++k)
        for (int c = 0; c < 3; ++c)
            mean[k][c] = kHalationPsfWeight[base_idx][ah_idx][k][c] *
                         kHalationPsfSigma[base_idx][ah_idx][k][c];
    double r[3] = {0, 0, 0};
    for (int k = 0; k < kBackReflectionComponents; ++k)
        for (int c = 0; c < 3; ++c) r[c] += mean[k][c];
    const double geo = std::cbrt(r[0] * r[1] * r[2]);
    for (int c = 0; c < 3; ++c) out[c] = 1.0 + t * (r[c] / geo - 1.0);
}

// The per-channel halo shape is an intentional divergence from the reference
// (which gives every film the same three-channel width); the parity harnesses
// set this to compare the two engines on the reference's own model.
bool reference_halation_shape() {
    static const bool reference = []() {
        const char* e = std::getenv("SPK_REFERENCE_HALATION_SHAPE");
        return e != nullptr && std::string(e) != "0" && !std::string(e).empty();
    }();
    return reference;
}

void apply_halation_preset(Params& p) {
    if (p.film.info.support != "film") return;
    const HalationParams defaults;
    for (int c = 0; c < 3; ++c) {
        p.film_render.halation.halation_strength[c] = defaults.halation_strength[c];
        p.film_render.halation.halation_first_sigma_um[c] = defaults.halation_first_sigma_um[c];
    }
    p.film_render.halation.back_reflection = false;
    const std::string& use = p.film.info.use;
    const std::string ah = p.film_render.halation.antihalation_removed ? std::string("no")
                                                                       : p.film.info.antihalation;
    const bool own_no = p.film.info.antihalation == "no";
    const double sigma = use == "cine" ? 50.0 : 65.0;

    // Phase 2: resolve base material (CTA n=1.48 vs PET Estar n=1.65) and
    // physical thickness (um). Sheet film (>= 90 mm) uses Estar PET 178 um;
    // roll PET uses 102 um; CTA cine uses 120 um; CTA still uses 125 um.
    int base_idx = 0;
    if (p.film_render.halation.base_material == "pet") base_idx = 1;
    else if (p.film_render.halation.base_material == "cta") base_idx = 0;
    else if (p.film.info.base_material == "pet") base_idx = 1;
    else if (p.film.info.base_material == "cta") base_idx = 0;
    else if (p.camera.film_format_mm >= 90.0) base_idx = 1;
    else base_idx = 0;

    double base_d_um = (base_idx == 1)
        ? (p.camera.film_format_mm >= 90.0 ? 178.0 : 102.0)
        : (use == "cine" ? 120.0 : (own_no ? 120.0 : 125.0));
    if (p.film_render.halation.base_material == "auto" && p.film.info.base_thickness_um > 0.0)
        base_d_um = p.film.info.base_thickness_um;
    p.film_render.halation.back_reflection_base = base_idx;
    p.film_render.halation.base_thickness_um = base_d_um;

    int ah_idx = 0;
    double s0, s1, s2;
    double shape[3] = {1, 1, 1};
    if (ah == "strong") {
        ah_idx = 2;
        s0 = 0.015; s1 = 0.005; s2 = 0.0;
        halation_channel_shape(0.25, base_idx, ah_idx, shape);
    } else if (ah == "weak") {
        ah_idx = 1;
        s0 = 0.08; s1 = 0.02; s2 = 0.0;
        halation_channel_shape(0.5, base_idx, ah_idx, shape);
    } else if (ah == "no" && own_no) {
        ah_idx = 0;
        s0 = kBackReflectionStrength[0]; s1 = kBackReflectionStrength[1]; s2 = kBackReflectionStrength[2];
        halation_channel_shape(1.0, base_idx, ah_idx, shape);
    } else if (ah == "no") {
        ah_idx = 0;
        s0 = 0.30; s1 = 0.10; s2 = 0.015;
        halation_channel_shape(1.0, base_idx, ah_idx, shape);
    } else {
        return;   // an unknown tag leaves the defaults, as the dict lookup does
    }
    p.film_render.halation.back_reflection_ah = ah_idx;
    if (use != "still" && use != "cine") return;
    if (reference_halation_shape()) { shape[0] = shape[1] = shape[2] = 1.0; }
    for (int c = 0; c < 3; ++c)
        p.film_render.halation.halation_first_sigma_um[c] = sigma * shape[c];
    set3(p.film_render.halation.halation_strength, s0, s1, s2);
    // Under reference mode only own_no uses the physical back-reflection kernel;
    // Phase 2 extends the Fresnel/TIR/slant-path PSF across weak and strong
    // stocks as well (and CTA/PET bases).
    p.film_render.halation.back_reflection = reference_halation_shape()
        ? own_no
        : (own_no || ah == "weak" || ah == "strong");
}

namespace {

void apply_film_specifics(Params& p) {
    DirCouplersParams& dc = p.film_render.dir_couplers;
    // ECN-2 cinema negatives get their own push/pull coefficients.  The C-41
    // fit is calibrated on Portra 800; using it on 50D made red the fastest
    // layer (+0.88 stop at push+1) and left green almost unpushed, the
    // opposite of Kodak's published ECN-2 response.
    if (p.film.info.is_bw()) {
        p.film_render.development.process = 2;
    } else if (p.film.info.is_positive()) {
        p.film_render.development.process = 3;
    } else if (p.film.info.stock.rfind("kodak_vision3", 0) == 0) {
        p.film_render.development.process = 1;
    } else {
        p.film_render.development.process = 0;
    }
    const char* ref_c = std::getenv("SPK_REFERENCE_COUPLERS");
    const bool reference_couplers = ref_c && std::string(ref_c) != "0";
    if (reference_couplers) {
        set3(dc.langmuir_donor_k_rgb, 0.0, 0.0, 0.0);
        set3(dc.langmuir_receiver_k_rgb, 0.0, 0.0, 0.0);
        if (p.film.info.is_positive()) {
            set3(dc.gamma_samelayer_rgb, 0.12, 0.08, 0.06);
            set2(dc.gamma_interlayer_r_to_gb, 0.12, 0.06);
            set2(dc.gamma_interlayer_g_to_rb, 0.08, 0.06);
            set2(dc.gamma_interlayer_b_to_rg, 0.06, 0.06);
        } else {
            set3(dc.gamma_samelayer_rgb, 0.336, 0.319, 0.273);
            set2(dc.gamma_interlayer_r_to_gb, 0.353, 0.302);
            set2(dc.gamma_interlayer_g_to_rb, 0.154, 0.353);
            set2(dc.gamma_interlayer_b_to_rg, 0.168, 0.226);
        }
    } else {
        set3(dc.langmuir_donor_k_rgb, 1.0, 1.0, 1.0);
        set3(dc.langmuir_receiver_k_rgb, 1.0, 1.0, 1.0);
        const std::string& cstock = p.film.info.base_stock.empty() ? p.film.info.stock : p.film.info.base_stock;
        if (p.film.info.is_bw()) {
            // Single silver-halide emulsion: isotropic same-layer Eberhard inhibition
            // only, zero inter-layer crosstalk so sharp B&W edges never pick up colour.
            const double g0 = p.film.info.is_positive() ? 0.12 : 0.5159;
            set3(dc.gamma_samelayer_rgb, g0, g0, g0);
            set2(dc.gamma_interlayer_r_to_gb, 0.0, 0.0);
            set2(dc.gamma_interlayer_g_to_rb, 0.0, 0.0);
            set2(dc.gamma_interlayer_b_to_rg, 0.0, 0.0);
        } else if (p.film.info.is_positive()) {
            // Profile-calibrated colour reversal gammas paired with receiver-side Langmuir
            // saturation (matches ClearRoll's shipped positive E-6/K-14 profiles).
            set3(dc.gamma_samelayer_rgb, 0.12, 0.08, 0.06);
            set2(dc.gamma_interlayer_r_to_gb, 0.12, 0.06);
            set2(dc.gamma_interlayer_g_to_rb, 0.08, 0.06);
            set2(dc.gamma_interlayer_b_to_rg, 0.06, 0.06);
        } else if (cstock == "kodak_vision3_50d" || cstock == "kodak_vision3_250d") {
            // defaults.color.negative.cine.daylight
            set3(dc.gamma_samelayer_rgb, 0.5456, 0.5434, 0.3766);
            set2(dc.gamma_interlayer_r_to_gb, 0.4263, 0.2781);
            set2(dc.gamma_interlayer_g_to_rb, 0.2051, 0.5015);
            set2(dc.gamma_interlayer_b_to_rg, 0.2950, 0.2449);
        } else if (cstock == "kodak_vision3_200t" || cstock == "kodak_vision3_500t") {
            // defaults.color.negative.cine.tungsten; 500T retains the MTF-fitted red
            // same-layer gain (0.336) so its 10 cy/mm R MTF stays within datasheet tolerance.
            set3(dc.gamma_samelayer_rgb,
                 cstock == "kodak_vision3_500t" ? 0.336 : 0.4601,
                 0.4433, 0.4414);
            set2(dc.gamma_interlayer_r_to_gb, 0.4313, 0.3157);
            set2(dc.gamma_interlayer_g_to_rb, 0.3145, 0.3890);
            set2(dc.gamma_interlayer_b_to_rg, 0.2423, 0.2506);
        } else {
            // defaults.color.negative (still C-41)
            set3(dc.gamma_samelayer_rgb, 0.5159, 0.5934, 0.2829);
            set2(dc.gamma_interlayer_r_to_gb, 0.4032, 0.2488);
            set2(dc.gamma_interlayer_g_to_rb, 0.2227, 0.4340);
            set2(dc.gamma_interlayer_b_to_rg, 0.1829, 0.1799);
        }
    }
    apply_halation_preset(p);
    if (p.film.info.stock == "kodak_vision3_50d") {
        // Fitted to the 50D MTF in developed density, including DIR and the
        // existing back reflection. Keep the existing exponential tail radii.
        set3(p.film_render.halation.scatter_core_um, 5.27, 3.99, 2.00);
        set3(p.film_render.halation.scatter_tail_weight, 0.301, 0.497, 0.760);
    }
    // P1b: the three other VISION3 cinema negatives get their own fitted
    // scatter pair.  Targets are the 10/20/30/40 cy/mm points of each stock's
    // published Modulation-Transfer chart: 250D 5207 SS page 2, 200T 5213 SS
    // page 2, 500T 5219 TI-2647 page 3.  The charts are raster at 10-15 px per
    // decade, so the target carries roughly +-0.05; the fit's worst residuals
    // are R/G 0.02-0.08 and B up to 0.095 against a 0.10 gate.  DIR and the halation
    // back-reflection stay global (the sheet's MTF is a total, not a split);
    // this is the same limitation recorded for the 50D fit.
    if (p.film.info.stock == "kodak_vision3_250d") {
        set3(p.film_render.halation.scatter_core_um, 5.22, 3.44, 1.57);
        set3(p.film_render.halation.scatter_tail_weight, 0.448, 0.488, 0.569);
    } else if (p.film.info.stock == "kodak_vision3_200t") {
        set3(p.film_render.halation.scatter_core_um, 4.21, 3.17, 0.83);
        set3(p.film_render.halation.scatter_tail_weight, 0.391, 0.441, 0.510);
    } else if (p.film.info.stock == "kodak_vision3_500t") {
        set3(p.film_render.halation.scatter_core_um, 3.22, 3.10, 3.16);
        set3(p.film_render.halation.scatter_tail_weight, 0.363, 0.498, 0.701);
    } else if (!reference_halation_shape()) {
        // Phase 2: official MTF scatter core/tail parameters across major still &
        // reversal emulsions (leaving VISION3 cinema stocks above untouched).
        // B&W stocks keep strictly equal R=G=B radii so edges stay chromatic-neutral.
        const std::string& mstock = p.film.info.base_stock.empty() ? p.film.info.stock : p.film.info.base_stock;
        if (mstock == "kodak_ektar_100") {
            // Kodak E-4046 (50% MTF ~60-70 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 2.40, 2.00, 1.50);
            set3(p.film_render.halation.scatter_tail_um, 6.50, 6.20, 5.50);
            set3(p.film_render.halation.scatter_tail_weight, 0.35, 0.38, 0.42);
        } else if (mstock == "kodak_portra_160") {
            // Kodak E-4051 (50% MTF ~50-55 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 3.00, 2.50, 1.90);
            set3(p.film_render.halation.scatter_tail_um, 7.50, 7.20, 6.50);
            set3(p.film_render.halation.scatter_tail_weight, 0.42, 0.44, 0.48);
        } else if (mstock == "kodak_portra_400") {
            // Kodak E-4040 (50% MTF ~38-44 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 4.00, 3.30, 2.50);
            set3(p.film_render.halation.scatter_tail_um, 9.00, 8.80, 8.20);
            set3(p.film_render.halation.scatter_tail_weight, 0.48, 0.50, 0.54);
        } else if (mstock == "kodak_portra_800") {
            // Kodak E-4050 (50% MTF ~30-36 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 5.00, 4.20, 3.30);
            set3(p.film_render.halation.scatter_tail_um, 10.50, 10.20, 9.50);
            set3(p.film_render.halation.scatter_tail_weight, 0.54, 0.56, 0.60);
        } else if (mstock == "kodak_gold_200" || mstock == "kodak_ultramax_400") {
            // Kodak E-7022 (50% MTF ~38-44 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 4.10, 3.40, 2.60);
            set3(p.film_render.halation.scatter_tail_um, 9.20, 9.00, 8.40);
            set3(p.film_render.halation.scatter_tail_weight, 0.50, 0.52, 0.56);
        } else if (mstock == "kodak_tri_x_400") {
            // Kodak F-4017 (50% MTF ~42-48 cy/mm; panchromatic isotropic)
            set3(p.film_render.halation.scatter_core_um, 3.30, 3.30, 3.30);
            set3(p.film_render.halation.scatter_tail_um, 8.80, 8.80, 8.80);
            set3(p.film_render.halation.scatter_tail_weight, 0.48, 0.48, 0.48);
        } else if (mstock == "kodak_tmax_100") {
            // Kodak F-4016 (T-Grain, 50% MTF ~85-95 cy/mm; panchromatic isotropic)
            set3(p.film_render.halation.scatter_core_um, 1.60, 1.60, 1.60);
            set3(p.film_render.halation.scatter_tail_um, 5.00, 5.00, 5.00);
            set3(p.film_render.halation.scatter_tail_weight, 0.28, 0.28, 0.28);
        } else if (mstock == "ilford_hp5_plus_400") {
            // Estimated from Ilford HP5 Plus resolving power (~50-63 lp/mm, classic ISO 400 panchromatic)
            set3(p.film_render.halation.scatter_core_um, 3.60, 3.60, 3.60);
            set3(p.film_render.halation.scatter_tail_um, 9.20, 9.20, 9.20);
            set3(p.film_render.halation.scatter_tail_weight, 0.50, 0.50, 0.50);
        } else if (mstock == "fujifilm_neopan_acros_100_ii") {
            // Fujifilm AF3-220E (50% MTF ~80-90 cy/mm; panchromatic isotropic)
            set3(p.film_render.halation.scatter_core_um, 1.75, 1.75, 1.75);
            set3(p.film_render.halation.scatter_tail_um, 5.40, 5.40, 5.40);
            set3(p.film_render.halation.scatter_tail_weight, 0.30, 0.30, 0.30);
        } else if (mstock == "fujifilm_velvia_100") {
            // Fujifilm AF3-202E (50% MTF ~65-75 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 2.10, 1.80, 1.40);
            set3(p.film_render.halation.scatter_tail_um, 6.00, 5.80, 5.20);
            set3(p.film_render.halation.scatter_tail_weight, 0.32, 0.34, 0.38);
        } else if (mstock == "fujifilm_provia_100f" || mstock == "kodak_ektachrome_100") {
            // Fujifilm AF3-036E / Kodak E-4000 (50% MTF ~55-65 cy/mm)
            set3(p.film_render.halation.scatter_core_um, 2.60, 2.20, 1.70);
            set3(p.film_render.halation.scatter_tail_um, 6.80, 6.50, 5.80);
            set3(p.film_render.halation.scatter_tail_weight, 0.38, 0.40, 0.44);
        }
    }
    if (p.film.info.stock == "fujifilm_velvia_100") {
        set3(dc.gamma_samelayer_rgb, 0.108, 0.072, 0.054);
        set2(dc.gamma_interlayer_r_to_gb, 0.108, 0.054);
        set2(dc.gamma_interlayer_g_to_rb, 0.072, 0.054);
        set2(dc.gamma_interlayer_b_to_rg, 0.054, 0.054);
    } else if (p.film.info.stock == "fujifilm_provia_100f") {
        set3(dc.gamma_samelayer_rgb, 0.156, 0.104, 0.078);
        set2(dc.gamma_interlayer_r_to_gb, 0.156, 0.078);
        set2(dc.gamma_interlayer_g_to_rb, 0.104, 0.078);
        set2(dc.gamma_interlayer_b_to_rg, 0.078, 0.078);
    }
    // Upstream grain.toml uniformity / density_min / sublayer tuning for VISION3.
    const char* off = std::getenv("SPK_GRAIN_STRUCTURE_OFF");
    const bool structure_off = off && std::string(off) != "0";
    if (!structure_off) {
        const std::string& gstock = p.film.info.base_stock.empty() ? p.film.info.stock : p.film.info.base_stock;
        if (gstock == "kodak_vision3_250d") {
            set3(p.film_render.grain.uniformity, 0.97, 0.94, 0.97);
            set3(p.film_render.grain.density_min, 0.10, 0.11, 0.12);
        } else if (gstock == "kodak_vision3_200t") {
            set3(p.film_render.grain.density_min, 0.03, 0.03, 0.12);
        } else if (gstock == "kodak_vision3_500t") {
            set3(p.film_render.grain.uniformity, 0.93, 0.97, 0.99);
            set3(p.film_render.grain.density_min, 0.12, 0.10, 0.35);
            set3(p.film_render.grain.particle_scale_layers, 2.0, 0.75, 0.5);
        }
    }
}

void apply_print_specifics(Params& p) {
    PrintGrainParams& pg = p.print_render.print_grain;
    const std::string& pstock = p.print.info.base_stock.empty() ? p.print.info.stock : p.print.info.base_stock;
    if (p.print.info.is_bw() || pstock == "ilford_multigrade_iv_rc") {
        // B&W RC darkroom paper (Ilford Multigrade IV RC): isotropic single silver stream.
        set3(pg.rms_density, 0.0060, 0.0060, 0.0060);
        pg.clump_sigma_um = 3.8;
        pg.monochrome = true;
    } else if (pstock == "kodak_2383" || pstock == "kodak_2393") {
        // Kodak H-1-2383 / 2393 cinema print stock: ultra-fine print grain (~4-5 RMS @ 48 um).
        set3(pg.rms_density, 0.0052, 0.0058, 0.0072);
        pg.clump_sigma_um = 2.8;
        pg.monochrome = false;
    } else {
        // RA-4 colour papers (Endura Premier / Supra Endura / Crystal Archive).
        set3(pg.rms_density, 0.0046, 0.0050, 0.0062);
        pg.clump_sigma_um = 3.5;
        pg.monochrome = false;
    }
}

}  // namespace

bool digest(Params& p, const Json& neutral_filters, std::string& error) {
    (void)error;
    // `apply_database_neutral_print_filters`: print stock -> illuminant ->
    // film stock -> (c, m, y). A missing entry leaves the defaults, which is
    // what the reference does after printing a warning.
    if (p.settings.neutral_print_filters_from_database) {
        const Json& by_film = neutral_filters.at(p.print.info.stock).at(p.enlarger.illuminant);
        // An alias film (`load_profile`) prints with its base's pack: it is the
        // base's emulsion, and the pack belongs to the dyes.
        const Json& own = by_film.at(p.film.info.stock);
        const Json& row = own.is_array() || p.film.info.base_stock.empty()
                              ? own : by_film.at(p.film.info.base_stock);
        if (row.is_array() && row.items().size() == 3) {
            p.enlarger.c_filter_neutral = row.items()[0].as_double();
            p.enlarger.m_filter_neutral = row.items()[1].as_double();
            p.enlarger.y_filter_neutral = row.items()[2].as_double();
        }
    }

    if (p.settings.preview_mode) {
        p.enlarger.lens_blur = 0.0;
        p.film_render.dir_couplers.diffusion_size_um = 0.0;
        p.film_render.dir_couplers.diffusion_samelayer_um = 0.0;
        p.film_render.dir_couplers.diffusion_interlayer_um = 0.0;
        p.film_render.grain.active = false;
        p.film_render.grain.particle_area_um2 = 0.0;
        p.film_render.grain.blur = 0.0;
        p.print_render.print_grain.amount = 0.0;
        p.print_render.glare.blur = 0.0;
        p.camera.lens_blur_um = 0.0;
        p.scanner.lens_blur = 0.0;
        set2(p.scanner.unsharp_mask, 0.0, 0.0);
    }

    apply_film_specifics(p);
    apply_print_specifics(p);

    if (p.debug.lut_mode) {
        p.debug.deactivate_spatial_effects = true;
        p.debug.deactivate_stochastic_effects = true;
        p.camera.auto_exposure = false;
        p.camera.exposure_baseline_ev = 0.0;
        p.camera.exposure_compensation_ev = 0.0;
        p.enlarger.print_exposure_compensation = false;
        p.enlarger.print_exposure = 1.0;
        p.film_render.halation.boost_ev = 0.0;
        p.scanner.white_correction = false;
        p.scanner.black_correction = false;
        set2(p.scanner.unsharp_mask, 0.0, 0.0);
    }

    if (p.debug.deactivate_spatial_effects) {
        p.film_render.halation.active = false;
        set3(p.film_render.halation.scatter_core_um, 0.0, 0.0, 0.0);
        set3(p.film_render.halation.scatter_tail_um, 0.0, 0.0, 0.0);
        set3(p.film_render.halation.halation_first_sigma_um, 0.0, 0.0, 0.0);
        p.film_render.dir_couplers.diffusion_size_um = 0.0;
        p.film_render.dir_couplers.diffusion_samelayer_um = 0.0;
        p.film_render.dir_couplers.diffusion_interlayer_um = 0.0;
        p.film_render.grain.blur = 0.0;
        p.film_render.grain.blur_dye_clouds_um = 0.0;
        p.print_render.print_grain.clump_sigma_um = 0.0;
        // Only the blur half of micro_structure is spatial; [1] is the field's
        // sigma in nm and is not this flag's to touch.
        p.film_render.grain.micro_structure[0] = 0.0;
        p.print_render.glare.blur = 0.0;
        p.camera.lens_blur_um = 0.0;
        p.enlarger.lens_blur = 0.0;
        p.enlarger.diffusion_filter.active = false;
        p.camera.diffusion_filter.active = false;
        p.camera.lens_aberrations.active = false;
        p.scanner.lens_blur = 0.0;
        set2(p.scanner.unsharp_mask, 0.0, 0.0);
    }

    if (p.debug.deactivate_stochastic_effects) {
        p.film_render.grain.active = false;
        p.print_render.print_grain.amount = 0.0;
        p.print_render.glare.active = false;
    }
    return true;
}

namespace {

// Per-stock RMS granularity, as the ratio each stock needs against the
// VISION3 50D calibration that `GrainParams::particle_scale` already carries.
//
// The numbers are the manufacturer's own diffuse-rms granularity curves read at
// each channel's density 1.0 (48 um aperture, ECN-2, Status M, sigma-D x1000):
// 50D 4.76/5.30/11.97, 250D 6.10/8.47/11.49 (blue is an edge read: the blue
// minimum density sits at about 1.0), 200T 5.15/8.19/20.38, 500T
// 6.09/10.99/30.44, per channel R, G, B.  Method, uncertainty and the reading
// history live in film-validation/realism/vision3_granularity.json.
//
// sigma scales as sqrt(particle_area_um2 * particle_scale[ch]), so a stock
// that wants k times 50D's sigma needs k^2 on `particle_scale`; storing k
// keeps the table comparable with the sheet numbers at a glance.
//
// This intentionally diverges from the reference, which has one global grain
// calibration for all 28 stocks and so renders an ISO 50 cinema negative with
// an ISO 500's grain.  The 22 upstream parity cases all run with grain off.
struct StockGrainRatio {
    const char* stock;
    double r, g, b;
};

constexpr StockGrainRatio kStockGrainRatios[] = {
    // k = sigma of the stock / sigma of VISION3 50D, per channel R,G,B.
    //
    // **T1: the four VISION3 cinema negatives**, read from each sheet page 4
    // by its own printed rule (density 1.0 -> characteristic curve ->
    // granularity curve).  Sheet values at density 1.0: 50D 4.76/5.30/11.97,
    // 250D 6.10/8.47/11.49 (blue is an edge read: 250D's blue minimum density
    // sits at about 1.0), 200T 5.15/8.19/20.38, 500T 6.09/10.99/30.44.
    // Numbers and method in film-validation/realism/vision3_granularity.json.
    {"kodak_vision3_250d", 6.10 / 4.76, 8.47 / 5.30, 11.49 / 11.97},
    {"kodak_vision3_200t", 5.15 / 4.76, 8.19 / 5.30, 20.38 / 11.97},
    {"kodak_vision3_500t", 6.09 / 4.76, 10.99 / 5.30, 30.44 / 11.97},

    // **T3: Kodak's still stocks, by PGI** (Kodak's Print Grain Index: a
    // *perceived* granularity on its own scale, not comparable with diffuse
    // rms; the relative ratio is what is defensible).  The anchor is PORTRA
    // 400 at the VISION3 50D visual level -- same maker, same negative
    // granularity convention at net density 1.0 -- an explicit assumption
    // recorded in film-validation/realism/sources.md §4 and §8.2:
    //     k = 10^((PGI - 37) / 100.8)
    // (E-58 PGI has 4 units ≈ 1 jnd; the three channels take the same k, as
    // the visual weighting is a scalar over the records.)
    {"kodak_ektar_100", 0.7600, 0.7600, 0.7600},     // PGI <= 25, a threshold: taken at 25
    {"kodak_portra_160", 0.8145, 0.8145, 0.8145},    // PGI 28
    {"kodak_portra_400", 1.0000, 1.0000, 1.0000},    // PGI 37: the anchor itself
    {"kodak_portra_800", 1.2864, 1.2864, 1.2864},    // PGI 48
    {"kodak_gold_200", 1.1735, 1.1735, 1.1735},      // PGI 44
    {"kodak_ultramax_400", 1.2280, 1.2280, 1.2280},  // PGI 46

    // **T2: Fujifilm's still negatives, a weak constraint** -- six datasheets
    // give DIFFUSE RMS 4 (48 um, +1.0 above min density, their own
    // measurements) against 50D's visual rms 5.63, so *ordering* is all it
    // supports: 4 / 5.63, the same for all three (they are all 4 -- the data
    // cannot tell them apart).  Confidence lowest; recorded as such.
    {"fujifilm_c200", 0.7105, 0.7105, 0.7105},       // RMS 4, weak
    {"fujifilm_pro_400h", 0.7105, 0.7105, 0.7105},   // RMS 4, weak
    {"fujifilm_xtra_400", 0.7105, 0.7105, 0.7105},   // RMS 4, weak
    // Pro 160S / 800Z / Reala Ace: Fujifilm diffuse RMS 3 / 5 / 4 at 48 um,
    // +1.0 above minimum density (PFDG AF3-207U 2005 and Reala Ace 013Ai158A).
    // Same anchor as the three Fuji rows above: RMS / 5.63.
    {"fujifilm_pro_160s", 0.5329, 0.5329, 0.5329},   // RMS 3
    {"fujifilm_pro_800z", 0.8881, 0.8881, 0.8881},   // RMS 5
    {"fujifilm_reala_ace", 0.7105, 0.7105, 0.7105},  // RMS 4
    // B&W silver negatives (ISO 6328 diffuse RMS granularity, 48 um aperture,
    // density +1.0 above Dmin; anchored at Ilford HP5 Plus 400 = 1.0 so HP5+
    // preserves the existing calibrated luminance noise power):
    //   Ilford HP5 Plus 400 ~ 15, Kodak Tri-X 400 = 17 (F-4017),
    //   Kodak T-Max 100 = 8 (F-4016), Fujifilm Neopan Acros 100 II = 7 (AF3-220E).
    {"ilford_hp5_plus_400", 1.0, 1.0, 1.0},
    {"kodak_tri_x_400", 17.0 / 15.0, 17.0 / 15.0, 17.0 / 15.0},
    {"kodak_tmax_100", 8.0 / 15.0, 8.0 / 15.0, 8.0 / 15.0},
    {"fujifilm_neopan_acros_100_ii", 7.0 / 15.0, 7.0 / 15.0, 7.0 / 15.0},
};

}  // namespace

void apply_stock_grain_calibration(Params& p) {
    // B&W silver stocks expose one panchromatic silver-halide emulsion, so their
    // particle_scale is isotropic. Setting each channel to (1.01 + 1.29 + 4.47)/9
    // preserves the existing equal-weight luminance variance when R/G/B switch from
    // 3 uncorrelated streams to 1 correlated silver-emulsion stream.
    if (p.film.info.is_bw()) {
        constexpr double kBwBaseParticleScale = (1.01 + 1.29 + 4.47) / 9.0;
        for (int c = 0; c < 3; ++c) {
            p.film_render.grain.particle_scale[c] = kBwBaseParticleScale;
            p.film_render.grain.uniformity[c] = 0.99;
        }
        // B&W silver halide has no dye-cloud micro-clumping; disabling this
        // avoids the unblurred kMicroAmplitude field at medium/high pitches.
        p.film_render.grain.micro_structure[0] = 0.0;
        p.film_render.grain.micro_structure[1] = 0.0;
    }
    const StockGrainRatio* row = nullptr;
    for (const auto& candidate : kStockGrainRatios) {
        if (p.film.info.stock == candidate.stock ||
            p.film.info.base_stock == candidate.stock) {
            row = &candidate;
            break;
        }
    }
    if (row == nullptr) return;  // 50D-calibrated default is the fallback
    const double ratio[3] = {row->r, row->g, row->b};
    for (int c = 0; c < 3; ++c) {
        p.film_render.grain.particle_scale[c] *= ratio[c] * ratio[c];
    }
}

namespace {

// Per-stock grain **spatial** structure, in film micrometres.  This is the
// companion of `kStockGrainRatios`: that table calibrates how strong a stock's
// grain is, this one calibrates how large its visible agglomerate is.  The two
// are independent -- a fine-grained stock and a coarse one can carry the same
// 48 um aperture sigma at different correlation lengths, which is exactly what
// the global clump cannot express.
//
// **Source (measured, not assumed):** grainifier's HP5+ EI 1600 profile,
// grainifier frame statistics dataset 2026.08, CC BY 4.0, DOI
// 10.5281/zenodo.22170495.  The profile is 494 frames / 4000 dpi (6.35 um/px),
// Nikon Coolscan V ED, linear transmittance DNG.  Its plane-detrended
// autocorrelation is 0.62 at lag 1 in x and 0.45 in y; the 1/e length the
// project report derives is 0.70 px = 4.4 um.  A Gaussian clump of 5.5 um
// reproduces the measured shape after the engine's own white particle noise is
// added (lag-1 0.674, 1/e 0.80 px at that pitch, against 0.62/0.45 and 0.70);
// the engine is isotropic, so one value per channel is the honest
// representation of an x/y measurement the model cannot resolve below one
// pixel.  At the product's coarser tiers (13-18 um/px) this sigma is sub-pixel
// and the blur is skipped, so the grain is white at the pixel scale -- which is
// what a real 4000-dpi scan of sub-pixel silver grain also shows, and the
// opposite of the old 36-41 um clump.
//
// **Scope:** HP5 Plus, Fujifilm Pro 400H (P1a), and VISION3 50D (P0-1b).  The
// other B&W profiles have no public measured autocorrelation yet; the other
// colour stocks keep the global clump.  Adding a row without a measured
// source would repeat the 'all stocks share one texture' bug this fixes.
//
// `SPK_GRAIN_STRUCTURE_OFF=1` is the test calibration hook: it restores the
// global clump exactly, so a before/after 48 um aperture sigma can be measured
// on one binary.  It is not on the wire and has no product meaning.
struct StockGrainStructure {
    const char* stock;
    double clump_sigma_um[3];
    double amplitude_scale;
    // Draw mode: 0 = legacy Poisson, 1 = legacy HP5 folded-Poisson,
    // 2 = exact Split Binomial-Poisson (BINV / BTPE).
    double draw_mode;
    bool legacy_continuous;
};

constexpr StockGrainStructure kStockGrainStructures[] = {
    // P0-1b: VISION3 50D measured ECN-2 dye-cloud structure (15.3 um @ 13.46 um/px).
    {"kodak_vision3_50d", {7.8, 6.7, 5.7}, 0.90, 2.0, false},
    {"ilford_hp5_plus_400", {5.5, 5.5, 5.5}, 0.31, 2.0, true},
    // P1a: Fujifilm Pro 400H measured BlueNeg dye-cloud structure.
    {"fujifilm_pro_400h", {5.9, 5.8, 5.25}, 1.0, 2.0, false},

    // Kodak C-41 still colour negatives
    {"kodak_ektar_100", {6.1, 5.8, 5.3}, 1.0, 2.0, false},
    {"kodak_portra_160", {6.1, 5.8, 5.3}, 1.0, 2.0, false},
    {"kodak_portra_400", {6.1, 5.8, 5.3}, 1.0, 2.0, false},
    {"kodak_portra_800", {6.1, 5.8, 5.3}, 1.0, 2.0, false},
    {"kodak_portra_800_push1", {6.1, 5.8, 5.3}, 1.0, 2.0, false},
    {"kodak_portra_800_push2", {6.1, 5.8, 5.3}, 1.0, 2.0, false},

    // Kodak VISION3 cinema negatives
    {"kodak_vision3_250d", {7.8, 6.7, 5.7}, 0.90, 2.0, false},
    {"kodak_vision3_200t", {7.8, 6.7, 5.7}, 0.90, 2.0, false},
    {"kodak_vision3_500t", {7.8, 6.7, 5.7}, 0.90, 2.0, false},

    // Fujifilm C-41 still colour negatives
    {"fujifilm_xtra_400", {5.9, 5.8, 5.25}, 1.0, 2.0, false},
    {"fujifilm_pro_160s", {5.9, 5.8, 5.25}, 1.0, 2.0, false},
    {"fujifilm_pro_800z", {5.9, 5.8, 5.25}, 1.0, 2.0, false},
    {"fujifilm_reala_ace", {5.9, 5.8, 5.25}, 1.0, 2.0, false},

    // B&W silver negatives (isotropic silver halide + exact Split Binomial-Poisson)
    {"kodak_tri_x_400", {5.8, 5.8, 5.8}, 0.33, 2.0, true},
    {"kodak_tmax_100", {4.6, 4.6, 4.6}, 0.26, 2.0, true},
    {"fujifilm_neopan_acros_100_ii", {4.5, 4.5, 4.5}, 0.255, 2.0, true},

    // Colour reversal / slide films
    {"kodak_ektachrome_100", {5.2, 4.9, 4.5}, 1.0, 2.0, false},
    {"fujifilm_provia_100f", {5.2, 4.9, 4.5}, 1.0, 2.0, false},
    {"fujifilm_velvia_100", {5.2, 4.9, 4.5}, 1.0, 2.0, false},
    {"kodak_kodachrome_64", {5.2, 4.9, 4.5}, 1.0, 2.0, false},
};

// P0-2: the density-dependent shape multiplier.  The table is the smoothed
// ratio (target vector sigma-D / the model's sigma-D) on a 0.1-density grid,
// normalised at D=1.0 and tapered to 1.0 over 0.3 density outside the
// datasheet's coverage.  Only the 50D entry is populated; everything else
// keeps the old shape.
struct StockGrainShape {
    const char* stock;
    double lut[3][27];
};

constexpr StockGrainShape kStockGrainShapes[] = {
    // P0-2: VISION3 50D measured RMS-vs-Density shape (TI-2657, normalized at D=1.0).
    {"kodak_vision3_50d",
     {{0.86, 0.73, 0.63, 0.75, 0.88, 0.99, 0.94, 0.91, 0.93,
       0.97, 0.98, 0.98, 0.96, 0.92, 0.90, 0.92, 0.90, 0.85,
       0.86, 0.90, 0.96, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00},
      {1.00, 1.02, 1.09, 1.16, 1.19, 1.14, 1.08, 1.04, 1.03,
       1.03, 1.05, 1.03, 1.01, 1.03, 1.06, 1.07, 1.17, 1.20,
       1.19, 1.15, 1.08, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00},
      {1.00, 1.01, 1.06, 1.12, 1.17, 1.15, 1.11, 1.07, 1.02,
       0.99, 0.97, 0.95, 0.83, 0.82, 0.83, 0.88, 0.91, 0.95,
       0.99, 1.00, 1.00, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00}}},

    // Phase 2: Kodak VISION3 250D (5207 p.4), 200T (5213 p.4), 500T (5219 TI-2647 p.4)
    // ECN-2 RMS-vs-Density curves normalized at D = 1.0 (index 10).
    {"kodak_vision3_250d",
     {{0.88, 0.84, 0.80, 0.82, 0.86, 0.91, 0.94, 0.96, 0.98,
       0.99, 1.00, 1.01, 1.00, 0.96, 0.91, 0.86, 0.81, 0.77,
       0.75, 0.76, 0.80, 0.86, 0.92, 0.97, 1.00, 1.00, 1.00},
      {0.96, 0.95, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00,
       1.00, 1.00, 1.02, 1.05, 1.09, 1.14, 1.18, 1.22, 1.26,
       1.28, 1.29, 1.27, 1.24, 1.19, 1.14, 1.08, 1.04, 1.01},
      {0.98, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00, 0.99, 0.99,
       0.99, 1.00, 1.01, 1.02, 1.03, 1.04, 1.05, 1.06, 1.06,
       1.06, 1.05, 1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00}}},

    {"kodak_vision3_200t",
     {{0.90, 0.86, 0.83, 0.84, 0.87, 0.91, 0.94, 0.96, 0.98,
       0.99, 1.00, 1.00, 0.98, 0.95, 0.91, 0.86, 0.82, 0.78,
       0.77, 0.79, 0.83, 0.88, 0.93, 0.97, 1.00, 1.00, 1.00},
      {0.95, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00,
       1.00, 1.00, 1.02, 1.05, 1.09, 1.13, 1.17, 1.21, 1.24,
       1.25, 1.24, 1.21, 1.17, 1.13, 1.09, 1.05, 1.02, 1.00},
      {1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 0.99, 0.99,
       0.99, 1.00, 1.01, 1.03, 1.05, 1.06, 1.07, 1.08, 1.08,
       1.07, 1.05, 1.04, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_vision3_500t",
     {{0.94, 0.92, 0.90, 0.91, 0.93, 0.96, 0.98, 0.99, 1.00,
       1.00, 1.00, 0.99, 0.96, 0.92, 0.87, 0.82, 0.78, 0.75,
       0.74, 0.76, 0.80, 0.86, 0.92, 0.96, 0.99, 1.00, 1.00},
      {0.98, 0.97, 0.97, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00,
       1.00, 1.00, 1.01, 1.03, 1.05, 1.06, 1.05, 1.02, 0.97,
       0.91, 0.86, 0.84, 0.86, 0.90, 0.94, 0.97, 0.99, 1.00},
      {1.02, 1.02, 1.02, 1.02, 1.01, 1.01, 1.01, 1.00, 1.00,
       1.00, 1.00, 1.01, 1.01, 1.02, 1.01, 0.99, 0.96, 0.92,
       0.88, 0.86, 0.87, 0.90, 0.94, 0.97, 0.99, 1.00, 1.00}}},

    // Kodak C-41 stills (E-4046 Ektar, E-4051 Portra 160, E-4040 Portra 400, E-4050 Portra 800,
    // E-7022 Gold 200; toe-rich fine/mid/fast sublayer transition anchored at D=1.0).
    {"kodak_ektar_100",
     {{0.85, 0.84, 0.84, 0.86, 0.89, 0.93, 0.96, 0.98, 0.99,
       1.00, 1.00, 0.99, 0.96, 0.92, 0.88, 0.84, 0.82, 0.82,
       0.85, 0.89, 0.93, 0.96, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.88, 0.87, 0.88, 0.90, 0.93, 0.96, 0.98, 0.99, 1.00,
       1.00, 1.00, 1.00, 0.98, 0.95, 0.91, 0.88, 0.86, 0.85,
       0.87, 0.90, 0.94, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.92, 0.92, 0.92, 0.94, 0.96, 0.98, 0.99, 1.00, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.97, 0.95, 0.93, 0.91, 0.91,
       0.92, 0.94, 0.96, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_portra_160",
     {{0.92, 0.90, 0.89, 0.90, 0.92, 0.94, 0.96, 0.98, 0.99,
       1.00, 1.00, 1.00, 0.98, 0.95, 0.91, 0.87, 0.84, 0.83,
       0.84, 0.87, 0.91, 0.95, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.93, 0.92, 0.92, 0.93, 0.95, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.97, 0.94, 0.91, 0.89, 0.88,
       0.89, 0.91, 0.94, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.96, 0.95, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.98, 0.96, 0.94, 0.93, 0.93,
       0.94, 0.95, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_portra_400",
     {{0.96, 0.95, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 0.99, 0.97, 0.94, 0.90, 0.86, 0.83, 0.81,
       0.82, 0.85, 0.89, 0.94, 0.97, 0.99, 1.00, 1.00, 1.00},
      {0.96, 0.95, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.96, 0.93, 0.90, 0.88, 0.87,
       0.88, 0.90, 0.93, 0.96, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.98, 0.98, 0.98, 0.98, 0.99, 0.99, 1.00, 1.00, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.98, 0.96, 0.94, 0.93, 0.93,
       0.94, 0.95, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_portra_800",
     {{1.02, 1.02, 1.02, 1.02, 1.03, 1.03, 1.02, 1.02, 1.01,
       1.00, 1.00, 0.98, 0.95, 0.91, 0.87, 0.83, 0.80, 0.79,
       0.80, 0.84, 0.88, 0.93, 0.97, 0.99, 1.00, 1.00, 1.00},
      {1.00, 1.00, 1.00, 1.00, 1.01, 1.01, 1.01, 1.01, 1.00,
       1.00, 1.00, 0.99, 0.97, 0.94, 0.90, 0.87, 0.84, 0.83,
       0.84, 0.87, 0.91, 0.95, 0.98, 1.00, 1.00, 1.00, 1.00},
      {1.02, 1.02, 1.02, 1.02, 1.01, 1.01, 1.01, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.98, 0.96, 0.93, 0.90, 0.89, 0.89,
       0.91, 0.93, 0.96, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_gold_200",
     {{0.94, 0.93, 0.93, 0.94, 0.95, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 0.99, 0.97, 0.94, 0.90, 0.86, 0.83, 0.82,
       0.84, 0.88, 0.92, 0.96, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.95, 0.94, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 1.00, 0.98, 0.96, 0.92, 0.89, 0.87, 0.86,
       0.88, 0.91, 0.94, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.98, 0.98, 0.98, 0.98, 0.99, 0.99, 1.00, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.98, 0.96, 0.94, 0.92, 0.91, 0.91,
       0.92, 0.94, 0.96, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_ultramax_400",
     {{0.98, 0.98, 0.98, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.96, 0.93, 0.89, 0.85, 0.82, 0.81,
       0.83, 0.87, 0.91, 0.95, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.98, 0.98, 0.98, 0.98, 0.99, 0.99, 1.00, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.98, 0.95, 0.92, 0.89, 0.87, 0.86,
       0.88, 0.91, 0.94, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00},
      {1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.98, 0.96, 0.93, 0.91, 0.90, 0.90,
       0.91, 0.94, 0.96, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    // Fujifilm C-41 stills (Pro 400H / Superia X-TRA 400): tighter dye-cloud couplers
    // hold flat midtone RMS and drop noticeably in dense highlights D > 1.4.
    {"fujifilm_pro_400h",
     {{0.95, 0.94, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 0.99, 0.97, 0.94, 0.90, 0.86, 0.83, 0.82,
       0.84, 0.87, 0.91, 0.95, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.96, 0.96, 0.96, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.97, 0.94, 0.91, 0.89, 0.88,
       0.89, 0.91, 0.94, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.98, 0.98, 0.98, 0.98, 0.99, 0.99, 1.00, 1.00, 1.00,
       1.00, 1.00, 1.00, 0.99, 0.98, 0.96, 0.94, 0.93, 0.93,
       0.94, 0.96, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00, 1.00}}},

    {"fujifilm_xtra_400",
     {{0.97, 0.97, 0.97, 0.97, 0.98, 0.99, 0.99, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.97, 0.94, 0.90, 0.86, 0.84, 0.83,
       0.85, 0.88, 0.92, 0.96, 0.98, 1.00, 1.00, 1.00, 1.00},
      {0.97, 0.97, 0.97, 0.97, 0.98, 0.98, 0.99, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.98, 0.96, 0.93, 0.90, 0.88, 0.88,
       0.89, 0.92, 0.95, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.99, 0.99, 0.99, 0.99, 0.99, 1.00, 1.00, 1.00, 1.00,
       1.00, 1.00, 0.99, 0.98, 0.96, 0.94, 0.92, 0.91, 0.91,
       0.93, 0.95, 0.97, 0.99, 1.00, 1.00, 1.00, 1.00, 1.00}}},

    // B&W silver-halide stocks (identical R=G=B rows): HP5+ / Tri-X cubic-grain
    // shows gently rising Siedentopf RMS through mid-densities while T-Max 100 / Acros II
    // tabular grains stay remarkably uniform from toe to high density.
    {"ilford_hp5_plus_400",
     {{0.94, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 0.99, 1.00,
       1.00, 1.00, 1.01, 1.02, 1.03, 1.04, 1.05, 1.05, 1.04,
       1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00},
      {0.94, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 0.99, 1.00,
       1.00, 1.00, 1.01, 1.02, 1.03, 1.04, 1.05, 1.05, 1.04,
       1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00},
      {0.94, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 0.99, 1.00,
       1.00, 1.00, 1.01, 1.02, 1.03, 1.04, 1.05, 1.05, 1.04,
       1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_tri_x_400",
     {{0.93, 0.93, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 1.02, 1.04, 1.06, 1.07, 1.08, 1.07, 1.05,
       1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00},
      {0.93, 0.93, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 1.02, 1.04, 1.06, 1.07, 1.08, 1.07, 1.05,
       1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00},
      {0.93, 0.93, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00,
       1.00, 1.00, 1.02, 1.04, 1.06, 1.07, 1.08, 1.07, 1.05,
       1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_tmax_100",
     {{0.88, 0.89, 0.90, 0.92, 0.94, 0.96, 0.97, 0.98, 0.99,
       1.00, 1.00, 1.00, 1.00, 0.99, 0.98, 0.97, 0.96, 0.95,
       0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.88, 0.89, 0.90, 0.92, 0.94, 0.96, 0.97, 0.98, 0.99,
       1.00, 1.00, 1.00, 1.00, 0.99, 0.98, 0.97, 0.96, 0.95,
       0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00},
      {0.88, 0.89, 0.90, 0.92, 0.94, 0.96, 0.97, 0.98, 0.99,
       1.00, 1.00, 1.00, 1.00, 0.99, 0.98, 0.97, 0.96, 0.95,
       0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00, 1.00}}},

    {"fujifilm_neopan_acros_100_ii",
     {{0.90, 0.91, 0.92, 0.93, 0.95, 0.96, 0.97, 0.98, 0.99,
       1.00, 1.00, 1.00, 0.99, 0.98, 0.97, 0.96, 0.95, 0.94,
       0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00},
      {0.90, 0.91, 0.92, 0.93, 0.95, 0.96, 0.97, 0.98, 0.99,
       1.00, 1.00, 1.00, 0.99, 0.98, 0.97, 0.96, 0.95, 0.94,
       0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00},
      {0.90, 0.91, 0.92, 0.93, 0.95, 0.96, 0.97, 0.98, 0.99,
       1.00, 1.00, 1.00, 0.99, 0.98, 0.97, 0.96, 0.95, 0.94,
       0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.00, 1.00}}},

    // E-6 Reversal / slide stocks: highlight clarity (D < 0.5) has minimal dye-cloud
    // granularity while dense shadows (D = 1.4..2.4) carry slightly more texture.
    {"fujifilm_velvia_100",
     {{0.78, 0.80, 0.83, 0.86, 0.89, 0.92, 0.95, 0.97, 0.98,
       0.99, 1.00, 1.02, 1.04, 1.06, 1.08, 1.09, 1.09, 1.08,
       1.07, 1.05, 1.04, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00},
      {0.80, 0.82, 0.85, 0.88, 0.90, 0.93, 0.95, 0.97, 0.98,
       0.99, 1.00, 1.02, 1.04, 1.06, 1.08, 1.09, 1.09, 1.08,
       1.06, 1.05, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00},
      {0.82, 0.84, 0.86, 0.89, 0.91, 0.93, 0.95, 0.97, 0.98,
       0.99, 1.00, 1.01, 1.03, 1.05, 1.06, 1.07, 1.07, 1.06,
       1.05, 1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00}}},

    {"fujifilm_provia_100f",
     {{0.80, 0.82, 0.85, 0.88, 0.90, 0.93, 0.95, 0.97, 0.98,
       0.99, 1.00, 1.02, 1.04, 1.06, 1.07, 1.08, 1.08, 1.07,
       1.06, 1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00},
      {0.82, 0.84, 0.86, 0.89, 0.91, 0.94, 0.96, 0.97, 0.98,
       0.99, 1.00, 1.02, 1.04, 1.05, 1.07, 1.08, 1.08, 1.07,
       1.05, 1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00},
      {0.84, 0.86, 0.88, 0.90, 0.92, 0.94, 0.96, 0.97, 0.98,
       0.99, 1.00, 1.01, 1.03, 1.04, 1.05, 1.06, 1.06, 1.05,
       1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00}}},

    {"kodak_ektachrome_100",
     {{0.80, 0.82, 0.85, 0.88, 0.91, 0.93, 0.95, 0.97, 0.98,
       0.99, 1.00, 1.02, 1.04, 1.06, 1.08, 1.09, 1.09, 1.08,
       1.06, 1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00},
      {0.82, 0.84, 0.86, 0.89, 0.91, 0.94, 0.96, 0.97, 0.98,
       0.99, 1.00, 1.02, 1.04, 1.06, 1.07, 1.08, 1.08, 1.07,
       1.05, 1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00},
      {0.84, 0.86, 0.88, 0.90, 0.92, 0.94, 0.96, 0.97, 0.98,
       0.99, 1.00, 1.01, 1.03, 1.04, 1.05, 1.06, 1.06, 1.05,
       1.04, 1.03, 1.02, 1.01, 1.00, 1.00, 1.00, 1.00, 1.00}}},
};

}  // namespace

void apply_stock_grain_structure(Params& p) {
    const char* off = std::getenv("SPK_GRAIN_STRUCTURE_OFF");
    const bool structure_off = off && std::string(off) != "0";
    const char* shape_off_env = std::getenv("SPK_GRAIN_SHAPE_OFF");
    const bool shape_off = shape_off_env && std::string(shape_off_env) != "0";
    p.film_render.grain.shape_active = false;
    for (const auto& shape : kStockGrainShapes) {
        if (p.film.info.stock == shape.stock || p.film.info.base_stock == shape.stock) {
            if (!shape_off) {
                p.film_render.grain.shape_active = true;
                for (int c = 0; c < 3; ++c)
                    for (int i = 0; i < 27; ++i)
                        p.film_render.grain.shape_lut[c][i] = shape.lut[c][i];
            }
            break;
        }
    }
    const auto configure_nps_and_layers = [&](bool is_bw_stock, bool off_hook) {
        if (off_hook) {
            set3(p.film_render.grain.clump_sigma_layers, 1.0, 1.0, 1.0);
            p.film_render.grain.nps_fine_weight = 1.0;
            p.film_render.grain.nps_fine_scale = 1.0;
            p.film_render.grain.nps_coarse_scale = 1.0;
        } else if (is_bw_stock) {
            set3(p.film_render.grain.clump_sigma_layers, 1.22, 1.00, 0.78);
            p.film_render.grain.nps_fine_weight = 0.82;
            p.film_render.grain.nps_fine_scale = 0.90;
            p.film_render.grain.nps_coarse_scale = 1.38;
        } else {
            set3(p.film_render.grain.clump_sigma_layers, 1.28, 1.00, 0.72);
            p.film_render.grain.nps_fine_weight = 0.72;
            p.film_render.grain.nps_fine_scale = 0.80;
            p.film_render.grain.nps_coarse_scale = 1.38;
        }
    };
    const auto& profile_structure = p.film.info.grain_structure;
    if (profile_structure.present) {
        if (structure_off) {
            p.film_render.grain.legacy_continuous = 1.0;
            configure_nps_and_layers(p.film.info.is_bw(), true);
            return;
        }
        configure_nps_and_layers(p.film.info.is_bw(), false);
        p.film_render.grain.folded_poisson = profile_structure.folded_poisson ? 2.0 : 0.0;
        p.film_render.grain.legacy_continuous = profile_structure.legacy_continuous ? 1.0 : 0.0;
        for (int c = 0; c < 3; ++c) {
            p.film_render.grain.clump_sigma_um[c] = profile_structure.clump_sigma_um[c];
            p.film_render.grain.particle_scale[c] *=
                profile_structure.amplitude_scale * profile_structure.amplitude_scale;
        }
        return;
    }
    for (const auto& row : kStockGrainStructures) {
        if (p.film.info.stock == row.stock || p.film.info.base_stock == row.stock) {
            if (structure_off) {
                p.film_render.grain.legacy_continuous = 1.0;
                configure_nps_and_layers(p.film.info.is_bw(), true);
                return;
            }
            configure_nps_and_layers(p.film.info.is_bw(), false);
            p.film_render.grain.folded_poisson = row.draw_mode;
            p.film_render.grain.legacy_continuous = row.legacy_continuous ? 1.0 : 0.0;
            for (int c = 0; c < 3; ++c) {
                p.film_render.grain.clump_sigma_um[c] = row.clump_sigma_um[c];
                p.film_render.grain.particle_scale[c] *= row.amplitude_scale * row.amplitude_scale;
            }
            return;
        }
    }
    configure_nps_and_layers(p.film.info.is_bw(), structure_off);
}

bool init_params(const std::string& resources_dir, const std::string& film_stock,
                 const std::string& print_stock, const Json& neutral_filters,
                 Params& out, std::string& error,
                 const std::vector<std::string>* extra_profile_roots) {
    if (!load_profile(resources_dir, film_stock, out.film, error, extra_profile_roots)) return false;
    if (!load_profile(resources_dir, print_stock, out.print, error, extra_profile_roots)) return false;
    // RFC-028: the DI's printing density is the film's own paper's. A film
    // with none named (the positives, which the DI ignores) falls back to the
    // session's paper so the profile is always loadable.
    const std::string di_paper = out.film.info.target_print.empty() ? print_stock
                                                                     : out.film.info.target_print;
    if (!load_profile(resources_dir, di_paper, out.di_paper, error, extra_profile_roots)) return false;
    out.film_stock = out.film.info.stock.empty() ? film_stock : out.film.info.stock;
    out.print_stock = out.print.info.stock.empty() ? print_stock : out.print.info.stock;
    return digest(out, neutral_filters, error);
}

}  // namespace spk
