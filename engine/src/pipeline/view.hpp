// Internal desktop view/export boundary. The public C result keeps its CPU
// ownership contract; this path retains the print on the device until the final
// display/file pixels are read once. Not part of the public engine ABI.
#pragma once
#include <cstddef>
#include <array>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>
#include "json.hpp"
#include "spektrafilm/spk_engine.h"

namespace spk::view {
enum class ProcessVersion : uint32_t { Encoded = 1, Linear = 2 };

// One boolean component of a PV2 mask. The operator lives in `combine`:
// 1 union, 2 intersect, 3 subtract (0 or absent = unused slot). It reuses the
// same 16-field shape record the primary mask uses, so linear, radial and brush
// components share one evaluator in the shader.
struct LocalComponent {
    uint32_t combine = 0;
    uint32_t kind = 0;
    bool invert = false;
    float x0 = 0.5f, y0 = 0.0f, x1 = 0.5f, y1 = 1.0f;
    float cx = 0.5f, cy = 0.5f, radius = 0.5f, radius_y = 0.0f;
    float angle = 0.0f;
    float feather = 0.35f;
    uint32_t mask_w = 0, mask_h = 0;
    std::vector<float> mask_data;
};

struct LocalLayer {
    uint32_t kind = 0; // 0=linear, 1=radial, 2=subject (SDF), 3=brush (weight)
    float x0 = 0.5f, y0 = 0.0f, x1 = 0.5f, y1 = 1.0f;
    float cx = 0.5f, cy = 0.5f, radius = 0.5f, radius_y = 0.0f;
    float angle = 0.0f;
    float feather = 0.35f;
    bool invert = false;
    float exposure_ev = 0.0f;
    float contrast = 0.0f;
    float saturation = 0.0f;
    float temperature = 0.0f;
    float tint = 0.0f;
    float highlights = 0.0f;
    float shadows = 0.0f;
    // Grade strength (1 = as drawn) and local monochrome.
    float opacity = 1.0f;
    float grayscale = 0.0f;
    // Range restrictions in the shader's units (see rangeWeight in
    // layer2_linear.slang): a luma window over log2(Y / midGrey) mapped
    // through [-6, +4] stops, and a circular hue window in degrees gated by a
    // saturation floor. The defaults select every pixel, so a layer written
    // before WP-3C keeps its previous behaviour.
    float luma_low = -0.25f, luma_high = 1.25f, luma_feather = 0.0f;
    float color_hue = 0.0f, color_tolerance = 0.0f, color_saturation = 0.0f;
    // Local clarity, -1..1: how much of the detail the clarity plane removed is
    // added back inside the mask.
    float clarity = 0.0f;
    uint32_t mask_w = 0, mask_h = 0;
    std::vector<float> mask_data;
    std::vector<LocalComponent> components;
};
enum class ResizeFilter { Mitchell, Lanczos3 };

struct Lut3DNode;
struct Request {
    std::shared_ptr<const Lut3DNode> look;
    ResizeFilter resize_filter = ResizeFilter::Mitchell;
    ProcessVersion process_version = ProcessVersion::Encoded;
    std::string tier = "full";
    Json adjustments = Json::object();
    Json geometry = Json::object();
    Json pair; // optional frozen per-hole print/grade layers and normalized source gates
    // Region of the final, native display grid. Never changes film or grade coordinates.
    struct { uint32_t x=0, y=0, width=0, height=0; } viewport;
    uint32_t long_edge = 0;  // after crop; zero retains native output size
    std::string target_space = "sRGB";
    bool export_intent = false; // File/proof semantics, incompatible with a viewport.
    bool output_gamut = false;  // Match the display target's output mapping without proofing.
    bool uses_output_transform() const {
        return process_version == ProcessVersion::Linear || export_intent || output_gamut;
    }
    bool rgba16 = false;
    bool linear_output = false; // RGB32F file output, or a display proof of that output.
    uint32_t output_channels = 4; // 3: encoder RGB; 4: display/public-style RGBA
    // A proof runs the exact file-size chain above before quantising to its
    // chosen depth, then downsamples on the GPU and converts for the display.
    // Zero disables proofing. The proof itself always returns RGBA8.
    uint32_t proof_long_edge = 0;
    uint32_t proof_bit_depth = 0; // 0 derives depth from the packed export type.
    std::string proof_display = "sRGB";
    bool cineon = false; // dedicated untagged DI: no Post-Dev or RGB output transform
    bool capture_linear_print = false; // live RGB32F before geometry and Layer 2
    // Layer 2's white-balance eyedropper (the host's `sample_linear_print`):
    // read one small patch of that same live print instead of the whole frame.
    // `sample_x`/`sample_y` index the print's own normalized frame (0..1, top
    // row first) and `sample_radius` is a radius in print pixels, so 2 asks for
    // the 5x5 mean the front end solves its temperature/tint from. The print is
    // the whole source at the live tier, before any crop, rotation or grade.
    bool sample_linear_print = false;
    double sample_x = 0, sample_y = 0;
    uint32_t sample_radius = 2;
    // Per-request source choice, not an engine parameter. Cineon rejects it.
    // The resident decode is graded/cropped normally; film caches stay intact.
    bool no_film = false;
    std::vector<LocalLayer> local_layers;
    // CPU fallback for proofing when the local grade cannot run on the GPU.
    // Receives target-linear RGB at file size, after the same base quantisation
    // as the CPU export fallback. Grade in place before proof statistics.
    std::function<void(float*, uint32_t, uint32_t)> proof_local_fallback;
    // Optional destination callback for direct GPU readback (e.g. into a
    // pre-acquired shared memory ring slot). Receives exact payload `bytes` and
    // 4-byte-padded Vulkan readback `padded_bytes`; return nullptr to fall back
    // to Result::pixels.
    using PixelSink = uint8_t* (*)(void* ctx, size_t bytes, size_t padded_bytes);
    PixelSink pixel_sink = nullptr;
    void* pixel_sink_ctx = nullptr;
};
struct Result {
    uint32_t width = 0, height = 0, source_width = 0, source_height = 0;
    // Tightly packed RGB/RGBA, 8-bit or little-endian 16-bit as requested.
    // No row padding or trailing GPU word padding is exposed to the caller.
    std::vector<uint8_t> pixels;
    bool used_pixel_sink = false;
    size_t pixel_bytes = 0;
    bool print_cached = false;
    // `sample_linear_print` only: the mean of the requested print patch in
    // linear ProPhoto RGB (signed values and above 1 pass through), the radius
    // actually used, and the print dimensions `sample_x`/`sample_y` resolved
    // against. `width`/`height` carry those print dimensions in this mode.
    std::array<double, 3> sample_rgb{};
    uint32_t sample_radius = 0;
    double print_ms = 0, post_ms = 0, readback_ms = 0, local_ms = 0;
    double film_ms = 0, print_stage_ms = 0, view_ms = 0, pack_ms = 0;
    uint32_t file_width = 0, file_height = 0;
    uint32_t moved_pixels = 0, clipped_pixels = 0, outside_pixels = 0;
    std::vector<uint8_t> preview_rgb; // dedicated DI's reduced sRGB second TIFF page
    uint32_t preview_width = 0, preview_height = 0;
};
bool render(spk_session* session, const Request& request, Result& result, std::string& error);
// Standalone GPU output-transform path for CPU-resident RGBA16 frames (e.g.
// `m_render` and `preview_stock_lut`), avoiding the per-pixel CPU CAM16-UCS loop.
bool transform_rgba16(spk_engine* engine, const uint16_t* rgba16,
                      uint32_t width, uint32_t height, uint32_t stride_px,
                      const std::string& source_space, const std::string& target_space,
                      bool rgba16_out, std::vector<uint8_t>& out_pixels, std::string& error);
// Current decoded source, before the film. No embedded camera JPEG and no
// display-space reinterpretation. The source stays resident on the device.
// WP-3E §5.2/§5.5: refused (`engine_error` at the host) while any tier carries
// an active dodge/burn grid -- this path precedes the paper curve, so the local
// exposure cannot be applied and must not be silently dropped. Clearing the
// maps restores the endpoint; a PV1 view never reaches it with a grid.
bool render_source(spk_session* session, uint32_t long_edge, const std::string& display,
                   Result& result, std::string& error);
struct SourceSample {
    std::array<double, 3> mean{}, minimum{}, maximum{};
    uint32_t samples = 0;
};
bool sample_source(spk_session* session, double x, double y, SourceSample& result, std::string& error);
// Host-worker safe point: release unused device scratch and transfer staging,
// without invalidating any source, negative or finished print. Returns only
// device-pool bytes (staging has its own Vulkan diagnostic accounting).
size_t trim_idle_memory(spk_engine* engine);

// Desktop batch residency only: preserve exact source/negative/print bytes on
// temporary disk storage while a different image uses the GPU. The session,
// parameters and pipeline RNG remain alive. No public C ABI entry is added.
// A host must resume before calling any source-touching public C operation;
// render() does so itself. A failed resume leaves the disk copy intact.
bool suspended(spk_session* session);
bool suspend(spk_session* session, std::string& error);
bool resume(spk_session* session, std::string& error);

// P2-2: packed uint16 Bayer input for Vulkan GPU demosaic + live white balance.
enum class BayerChromaMode { Off, Denoise, DenoiseAndDefringe };

struct BayerInput {
    const uint16_t* bayer = nullptr;
    uint32_t width = 0, height = 0;
    int flip = 0;
    std::array<uint8_t, 4> cfa{0, 1, 1, 2};
    std::array<float, 4> black{};
    std::array<float, 4> white{};
    std::array<float, 4> scale{};
    std::array<float, 9> camera_to_output{};
    float exposure_restore = 1.0f;
    bool headroom = false;
    bool half_size = false;
    ProcessVersion process_version = ProcessVersion::Encoded;
    BayerChromaMode chroma_mode = BayerChromaMode::Off;
};
spk_session* open_bayer(spk_engine* engine, const BayerInput& input,
                        const uint32_t* clipped, uint32_t clipped_words,
                        const char* params_delta_json, char** out_json);
bool has_bayer(spk_session* session);
// Map complete clipped 2x2 blocks from an oriented half image to native coordinates.
bool expand_bayer_clipping(uint32_t width, uint32_t height, int flip, std::vector<uint32_t>& mask);
// Upgrade the original, unmodified half-size source. Failure leaves it usable.
bool promote_bayer(spk_session* session, uint32_t& width, uint32_t& height, std::string& error);
bool rebalance_bayer(spk_session* session, const std::array<float, 4>& scale,
                     float exposure_restore, bool headroom, std::string& error,
                     ProcessVersion process_version = ProcessVersion::Encoded);

// P2-4: GPU optical lens correction (PA vignetting, distortion, TCA, auto-scale).
struct LensCorrectParams {
    int orientation = 1;
    uint32_t dist_model = 0; // 0=None, 1=Poly3, 2=Poly5, 3=PtLens, 4=Acm
    uint32_t tca_model = 0;  // 0=None, 1=Linear, 2=Poly3, 3=Acm
    uint32_t vig_model = 0;  // 0=None, 1=Pa/Acm
    float norm_scale = 1.0f;
    float norm_unscale = 1.0f;
    float center_x = 0.0f;
    float center_y = 0.0f;
    float inv_scale = 1.0f;
    std::array<float, 5> dist_terms{};
    std::array<float, 12> tca_terms{};
    std::array<float, 3> vig_terms{};
    std::array<float, 9> to_camera{1, 0, 0, 0, 1, 0, 0, 0, 1};
    std::array<float, 9> to_working{1, 0, 0, 0, 1, 0, 0, 0, 1};
};
bool correct_lens_gpu(spk_session* session, const LensCorrectParams& params, std::string& error);

// Pre-film non-destructive object removal patches (linear ProPhoto RGB + alpha in [0, 1]).
struct RetouchPatch {
    uint32_t x = 0, y = 0, w = 0, h = 0;
    std::vector<float> rgba;  // tightly packed w * h * 4
};
bool set_retouch_patches(spk_session* session,
                         const std::vector<RetouchPatch>& patches,
                         std::string& error);

// Snapshot of this tier before rasterising a stroke. A tier reset can drop
// the map independently of the host's last key. Zero sides mean no canvas
// was requested or Film Edge is off.
struct PrintExposureContext {
    uint32_t canvas_w = 0, canvas_h = 0;
    bool map_resident = false;
};
bool print_exposure_context(spk_session* session, const char* tier_name, bool need_canvas,
                            PrintExposureContext& out, std::string& error);

// WP-3E: the print-side optical dodge/burn map. One float32 EV grid per tier,
// in the visible frame's normalised coordinates -- crop, rotation, pair layout
// and flips already applied, exactly the frame a mask is drawn on. The engine
// keeps a persistent GPU copy; the next print of that tier samples it between
// print_exposure and print_curves, so the paper's own H&D curve rolls the
// modulated exposure off.
//
// A null `ev`, a zero `gw` or a grid with no non-zero cell clears the tier's
// map: "no local exposure" is not an active node, and the print keeps its fused
// exposure+develop path (byte-identical to a render with no dodge/burn at all).
// `gw, gh` are in 1..8192, every value must be finite (host clamps to +-4 EV;
// the engine still refuses a non-finite grid rather than paint NaN), and a grid
// identical to the one already stored is a no-op -- it does not throw away the
// tier's cached print.
// A grid that does change invalidates that tier's print cache but keeps the
// negative: the film did not change, so its grain is not re-rolled (Trap 1).
//
// There is no public C ABI for this: it is an internal spk::view entry, the
// same shape as set_retouch_patches.
bool set_print_exposure_map(spk_session* session, const char* tier,
                            const float* ev, uint32_t gw, uint32_t gh,
                            std::string& error);
bool read_source_roi(spk_session* session,
                     uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                     bool include_retouch,
                     std::vector<float>& out_rgb,
                     std::string& error);
}
