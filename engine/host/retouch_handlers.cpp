#include "retouch_handlers.hpp"
#include "rpc_handlers.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

#include "ai/ai_runtime.hpp"
#include "ai/inpaint_fast_ort.hpp"
#include "host_context.hpp"
#include "mask_handlers.hpp"
#include "rpc_common.hpp"
#include "segmentation_model.hpp"

namespace spkhost::app {
namespace {

struct RetouchSyncSummary {
    size_t applied_count = 0;
    size_t cache_hits = 0;
    double elapsed_ms = 0.0;
    std::string last_backend;
    spk::view::RetouchPatch last_patch;
};

// Reuse only within one replay. A successful replay changes the source
// revision anyway. A failed or cancelled one must not seed the next request.
struct ReplaySubject {
    std::vector<float> probability;
    uint32_t width = 0, height = 0;
};

void ensure_retouch_subject_prob(HostContext& host, Session& s, ReplaySubject& subject) {
    if (!subject.probability.empty()) return;
    spk::view::Request src_req;
    src_req.geometry = Json::object();
    src_req.no_film = true;
    std::string why;
    bool built_new = false;
    if (!ensure_subject_source(s, src_req, why, &built_new)) return;
    if (built_new && host.engine) spk::view::trim_idle_memory(host.engine);
    const auto src = subject_source_of(s);
    if (!src.rgb || src.width == 0 || src.height == 0) return;
    std::vector<float> prob;
    uint32_t pw = 0, ph = 0;
    if (spkhost::predict_subject_probability(src.rgb, src.width, src.height, prob, pw, ph, why, true)) {
        subject.probability = std::move(prob);
        subject.width = pw;
        subject.height = ph;
    }
}

uint64_t decode_fingerprint(const spkhost::DecodeOptions& d) {
    uint64_t h = 14695981039346656037ull;
    auto mix = [&](const void* data, size_t n) {
        const auto* b = static_cast<const uint8_t*>(data);
        for (size_t i = 0; i < n; ++i) {
            h ^= b[i];
            h *= 1099511628211ull;
        }
    };
    const uint32_t mode_len = uint32_t(d.raw_mode.size());
    mix(&mode_len, sizeof(mode_len));
    if (mode_len) mix(d.raw_mode.data(), mode_len);
    const uint8_t has_temp = d.temperature_k.has_value() ? 1u : 0u;
    mix(&has_temp, 1);
    if (has_temp) {
        const int64_t k = llround(*d.temperature_k * 100.0);
        mix(&k, sizeof(k));
    }
    const uint8_t has_tint = d.tint.has_value() ? 1u : 0u;
    mix(&has_tint, 1);
    if (has_tint) {
        const int64_t t = llround(*d.tint * 100.0);
        mix(&t, sizeof(t));
    }
    const uint8_t lens = d.lens_correction ? 1u : 0u;
    mix(&lens, 1);
    const uint32_t ov_len = uint32_t(d.input_color_space_override.size());
    mix(&ov_len, sizeof(ov_len));
    if (ov_len) mix(d.input_color_space_override.data(), ov_len);
    return h;
}

void sync_session_retouch_ops(HostContext& host, Session& s,
                              const std::vector<spkhost::RetouchOp>& ops,
                              RetouchSyncSummary* summary,
                              const std::string& progress_id) {
    if (s.pair_source || !s.handle) {
        if (!ops.empty()) throw HostError{"bad_request", "retouch is only supported on single-photo sessions"};
        return;
    }
    const auto t0 = Clock::now();
    std::vector<spk::view::RetouchPatch> patches;
    std::string chain_hash;
    size_t cache_hits = 0;
    std::string last_backend;
    bool gpu_dirty = !s.retouch_ops.empty();

    auto invalidate_subject_caches = [&]() {
        ++s.subject_source_revision;
        {
            std::lock_guard<std::mutex> lock(s.subject_source_mutex);
            s.subject_source_key.clear();
            s.subject_source_rgb.clear();
            s.subject_source_width = s.subject_source_height = 0;
        }
    };

    std::string error;
    if (ops.empty()) {
        const bool had_ops = !s.retouch_ops.empty();
        if (!spk::view::set_retouch_patches(s.handle, patches, error)) throw HostError{"engine_error", error};
        s.retouch_ops.clear();
        if (had_ops) invalidate_subject_caches();
        if (summary) summary->elapsed_ms = ms_since(t0);
        return;
    }

    auto read_roi = [&](uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                        std::vector<float>& out_rgb, std::string& err) -> bool {
        if (gpu_dirty) {
            if (!spk::view::set_retouch_patches(s.handle, patches, err)) return false;
            gpu_dirty = false;
        }
        return spk::view::read_source_roi(s.handle, x, y, w, h, !patches.empty(), out_rgb, err);
    };
    // Sample prior operations in the donor ROI without changing the active GPU patch list.
    RetouchRoiReader read_sample = [&](uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                                       std::vector<float>& rgb, std::string& err) {
        if (!spk::view::read_source_roi(s.handle, x, y, w, h, false, rgb, err)) return false;
        if (rgb.size() != size_t(w) * h * 3u) {
            err = "retouch: ROI pixel count mismatch";
            return false;
        }
        for (const auto& patch : patches) {
            const uint32_t x0 = std::max(x, patch.x), y0 = std::max(y, patch.y);
            const uint32_t x1 = std::min(x + w, patch.x + patch.w), y1 = std::min(y + h, patch.y + patch.h);
            for (uint32_t py = y0; py < y1; ++py) {
                for (uint32_t px = x0; px < x1; ++px) {
                    const size_t p = (size_t(py - patch.y) * patch.w + px - patch.x) * 4u;
                    const float alpha = std::clamp(patch.rgba[p + 3u], 0.0f, 1.0f);
                    if (alpha <= 0.0f) continue;
                    const size_t d = (size_t(py - y) * w + px - x) * 3u;
                    for (size_t c = 0; c < 3; ++c) {
                        rgb[d + c] = rgb[d + c] * (1.0f - alpha) + patch.rgba[p + c] * alpha;
                    }
                }
            }
        }
        return true;
    };
    ReplaySubject subject;
    auto subject_reader = [&](uint32_t rx, uint32_t ry, uint32_t rw, uint32_t rh,
                              std::vector<float>& prob_out) -> bool {
        ensure_retouch_subject_prob(host, s, subject);
        if (subject.probability.empty() || subject.width == 0 || subject.height == 0 ||
            s.width == 0 || s.height == 0) {
            return false;
        }
        prob_out.resize(size_t(rw) * size_t(rh));
        for (uint32_t py = 0; py < rh; ++py) {
            const double ny = (double(ry + py) + 0.5) / double(s.height);
            const uint32_t sy = std::min<uint32_t>(subject.height - 1,
                uint32_t(std::clamp(ny * double(subject.height), 0.0, double(subject.height - 1))));
            for (uint32_t px = 0; px < rw; ++px) {
                const double nx = (double(rx + px) + 0.5) / double(s.width);
                const uint32_t sx = std::min<uint32_t>(subject.width - 1,
                    uint32_t(std::clamp(nx * double(subject.width), 0.0, double(subject.width - 1))));
                prob_out[size_t(py) * rw + px] = subject.probability[size_t(sy) * subject.width + sx];
            }
        }
        return true;
    };

    const auto& rt = spkhost::ai::AiRuntime::instance();
    const uint64_t decode_fp = decode_fingerprint(s.decode);
    const std::string cache_source = s.decoded_file_revision + "|" + s.path;
    const auto* disk_cache = s.decoded_file_revision.empty() ? nullptr : &host.retouch_cache;
    ai::FastInpaintBatch fast_batch;
    // Export replays the stack before its first render event, including on
    // private sessions. Keep interactive smart-worker events unchanged.
    const bool exporting = !summary && !progress_id.empty();
    for (const auto& op : ops) {
        if (!op.enabled) continue;
        host.check_cancelled();
        const bool sampled = op.source.has_value();
        const char* export_stage = op.mode == "smart" ? "retouch_smart" : "retouch";
        if (exporting) progress_event(s, progress_id, 0.0, export_stage);
        // Never overlap the fast model with segmentation or smart inpainting.
        if (sampled || op.protect_subject || op.mode != "fast") fast_batch.release();
        const auto version = s.bayer_process_version.value_or(s.process_version);
        std::string model_id = sampled
            ? op.mode + "-v1|pv:" + std::to_string(static_cast<int>(version))
            : rt.task_model_path(op.mode == "smart" ? "inpaint-smart" : "inpaint-fast");
        if (op.protect_subject) {
            model_id += "|seg:" + rt.task_model_path("subject-segmentation");
        }
        auto inpainter = [&](const spkhost::RetouchOp& cur, uint32_t w, uint32_t h,
                             const std::vector<float>& srgb_in, const std::vector<uint8_t>& hard_mask,
                             std::vector<float>& srgb_out, std::string& backend_used, std::string& err) -> bool {
            // Reclaim idle Vulkan scratch before DirectML/SD inpainting loads model weights.
            if (host.engine) spk::view::trim_idle_memory(host.engine);
            return spkhost::default_retouch_inpainter(
                cur, w, h, srgb_in, hard_mask, srgb_out, backend_used, err,
                [&](float frac, const std::string& stage) {
                    if (!progress_id.empty()) progress_event(s, progress_id, frac, exporting ? export_stage : stage.c_str());
                },
                &host.running_cancelled, &fast_batch);
        };
        spkhost::RetouchEvalOutcome outcome;
        if (!spkhost::evaluate_retouch_op(op, cache_source, decode_fp, s.width, s.height,
                                          chain_hash, model_id, disk_cache,
                                          sampled ? read_sample : RetouchRoiReader(read_roi),
                                          inpainter, subject_reader, outcome, error, &host.running_cancelled)) {
            host.check_cancelled();
            throw HostError{"engine_error", error};
        }
        chain_hash = outcome.chain_hash;
        if (op.mode == "smart" || outcome.elapsed_ms >= 250) {
            std::fprintf(stderr, "clearroll-host info: retouch mode=%s backend=%s roi=%ux%u cache=%d "
                         "lookup=%s store=%s source=%ux%u "
                         "mask_ms=%.1f source_ms=%.1f inpaint_ms=%.1f composite_ms=%.1f total_ms=%.1f\n",
                         op.mode.c_str(), outcome.backend_used.c_str(), outcome.patch.w, outcome.patch.h,
                         int(outcome.cache_hit), outcome.cache_lookup, outcome.cache_store, s.width, s.height,
                         outcome.mask_ms, outcome.source_ms, outcome.inpaint_ms,
                         outcome.composite_ms, outcome.elapsed_ms);
        }
        if (outcome.cache_hit) ++cache_hits;
        gpu_dirty = true;
        last_backend = outcome.backend_used;
        patches.push_back(std::move(outcome.patch));
    }

    fast_batch.release();
    host.check_cancelled();
    if (!spk::view::set_retouch_patches(s.handle, patches, error)) {
        throw HostError{"engine_error", error};
    }
    s.retouch_ops = ops;
    invalidate_subject_caches();
    if (summary) {
        summary->applied_count = patches.size();
        summary->cache_hits = cache_hits;
        summary->elapsed_ms = ms_since(t0);
        summary->last_backend = std::move(last_backend);
        // retouch_apply only needs the bounds. Never copy a full RGBA patch
        // (potentially tens of MiB) for each operation in a replay.
        if (!patches.empty()) {
            const auto& last = patches.back();
            summary->last_patch = {last.x, last.y, last.w, last.h, {}};
        }
    }
}

} // namespace

void sync_session_retouch_ops(HostContext& host, Session& session, const std::vector<RetouchOp>& ops,
                              const std::string& export_progress_id) {
    sync_session_retouch_ops(host, session, ops, nullptr, export_progress_id);
}

Json m_retouch_apply(HostContext& host, const Request& q) {
    auto s = host.find_session(q.params);
    if (s->pair_source) throw HostError{"bad_request", "retouch is only supported on single-photo sessions"};
    Running running(host, s->id, optional_string(q.params, "progress_id"));
    spkhost::RetouchOp op;
    std::string error;
    if (!spkhost::parse_retouch_op(q.params.at("op"), op, error)) throw HostError{"bad_request", error};

    std::vector<spkhost::RetouchOp> ops;
    if (q.params.has("ops")) {
        if (!spkhost::parse_retouch_ops(q.params.at("ops"), ops, error)) throw HostError{"bad_request", error};
    } else {
        ops = s->retouch_ops;
    }
    ops.push_back(op);

    RetouchSyncSummary summary;
    sync_session_retouch_ops(host, *s, ops, &summary, optional_string(q.params, "progress_id"));

    Json bbox = Json::object();
    bbox.set("x", number(double(summary.last_patch.x)));
    bbox.set("y", number(double(summary.last_patch.y)));
    bbox.set("w", number(double(summary.last_patch.w)));
    bbox.set("h", number(double(summary.last_patch.h)));

    Json r = Json::object();
    r.set("op_id", str(op.id));
    r.set("bbox", std::move(bbox));
    r.set("backend_used", str(summary.last_backend));
    r.set("elapsed_ms", number(summary.elapsed_ms));
    r.set("cache_hit", Json(summary.cache_hits == summary.applied_count && summary.applied_count > 0));
    r.set("applied_count", number(double(summary.applied_count)));
    return r;
}

Json m_retouch_sync(HostContext& host, const Request& q) {
    auto s = host.find_session(q.params);
    if (s->pair_source) throw HostError{"bad_request", "retouch is only supported on single-photo sessions"};
    const std::string progress_id = optional_string(q.params, "progress_id");
    Running running(host, s->id, progress_id);
    std::vector<spkhost::RetouchOp> ops;
    std::string error;
    if (!spkhost::parse_retouch_ops(q.params.at("ops"), ops, error)) throw HostError{"bad_request", error};

    RetouchSyncSummary summary;
    sync_session_retouch_ops(host, *s, ops, &summary, progress_id);

    Json r = Json::object();
    r.set("applied_count", number(double(summary.applied_count)));
    r.set("cache_hits", number(double(summary.cache_hits)));
    r.set("elapsed_ms", number(summary.elapsed_ms));
    return r;
}

} // namespace spkhost::app
