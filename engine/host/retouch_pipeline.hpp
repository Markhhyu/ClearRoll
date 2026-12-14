// retouch_pipeline.hpp -- non-destructive pre-film object removal pipeline.
//
// Coordinates source-space stroke rasterization, ROI crop-and-stitch padding,
// HDR-safe reversible ProPhoto<->sRGB conversion, boundary color alignment,
// optional subject protection, and content-addressed disk patch caching.
#pragma once

#include <atomic>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"
#include "pipeline/view.hpp"

namespace spkhost {

namespace ai { class FastInpaintBatch; }

struct RetouchStroke {
    std::vector<std::pair<double, double>> points;  // normalized source [0, 1] coords
    double radius = 0.03;                           // fraction of source short/width side
    bool erase = false;
};

struct RetouchOp {
    std::string id;
    bool enabled = true;
    std::string mode = "fast";  // "fast" | "smart" | "clone" | "heal"
    std::optional<std::pair<double, double>> source;  // normalized donor anchor
    uint32_t seed = 0;
    double feather = 0.25;      // 0..1 fraction of brush radius
    bool protect_subject = false;
    std::vector<RetouchStroke> strokes;
};

bool parse_retouch_op(const spk::Json& obj, RetouchOp& out, std::string& error);
bool parse_retouch_ops(const spk::Json& arr, std::vector<RetouchOp>& out, std::string& error);

/// Deterministic 64-bit hex fingerprint for a retouch operation + upstream chain.
std::string retouch_op_cache_key(const std::string& source_key,
                                 uint64_t source_revision,
                                 uint32_t src_w,
                                 uint32_t src_h,
                                 const std::string& prev_chain_hash,
                                 const RetouchOp& op,
                                 const std::string& model_identity);

/// Rasterizes strokes into a tightly-padded ROI over [0, src_w) x [0, src_h).
/// `soft_alpha` is guaranteed strictly 0.0f outside the masked + feather halo.
bool compute_retouch_roi(const RetouchOp& op,
                         uint32_t src_w,
                         uint32_t src_h,
                         uint32_t& rx,
                         uint32_t& ry,
                         uint32_t& rw,
                         uint32_t& rh,
                         std::vector<uint8_t>& hard_mask,
                         std::vector<float>& soft_alpha,
                         std::string& error,
                         const std::atomic<bool>* cancel_flag = nullptr);

/// Reversible ProPhoto Linear <-> sRGB OETF [0, 1] with smooth highlight knee.
void prophoto_linear_to_srgb(const float* linear_rgb, size_t pixel_count, float* srgb_out);
void srgb_to_prophoto_linear(const float* srgb_rgb, size_t pixel_count, float* linear_out);

/// Simple bounded LRU disk cache (`CRRP` v1/v2 binary format) storing pre-film RGBA float32 patches.
class RetouchDiskCache {
public:
    static constexpr uint64_t kDefaultMaxBytes = 1024ull << 20;  // 1 GiB

    explicit RetouchDiskCache(std::string root_dir = {}, uint64_t max_bytes = kDefaultMaxBytes)
        : root_dir_(std::move(root_dir)), max_bytes_(max_bytes) {}

    void set_root_dir(std::string dir) { root_dir_ = std::move(dir); }
    const std::string& root_dir() const { return root_dir_; }
    void set_max_bytes(uint64_t max_bytes) { max_bytes_ = max_bytes; }

    bool load(const std::string& key, spk::view::RetouchPatch& out) const;
    bool store(const std::string& key, const spk::view::RetouchPatch& patch) const;

    bool load_with_source(const std::string& key, spk::view::RetouchPatch& out,
                          uint32_t& src_w, uint32_t& src_h) const;
    bool store_with_source(const std::string& key, const spk::view::RetouchPatch& patch,
                           uint32_t src_w, uint32_t src_h) const;
    bool peek_source_dims(const std::string& key, uint32_t& src_w, uint32_t& src_h) const;
    void prune_if_needed(const std::string& keep_filename = {}) const;

private:
    std::string root_dir_;
    uint64_t max_bytes_ = kDefaultMaxBytes;
};

/// Bilinearly downsamples a cached higher-resolution retouch patch to a smaller source resolution.
bool resample_retouch_patch(const spk::view::RetouchPatch& src_patch,
                            uint32_t cached_src_w,
                            uint32_t cached_src_h,
                            uint32_t target_src_w,
                            uint32_t target_src_h,
                            spk::view::RetouchPatch& dst_patch);

/// Pluggable ROI source reader & inpainter hooks so unit tests can run without Vulkan or ORT.
using RetouchRoiReader = std::function<bool(uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                                            std::vector<float>& linear_rgb, std::string& error)>;
using RetouchInpainter = std::function<bool(const RetouchOp& op,
                                            uint32_t w, uint32_t h,
                                            const std::vector<float>& srgb_in,
                                            const std::vector<uint8_t>& hard_mask,
                                            std::vector<float>& srgb_out,
                                            std::string& backend_used,
                                            std::string& error)>;
using RetouchSubjectReader = std::function<bool(uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                                                std::vector<float>& prob_out)>;

struct RetouchEvalOutcome {
    double mask_ms = 0, source_ms = 0, inpaint_ms = 0, composite_ms = 0;
    spk::view::RetouchPatch patch;
    std::string chain_hash;
    std::string backend_used;
    double elapsed_ms = 0.0;
    bool cache_hit = false;
    const char* cache_lookup = "unavailable";
    const char* cache_store = "skipped";
};

/// Evaluates one RetouchOp (checking `cache` first, falling back to `read_roi` + `inpainter` +
/// HDR inverse mapping + seamless boundary alignment + cache write).
bool evaluate_retouch_op(const RetouchOp& op,
                         const std::string& source_key,
                         uint64_t source_revision,
                         uint32_t src_w,
                         uint32_t src_h,
                         const std::string& prev_chain_hash,
                         const std::string& model_identity,
                         const RetouchDiskCache* cache,
                         const RetouchRoiReader& read_roi,
                         const RetouchInpainter& inpainter,
                         const RetouchSubjectReader& subject_reader,
                         RetouchEvalOutcome& out,
                         std::string& error,
                         const std::atomic<bool>* cancel_flag = nullptr);

/// Default production inpainter routing `"fast"` -> Big-LaMa ORT and `"smart"` -> WorkerClient.
bool default_retouch_inpainter(const RetouchOp& op,
                               uint32_t w,
                               uint32_t h,
                               const std::vector<float>& srgb_in,
                               const std::vector<uint8_t>& hard_mask,
                               std::vector<float>& srgb_out,
                               std::string& backend_used,
                               std::string& error,
                               const std::function<void(float, const std::string&)>& on_progress = {},
                               std::atomic<bool>* cancel_flag = nullptr,
                               ai::FastInpaintBatch* batch = nullptr);

}  // namespace spkhost
