// optical_dodge_burn.hpp -- WP-3E: the print-side optical dodge/burn map.
//
// A dodge/burn layer is a mask plus a stops value. The host turns the layer set
// into a single-channel float32 EV grid in the visible frame's normalised
// coordinates, and hands that grid to the engine before the print. The engine
// samples it inside the print chain between the paper exposure and the paper
// curve, so the paper's own H&D curve rolls the modulated exposure off; this
// host side never touches the pixels.
//
// Why a grid instead of packing a shader uniform per layer: the mask math is
// the same WP-3C coverage the local grade and `mask_preview` use, and a grid
// lets one 33 MP print read a bounded, tier-sized plane once. The engine's
// node is a plain `L + dEV*log10(2)`, so the grid is the whole wire.
//
// This header is the pure half: parse/coverage/grid/cache decisions, with no
// engine or host-context dependency, so `spk_host_optical_dodge_burn` can pin
// them without a GPU. The host glue (subject source, engine setter, reply
// stats) lives in mask_handlers.cpp's sync_optical_print_exposure().

#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "json.hpp"
#include "local_adjust.hpp"
#include "subject_mask.hpp"

namespace spkhost {

// The design's hard ceiling on either grid side (§4.3/§4.6). A longer side
// would spend host->GPU bandwidth on samples the print cannot resolve.
inline constexpr uint32_t kDodgeBurnMaxGridEdge = 4096;
// `io.preview_long_edge`'s documented default (engine.cpp kTiers), used when
// the session has not told us a preview resolution yet.
inline constexpr uint32_t kDodgeBurnDefaultPreviewEdge = 1600;

// Does any layer still move the paper exposure? A disabled layer or one at
// 0 EV changes no pixel, so the host must never inject (or keep) a map for it
// (design §3.5/§4.3 step 2).
bool dodge_burn_active(const std::vector<LocalLayer>& layers);

// True when an enabled, non-zero layer (or one of its boolean components) reads
// the subject matte. Only then may the host run the segmentation source.
bool dodge_burn_has_subject(const std::vector<LocalLayer>& layers);

// The tier's print long edge before the visible-frame aspect and the 4096
// ceiling are applied: `live` follows the session's preview_long_edge,
// `preview` is 3400, `full` is the frame's own long edge. 0 means "unknown" in
// `source_long_edge`/`preview_long_edge`; the documented defaults fill in.
uint32_t dodge_burn_tier_long_edge(const char* tier, uint32_t source_long_edge,
                                   uint32_t preview_long_edge);

// The Session's per-tier slot: 0 = live, 1 = preview, 2 = full, -1 = unknown.
int dodge_burn_tier_index(const char* tier);

// Identity of a rasterised grid for the per-tier cache: the layer set as the
// host received it, the subject matte identity (only when a subject layer is
// active, because the matte is the only part that depends on the frame's
// content), and the grid dimensions. Reordering JSON fields can only cause a
// redundant rasterisation; the engine's content hash still makes the setter a
// no-op, so a redundant send never invalidates the cached print.
std::string dodge_burn_grid_key(const std::string& layers_json, const std::string& subject_tag,
                                uint32_t gw, uint32_t gh);

// What the host last injected into one tier. `key` is empty until the first
// decision; `active` means the engine holds a non-zero grid for that tier.
struct PrintExposureMapState {
    std::string key;
    bool active = false;
};

struct DodgeBurnMapPlan {
    // Grid identity, valid for both an upload and a known no-op.
    std::string key;
    // The caller must call spk::view::set_print_exposure_map: with `ev.data()`
    // unless `clear`, in which case with `nullptr`.
    bool upload = false;
    bool clear = false;
    // The grid to upload; empty when `clear` or when the plan is a no-op.
    std::vector<float> ev;
    uint32_t gw = 0, gh = 0;
    // The tier's state after a successful upload (false for clear/no-op).
    bool active = false;
};

// Decides what this tier needs. Returns false with `error` only for the frozen
// subject failure: an active subject layer with no matte must abort the render,
// never inject a zero or fallback grid (design §4.3 step 3 / §5.5).
//
// `gw`/`gh` may be 0 when no layer is active. A cache hit does not rasterise.
// When the rasterised grid is all zeros (e.g. a brush layer with no strokes at
// a non-zero EV) the plan clears an existing map instead of uploading a 44 MB
// no-op; the key is still remembered so the next render does not rasterise
// again.
bool prepare_dodge_burn_map(const std::vector<LocalLayer>& layers, const SubjectMask& subject,
                            uint32_t gw, uint32_t gh, const std::string& layers_json,
                            const std::string& subject_tag, const PrintExposureMapState& state,
                            DodgeBurnMapPlan& plan, std::string& error,
                            double* raster_ms = nullptr);

// Records what the engine now holds. Call only after the setter succeeded (or
// when there was nothing to upload).
void commit_dodge_burn_map(const DodgeBurnMapPlan& plan, PrintExposureMapState& state);

// The engine reports flat parameters (`preview_long_edge`) and older paths may
// nest them under `io`; accept both and return 0 when neither is usable.
uint32_t preview_long_edge_of(const spk::Json& params);

}  // namespace spkhost
