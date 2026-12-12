// pipeline.hpp -- the render graph.
//
// A port of `runtime/pipeline.SimulationPipeline` plus the three stage objects
// and the node bodies `backends/metal/nodes.py` binds to them. The node order,
// the identity-pruning conditions and the labels are the reference's, because
// the labels are what per-node timings and a bisection over a regression are
// reported in.
//
// Two structural differences from the Python side, both deliberate:
//
// **No tap dictionary.** The Python topology is a general graph over named
// taps because it must support entering and leaving at any of them. Three
// entry/exit pairs are actually used -- RGB_IN -> CMY_FILM for the negative,
// CMY_FILM -> RGB_OUT for a reprint, RGB_IN -> RGB_OUT for a full render --
// so this exposes those three as `run_film` and `run_print` and keeps the
// order in code. Nothing is lost: the pruning decisions and the timings are
// the same.
//
// **Blur sigmas are computed per run, not per build.** The reference derives
// `lens_sigma` from `pixel_size_um` while building the topology, and
// `pixel_size_um` does not exist until the first render -- so
// `camera.lens_blur_um` is pruned unconditionally and has never done anything
// (verified: max |out(0) - out(50 um)| == 0.0 exactly). Here the pitch is a
// per-run argument, so the parameter works. That is a knowing divergence and
// the render-parity harness reports it as one.
#pragma once
#include <atomic>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include "blob.hpp"
#include "blur.hpp"
#include "cam16.hpp"
#include "colour.hpp"
#include "curves.hpp"
#include "diffusion_psf.hpp"
#include "digital_intermediate.hpp"
#include "hanatos.hpp"
#include "image.hpp"
#include "negative_hue.hpp"
#include "params.hpp"
#include "printing.hpp"
#include "strip.hpp"
#include "setup_cache.hpp"
#include "spectral.hpp"

namespace spk {

/// A frame's dimensions, as a type rather than two loose `uint32_t`s.
///
/// `film_prefix` takes this rather than `(frame_h, frame_w)` for the reason
/// step 4 named and could not yet enforce: a signature of plain integers lets a
/// *band's* height be passed where the frame's belongs, with no compiler
/// complaint and no failing test until a micrometre-specified effect is quietly
/// wrong. The film's pitch is `frame_long_edge`'s inverse and every grain size,
/// blur radius and diffusion length downstream is measured through it.
struct FrameShape {
    uint32_t h = 0;
    uint32_t w = 0;
    uint32_t long_edge() const { return h > w ? h : w; }
};

/// A full-width band of a frame: what the executor hands a node that can be
/// striped (RFC-020 §4.2's classes P, I, F, R).
///
/// **Not an `Image`, and not convertible to one.** A whole-frame node takes
/// `const Image&` and therefore *cannot* be handed a band by accident, which is
/// §4.5's offset trap closed by the compiler rather than by a comment asking
/// for care. A striped node takes `const Strip&` and reads `y0` because there
/// is nothing else to read.
///
/// `plane` is the band's **own** buffer -- `rows()` tall and tightly packed,
/// with `plane.w` the *frame's* width, because a band is full-width by
/// construction. It is a real buffer and not a view because `image.hpp` is
/// explicit that an `Image` has no stride and no padding, and every kernel's
/// indexing depends on that; the executor pays a row copy at each crossing
/// between a whole-frame node and a striped one instead of teaching every
/// kernel an offset.
///
/// `frame_h` is the frame's, **never the band's** -- that is the whole reason
/// it is a member and not derived from `plane.h`.
struct Strip {
    Image plane;
    uint32_t y0 = 0;
    uint32_t frame_h = 0;
    uint32_t rows() const { return plane.h; }
};

// A render's progress and its cancellation flag. `cancel` is read between
// nodes, so a cancelled render unwinds at a node boundary rather than being
// abandoned mid-kernel.
//
// `node_ms` is **empty unless `detailed` is set**, and that is a correctness
// choice rather than a saving. Dispatches batch into one command buffer and
// only the final flush waits, so a wall-clock timer around a node body
// measures how long it took to *encode* -- which came out at 0.003 ms for a
// full-frame matmul, three orders of magnitude below the truth. Reporting
// those as per-node render times would put a plausible, wrong number in front
// of anyone bisecting a slow frame.
//
// With `detailed`, each node flushes before its timer stops, so the numbers
// are real GPU time and the batching is given up for the run. Set
// `SPEKTRAFILM_NODE_TIMINGS=1` to ask for it.
struct Progress {
    std::string progress_id;
    int total_nodes = 0;
    int fired = 0;
    std::string stage = "queued";
    std::atomic<bool> cancelled{false};
    bool done = false;
    bool detailed = false;
    std::unordered_map<std::string, double> node_ms;

    bool is_cancelled() const noexcept { return cancelled.load(std::memory_order_acquire); }
    void request_cancel() noexcept { cancelled.store(true, std::memory_order_release); }
    void reset(std::string id = {}) {
        progress_id = std::move(id);
        total_nodes = 0;
        fired = 0;
        stage = "queued";
        cancelled.store(false, std::memory_order_release);
        done = false;
        detailed = false;
        node_ms.clear();
        auto_exposure_ev.reset();
        strips.clear();
        memory_pressure_critical = false;
    }
    // The EV the auto-exposure node applied to this render's negative;
    // empty with the meter off. `spk_progress` reports it (RFC-015 P.1), so a
    // harness can hold every tier to the same number.
    std::optional<double> auto_exposure_ev;
    // RFC-020 §4, step 4: one entry per segment the striped executor ran, with
    // the plan it built and the passes it executed. Both, because they can
    // disagree and that disagreement is a different bug from a wrong plan -- a
    // plan nothing runs is a plan nothing tested.
    //
    // Per segment rather than per render, because a `spk_render` runs two
    // (film then print) and one counter for both would make "the passes equal
    // the plan's length" unassertable, which is the whole reason it is
    // reported.
    //
    // **Not an answer to §10.4.** That question is whether strips should
    // change the *granularity a progress bar sees* (`fired`/`total_nodes`);
    // this is the plan the run used, reported for inspection. Nothing here
    // changes how often progress moves.
    struct StripRun {
        std::string stage;              // "film" or "print"
        std::vector<StripSpan> plan;
        /// Strip passes over a **band-able** run. Zero when the segment has
        /// none, which is honest rather than a failure: a stage that needs the
        /// whole plane is not run per strip, so there is no pass to count.
        uint32_t passes = 0;
        /// Band runs in this segment, and the crossings they cost: **two per
        /// run** -- one slice into it, one assembly out of it. A run has both
        /// ends in a plane even when it starts at the segment's input or ends
        /// at its output, which is the part that has been dropped twice now,
        /// once in each direction (`couplers -> grain` counted as a copy when
        /// both are whole, then print's entry and final assembly counted as
        /// neither).
        ///
        /// Counted **per run, not per strip**: the number under discussion is
        /// the number of places a plane and a band meet, and it does not grow
        /// with the plan's length. The `log_e_film` field a film crossing
        /// carries when it is live is a *separate* fact -- it is the second
        /// plane §4.4 does not know about -- and is deliberately not folded in
        /// here, because a count that mixes the two is the count that keeps
        /// slipping.
        uint32_t runs = 0;
        uint32_t crossings = 0;
        /// The stages this segment executed, in order, each with its kind.
        /// Reported so the *plan* and the *execution* can be held together:
        /// with the kinds visible, a caller can check that every strip pass
        /// belongs to a band-able run and that the runs are where the chain
        /// says they are. It is not a drift check between two orderings --
        /// there is only one, the stage table, walked by both paths.
        struct StageRun {
            std::string name;
            /// The table's class for this stage: a property of the code, the
            /// same on every run of every frame.
            std::string stage_class;
            /// What this run resolved to. False for a `Neighbourhood` stage
            /// whose demand came back `carried`, or whose halo was wider than
            /// the plane -- and that distinction is the difference between "the
            /// mode saved nothing because the code cannot" and "because these
            /// parameters cannot", which is what a user's report needs.
            bool band_able = false;
            /// **Why**, in one word, because `band_able == false` cannot tell
            /// two very different things apart:
            ///
            ///   * `"banded"` -- ran once per strip, with `halo` rows of
            ///     context;
            ///   * `"swept"` -- a neighbourhood stage whose recurrence is over
            ///     the plane (some active channel is IIR), so it runs whole and
            ///     is **already minimal**: class R removed its transposes for
            ///     every render, mode or no mode. Not a saving the mode is
            ///     missing;
            ///   * `"whole"` -- cannot be striped at all: `geometry`, `boost`,
            ///     and the nodes this RFC has not reached.
            ///
            /// The third is a gap and the second is not, and a reader deciding
            /// whether the mode is doing its job needs to know which.
            std::string resolution;
            /// The context this stage actually executed with, in rows each
            /// side: **the run's halo**, which is the sum of the run's stages'
            /// demands and not any single stage's. Reported per stage rather
            /// than per run because a run has no name of its own, and because
            /// a reader checking the sum against a stage's own radius is
            /// checking the one thing that can be silently too small.
            uint32_t halo = 0;
            /// For a `"swept"` stage: the rows its sweeps covered, in the order
            /// the sweeps ran, and how many launches that took. **Filled by the
            /// blurs that launched them, never copied from the executor's
            /// plan** -- the plan is about bands and a swept pass makes none --
            /// so a reader can see what the stage did rather than what it was
            /// handed.
            std::vector<StripSpan> swept;
            uint32_t launches = 0;
        };
        std::vector<StageRun> stages;
    };
    std::vector<StripRun> strips;
    // RFC-020 §3.2: a critical memory-pressure event had arrived when this
    // render started. It changes nothing -- a render already encoded cannot be
    // made smaller, which is what §4's striped mode is for -- so it is read,
    // reported by `spk_progress`, and no more.
    bool memory_pressure_critical = false;
};

// RFC-015 §2.3: what each of the four exposure intents would choose, all from
// one sample. `solve` reports them together so a UI can show what each mode
// does without four round trips, and they are computed from one Y vector
// because the trim and the percentiles are shared.
struct ExposureEvs {
    double balanced = 0.0;
    double center = 0.0;
    double protect_highlights = 0.0;
    double protect_shadows = 0.0;
    double p5 = 0.0, p995 = 0.0;
    // The three legacy meters, from the same sample (RFC-015 P.1): a session
    // caches all seven, so a method change does not re-meter.
    double center_weighted = 0.0;
    double average = 0.0;
    double median = 0.0;
    /// The EV for a method by its wire name.
    double of(const std::string& method) const;
};

// The two matrix conventions the transferred kernels use, named so they cannot
// be confused again (AGENTS.md trap 20). Defined in `pipeline.cpp` beside the
// comment that says why there are two; declared here because
// `spk_output_transform` marshals the same CAM16 block out over the ABI and
// must call the same helper rather than re-spell the orientation.
void row_major(const Mat3& m, double out[9]);
void transposed(const Mat3& m, double out[9]);

// The transfer-function modes, as `shaders/nodes.metal` numbers them: 0 sRGB
// (and Display P3), 1 ProPhoto RGB, 2 Adobe RGB (1998), 3 BT.709/BT.2020,
// 4 identity (the ACES spaces).
//
// One definition, called by `Pipeline::build` for the session's input and
// output spaces and by `spk_output_transform` for both ends of the transform
// the app runs. The kernels read this number and nothing else about the space,
// so two copies of this mapping would be two chances for a picture to be
// decoded with one curve and encoded with another.
uint32_t cctf_mode_for(const std::string& colour_space);

// RFC-032 §27: every random and geometric choice of one overscan render,
// drawn once per run from the seeds (`overscan.cpp`). Film millimetres: `s`
// along the film, `t` across, `t = 0` at the first long edge.
struct OverscanLayout {
    bool valid = false;
    std::string format;
    double px = 0.0;                      // mm per pixel (the frame's pitch)
    uint32_t frame_w = 0, frame_h = 0;
    uint32_t canvas_w = 0, canvas_h = 0;
    bool vertical = false;                // the film runs along the image's y axis
    double gate_s0 = 0, gate_t0 = 0, gate_along = 0, gate_across = 0;
    double pair_adv = 0;                  // > 0: a half-frame pair, the same gate again this far along
    double corner = 0, penumbra = 0;
    double wob_a[4][3] = {{0}}, wob_ph[4][3] = {{0}};
    double film_w = 0;
    double A[4] = {1, 0, 0, 1};           // canvas mm (about its centre) -> film mm
    double cu = 0, cv = 0, cs = 0, ct = 0;
    double scan_rot = 0;
    bool perforated = false;
    double perf_pitch = 0, perf_w = 0, perf_h = 0, perf_edge = 0, perf_r = 0, perf_phase = 0;
    double fog_amp = 0, fog_width = 0.5, fog_period = 8.0;
    uint32_t fog_seed = 0;
    struct Leak { double s = 0; int side = 0; double amp = 0, sig_s = 1, sig_t = 1; };
    std::vector<Leak> leaks;
    double fog_rgb[3] = {1, 1, 1}, date_rgb[3] = {1, 1, 0}, edge_rgb[3] = {1, 1, 0};
    double hole_cmy[3] = {0, 0, 0};
    double flare_amp = 0, flare_width = 0.05;
    // API-SPEC §21.4, macOS 2.x: the picture's cos^n falloff over the gate.
    // `falloff` is the amount (0 = off), `falloff_f` the format's normal lens
    // (mm, the axis the angle is taken from), `falloff_n` the camera's own
    // exponent, drawn from the camera seed (3.8-4.2, about cos^4).
    double falloff = 0.0, falloff_f = 50.0, falloff_n = 4.0;
    // RFC-032 §29: the gate's own shape -- corner radii (s-,t-), (s+,t-),
    // (s+,t+), (s-,t+); convex quads added to (+1) or cut from (-1) the
    // opening, film mm; the machined edge's roughness.
    std::string gate_family;
    double gate_r[4] = {0, 0, 0, 0};
    struct Quad { double pts[8] = {0}; double round = 0; double sign = 1; };
    std::vector<Quad> quads;
    double rough_amp = 0, rough_period = 0.15;
    uint32_t rough_seed = 0;
    double top_recess = 0;                // how far the t- side's middle sits back from its ears (shouldered)
    bool holes_light = false;
    bool carrier_open = false;            // past the film's long edges: the scan's light, not a black carrier
    bool carrier_none = false;            // no carrier: the canvas ends at the film's edge
    double light_rgb[3] = {1, 1, 1};      // the backlight through the scan, linear output RGB
    double light_fall = 0, light_dir = 0; // the light panel's falloff across the canvas
    uint32_t perf_seed = 0;               // per-hole punch tolerances, burrs, wall slant
    // RFC-032 §31: the base's thickness at a perforation's cut wall
    double wall_t = 0.13;                 // base thickness, mm
    double wall_tilt[2] = {0, 0};         // the scan's viewing tilt, tan(angle) along (s, t)
    double wall_parallax = 0;             // 1 / the scan's viewing distance, 1/mm
    double base_rgb[3] = {1, 1, 1};       // the base's transmittance colour, linear output RGB
    double wall_glow = 0;                 // black holes: the wall's rim brightness
    double wall_scatter = 0.02;           // light scattered in the base widens the wall, mm
};

enum class PrintOutput {
    Configured,
    // Scanner-linear working RGB after EDR. The consumer owns gamut and CCTF.
    WorkingLinear,
};

class Pipeline {
public:
    Pipeline(gpu::Gpu* gpu, const Colour* colour, const Blob* blob, SetupCache* cache)
        : gpu_(gpu), colour_(colour), blob_(blob), cache_(cache), blur_(gpu) {}
    // No destructor: every buffer it owns is a counted handle.

    // Bake everything that does not depend on a pixel or on the frame's size.
    // Expensive: the tc_lut is a 192x192x81 contraction and the C_max table is
    // 46,080 bisections, which is why `warm_up` exists to pay it early.
    bool build(const Params& params, std::string& error);

    /// The effective DIR coupler amount as a fraction of the requested value.
    /// 1.0: applied as requested. <1.0: the monotone guard trimmed it.
    double coupler_monotone_scale() const { return coupler_monotone_scale_; }

    // RFC-032 §27: the film canvas's layout for the frame a negative was made
    // from, set before a print run that may not follow this pipeline's own
    // film run -- a reprint after a print-layer rebuild, or of another tier's
    // negative. The layout is drawn from the seeds, the frame's size and the
    // pitch, so making it again is making the same one. `overscan_frame` is
    // the frame the last film run laid out (zero without overscan), which is
    // what the caller keeps beside the negative. Call the setter after
    // `set_source_long_edge`.
    void overscan_frame(uint32_t& frame_w, uint32_t& frame_h) const;
    std::string overscan_geometry_json() const;
    bool set_overscan_frame(uint32_t frame_w, uint32_t frame_h, std::string& error);
    // The film's pixel pitch, from the frame this pipeline is about to render.
    //
    // It must be set before *any* run, not just before `run_film`, and that is
    // the whole reason it is a separate call. `set_params` replaces the
    // pipeline for anything outside `LIVE_MUTABLE`, but only a *shoot*-layer
    // change drops the cached negative -- so a print-layer rebuild
    // (`scanner_lens_blur`, `output_color_space`, the filter pack, twelve
    // fields in all) left a fresh pipeline reprinting a negative it had never
    // rendered, with no pitch and no way to get one.
    //
    // `frame_long_edge` is the frame's **own** long edge, and it is the
    // reference the output-pixel parameters are measured against: they are
    // pixels at the full tier, so a smaller tier gets the same *fraction of
    // the frame* (see `node_unsharp`). Both are set at every render, so a
    // rebuilt pipeline cannot miss either.
    void set_source_long_edge(uint32_t long_edge, uint32_t frame_long_edge);
    // Film Edge/date frame a physically cropped source, like Mac cutSource.
    void set_source_shape(uint32_t w, uint32_t h, uint32_t full_w, uint32_t full_h);
    bool full_output_size(uint32_t w, uint32_t h, uint32_t& out_w, uint32_t& out_h,
                          std::string& error);

    // `Tap.RGB_IN` -> `Tap.CMY_FILM`. `out` is the developed negative.
    bool run_film(const Image& in, Image& out, Progress* progress, std::string& error);
    // `Tap.CMY_FILM` -> `Tap.RGB_OUT`.
    bool run_print(const Image& cmy, Image& out, Progress* progress, std::string& error,
                   PrintOutput output = PrintOutput::Configured);

    // The reference's per-input meter: what `preprocess.auto_exposure` does
    // when no session EV was set (a standalone pipeline, `warm_up`), on a
    // 256 px stride sample (`small_preview`) or, with `stride` false, on the
    // whole input. A session meters with `measure_meter_evs` instead.
    bool measure_exposure_ev(const Image& in, double& ev, std::string& error, bool stride = true);

    // RFC-015 P.1: the session's one meter of the frame. `in` is the frame at
    // the meter's own resolution; this runs the node's own upstream nodes on
    // it (input_cast, decode_input, geometry), reads the whole image back and
    // returns all seven methods' EVs. Leaves the pipeline's pitch as it was.
    bool measure_meter_evs(const Image& in, ExposureEvs& out, std::string& error);
    void update_protection(ExposureEvs& evs) const;

    // RFC-024: the mask this print would apply, as the delta in stops at each
    // cell of its analysis grid (`gw` x `gh`, row-major, the frame's own
    // aspect). Empty with the mask off. Runs the analysis only -- no print --
    // and leaves the pipeline's print state as it was.
    bool contrast_mask_field(const Image& cmy, std::vector<float>& delta, uint32_t& gw,
                             uint32_t& gh, std::string& error);

    // RFC-023 §9.1: the scene on Scene Latitude's own axis -- stops of the
    // node's norm relative to the metered mid-grey -- for every pixel of `in`
    // (the frame at the meter's resolution) after the node's upstream nodes
    // and the auto-exposure gain `ev`. Leaves the pipeline's pitch as it was,
    // as `measure_meter_evs` does.
    bool scene_latitude_sample(const Image& in, double ev, std::vector<double>& E,
                               std::string& error, const double* region = nullptr);

    // The EV the auto-exposure node applies instead of metering its own
    // input. The session sets it before every film render, so every tier is
    // exposed alike; empty (a standalone pipeline, `warm_up`) meters the
    // input as the reference does.
    void set_auto_exposure_ev(std::optional<double> ev) { injected_ev_ = ev; }
    // What the node applied in the last `run_film`; empty with the meter off.
    std::optional<double> last_auto_exposure_ev() const { return last_ae_ev_; }

    // The frame's own long edge, in pixels: the reference the output-pixel
    // parameters are expressed against.
    uint32_t frame_long_edge_ = 0;

    // --- RFC-020 §4: the striped execution (step 4: every node whole-frame) --

    /// One stage: a **contiguous run** of the chain that shares a class
    /// (§4.2). Stages exist because a class boundary is where the executor has
    /// to convert between a band and the plane -- and the run is contiguous
    /// because the chain's order is the reference's. Grouping by class across
    /// a whole-frame node would mean reordering nodes, which changes the
    /// picture: `lens_blur` and `halation` sit *between* `boost` and
    /// `expose_log` in the film chain, so the pointwise nodes are two stages
    /// and not one.
    /// What a stage reads and writes. **Not one image: the film chain is not
    /// a straight line.** `log_e_film` is produced by `film_log_and_curves`
    /// and read twice -- by `film_curves` inside that stage and by
    /// `film_couplers` afterwards -- so a stage cannot be a one-in-one-out
    /// function. Threading the struct also means a crossing between a band run
    /// and a whole-frame stage has to copy every *live* field, not just `cur`.
    struct Chain {
        Image cur;         // the running image: each stage's input and output
        Image log_e_film;  // film only: live from `log_and_curves` to `couplers`
        PrintOutput print_output = PrintOutput::Configured;
    };

    // **A step 6 consequence, written down where the crossings are.** At the
    // `film_log_and_curves -> film_couplers` crossing, `cur` *and* `log_e_film`
    // must be planes at the same moment, so that boundary holds one more full
    // plane than §4.4's memory table accounts for -- its nine-plane count was
    // built from a straight-line reading of the graph, and §4.2's table reads
    // every node as one-in-one-out, which only `node_dir_couplers` is not. At
    // 102 MP that is 1.22 GB at a crossing the estimate does not know about.
    // Step 5 does not care (everything is whole-frame); step 6's measurement is
    // where to look for it.
    //
    /// A stage's demand is its blurs' demand: `Blur::Demand` is the type the
    /// FIR/IIR rule produces, and re-spelling it here would be a second place
    /// the crossover lives.
    ///
    /// **It is resolved from this run's parameters rather than read from the
    /// table**, because F and R are not node properties: they are the two
    /// branches of one blur call, chosen per channel by sigma (`sigma < 3.0` is
    /// FIR, `>= 3` the YvV IIR). Halation's three channels routinely straddle
    /// the crossover, so "is this stage band-able" is a question about the run,
    /// and a table cannot answer it: the same `film_blurs` is strippable at
    /// `lens_blur_um = 4` and whole-frame at `lens_blur_um = 40`.
    ///
    /// A `carried` demand is the escape hatch doing its job (§4.6): the stage
    /// declares itself whole-frame for this run and the mode simply saves less.
    /// That is exact rather than approximate, and it stays exact until step 6's
    /// R half replaces it with the carried state.
    enum class StageClass {
        /// Band-able with no boundary maths at all: RFC-020's class P, and
        /// class I once §4.5's global-row offset is plumbed through to the
        /// kernels (step 6's second half).
        Pointwise,
        /// Band-able when `demand` says every active channel takes the FIR
        /// branch, with `demand.halo` rows of context. Otherwise whole-frame.
        Neighbourhood,
        /// Never band-able: `geometry` (a rotated source rect), `boost` (an
        /// image-global reduction), and every node this RFC has not striped.
        Whole,
    };

    struct Stage {
        const char* name;
        /// **The class is a property of the code and does not vary between
        /// runs.** `demand` below is what varies, and the two must stay
        /// distinguishable: a stage wrongly marked here can otherwise hide
        /// behind "it resolved to whole for that run", which a reader cannot
        /// tell apart from a legitimate IIR resolution. So `spk_progress`
        /// reports both -- this, pinned by the harness, and the resolved
        /// `band_able`, which explains the run.
        StageClass klass;
        // Transfer the chain so a stage can release its last-use inputs.
        bool (Pipeline::*run)(Chain, Chain&, std::string&);
        /// Non-null exactly for `Neighbourhood` stages. Called once per run,
        /// before any strip executes, because the answer decides the plan's
        /// crossings -- a demand consulted mid-run would be a crossing chosen
        /// after the copy it governs.
        Blur::Demand (Pipeline::*demand)() const;
    };
    static const Stage kFilmStages[];
    static const size_t kFilmStageCount;
    static const Stage kPrintStages[];
    static const size_t kPrintStageCount;

    // The stages, in chain order. Each one is a contiguous run of the nodes
    // the segment used to call inline, and the un-stripped path calls them in
    // this order exactly as it called the nodes -- which is what keeps the
    // two paths' sequences comparable, and the drift witnesses in
    // `strip_executor.py` exist because they are still two encodings of one
    // order.
    bool film_scale_and_expose(Chain in, Chain& out, std::string& error);
    bool film_boost(Chain in, Chain& out, std::string& error);
    bool film_overscan(Chain in, Chain& out, std::string& error);
    bool film_blurs(Chain in, Chain& out, std::string& error);
    bool film_log_and_curves(Chain in, Chain& out, std::string& error);
    bool film_couplers(Chain in, Chain& out, std::string& error);
    bool film_grain(Chain in, Chain& out, std::string& error);
    bool print_spectral(Chain in, Chain& out, std::string& error);
    bool print_glare(Chain in, Chain& out, std::string& error);
    bool print_linear(Chain in, Chain& out, std::string& error);
    bool print_scan_finish(Chain in, Chain& out, std::string& error);
    bool print_output(Chain in, Chain& out, std::string& error);

    /// §7's **one policy call site**, called from exactly one place
    /// (`strip_plan`). RFC-020's body is constant: the caller's requested
    /// height, or the whole plane when it asked for none. RFC-021 replaces
    /// this body with one that derives the height from `budget_bytes` -- and
    /// because the budget is already a parameter, that is a new body and no
    /// new ABI field.
    ///
    /// `node_count` and `budget_bytes` are accepted and unused on purpose
    /// (§7: recorded in RFC-020, varied in RFC-021). Do not grow a second
    /// caller, and do not key anything on the height this returns.
    static uint32_t choose_strip_height(uint32_t plane_h, uint32_t node_count,
                                        size_t budget_bytes, uint32_t requested_rows);

    /// The plan itself: contiguous, full-width, covering `[0, plane_h)` once.
    /// Built by the executor before it runs, and reported through
    /// `Progress::strip_plan`, because a plan nothing asserts on is a plan
    /// that can be off by a row and still hash green -- with every node
    /// whole-frame the arithmetic cannot notice.
    std::vector<StripSpan> strip_plan(uint32_t plane_h) const;

    /// What a band read actually took: the strip it is *for*, and the rows it
    /// actually holds, which are the strip's plus `halo` each side **clamped to
    /// the plane**. One type rather than loose `uint32_t`s for §4.5's reason --
    /// this pair has to agree with itself at the write-back, and a pair of
    /// integers is exactly the shape that lets them drift one apart.
    struct BandRead {
        StripSpan span;      ///< the strip this band is for
        uint32_t y0 = 0;     ///< the band's first row, in the plane
        uint32_t rows = 0;   ///< rows the band holds, after clamping
        uint32_t offset() const { return span.y0 - y0; }
    };

    /// Copy a band's rows out of a whole plane, into a band-sized buffer.
    /// The copy is the price of `image.hpp`'s no-stride contract, paid once per
    /// live field at each crossing where the kind changes.
    ///
    /// `halo` is the run's context, in rows, and it is **clamped at the plane's
    /// own edges**. That clamping is what makes the existing FIR kernel exact
    /// on a band without changing a line of it: an interior band's kept rows
    /// never reflect inside the band's own support, and an edge band's buffer
    /// edge *is* the plane's edge, where the kernel's `reflect_index` over the
    /// band's smaller `nlim` lands on the same source row as the full plane's
    /// would. Nothing here approximates anything.
    bool band_from(const Image& plane, const StripSpan& span, uint32_t halo, BandRead& read,
                   Image& out, std::string& error);
    /// And back: the strip's rows -- not the band's, which are the strip's plus
    /// the halo -- into the plane at the band's own offset.
    bool band_into(const Image& band, const BandRead& read, Image& plane, std::string& error);

    /// Walk a stage table over a plan: a band-able run once per strip, a plane
    /// stage once for the frame, and the **crossings derived from the kinds**
    /// rather than listed beside the chain -- so `choose_strip_height` stays the
    /// only place a size is chosen, which is what §7 owes RFC-021.
    bool run_stages_striped(const Stage* stages, size_t count, Chain& chain,
                            const std::vector<StripSpan>& plan, Progress::StripRun& report,
                            std::string& error);

    /// `run_film` / `run_print` with the striped executor in place of the
    /// single pass. What each pass actually *computes* is the same graph in
    /// step 4 (every node declares itself whole-frame), so a pass has no
    /// band-local work; that redundancy is what makes the seed hoist testable
    /// and it is a scaffold, not the shipping shape. §4.4's topology is
    /// strip-outer within segments, with whole-frame nodes materialised once
    /// per run at a segment boundary -- step 5's shape, not this one.
    bool run_film_striped(const Image& in, Image& out, Progress* progress, std::string& error);
    bool run_print_striped(const Image& cmy, Image& out, Progress* progress, std::string& error,
                           PrintOutput output = PrintOutput::Configured);

    // The film's pixel pitch for the frame most recently run through
    // `run_film`, in micrometres. Grain, halation and the DIR-coupler
    // diffusion are all specified in micrometres and converted with it.
    double pixel_size_um() const { return pixel_size_um_; }

    const Params& params() const { return params_; }
    // The live-mutable print fields (`print_exposure`, the filter shifts,
    // `preflash_exposure`) are written straight onto the baked copy; the print
    // side re-derives its cheap constants every run, exactly as the reference
    // does, because the service mutates them between renders.
    void apply_live_delta(const Json& delta) { apply_delta(params_, delta); }

    int node_count() const { return node_count_; }

    // --- WP-3E: optical dodge/burn ---------------------------------------
    // The paper exposure's local multiplier, between `print_exposure` and
    // `print_curves`. `map` is the session's per-tier float32 EV grid, in the
    // **visible frame's** normalised coordinates (the same frame
    // `localAdjustments` masks are drawn on); this Pipeline only borrows it.
    // The print run that attaches it is the one that samples it, so a rebuilt
    // Pipeline re-attaches on its next print.
    //
    // With no map the node does not exist and the print chain is the one it
    // was before WP-3E: `dodge_burn_active() == false` skips the dispatch, so
    // the topology, the node count and every pixel are unchanged. `ev == 0` in
    // the grid is the kernel's own bit-copy branch, not this one.
    bool dodge_burn_active() const { return dodge_burn_active_; }
    // Whether this film/paper pair prints through a catalogued minilab table.
    // A qualified 3-D table replaces the enlarger, the print exposure and the
    // paper's curves with one mapping, so it has no place for a curve-before
    // exposure change: an active dodge/burn map makes that print take the
    // physical enlarger chain instead (`print_spectral`), while the table stays
    // loaded for the next print that has no map.
    bool minilab_active() const { return minilab_active_; }
    // `geometry` is `prepare_geometry`'s seven parameters for the print plane
    // (cx, cy, cw, ch, cos, sin, aspect); `turns`/`flips` are its rotation and
    // mirror words. Invalid arguments (zero/oversized grid, non-finite
    // geometry, zero-sized plane) clear the map rather than attach a broken
    // one: the view layer validates and reports before calling.
    void set_print_exposure_map(const gpu::BufferRef& map, uint32_t gw, uint32_t gh,
                                uint32_t turns, uint32_t flips, const float geometry[7],
                                uint32_t print_w, uint32_t print_h);
    void clear_print_exposure_map();

private:
    struct Timer;

    // The meter's sample: the frame strided down, read back, and turned into
    // luminance by the auto-exposure Y row. Shared so the three legacy meters
    // and the four intents cannot disagree about what they are metering.
    bool exposure_sample_y(const Image& in, bool stride, std::vector<double>& Y,
                           uint32_t& sh, uint32_t& sw, std::string& error);
    // The three legacy meters. This arithmetic is the Python reference's and
    // does not change (RFC-015 §3) — the parity harnesses pin these three.
    static bool legacy_exposure_ev(const std::vector<double>& Y, uint32_t sh, uint32_t sw,
                                   const std::string& method, double& ev, std::string& error);
    // RFC-015 §2.3's four intents, from one sample.
    ExposureEvs exposure_evs_from(const std::vector<double>& Y, uint32_t sh, uint32_t sw) const;
    double highlight_stops_ = 2.5, shadow_stops_ = 3.5;

    /// The film side split at the one place the strips can cut it. The prefix
    /// is everything that must see the whole plane -- `geometry` changes the
    /// frame's dimensions, and the pitch it fixes is every micrometre-specified
    /// effect downstream's unit -- and the segment is what the strips cut,
    /// which is dimension-preserving throughout.
    ///
    /// `frame` is the frame's **own** shape, passed down rather than read off
    /// `cur` (§4.5 trap 1), and typed so that a band's height cannot be handed
    /// to it by mistake. In step 4 nothing can reach that line wrongly -- every
    /// node is handed a full plane, so `cur.h` *is* the frame height -- so the
    /// typing is plumbing, not a fix. **Plumbed and not yet verified**: step 5
    /// is where a band first reaches a node, and where a pitch taken from one
    /// would first bend every grain size and blur radius in the picture.
    bool film_prefix(const Image& in, const FrameShape& frame, Image& cur, std::string& error);
    bool film_segment(Image in, Image& out, std::string& error);
    /// The print side's split. Its prefix is the enlarger's live-mutable
    /// constants, which are host constants rather than pixels, and its segment
    /// is dimension-preserving from end to end -- so the strips cut the
    /// negative's own rows.
    bool print_prefix(const Image& negative, bool striped, PrintOutput output, std::string& error);
    bool print_segment(const Image& cmy, Image& out, PrintOutput output, std::string& error);

    // --- what a neighbourhood stage needs from a boundary ----------------
    // One demand per `Neighbourhood` stage, computed from **the same parameter
    // arithmetic the node bodies use**. The sigmas are factored out just below
    // so that a node and its own demand cannot disagree about what will run: a
    // halo a row short is a seam in the picture, and a `carried` that disagrees
    // with the branch the kernel takes is a different picture, and neither has
    // a second place to come from.
    Blur::Demand film_blurs_demand() const;
    Blur::Demand film_couplers_demand() const;
    Blur::Demand print_spectral_demand() const;
    Blur::Demand print_scan_finish_demand() const;
    /// WP-3E: how many nodes a print runs beyond the static `node_count_`.
    /// Both facts are runtime and neither is in `build`'s count: the map is
    /// attached per print, and a catalogued minilab pair's single table node
    /// gives way to the three-node optical chain when the map is active.
    int active_print_node_delta() const;
    /// The class as it appears in `spk_progress` -- "pointwise",
    /// "neighbourhood", "whole". One spelling, next to the enum, so a reader
    /// and a harness cannot disagree about which string means which value.
    static const char* class_name(StageClass klass);

    /// The blur plans the F nodes actually run, derived from this run's
    /// parameters. Each returns an empty list when its node's own guard would
    /// take the identity path, so a demand can never ask for context a stage
    /// will not use -- and, the other way, can never miss one it will.
    struct HalationBlurs {
        std::vector<Blur::Component> scatter;  ///< empty when the guard says no
        std::vector<Blur::Component> bounces;
    };
    HalationBlurs halation_blurs() const;
    std::vector<Blur::Component> dir_coupler_diffusion() const;
    std::vector<Blur::Component> dir_coupler_diffusion_same() const;
    std::vector<Blur::Component> dir_coupler_diffusion_inter() const;
    /// The sigma `node_lens_blur` blurs with -- one number, three channels --
    /// and the ones the print side's two sharpening nodes use.
    double lens_blur_sigma() const;
    double enlarger_blur_sigma() const;
    double print_grain_blur_sigma() const;
    bool print_grain_wanted() const;
    bool saunderson_wanted() const;
    double scanner_blur_sigma() const;
    double unsharp_sigma() const;
    double scanner_backend_fine_sigma() const;
    double scanner_backend_wide_sigma() const;
    /// `source_long_edge_ / frame_long_edge_`: the full tier's long edge over
    /// this render's, which is what turns a parameter stated as a fraction of
    /// the frame into this frame's pixels.
    double tier_ratio() const;

    // --- per-node bodies, in topology order -----------------------------
    bool node_input_cast(const Image& in, Image& out, std::string& error);
    bool node_decode_input(const Image& in, Image& out, std::string& error);
    bool node_geometry(const Image& in, Image& out, std::string& error);
    bool node_auto_exposure(const Image& in, Image& out, std::string& error);
    bool node_upsample(const Image& in, Image& out, std::string& error);
    bool node_exposure(const Image& in, Image& out, std::string& error);
    bool reciprocity_wanted() const;
    bool node_reciprocity(const Image& in, Image& out, std::string& error);
#if defined(SPK_VULKAN_BACKEND)
    bool node_upsample_expose(const Image& in, Image& out, std::string& error);
    bool node_log_and_film_curves(const Image& in, bool write_log, Image& out_log, Image& out_cur, std::string& error);
    bool node_print_expose_develop(const Image& in, Image& out, std::string& error);
    bool node_xyz_to_rgb_gamut(const Image& in, Image& out, std::string& error);
    bool node_edr_cctf(const Image& in, Image& out, std::string& error);
#endif
    bool node_boost(const Image& in, Image& out, std::string& error);
    // RFC-032 §27 / RFC-031 (`overscan.cpp`): the film canvas, its imprints,
    // and the no-film mask at the start of the print side. Not in the graph
    // while off.
    bool overscan_wanted() const;
    double overscan_gate_long_mm() const;
    bool overscan_layout(uint32_t frame_w, uint32_t frame_h, std::string& error);
    void overscan_params_block(std::vector<float>& P) const;
    bool node_overscan(const Image& in, Image& out, std::string& error);
    bool node_overscan_film_present(const Image& in, Image& out, std::string& error);
    bool node_overscan_light(const Image& in, Image& out, std::string& error);
    bool node_lens_blur(const Image& in, Image& out, std::string& error);
    bool node_halation(Image raw, Image& out, std::string& error);
    bool node_expose_log(const Image& in, Image& out, std::string& error);
    bool node_film_curves(const Image& in, Image& out, std::string& error);
    bool node_dir_couplers(Image cmy, Image log_raw, Image& out, std::string& error);
    bool node_grain(const Image& in, Image& out, std::string& error);
    /// The grain model itself; `node_grain` is this plus RFC-025's strength.
    bool grain_realise(const Image& in, Image& out, std::string& error);
    /// The grain's spatial scale: `dens - in` blurred with
    /// `clump_sigma_um / pixel_size_um_` and added back (see `GrainParams`).
    bool grain_spatial_scale(const Image& in, const Image& dens, Image& out, std::string& error);
    bool node_enlarger_spectral(const Image& in, Image& out, std::string& error, bool log_out = true);
    bool node_enlarger_linear_blur(const Image& in, bool input_is_log, Image& out, std::string& error);
    bool node_print_exposure(const Image& in, Image& out, std::string& error);
    // WP-3E: the mask-driven exposure multiplier, between exposure and curves.
    bool node_optical_dodge_burn(const Image& in, Image& out, std::string& error);
    bool node_print_curves(const Image& in, Image& out, std::string& error);
    bool node_print_grain(const Image& in, Image& out, std::string& error);
    bool node_saunderson(const Image& in, Image& out, std::string& error);

    // RFC-023's Scene Latitude Mapping (`scene_latitude.cpp`): pointwise,
    // before `node_upsample`, and not dispatched at all while it is off.
    bool scene_latitude_wanted() const;
    bool node_scene_latitude(const Image& in, Image& out, std::string& error);
    // The Decode curve (API-SPEC §17, macOS 2.x): a tone curve on the scene
    // before the film, on Scene Latitude's axis (stops about the metered
    // mid-grey), so it composes with placement and ignores Film Exposure by
    // reading its table at E + c.
    bool scene_curve_wanted() const;
    bool node_scene_curve(const Image& in, Image& out, std::string& error);

    // RFC-024's virtual contrast mask (`contrast_mask.cpp`). `prepare` runs
    // once per print run on the whole negative, after `print_prefix`; the
    // epilogue replaces `node_enlarger_spectral` in `print_spectral` only
    // while `mask_on_` is set, and is pointwise, so it bands.
    bool contrast_mask_wanted() const;
    bool prepare_contrast_mask(const Image& cmy, std::string& error,
                               std::vector<float>* delta_out = nullptr);
    void release_contrast_mask();
    bool node_contrast_mask_epilogue(const Image& in, Image& out, std::string& error);
    bool node_scan_spectral(const Image& in, Image& out, std::string& error);
    // The print's hue, from the negative (core/negative_hue.hpp, ported from the
    // macOS 2.x line): every colour negative on a colour paper no table covers.
    bool node_negative_hue(const Image& negative, const Image& in, Image& out, std::string& error);
    // The camera's diffusion filter (柔光镜, API-SPEC §21.5, macOS 2.x, ported):
    // a pass on the tier's source in linear light, before the film chain.
    bool node_diffusion_filter(const Image& in, double um_per_px, Image& out, std::string& error);
    bool diffusion_components(double um_per_px, double& p_s,
                              std::vector<Blur::Component>& comps, std::string& error) const;
    // The taking lens's aberrations (API-SPEC §21.6, macOS 2.x, ported): the
    // spherical glow, lateral CA, LoCA and the field's curvature/astigmatism/
    // coma gathers. All on the tier's source, in linear light, before the film.
    struct LensFieldPx {
        double sfc = 0.0, sast = 0.0, coma = 0.0;
        double var_t1 = 0.0, var_r1 = 0.0;
        bool tangential = false, radial = false;
        int lmax = 0;
    };
    bool lens_aberrations_wanted(double um_per_px) const;
    LensFieldPx lens_field_px(double um_per_px) const;
    bool lens_glow(double um_per_px, double& weight, double& sigma) const;
    bool node_lens_glow(const Image& in, double um_per_px, Image& out, std::string& error);
    bool node_lens_aberrations(const Image& in, double um_per_px, Image& out, std::string& error);
    bool lens_pyramid(const Image& base, int lmax, std::vector<Image>& levels, std::string& error);
    bool lens_line(const std::vector<Image>& levels, double pcx, double pcy, double inv_hd,
                   const LensFieldPx& F, uint32_t mode, Image& out, std::string& error);
    // The minilab print (core/minilab.hpp, macOS 2.x): the pair-specific
    // log-positive -> paper-CMY table for the catalogued pairs.
    bool node_minilab(const Image& in, Image& out, std::string& error);
    // RFC-028: the Digital Intermediate, in place of the whole paper and scan.
    bool node_digital_intermediate(const Image& in, Image& out, std::string& error);
    bool node_bw_correction(const Image& in, Image& out, std::string& error);
    bool node_glare(const Image& in, Image& out, std::string& error);
    bool node_xyz_to_rgb(const Image& in, Image& out, std::string& error);
    bool node_edr(const Image& in, Image& out, std::string& error);
    bool node_gamut_compress(const Image& in, Image& out, std::string& error);
    bool node_scanner_blur(const Image& in, Image& out, std::string& error);
    bool node_unsharp(const Image& in, Image& out, std::string& error);
    bool node_scanner_backend(const Image& in, Image& out, std::string& error);
    bool node_cctf(const Image& in, Image& out, std::string& error);

    // --- helpers ---------------------------------------------------------
    bool alloc_like(const Image& img, Image& out, std::string& error);
    bool curve_interp(const Image& x, const gpu::BufferRef& xa, const gpu::BufferRef& inv,
                      const gpu::BufferRef& y, size_t k, Image& out, std::string& error);
    bool matmul3(const Image& x, const gpu::BufferRef& m, Image& out, std::string& error);
    bool spectral(const Image& cmy, const gpu::BufferRef& chd, const gpu::BufferRef& base,
                  const gpu::BufferRef& ixs, const double gain[3], const double offset[3],
                  bool log_out, size_t n_lambda, Image& out, std::string& error);
    bool lognormal_field(uint32_t h, uint32_t w, double mean, double std, uint32_t seed,
                         uint32_t stream0, bool per_channel, Image& out, std::string& error);
    bool device_max(const Image& img, double& out, std::string& error);
    bool read_back(const Image& img, std::vector<float>& out, std::string& error);
    uint32_t fresh_seed();
    /// The run's film seed: `grain_seed` when set (settings.film_seed > 0),
    /// else the historic fresh/pinned draw.
    uint32_t draw_film_seed();

    // The black/white scanner references, and the two exposure corrections
    // that fall out of them (`runtime/services/color_reference.py`). All of it
    // is 1x1 spectral integrals on the host; none of it is per pixel.
    bool update_bw_references(std::string& error);
    void correction_line(double& m, double& q, double& midgray_corrected) const;

    // Enlarger-side constants that a live filter-shift edit invalidates, so
    // they are re-derived at the top of every `run_print`.
    bool refresh_print_constants(std::string& error);

    gpu::Gpu* gpu_;
    const Colour* colour_;
    const Blob* blob_;
    SetupCache* cache_;
    Blur blur_;
    Params params_;
    bool built_ = false;
    int node_count_ = 0;
    double pixel_size_um_ = 0.0;
    uint32_t source_long_edge_ = 0;
    Progress* progress_ = nullptr;
    std::optional<double> injected_ev_;
    std::optional<double> last_ae_ev_;

    // The run's seeds, drawn **once per run** rather than inside the nodes
    // (RFC-020 §4.3, trap 4). Under strips a per-node draw is a different
    // realisation per band, which is the one place a seam can appear: grain
    // and the glare field are the two nodes whose output is a random
    // realisation of the *frame*, not of a band.
    //
    // Drawn in the same order and under the same conditions as before, so the
    // un-striped path's sequence is unchanged and its picture is byte-identical
    // -- which the hash gate checks rather than assumes.
    uint32_t film_seed_ = 0;
    uint32_t print_seed_ = 0;

    // RFC-032 §27: kept across a reprint of the cached negative, which the
    // print side's no-film mask must match pixel for pixel.
    OverscanLayout overscan_;
    double frame_w_mm_ = 0.0, frame_h_mm_ = 0.0;

    // --- baked, persistent ----------------------------------------------
    struct Baked {
        gpu::BufferRef tc_lut;
        size_t tc_lut_side = 0;

        gpu::BufferRef film_curve_x, film_curve_inv, film_curve_y;
        size_t film_curve_k = 0;
        gpu::BufferRef coupler_curve_x, coupler_curve_inv, coupler_curve_y;
        gpu::BufferRef coupler_matrix, coupler_matrix_same, coupler_matrix_inter;
        gpu::BufferRef coupler_dmax, coupler_shift;
        gpu::BufferRef coupler_langmuir_donor, coupler_langmuir_receiver;

        gpu::BufferRef grain_xa, grain_inv, grain_ylay;
        gpu::BufferRef grain_streams;
        gpu::BufferRef grain_shape_x, grain_shape_inv, grain_shape_y;
        size_t grain_shape_k = 0;
        gpu::BufferRef reciprocity_lut;

        gpu::BufferRef print_curve_x, print_curve_inv, print_curve_y;
        size_t print_curve_k = 0;

        gpu::BufferRef scan_chd, scan_base, scan_ixs;
        gpu::BufferRef glare_illuminant;

        gpu::BufferRef tc_b_matrix;
        gpu::BufferRef xyz_to_rgb;
        gpu::BufferRef output_matrix;
        gpu::BufferRef edr_params;
        gpu::BufferRef edr_lut;

        gpu::BufferRef cam16_m2x, cam16_m2r, cam16_cmax, cam16_k;
        size_t cam16_nl = 0, cam16_nh = 0;
        bool cam16_lightness = false;

        // RFC-028's Digital Intermediate
        gpu::BufferRef di_chd, di_zero_base, di_ixs;
        gpu::BufferRef di_curve_x, di_curve_inv, di_curve_y;
    } baked_;

    // RFC-028: on when the DI replaces the paper (negative film, no scan_film).
    bool di_active_ = false;
    DiConstants di_;

    // --- derived on the host, refreshed per run --------------------------
    Vec film_sensitivity_;
    Vec film_sensitivity_edge_;   // without the lens's colour filter (overscan.cpp)
    // The tc_lut and its matrix are kept on the host as well as on device:
    // the print exposure's midgray probe runs one pixel of grey through the
    // film model, and rebuilding a 192x192x81 contraction to do that on every
    // print run cost more than the render it was normalising.
    Vec tc_lut_host_;
    Mat3 tc_b_host_;
    PrintConstants print_constants_;
    Cam16Setup cam16_;
    Mat3 rgb_to_xyz_ae_;          // the auto-exposure meter's luminance row
    Mat3 scanner_to_srgb_;        // output working space -> linear sRGB for scanner backend
    Mat3 srgb_to_scanner_;        // linear sRGB -> output working space for scanner backend
    uint32_t output_cctf_mode_ = 4;
    uint32_t input_cctf_mode_ = 4;
    // P1-7: the development morph's grain strength, folded into the grain
    // node's own mix so every sampler path sees the same push. 1 = the film's
    // measured grain, exactly.
    double dev_grain_scale_ = 1.0;
    // The fraction of `dir_couplers_amount` the last build actually applied.
    // `dir_couplers_monotone_scale` trims it near the 1.7 ceiling so the
    // coupler inverse stays monotone; `open` and `set_params` report it.
    double coupler_monotone_scale_ = 1.0;
    double dev_base_fog_delta_[3] = {0.0, 0.0, 0.0};
    double reciprocity_ref_rgb_[3] = {0.184, 0.184, 0.184};
    bool reciprocity_is_bw_ = false;
    double saunderson_view_xyz_[3] = {0.95047, 1.0, 1.08883};
    bool coupler_donor_langmuir_ = false;
    bool coupler_receiver_langmuir_ = false;
    bool coupler_dual_fp_ = false;
    // The print's hue, from the negative (core/negative_hue.hpp, ported from the
    // macOS 2.x line). Built with the pipeline; the enlarger's filter offsets
    // are per print run because the live shifts change what the negative's
    // reading sees.
    NegativeHue negative_hue_;
    bool negative_hue_active_ = false;
    gpu::BufferRef negative_hue_layers_, negative_hue_gamut_, negative_hue_map_;
    bool negative_hue_offsets(double out[3], std::string& error);
    bool negative_hue_params(float p[60], std::string& error);
    // The minilab print (core/minilab.hpp, macOS 2.x): a catalogued pair's table
    // replaces the optical printing stage; the enlarger's live controls act on
    // the light through the negative, before the table (the kernel's epilogue).
    gpu::BufferRef minilab_table_;
    uint32_t minilab_side_ = 0;
    float minilab_lo_[3]{}, minilab_inv_[3]{};
    bool minilab_active_ = false;
    bool minilab_enlarger(float ep[6], std::string& error);

    // print side, per run
    gpu::BufferRef print_chd_, print_base_, print_ixs_;
    double print_gain_[3] = {1, 1, 1};
    double print_offset_[3] = {0, 0, 0};
    double print_exposure_gain_[3] = {1, 1, 1};

    // WP-3E, per print run: the borrowed EV grid and where it came from. The
    // grid belongs to the session; `geometry`/`turns`/`flips` are the visible
    // frame's mapping (the inverse of `spk_view_geometry`) and
    // `dodge_burn_print_w_/h_` the plane it was rasterised against.
    gpu::BufferRef dodge_burn_map_;
    uint32_t dodge_burn_gw_ = 0, dodge_burn_gh_ = 0;
    uint32_t dodge_burn_turns_ = 0, dodge_burn_flips_ = 0;
    float dodge_burn_geometry_[7] = {0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, 1.0f};
    uint32_t dodge_burn_print_w_ = 0, dodge_burn_print_h_ = 0;
    bool dodge_burn_identity_ = true;
    bool dodge_burn_active_ = false;

    // RFC-024, per print run: the prepared field and the parameter block both
    // mask kernels read. The coefficients are a frame-arena buffer, dropped at
    // the end of the run that made them.
    bool mask_on_ = false;
    gpu::BufferRef mask_coef_;
    uint32_t mask_gw_ = 0, mask_gh_ = 0, mask_frame_w_ = 0, mask_frame_h_ = 0;
    float mask_params_[16] = {};
    // The first row, in the plane, of the band a band-able stage is running
    // on; 0 on the un-striped path. Set by `run_stages_striped` -- the one
    // node that needs a frame coordinate reads it rather than every stage
    // growing a `Strip` argument.
    uint32_t band_row0_ = 0;
    // The height of that plane, with it; 0 on the un-striped path. A pair's
    // Scene Placement reads it: where its second frame starts is a fraction of
    // the frame, not of the strip.
    uint32_t strip_plane_h_ = 0;

    // black/white references
    bool bw_active_ = false;
    double y_black_ = 0.0, y_white_ = 1.0;
    double black_level_ = 0.0, white_level_ = 1.0;
    Vec log_raw_print_black_, log_raw_print_white_;
    bool have_print_references_ = false;

    uint64_t rng_state_ = 0x243F6A8885A308D3ull;
};

}  // namespace spk
