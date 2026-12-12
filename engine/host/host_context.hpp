#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <vector>

#include "cancel_queue.hpp"
#include "image_io.hpp"
#include "io/raw_camera.hpp"
#include "output.hpp"
#include "pair_source.hpp"
#include "retouch_pipeline.hpp"

#ifndef CLEARROLL_HOST_VERSION
#define CLEARROLL_HOST_VERSION "0.1.0"
#endif

namespace spkhost::app {

inline constexpr char kHostVersion[] = CLEARROLL_HOST_VERSION;

using spk::Json;
using spk::view::ProcessVersion;
namespace fs = std::filesystem;

using Clock = std::chrono::steady_clock;
inline double ms_since(Clock::time_point t) {
    return std::chrono::duration<double, std::milli>(Clock::now() - t).count();
}

struct Session {
    std::string id;
    spk_session* handle = nullptr;
    std::string path;
    uint32_t width = 0, height = 0;
    Metadata metadata;
    std::optional<spk::io::RawMetadata> raw_metadata;
    std::string output_space = "ProPhoto RGB";
    ProcessVersion process_version = ProcessVersion::Encoded;
    DecodeOptions decode;
    std::unique_ptr<PairSource> pair_source;
    Json pair, pair_info;
    std::string pair_signature;
    std::array<std::optional<spk::io::RawMetadata>, 2> pair_raw_metadata;
    std::array<double, 2> pair_gains{1., 1.};
    // A display-encoded source view in the output crop/rotation, used by the
    // optional subject model.  It is cached per geometry: sliders reuse it.
    std::mutex subject_source_mutex;
    std::string subject_source_key;
    std::vector<float> subject_source_rgb;
    uint32_t subject_source_width = 0, subject_source_height = 0;
    uint64_t source_revision = 0;
    // Increments only when decode appearance/geometry changes (WB, lens
    // correction, file revision, retouch), not on a pure half-res -> full-res
    // upgrade whose 1024 px segmentation input is unchanged.
    uint64_t subject_source_revision = 0;
    // WP-3E: the engine's `io.preview_long_edge`, mirrored here so the optical
    // dodge/burn grid can be sized like the live print without asking the
    // engine for its parameters on every frame. Updated whenever the host sees
    // a parameter snapshot; 0 until then (the grid code falls back to 1600).
    uint32_t preview_long_edge = 0;
    // What the host last injected per tier (live/preview/full). The engine owns
    // the grid; this is the cache key, so an unchanged grid is neither
    // re-rasterised nor re-hashed, and a removed layer clears the map once.
    std::array<std::string, 3> print_exposure_map_key;
    std::array<bool, 3> print_exposure_map_active{};
    Json source_geometry = Json::object();
    std::string decoded_file_revision;
    std::vector<spkhost::RetouchOp> retouch_ops;
    std::vector<float> retouch_subject_prob;
    uint32_t retouch_subject_pw = 0, retouch_subject_ph = 0;
    uint64_t retouch_subject_rev = UINT64_MAX;
    // The current source may have been selected by an explicit render
    // version. The open-time process_version is still the RPC default.
    std::optional<ProcessVersion> bayer_process_version;
    // P2-2: retained packed Bayer metadata for zero-redecode GPU WB.
    std::array<uint8_t, 4> bayer_cfa{0, 1, 1, 2};
    float bayer_inv_span = 1.0f;
    bool bayer_half_size = false;
    std::array<float, 4> bayer_as_shot_wb{1.0f, 1.0f, 1.0f, 1.0f};
    // P0-3: LRU stamp for the host's resident-editor budget. Bumped by
    // find_session, i.e. every request that actually touches this editor.
    uint64_t last_used = 0;
};

struct HostContext {
    std::shared_ptr<Session> find_session(const Json& params, bool restore_pixels = true);
    void check_cancelled();
    void check_progress_cancelled(const std::string& progress);
    void apply_profile_roots(const Json& params);
    const OutputTransform& transform(const std::string& source, const std::string& target);
    void suspend_excess_editors(std::size_t reserve);
    [[noreturn]] void engine_fail(spk_status status, const std::string& what) const;
    void need_engine() const;
    ProcessVersion request_process_version(const Json& params, ProcessVersion fallback = ProcessVersion::Encoded) const;

    fs::path resources;
    spk_engine* engine = nullptr;
    std::timed_mutex gpu_mutex;
    bool linear_view_available = false;
    std::string engine_error;
    std::map<std::string, std::shared_ptr<Session>> sessions;
    std::mutex sessions_mutex;   // the reader thread reads `sessions` for cancel
    uint64_t next_session = 1;
    std::map<std::string, OutputTransform> transforms;
    std::mutex transforms_mutex;
    // P0-3: monotonically increasing recency clock for the editor budget.
    uint64_t use_clock = 0;

    // cancellation
    std::mutex cancel_mutex;
    std::string running_session, running_requested_session, running_progress;
    bool running_active = false;
    spkhost::BoundedCancelSet cancelled{1024};   // (session, progress_id) not yet started
    std::atomic<bool> running_cancelled{false};
    spkhost::RetouchDiskCache retouch_cache;
};

// Marks the session/progress pair in flight and clears it on every exit.
class Running {
public:
    Running(HostContext& host, const std::string& session, const std::string& progress);
    ~Running();
    Running(const Running&) = delete;
    Running& operator=(const Running&) = delete;
    void bind(const std::string& session);

private:
    HostContext& host_;
};

Json parse_json(const char* text);
Json take_json(char* text);
std::string output_space_of(const Json& params);
bool memory_pressure();

void progress_event_id(const std::string& session, const std::string& progress_id, double fraction, const char* stage);
void progress_event(const Session& session, const std::string& progress_id, double fraction, const char* stage);
void log_line(int level, const std::string& text);

} // namespace spkhost::app
