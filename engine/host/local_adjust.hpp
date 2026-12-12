// local_adjust.hpp -- local adjustments (masked grades) for the Windows host.
//
// The engine's Layer 2 grade (white balance, exposure, curves, colour balance,
// vignette) is applied on the GPU inside spk::view::render. Local adjustments
// are a host-side pass on the rendered pixels: the host decodes the finished
// frame to linear light, evaluates one mask per adjustment, applies the grade
// with that mask's weight, and re-encodes. Keeping the pass here means the
// engine ABI, the parameter schema and the macOS behaviour stay untouched.
//
// Coordinates are normalised over the rendered frame (after crop, rotation and
// pair layout), so a mask follows the output picture, not the sensor.

#pragma once

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"
#include "pipeline/view.hpp"
#include "subject_mask.hpp"

namespace spkhost {

struct BrushStroke {
    std::vector<std::pair<double, double>> points;  // normalised frame coordinates
    double radius = 0.04;                            // fraction of frame width
    double feather = 0.5;                            // fraction of the radius
    bool erase = false;
};

// One boolean component of a mask: the same shape fields the primary mask uses
// plus the operator that folds it into the layer's weight (1 union, 2
// intersect, 3 subtract). The layer keeps a single grade, so the components
// describe one region rather than a second adjustment.
struct LocalComponent {
    int op = 0;
    int kind = 0;
    bool invert = false;
    double x0 = 0.5, y0 = 0.0, x1 = 0.5, y1 = 1.0;
    double cx = 0.5, cy = 0.5, radius = 0.5, radius_y = 0.0;
    double angle = 0.0;
    double feather = 0.35;
    std::vector<BrushStroke> strokes;  // brush strokes, or subject refinement strokes
};

struct LocalLayer {
    int kind = 0;  // 0 = linear, 1 = radial, 2 = subject, 3 = brush
    // A disabled layer is not rendered at all (the GPU keeps its slots free)
    // and its mask preview is empty, so the eye is an exact off switch.
    bool enabled = true;
    // Linear gradient: the mask ramps from 0 at (x0,y0) to 1 at (x1,y1).
    double x0 = 0.5, y0 = 0.0, x1 = 0.5, y1 = 1.0;
    // Normalised centre and horizontal radius. A missing vertical radius uses the legacy aspect rule.
    double cx = 0.5, cy = 0.5, radius = 0.5, radius_y = 0.0;
    // Clockwise rotation in degrees (screen coordinates).
    double angle = 0.0;
    // Feather softens the mask edge; 0 is a hard edge. For a subject layer it
    // is the transition width as a fraction of the short side: the weight
    // ramps over +/- feather/4 around the segmentation's edge.
    double feather = 0.35;
    bool invert = false;
    // Grades. Exposure is in EV; the rest are -100..100 UI units.
    double exposure_ev = 0.0;
    double contrast = 0.0;
    double saturation = 0.0;
    double temperature = 0.0;  // positive = warmer
    double tint = 0.0;         // positive = magenta
    double highlights = 0.0;
    double shadows = 0.0;
    // Grade strength and local monochrome, 0..1.
    double opacity = 1.0;
    double grayscale = 0.0;
    // Range restrictions. `luma_low`/`luma_high`/`luma_feather` are fractions
    // of log2(Y / midGrey) over [-6, +4] stops, so the defaults (-0.25..1.25
    // with no feather) select every pixel and an older sidecar keeps its
    // previous result. `color_tolerance` of 0 disables the hue window.
    double luma_low = -0.25, luma_high = 1.25, luma_feather = 0.0;
    double color_hue = 0.0;          // degrees, 0..360
    double color_tolerance = 0.0;    // degrees of hue width, 0 = off
    double color_saturation = 0.0;   // saturation floor, 0..1
    // Local clarity, -1..1: how much of the detail a blurred copy of the frame
    // removed is added back inside the mask. Part of the PV2 pipeline.
    double clarity = 0.0;
    std::vector<LocalComponent> components;  // up to four, folded into the mask
    std::vector<BrushStroke> strokes;  // brush strokes or optional subject/background refinement strokes
};

// Parses `adjustments.localAdjustments`. An absent/empty array yields an empty
// list (the caller then skips the pass). Malformed layers are a bad request.
bool parse_local_layers(const spk::Json& adjustments, std::vector<LocalLayer>& out, std::string& error);

// WP-3E: parses `adjustments.opticalDodgeBurn` into the same LocalLayer record
// the local grade uses. The wire `ev` lands in `exposure_ev`; the grade-only
// fields (opacity, grayscale, luma/colour windows, clarity) are not read at
// all -- at this stage the pixels are log10(paper exposure) and have no luma or
// hue a window could gate on (design §4.1). Missing/empty is an empty list,
// malformed input is a bad request, and an `ev` that is not a finite number is
// rejected rather than silently zeroed (§5.5).
bool parse_dodge_burn_layers(const spk::Json& adjustments, std::vector<LocalLayer>& out,
                             std::string& error);

// Top-first UNORM8 coverage of one mask, independent of its colour grade.
std::vector<uint8_t> mask_coverage(const LocalLayer& layer, uint32_t w, uint32_t h,
                                   const SubjectMask& subject);

// WP-3E: rasterises the print-side optical dodge/burn EV grid -- one float32
// cell per visible-frame sample, `gw`x`gh`, visible-frame normalised
// coordinates. It reuses prepared_mask_weight(), so linear/radial/brush/
// subject shapes, feather, invert and boolean components are the same math as
// the local grade and mask_coverage() (design §4.1/§3.3). Cells are the
// double-precision sum of `ev_i * w_i` in layer order, clamped to +-4 EV and
// rounded to float32 once (§3.2/§3.6). Layers that are disabled or at `ev == 0`
// contribute nothing. Independent cells make the bytes identical for any
// worker count; `SPEKTRALAB_LOCAL_THREADS=1` forces the serial path.
void rasterize_print_exposure_grid(const std::vector<LocalLayer>& layers,
                                   const SubjectMask& subject, uint32_t gw, uint32_t gh,
                                   std::vector<float>& out);

// Applies the layers to a w*h*3 linear-light RGB buffer in place.  A non-empty
// `mask_key` lets the subject matte be reused across renders of the same frame
// and crop instead of rerunning the segmentation model for every slider move.
//
// Rows are independent, so the grade runs on several threads. A parallel run
// matches a one-thread run bit for bit. `SPEKTRALAB_LOCAL_THREADS` forces the
// count (1 is the serial path); unset uses the hardware count on frames of
// 32 rows and 65536 pixels or more, and one thread below that. Colour math is
// float; `SPEKTRALAB_LOCAL_GRADE=double` keeps the previous double path. Mask
// weights stay double either way.
struct LocalGradeTiming {
    double mask_ms = 0;
    double grade_ms = 0;
};

// `linear` selects the PV2 semantics: opacity, the range restrictions and the
// monochrome control are part of the single-source linear shader, and this
// function is its CPU reference. The default (false) is the encoded path the
// desktop still uses for PV1, which keeps its pre-WP-3C pixels exactly.
void apply_local_layers(float* rgb, uint32_t w, uint32_t h, const std::vector<LocalLayer>& layers,
                        const std::string& mask_key = {}, const SubjectSource* source = nullptr,
                        LocalGradeTiming* timing = nullptr, bool linear = false);

// Prepares GPU-side layer uniforms and pre-built subject/brush mask grids for
// spk::view::Request::local_layers. Returns false when the caller should fall
// back to apply_local_layers() on the CPU for PV1. PV2 requires these planes
// and uses the shared GPU grade even when a legacy debug switch requests CPU.
bool prepare_gpu_local_layers(const std::vector<LocalLayer>& layers,
                              uint32_t approx_w, uint32_t approx_h,
                              const std::string& mask_key,
                              const SubjectSource* source,
                              std::vector<spk::view::LocalLayer>& out,
                              double* mask_ms = nullptr,
                              spk::view::ProcessVersion version = spk::view::ProcessVersion::Encoded);

// Worker count for a row-parallel pass over `rows`*`cols` pixels.
// SPEKTRALAB_LOCAL_THREADS=1 forces the serial path; unset uses one thread
// below 32 rows or 65536 pixels and the hardware count above that.
unsigned local_worker_count(uint32_t rows, uint32_t cols);

}  // namespace spkhost
