// Build an isolated Release clearroll-host copy for CR-65F-DML-AB-80D7.
//
// Product sources in the repository are never modified: this script copies the
// required sources to a fresh out-of-repository directory, applies the exact
// anchored observer patches (failing on any anchor-count mismatch) or, with
// --clean, applies none, and compiles clearroll-host with CMake + Ninja + GCC.
// LFS model files are never copied; the driver points the generated host at the
// repository model through CLEARROLL_SEGMENTATION_MODEL.  Read-only runtime
// dependencies are taken from the caller-supplied --deps directory.
//
// Usage:
//   node build.mjs --check --deps <readonly-deps-dir>
//   node build.mjs --check --deps <readonly-deps-dir> --clean
//   node build.mjs <fresh-out-dir> --deps <readonly-deps-dir> [--clean]
//                  [--glslang <glslang.exe>] [--jobs 5]
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  copyFileSync, existsSync, lstatSync, mkdirSync, readFileSync, readdirSync,
  realpathSync, statSync, writeFileSync,
} from 'node:fs';
import { basename, dirname, join, relative, resolve, sep } from 'node:path';

const here = import.meta.dirname;
const repo = realpathSync(resolve(here, '../../../../..'));
const CLI = process.argv.slice(2);
const flags = { check: false, clean: false, deps: null, glslang: null, jobs: 5, out: null };
for (let i = 0; i < CLI.length; ++i) {
  const a = CLI[i];
  if (a === '--check') flags.check = true;
  else if (a === '--clean') flags.clean = true;
  else if (a === '--deps' || a === '--glslang' || a === '--jobs') {
    if (i + 1 >= CLI.length) die(`missing value for ${a}`);
    const v = CLI[++i];
    if (a === '--deps') flags.deps = v;
    else if (a === '--glslang') flags.glslang = v;
    else {
      flags.jobs = Number(v);
      if (!Number.isInteger(flags.jobs) || flags.jobs < 1 || flags.jobs > 16) die('invalid --jobs');
    }
  } else if (a.startsWith('--')) die(`unknown option ${a}`);
  else if (flags.out === null) flags.out = a;
  else die('unexpected extra positional argument');
}
if (!flags.deps) die('--deps <readonly-deps-dir> is required');
if (!flags.check && !flags.out) die('fresh out-of-repo directory argument is required');

function die(message) {
  console.error(`[build] ${message}`);
  process.exit(2);
}

function sha256(buf) {
  return createHash('sha256').update(buf).digest('hex');
}

function readLf(abs) {
  return readFileSync(abs, 'utf8').replace(/\r\n/g, '\n');
}

function countOf(text, needle) {
  let n = 0;
  let at = 0;
  for (;;) {
    const hit = text.indexOf(needle, at);
    if (hit < 0) return n;
    n += 1;
    at = hit + needle.length;
  }
}

function apply(text, patches, file) {
  const applied = [];
  for (const patch of patches) {
    const expected = patch.replaceCount ?? 1;
    const got = countOf(text, patch.find);
    if (got !== expected) {
      throw new Error(`${file}: anchor '${patch.name}' found ${got}, expected ${expected}`);
    }
    text = text.split(patch.find).join(patch.to);
    applied.push({ name: patch.name, matches: got });
    for (const [kind, needle, count] of patch.expect ?? []) {
      const actual = countOf(text, needle);
      if (actual !== count) {
        throw new Error(`${file}: post-check ${kind} '${needle.slice(0, 40)}' found ${actual}, expected ${count}`);
      }
    }
  }
  return { text, applied };
}

const deps = resolve(flags.deps);
if (!existsSync(deps) || !statSync(deps).isDirectory()) die('--deps directory does not exist');
const glslang = flags.glslang
  ? resolve(flags.glslang)
  : join(deps, 'glslang-16.7.0', 'bin', 'glslang.exe');
if (!existsSync(glslang)) die('glslang executable missing (use --glslang <glslang.exe>)');

const ORT_PINS = {
  'onnxruntime.dll': 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
  'DirectML.dll': '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
};
const ortWin = join(deps, 'onnxruntime', 'win-x64');
for (const [name, pin] of Object.entries(ORT_PINS)) {
  const file = join(ortWin, name);
  if (!existsSync(file)) die(`pinned runtime DLL missing from deps (${name})`);
  const got = sha256(readFileSync(file));
  if (got !== pin) die(`pinned runtime DLL digest mismatch (${name})`);
}
const requiredDeps = [
  'Vulkan-Headers/include/vulkan/vulkan_core.h',
  'LibRaw-0.22.3/libraw/libraw.h',
  'LibRaw-0.22.3/src/decoders/sony_arw6.cpp',
  'export-codecs/libjpeg-turbo-3.2.1/CMakeLists.txt',
  'export-codecs/libpng-1.6.59/CMakeLists.txt',
  'export-codecs/zlib-ng-2.3.3/CMakeLists.txt',
  'export-codecs/libwebp-1.6.0/CMakeLists.txt',
  'export-codecs/libavif-1.4.2/CMakeLists.txt',
  'export-codecs/libaom-3.15.3/CMakeLists.txt',
  'export-codecs/libjxl-0.13.0/CMakeLists.txt',
  'export-codecs/brotli-1.2.1/CMakeLists.txt',
  'export-codecs/highway-1.2.0/CMakeLists.txt',
  'input-codecs/install/include/lcms2.h',
  'lens-codecs/install/share/lensfun/version_2',
];
for (const rel of requiredDeps) {
  if (!existsSync(join(deps, rel))) die(`required read-only dependency missing (${rel})`);
}

const obsHeaderSrc = join(here, 'lifecycle_obs.hpp');
if (!existsSync(obsHeaderSrc)) die('lifecycle_obs.hpp missing beside build.mjs');

// ---------------------------------------------------------------------------
// Anchored observer patches. Every anchor count is exact and fail-closed.
// Normal mask_preview semantics, provider/fallback/thread selection and ABI
// stay unchanged; only observation, optional research slot input, optional
// memory/quality diagnostics and event flushing are added.
// ---------------------------------------------------------------------------
const patches = new Map();
function addPatch(file, list) {
  patches.set(file, list);
}

addPatch('engine/host/main.cpp', [
  {
    name: 'include observer header',
    find: '#include "session_handlers.hpp"\n\nusing spk::Json;',
    to: '#include "session_handlers.hpp"\n#include "lifecycle_obs.hpp"\n\nusing spk::Json;',
  },
  {
    name: 'lifecycle event flush helper',
    find: 'void emit_event(Json event) { g_rpc.write(std::move(event)); }\n',
    to: `void emit_event(Json event) { g_rpc.write(std::move(event)); }

void flush_lifecycle_events() {
    for (const std::string& text : lifecycle_obs::take_pending_json()) {
        Json event;
        std::string parse_error;
        if (Json::parse(text, event, parse_error)) emit_event(std::move(event));
    }
}
`,
  },
  {
    name: 'memory stage S1 after native render_view subject trim',
    find: `    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        // Reclaim idle Vulkan scratch before cold DirectML segmentation loads
        // large model weights (~2.5 GB for BiRefNet) on 8 GB GPUs.
        if (fresh_subject_source && g.engine) spk::view::trim_idle_memory(g.engine);
    }
`,
    to: `    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        lifecycle_obs::mem_stage("post_source_pre_trim");
        // Reclaim idle Vulkan scratch before cold DirectML segmentation loads
        // large model weights (~2.5 GB for BiRefNet) on 8 GB GPUs.
        if (fresh_subject_source && g.engine) spk::view::trim_idle_memory(g.engine);
        lifecycle_obs::mem_stage("S1");
    }
`,
  },
  {
    name: 'memory stage after local subject preparation',
    find: `    const bool gpu_local = spkhost::prepare_gpu_local_layers(
        local_layers, approx_w, approx_h, subject_mask_cache_key(*s, subject_layout),
        subject_source.rgb ? &subject_source : nullptr, req.local_layers, &timing.mask_ms, req.process_version);
    if (!gpu_local && req.process_version == ProcessVersion::Linear)
`,
    to: `    const bool gpu_local = spkhost::prepare_gpu_local_layers(
        local_layers, approx_w, approx_h, subject_mask_cache_key(*s, subject_layout),
        subject_source.rgb ? &subject_source : nullptr, req.local_layers, &timing.mask_ms, req.process_version);
    if (want_subject_source) lifecycle_obs::mem_stage("post_mask");
    if (!gpu_local && req.process_version == ProcessVersion::Linear)
`,
  },
  {
    name: 'render_view done event',
    find: `    const double render_ms = ms_since(started);
    payload = std::move(v.pixels);
`,
    to: `    const double render_ms = ms_since(started);
    payload = std::move(v.pixels);
    lifecycle_obs::record_render_view(v.width, v.height, req.rgba16, v.print_cached, payload.size());
`,
  },
  {
    name: 'dispatch request begin/end and flush',
    find: `void dispatch(const Request& q, const RpcMethod& method) {
    RpcOutput output(&g_rpc.shared_memory());
    const auto started = Clock::now();
    log_line(2, "request #" + std::to_string(q.id) + " " + q.method + " start");
    Json result = method.invoke(g, q, output);
    respond_ok(q.id, std::move(result), output.payload.data(), output.payload.size(), &output.prewritten);
    log_line(2, "request #" + std::to_string(q.id) + " " + q.method + " " + std::to_string(ms_since(started)) + " ms");
}
`,
    to: `void dispatch(const Request& q, const RpcMethod& method) {
    RpcOutput output(&g_rpc.shared_memory());
    const auto started = Clock::now();
    lifecycle_obs::request_begin(q.id, q.method);
    flush_lifecycle_events();
    log_line(2, "request #" + std::to_string(q.id) + " " + q.method + " start");
    Json result = method.invoke(g, q, output);
    lifecycle_obs::request_end(true, nullptr);
    flush_lifecycle_events();
    respond_ok(q.id, std::move(result), output.payload.data(), output.payload.size(), &output.prewritten);
    log_line(2, "request #" + std::to_string(q.id) + " " + q.method + " " + std::to_string(ms_since(started)) + " ms");
}
`,
  },
  {
    name: 'worker idle trim reasons and events',
    find: `    auto trim_if_idle = [&] {
        std::lock_guard<std::timed_mutex> gpu_lock(g.gpu_mutex);
        if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
            const auto freed = spk::view::trim_idle_memory(g.engine);
            log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
            if (g.engine && !spk_device_lost(g.engine)) spk_engine_persist_caches(g.engine);
            idle_trimmed = true;
        }
        const size_t ai_freed = memory_pressure()
            ? spkhost::ai::AiRuntime::instance().unload_all()
            : spkhost::ai::AiRuntime::instance().unload_idle();
        if (ai_freed > 0) {
            log_line(1, "idle AI unload: released " + std::to_string(ai_freed) + " session(s)");
        }
    };
`,
    to: `    auto trim_if_idle = [&] {
        std::lock_guard<std::timed_mutex> gpu_lock(g.gpu_mutex);
        size_t freed = 0;
        if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
            freed = spk::view::trim_idle_memory(g.engine);
            log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
            if (g.engine && !spk_device_lost(g.engine)) spk_engine_persist_caches(g.engine);
            idle_trimmed = true;
        }
        const bool pressure = memory_pressure();
        size_t ai_freed = 0;
        if (pressure) {
            lifecycle_obs::ScopedReason life_reason("memory_pressure");
            ai_freed = spkhost::ai::AiRuntime::instance().unload_all();
        } else {
            lifecycle_obs::ScopedReason life_reason("idle");
            ai_freed = spkhost::ai::AiRuntime::instance().unload_idle();
        }
        if (ai_freed > 0) {
            log_line(1, "idle AI unload: released " + std::to_string(ai_freed) + " session(s)");
        }
        if (freed > 0 || ai_freed > 0 || pressure) {
            lifecycle_obs::record_idle_trim(freed, ai_freed, pressure);
        }
    };
`,
  },
  {
    name: 'worker queue lock scope and pressure unload reason',
    find: `        const auto& method = find_rpc_method(q.method);
        try {
            std::lock_guard<std::timed_mutex> gpu_lock(g.gpu_mutex);
            if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
                const auto freed = spk::view::trim_idle_memory(g.engine);
                log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
                idle_trimmed = true;
            }
            if (memory_pressure()) {
                spk::view::trim_idle_memory(g.engine);
                trim_session_prefetch();
                spkhost::ai::AiRuntime::instance().unload_all();
            }
            g.apply_profile_roots(q.params);
            dispatch(q, method);
        } catch (...) {
            dispatch_error(q.id, std::current_exception());
        }
`,
    to: `        const auto& method = find_rpc_method(q.method);
        try {
            std::lock_guard<std::timed_mutex> gpu_lock(g.gpu_mutex);
            lifecycle_obs::QueueScope life_queue(q.id, q.method);
            if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
                const auto freed = spk::view::trim_idle_memory(g.engine);
                log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
                idle_trimmed = true;
            }
            if (memory_pressure()) {
                spk::view::trim_idle_memory(g.engine);
                trim_session_prefetch();
                lifecycle_obs::ScopedReason life_reason("memory_pressure");
                spkhost::ai::AiRuntime::instance().unload_all();
            }
            g.apply_profile_roots(q.params);
            dispatch(q, method);
        } catch (const HostError& e) {
            lifecycle_obs::request_end(false, e.code.c_str());
            flush_lifecycle_events();
            dispatch_error(q.id, std::current_exception());
        } catch (...) {
            lifecycle_obs::request_end(false, "internal");
            flush_lifecycle_events();
            dispatch_error(q.id, std::current_exception());
        }
`,
  },
  {
    name: 'flush pending events before shutdown response',
    find: `        if (lane == RpcLane::Shutdown) {
            persist_caches_before_exit();
            respond_ok(q.id, Json::object());
`,
    to: `        if (lane == RpcLane::Shutdown) {
            persist_caches_before_exit();
            flush_lifecycle_events();
            respond_ok(q.id, Json::object());
`,
  },
]);

addPatch('engine/host/mask_handlers.cpp', [
  {
    name: 'include observer header',
    find: '#include "mask_handlers.hpp"\n#include "session_handlers.hpp"\n#include "rpc_handlers.hpp"\n',
    to: '#include "mask_handlers.hpp"\n#include "session_handlers.hpp"\n#include "rpc_handlers.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'mask_preview optional research slot and S1 stage without adding trim',
    find: `    if (layers.size() != 1 || w < 1 || h < 1 || w > 1024 || h > 1024)
        throw HostError{"bad_request", "mask_preview requires one layer and dimensions within 1..1024"};
    Running running(host, s->id, optional_string(q.params, "progress_id"));
    spkhost::SubjectMask subject;
    if (layers.front().kind == 2) {
        const auto req = view_request(host, q.params, false, s->process_version);
        ensure_bayer_process_version(host, s, req.process_version);
        const auto layout = resolve_subject_frame_layout(*s, req, &q.params.at("source_geometry"));
        std::string error;
        if (!ensure_subject_source(*s, req, error, nullptr, &layout))
            throw HostError{"engine_error", error.empty() ? "subject mask source is unavailable" : error};
        const auto source = subject_source_of(*s);
        subject = spkhost::build_subject_mask(nullptr, source.width, source.height,
            subject_mask_cache_key(*s, layout), &source, req.process_version == ProcessVersion::Linear);
        if (subject.sdf.empty()) throw HostError{"engine_error", "subject mask is unavailable"};
    }
`,
    to: `    if (layers.size() != 1 || w < 1 || h < 1 || w > 1024 || h > 1024)
        throw HostError{"bad_request", "mask_preview requires one layer and dimensions within 1..1024"};
    const bool life_has_slot = q.params.has("slot");
    int life_slot = -1;
    if (life_has_slot) {
        const Json& slot_value = q.params.at("slot");
        if (!slot_value.is_number())
            throw HostError{"bad_request", "slot must be an integer 0..7"};
        const double slot_number = slot_value.as_double();
        if (!std::isfinite(slot_number) || slot_number != std::trunc(slot_number) ||
            slot_number < 0 || slot_number > 7)
            throw HostError{"bad_request", "slot must be an integer 0..7"};
        if (layers.front().kind != 2)
            throw HostError{"bad_request", "slot requires one subject layer"};
        life_slot = int(slot_number);
    }
    Running running(host, s->id, optional_string(q.params, "progress_id"));
    spkhost::SubjectMask subject;
    if (layers.front().kind == 2) {
        const auto req = view_request(host, q.params, false, s->process_version);
        ensure_bayer_process_version(host, s, req.process_version);
        const auto layout = resolve_subject_frame_layout(*s, req, &q.params.at("source_geometry"));
        std::string error;
        std::string life_mask_key = subject_mask_cache_key(*s, layout);
        if (life_slot >= 0) {
            lifecycle_obs::set_request_slot(life_slot);
            std::vector<float> slot_rgb;
            uint32_t slot_w = 0, slot_h = 0;
            std::string slot_error;
            if (!lifecycle_obs::load_slot_rgb(life_slot, slot_rgb, slot_w, slot_h, slot_error)) {
                lifecycle_obs::record_slot_rejected(life_slot, slot_error);
                throw HostError{"bad_request", "slot input rejected: " + slot_error};
            }
            {
                std::lock_guard<std::mutex> lock(s->subject_source_mutex);
                s->subject_source_key = "slot|" + std::to_string(life_slot) + "|" +
                                        std::to_string(slot_w) + "x" + std::to_string(slot_h);
                s->subject_source_rgb = std::move(slot_rgb);
                s->subject_source_width = slot_w;
                s->subject_source_height = slot_h;
            }
            lifecycle_obs::record_slot_loaded(life_slot, slot_w, slot_h);
            life_mask_key += "|slot=" + std::to_string(life_slot);
            lifecycle_obs::mem_stage("S1");
        } else {
            if (!ensure_subject_source(*s, req, error, nullptr, &layout))
                throw HostError{"engine_error", error.empty() ? "subject mask source is unavailable" : error};
            lifecycle_obs::mem_stage("S1");
        }
        const auto source = subject_source_of(*s);
        subject = spkhost::build_subject_mask(nullptr, source.width, source.height,
            life_mask_key, &source, req.process_version == ProcessVersion::Linear);
        lifecycle_obs::mem_stage("post_mask");
        if (subject.sdf.empty()) throw HostError{"engine_error", "subject mask is unavailable"};
    }
`,
  },
  {
    name: 'memory stage after optical subject source trim',
    find: `        if (built_new && host.engine) spk::view::trim_idle_memory(host.engine);
        if (!have_source)
`,
    to: `        if (built_new && host.engine) spk::view::trim_idle_memory(host.engine);
        lifecycle_obs::mem_stage("post_source_trim_optical");
        if (!have_source)
`,
  },
]);

addPatch('engine/host/ai/ort_session.cpp', [
  {
    name: 'include observer header',
    find: '#include "ai/ort_session.hpp"\n#include "ai/ort_compat.hpp"\n',
    to: '#include "ai/ort_session.hpp"\n#include "ai/ort_compat.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'observe open begin/result',
    find: `    want_ = normalize_ep(config.ep_request.empty() ? default_ep_request() : config.ep_request);
    allow_fallback_ = config.allow_fallback;
    threads_ = config.intra_threads > 0 ? config.intra_threads : default_intra_threads();
    device_id_ = config.device_id >= 0 ? config.device_id : default_device_id();
    log_tag_ = config.log_tag.empty() ? std::string("clearroll-ai") : config.log_tag;
    return open_impl(error);
`,
    to: `    want_ = normalize_ep(config.ep_request.empty() ? default_ep_request() : config.ep_request);
    allow_fallback_ = config.allow_fallback;
    threads_ = config.intra_threads > 0 ? config.intra_threads : default_intra_threads();
    device_id_ = config.device_id >= 0 ? config.device_id : default_device_id();
    log_tag_ = config.log_tag.empty() ? std::string("clearroll-ai") : config.log_tag;
    lifecycle_obs::session_open_begin(this, want_, config.ep_request, allow_fallback_, threads_, device_id_, model_utf8_);
    const bool life_open_ok = open_impl(error);
    lifecycle_obs::session_open_end(this, life_open_ok, model_utf8_);
    return life_open_ok;
`,
  },
  {
    name: 'observe session release',
    find: 'void OrtSessionWrapper::release() {\n    if (api_) {\n',
    to: 'void OrtSessionWrapper::release() {\n    lifecycle_obs::session_release(this);\n    if (api_) {\n',
  },
  {
    name: 'observe rebuild_cpu start',
    find: `bool OrtSessionWrapper::rebuild_cpu(std::string& error) {
    if (persistent_output_ && api_) {
`,
    to: `bool OrtSessionWrapper::rebuild_cpu(std::string& error) {
    lifecycle_obs::session_rebuild(this);
    if (persistent_output_ && api_) {
`,
  },
  {
    name: 'observe rebuild_cpu CreateSession result',
    find: `    const auto model = detail::utf8_fs(model_utf8_);
    OrtStatus* st = api_->CreateSession(env_, model.c_str(), options, &session_);
    api_->ReleaseSessionOptions(options);
    if (st) {
        error = ort_error(api_, st);
        session_ = nullptr;
        return false;
    }
`,
    to: `    const auto model = detail::utf8_fs(model_utf8_);
    const uint64_t life_gen = lifecycle_obs::next_session_gen();
    OrtStatus* st = api_->CreateSession(env_, model.c_str(), options, &session_);
    api_->ReleaseSessionOptions(options);
    lifecycle_obs::session_create(this, life_gen, "CPU", st == nullptr, model_utf8_, "rebuild_cpu");
    if (st) {
        error = ort_error(api_, st);
        session_ = nullptr;
        return false;
    }
`,
  },
  {
    name: 'observe provider CreateSession result',
    find: `        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (!st) {
            provider = got;
            break;
        }
        provider_note = got + " session failed (" + ort_error(api_, st) + ")";
`,
    to: `        const uint64_t life_gen = lifecycle_obs::next_session_gen();
        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        lifecycle_obs::session_create(this, life_gen, got, st == nullptr, model_utf8_, "open");
        if (!st) {
            provider = got;
            break;
        }
        provider_note = got + " session failed (" + ort_error(api_, st) + ")";
`,
  },
  {
    name: 'observe CPU fallback CreateSession result in open_impl',
    find: `        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (st) {
            const std::string message = ort_error(api_, st);
            api_->ReleaseSessionOptions(options);
            release();
            attempted_ = true;
            status_ = message;
            error = message;
            return false;
        }
        provider = "CPU";
`,
    to: `        const uint64_t life_gen = lifecycle_obs::next_session_gen();
        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        lifecycle_obs::session_create(this, life_gen, "CPU", st == nullptr, model_utf8_, "open_cpu");
        if (st) {
            const std::string message = ort_error(api_, st);
            api_->ReleaseSessionOptions(options);
            release();
            attempted_ = true;
            status_ = message;
            error = message;
            return false;
        }
        provider = "CPU";
`,
  },
  {
    name: 'observe real Run begin/end',
    find: `    const bool reused_output = persistent_output_ != nullptr;
    OrtValue* output_value = persistent_output_;
    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    api_->ReleaseValue(input_value);
`,
    to: `    const bool reused_output = persistent_output_ != nullptr;
    OrtValue* output_value = persistent_output_;
    const int64_t life_run_t0 = lifecycle_obs::run_begin(this, reused_output, input_count);
    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    lifecycle_obs::run_end(this, life_run_t0, st == nullptr);
    api_->ReleaseValue(input_value);
`,
  },
  {
    name: 'observe mid-run fallback attempt',
    find: `    const std::string failed = provider_;
    std::fprintf(stderr, "clearroll-host warn: ai_runtime (%s): %s inference failed (%s); retrying on CPU\\n",
                 log_tag_.c_str(), failed.c_str(), why.c_str());
    std::fflush(stderr);
    std::string rebuild_error;
    if (!rebuild_cpu(rebuild_error)) {
        error = rebuild_error.empty() ? why : rebuild_error;
        available_ = false;
        status_ = error;
        return false;
    }
    status_ = "ready (CPU, " + std::to_string(threads_) + " intra-op threads); " +
              failed + " inference failed (" + why + ")";
    if (run_single_once(input_data, input_count, dims, dim_count, out, out_dims, why)) return true;
`,
    to: `    const std::string failed = provider_;
    lifecycle_obs::run_fallback(this, failed);
    std::fprintf(stderr, "clearroll-host warn: ai_runtime (%s): %s inference failed (%s); retrying on CPU\\n",
                 log_tag_.c_str(), failed.c_str(), why.c_str());
    std::fflush(stderr);
    std::string rebuild_error;
    if (!rebuild_cpu(rebuild_error)) {
        error = rebuild_error.empty() ? why : rebuild_error;
        available_ = false;
        status_ = error;
        return false;
    }
    status_ = "ready (CPU, " + std::to_string(threads_) + " intra-op threads); " +
              failed + " inference failed (" + why + ")";
    if (run_single_once(input_data, input_count, dims, dim_count, out, out_dims, why)) return true;
`,
  },
]);

addPatch('engine/host/ai/ai_runtime.cpp', [
  {
    name: 'include observer header',
    find: '#include "ai/ai_runtime.hpp"\n',
    to: '#include "ai/ai_runtime.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'reconfigure unload reason',
    find: `            if (entry->session) {
                entry->session->release();
                entry->session.reset();
                entry->last_status = entry->has_spec ? "reconfigured (reopen pending)" : "not configured";
            }
`,
    to: `            if (entry->session) {
                lifecycle_obs::ScopedReason life_reason("reconfigure");
                entry->session->release();
                entry->session.reset();
                entry->last_status = entry->has_spec ? "reconfigured (reopen pending)" : "not configured";
            }
`,
  },
  {
    name: 'observe effective ai runtime configuration',
    find: `    if (update_worker) {
        smart_worker_.configure(worker_path, effective_model);
        smart_worker_.configure_cli(effective_cli);
    }
}

void AiRuntime::set_task_model(const AiModelSpec& spec) {
`,
    to: `    if (update_worker) {
        smart_worker_.configure(worker_path, effective_model);
        smart_worker_.configure_cli(effective_cli);
    }
    lifecycle_obs::record_ai_configure(effective_ep_preference(), int(default_idle_timeout().count()),
                                       effective_device_id(), effective_intra_threads());
}

void AiRuntime::set_task_model(const AiModelSpec& spec) {
`,
  },
  {
    name: 'model switch unload reason',
    find: `        if (!unchanged && entry->session) {
            entry->session->release();
            entry->session.reset();
        }
`,
    to: `        if (!unchanged && entry->session) {
            lifecycle_obs::ScopedReason life_reason("switch_model");
            entry->session->release();
            entry->session.reset();
        }
`,
  },
  {
    name: 'clear model unload reason',
    find: `        if (entry->session) {
            entry->session->release();
            entry->session.reset();
        }
        entry->last_status = task + " model cleared";
`,
    to: `        if (entry->session) {
            lifecycle_obs::ScopedReason life_reason("clear_model");
            entry->session->release();
            entry->session.reset();
        }
        entry->last_status = task + " model cleared";
`,
  },
  {
    name: 'unload_task fallback reason',
    find: `bool AiRuntime::unload_task(const std::string& task) {
    std::shared_ptr<TaskEntry> entry;
`,
    to: `bool AiRuntime::unload_task(const std::string& task) {
    lifecycle_obs::ScopedReasonIfNone life_reason("unload_task");
    std::shared_ptr<TaskEntry> entry;
`,
  },
  {
    name: 'unload_idle fallback reason',
    find: `size_t AiRuntime::unload_idle(std::chrono::seconds max_idle) {
    std::vector<std::shared_ptr<TaskEntry>> snapshot;
`,
    to: `size_t AiRuntime::unload_idle(std::chrono::seconds max_idle) {
    lifecycle_obs::ScopedReasonIfNone life_reason("unload_idle");
    std::vector<std::shared_ptr<TaskEntry>> snapshot;
`,
  },
]);

addPatch('engine/host/segmentation_model.cpp', [
  {
    name: 'include observer header',
    find: '#include "segmentation_model.hpp"\n#include "subject_prediction_cache.hpp"\n',
    to: '#include "segmentation_model.hpp"\n#include "subject_prediction_cache.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'capture production subject source when quality is enabled',
    find: `bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                 std::string& error, bool encoded_srgb) {
    ai::AiModelSpec spec;
`,
    to: `bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
    std::string& error, bool encoded_srgb) {
    lifecycle_obs::capture_source(linear_rgb, width, height, encoded_srgb);
    ai::AiModelSpec spec;
`,
  },
  {
    name: 'treat env-resolved subject model as an onnx spec for isolated prediction cache',
    find: `    ai::AiModelSpec spec;
    const bool has_spec = ai::AiRuntime::instance().task_model_spec(kSubjectTask, spec);
    const std::string expected_path = has_spec
        ? spec.model_path
        : resolve_fallback_model(ai::AiRuntime::instance().resources_dir());
    const SegmentPreprocess prep = resolve_preprocess(has_spec ? &spec : nullptr, expected_path);
`,
    to: `    ai::AiModelSpec spec;
    const bool has_spec = ai::AiRuntime::instance().task_model_spec(kSubjectTask, spec);
    const std::string expected_path = has_spec
        ? spec.model_path
        : resolve_fallback_model(ai::AiRuntime::instance().resources_dir());
    if (!has_spec && !expected_path.empty()) {
        spec.task = kSubjectTask;
        spec.model_path = expected_path;
        spec.backend = "onnx";
    }
    const SegmentPreprocess prep = resolve_preprocess(has_spec ? &spec : nullptr, expected_path);
`,
  },
  {
    name: 'allow prediction cache for env-resolved subject model when cache dir is isolated',
    find: '        if (has_spec && spec.backend == "onnx") dir = prediction_dir();\n',
    to: '        if (!expected_path.empty() && spec.backend == "onnx") dir = prediction_dir();\n',
  },
  {
    name: 'observe prediction cache hit and captured probability',
    find: `            if (prediction_cache::load(dir, id, size_t(prep.edge) * prep.edge, probability)) {
                pw = ph = uint32_t(prep.edge);
                std::fprintf(stderr, "clearroll-host info: subject prediction cache hit\\n");
                return true;
            }
`,
    to: `            if (prediction_cache::load(dir, id, size_t(prep.edge) * prep.edge, probability)) {
                pw = ph = uint32_t(prep.edge);
                lifecycle_obs::record_prediction_cache_hit();
                lifecycle_obs::capture_probability(probability, pw, ph);
                std::fprintf(stderr, "clearroll-host info: subject prediction cache hit\\n");
                return true;
            }
`,
  },
  {
    name: 'memory stage before session open',
    find: `    std::string used_provider;
    using Clock = std::chrono::steady_clock;
`,
    to: `    lifecycle_obs::mem_stage("pre_session");
    std::string used_provider;
    using Clock = std::chrono::steady_clock;
`,
  },
  {
    name: 'capture normalized probability after real inference',
    find: `    update_cached_status(ai::AiRuntime::instance().task_status(kSubjectTask));
    if (!ok) return false;
    // The resulting mask is cached on CPU (~384 KB) per frame/geometry, while
`,
    to: `    update_cached_status(ai::AiRuntime::instance().task_status(kSubjectTask));
    if (!ok) return false;
    lifecycle_obs::capture_probability(probability, uint32_t(prep.edge), uint32_t(prep.edge));
    // The resulting mask is cached on CPU (~384 KB) per frame/geometry, while
`,
  },
  {
    name: 'observe resident release policy, infer timing and post-infer memory',
    find: `    if (!used_provider.empty() && used_provider != "CPU" && !keep_segmenter_resident()) {
        ai::AiRuntime::instance().unload_task(kSubjectTask);
    }
    const auto ms = [](auto d) { return std::chrono::duration<double, std::milli>(d).count(); };
    std::fprintf(stderr, "clearroll-host info: subject provider=%s prepare_ms=%.1f inference_ms=%.1f release_ms=%.1f\\n",
                 used_provider.c_str(), ms(ready - started), ms(inferred - ready), ms(Clock::now() - inferred));
`,
    to: `    const bool life_keep = keep_segmenter_resident();
    if (!used_provider.empty() && used_provider != "CPU" && !life_keep) {
        lifecycle_obs::ScopedReason life_reason("default_release");
        ai::AiRuntime::instance().unload_task(kSubjectTask);
    }
    const auto ms = [](auto d) { return std::chrono::duration<double, std::milli>(d).count(); };
    lifecycle_obs::record_infer_done(used_provider, ms(ready - started), ms(inferred - ready),
                                     ms(Clock::now() - inferred), life_keep);
    lifecycle_obs::mem_stage("post_infer");
    std::fprintf(stderr, "clearroll-host info: subject provider=%s prepare_ms=%.1f inference_ms=%.1f release_ms=%.1f\\n",
                 used_provider.c_str(), ms(ready - started), ms(inferred - ready), ms(Clock::now() - inferred));
`,
  },
  {
    name: 'observe prediction cache store',
    find: `    if (!id.empty()) {
        try {
            if (prediction_cache::store(dir, id, probability))
                std::fprintf(stderr, "clearroll-host info: subject prediction cache stored\\n");
        } catch (const std::exception&) {
            // Read-only directories and eviction races cannot invalidate a good prediction.
        }
    }
`,
    to: `    if (!id.empty()) {
        try {
            const bool life_stored = prediction_cache::store(dir, id, probability);
            lifecycle_obs::record_prediction_cache_store(life_stored);
            if (life_stored)
                std::fprintf(stderr, "clearroll-host info: subject prediction cache stored\\n");
        } catch (const std::exception&) {
            lifecycle_obs::record_prediction_cache_store(false);
            // Read-only directories and eviction races cannot invalidate a good prediction.
        }
    }
`,
  },
]);

addPatch('engine/host/subject_mask.cpp', [
  {
    name: 'include observer header',
    find: '#include "subject_mask.hpp"\n\n#include "local_adjust.hpp"\n',
    to: '#include "subject_mask.hpp"\n#include "lifecycle_obs.hpp"\n\n#include "local_adjust.hpp"\n',
  },
  {
    name: 'observe ellipse fallback',
    find: 'SubjectMask ellipse_mask(uint32_t w, uint32_t h) {\n    SubjectMask mask;\n',
    to: 'SubjectMask ellipse_mask(uint32_t w, uint32_t h) {\n    lifecycle_obs::record_ellipse_fallback();\n    SubjectMask mask;\n',
  },
  {
    name: 'capture production pre-morphology threshold mask',
    find: `    std::vector<uint8_t> mask(n, 0);
    int64_t raw_area = 0;
    for (size_t i = 0; i < n; ++i) {
        mask[i] = smooth[i] >= 0.5f ? 1 : 0;
        raw_area += mask[i];
    }
`,
    to: `    std::vector<uint8_t> mask(n, 0);
    int64_t raw_area = 0;
    for (size_t i = 0; i < n; ++i) {
        mask[i] = smooth[i] >= 0.5f ? 1 : 0;
        raw_area += mask[i];
    }
    lifecycle_obs::capture_threshold_mask(mask, mw, mh);
`,
  },
  {
    name: 'capture final SDF result on production model path',
    find: `        if (model_rgb && predict_subject_probability(model_rgb, model_w, model_h, probability, pw, ph,
                                                     model_error, source_ready)) {
            std::lock_guard<std::mutex> lock(log_mu);
            last_logged_error.clear();
            return mask_from_probability(probability, pw, ph, mw, mh);
        }
`,
    to: `        if (model_rgb && predict_subject_probability(model_rgb, model_w, model_h, probability, pw, ph,
                                                     model_error, source_ready)) {
            std::lock_guard<std::mutex> lock(log_mu);
            last_logged_error.clear();
            SubjectMask life_mask = mask_from_probability(probability, pw, ph, mw, mh);
            lifecycle_obs::capture_final_mask(life_mask.sdf, life_mask.w, life_mask.h);
            return life_mask;
        }
`,
  },
  {
    name: 'observe mask cache hit and miss',
    find: `    {
        std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
        const auto found = g_mask_cache.find(key);
        if (found != g_mask_cache.end()) return found->second;
    }
    SubjectMask mask = build_subject_mask_uncached(rgb, w, h, source, allow_source_matte);
`,
    to: `    {
        std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
        const auto found = g_mask_cache.find(key);
        if (found != g_mask_cache.end()) {
            lifecycle_obs::record_mask_cache(true, allow_source_matte);
            return found->second;
        }
    }
    lifecycle_obs::record_mask_cache(false, allow_source_matte);
    SubjectMask mask = build_subject_mask_uncached(rgb, w, h, source, allow_source_matte);
`,
  },
  {
    name: 'observe mask cache clear',
    find: `void clear_subject_mask_cache() {
    std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
    g_mask_cache.clear();
}
`,
    to: `void clear_subject_mask_cache() {
    size_t life_entries = 0;
    {
        std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
        life_entries = g_mask_cache.size();
        g_mask_cache.clear();
    }
    lifecycle_obs::record_mask_cache_clear(life_entries);
}
`,
  },
]);

addPatch('engine/host/ai_handlers.cpp', [
  {
    name: 'include observer header',
    find: '#include "ai/ai_runtime.hpp"\n#include "host_context.hpp"\n',
    to: '#include "ai/ai_runtime.hpp"\n#include "host_context.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'explicit ai_unload reason',
    find: `    size_t count = 0;
    if (task.empty()) count = spkhost::ai::AiRuntime::instance().unload_all();
    else if (spkhost::ai::AiRuntime::instance().unload_task(task)) count = 1;
`,
    to: `    size_t count = 0;
    lifecycle_obs::ScopedReason life_reason("explicit");
    if (task.empty()) count = spkhost::ai::AiRuntime::instance().unload_all();
    else if (spkhost::ai::AiRuntime::instance().unload_task(task)) count = 1;
`,
  },
]);

addPatch('engine/host/session_handlers.cpp', [
  {
    name: 'include observer header',
    find: '#include "session_handlers.hpp"\n#include "rpc_handlers.hpp"\n',
    to: '#include "session_handlers.hpp"\n#include "rpc_handlers.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'observe real open session',
    find: `    const bool full_resolution = staged.bayer ? !staged.bayer->half_size : !effective_options.half_size;
    return open_reply(*s, d, opened, open_ms, prefetch_hit, full_resolution);
`,
    to: `    const bool full_resolution = staged.bayer ? !staged.bayer->half_size : !effective_options.half_size;
    lifecycle_obs::record_open(d.frame.width, d.frame.height, s->raw_metadata.has_value(),
                               bool(staged.bayer), full_resolution, prefetch_hit,
                               int(process_version));
    return open_reply(*s, d, opened, open_ms, prefetch_hit, full_resolution);
`,
  },
]);

addPatch('engine/host/export_handlers.cpp', [
  {
    name: 'include observer header',
    find: '#include "export_handlers.hpp"\n#include "rpc_handlers.hpp"\n',
    to: '#include "export_handlers.hpp"\n#include "rpc_handlers.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'observe export completion',
    find: `    progress_event_id(job.session_id, prep.progress, 1, "done");
    return r;
}
`,
    to: `    lifecycle_obs::record_export_done(v.width, v.height, prep.req.rgba16, v.print_cached,
                                     size_t(bytes));
    progress_event_id(job.session_id, prep.progress, 1, "done");
    return r;
}
`,
  },
  {
    name: 'memory stage S1 after export subject source trim',
    find: `    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        if (fresh_subject_source && host.engine) spk::view::trim_idle_memory(host.engine);
    }
`,
    to: `    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        if (fresh_subject_source && host.engine) spk::view::trim_idle_memory(host.engine);
        lifecycle_obs::mem_stage("S1");
    }
`,
  },
]);

addPatch('engine/host/host_context.cpp', [
  {
    name: 'include observer header',
    find: '#include "host_context.hpp"\n\n#include "rpc_common.hpp"\n',
    to: '#include "host_context.hpp"\n#include "lifecycle_obs.hpp"\n\n#include "rpc_common.hpp"\n',
  },
  {
    name: 'editor suspend unload reason',
    find: `    spk::view::trim_idle_memory(engine);
    spkhost::ai::AiRuntime::instance().unload_all();
}
`,
    to: `    spk::view::trim_idle_memory(engine);
    lifecycle_obs::ScopedReason life_reason("editor_suspend");
    spkhost::ai::AiRuntime::instance().unload_all();
}
`,
  },
]);

addPatch('engine/src/gpu/vulkan_gpu.cpp', [
  {
    name: 'include observer header',
    find: '#include "gpu.hpp"\n#include "file_path.hpp"\n',
    to: '#include "gpu.hpp"\n#include "file_path.hpp"\n#include "lifecycle_obs.hpp"\n',
  },
  {
    name: 'record selected Vulkan physical device LUID locally',
    find: `    vkGetPhysicalDeviceMemoryProperties(physical_, &memory_properties_);
`,
    to: `    vkGetPhysicalDeviceMemoryProperties(physical_, &memory_properties_);
    {
        bool life_luid_valid = false;
        uint32_t life_luid_low = 0, life_luid_high = 0;
        if (vkGetPhysicalDeviceProperties2) {
            VkPhysicalDeviceIDProperties life_id{};
            life_id.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ID_PROPERTIES;
            VkPhysicalDeviceProperties2 life_props{};
            life_props.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2;
            life_props.pNext = &life_id;
            vkGetPhysicalDeviceProperties2(physical_, &life_props);
            if (life_id.deviceLUIDValid) {
                std::memcpy(&life_luid_low, life_id.deviceLUID, sizeof(uint32_t));
                std::memcpy(&life_luid_high, life_id.deviceLUID + 4, sizeof(uint32_t));
                life_luid_valid = true;
            }
        }
        lifecycle_obs::record_vulkan_luid(life_luid_valid, life_luid_low, life_luid_high);
    }
`,
  },
]);

// ---------------------------------------------------------------------------
// Apply (or dry-check) patches in memory.
// ---------------------------------------------------------------------------
const sourcePlan = [];
const manifestFiles = [];
for (const [rel, list] of patches) {
  const abs = join(repo, rel);
  const out = apply(readLf(abs), list, rel);
  sourcePlan.push({ rel, text: out.text, applied: out.applied });
  manifestFiles.push({
    file: rel,
    sourceSha256: sha256(readFileSync(abs)),
    generatedSha256: sha256(Buffer.from(out.text)),
    anchors: out.applied,
  });
}
if (flags.clean) {
  // Clean control copy: no observer header and no source patches.
  console.log('[build] variant=clean (no anchored patches)');
} else {
  console.log(`[build] anchors ok: ${manifestFiles.length} generated files, ` +
              `${manifestFiles.reduce((n, f) => n + f.anchors.length, 0)} anchored patches`);
  for (const f of manifestFiles) {
    console.log(`[build]   ${f.file}: ${f.anchors.length} anchors`);
  }
}
if (flags.check) {
  console.log('[build] check ok (no files written, no compiler or device used)');
  process.exit(0);
}

// ---------------------------------------------------------------------------
// Fresh out-of-repository source copy and CMake/Ninja Release build.
// ---------------------------------------------------------------------------
const outDir = resolve(process.cwd(), flags.out);
const parent = dirname(outDir);
let parentReal;
try {
  if (!statSync(parent).isDirectory()) throw new Error('parent is not a directory');
  parentReal = realpathSync(parent);
} catch (e) {
  die(`out parent directory must already exist (${e.code ?? 'error'})`);
}
if (parentReal === repo || parentReal.startsWith(repo + sep)) {
  die('out directory must resolve outside the repository');
}
try {
  lstatSync(outDir);
  die('out directory already exists; refusing to overwrite');
} catch (e) {
  if (e.code !== 'ENOENT') throw e;
}
mkdirSync(outDir, { recursive: false });
const srcRoot = join(outDir, 'src');
const buildRoot = join(outDir, 'build');
mkdirSync(srcRoot, { recursive: false });

const skipNames = new Set(['.git']);
const skippedModelFiles = [];
let copiedFiles = 0;
function copyTree(srcAbs, dstAbs, relBase) {
  const st = lstatSync(srcAbs);
  if (st.isSymbolicLink()) die(`refusing symlink in source copy (${relBase})`);
  if (st.isDirectory()) {
    mkdirSync(dstAbs, { recursive: true });
    for (const name of readdirSync(srcAbs).sort()) {
      if (skipNames.has(name)) continue;
      copyTree(join(srcAbs, name), join(dstAbs, name), relBase ? `${relBase}/${name}` : name);
    }
    return;
  }
  if (!st.isFile()) die(`unsupported file type in source copy (${relBase})`);
  if (nameIsOnnx(srcAbs)) {
    skippedModelFiles.push(relBase);
    return;
  }
  copyFileSync(srcAbs, dstAbs);
  copiedFiles += 1;
}
function nameIsOnnx(path) {
  return /\.onnx$/i.test(basename(path));
}
copyTree(join(repo, 'engine'), join(srcRoot, 'engine'), 'engine');
copyTree(join(repo, 'assets', 'DI'), join(srcRoot, 'assets', 'DI'), 'assets/DI');
copyTree(join(repo, 'license'), join(srcRoot, 'license'), 'license');
copyFileSync(join(repo, 'CMakeLists.txt'), join(srcRoot, 'CMakeLists.txt'));
copiedFiles += 1;

if (!flags.clean) {
  for (const item of sourcePlan) {
    const target = join(srcRoot, item.rel);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, item.text, 'utf8');
  }
  copyFileSync(obsHeaderSrc, join(srcRoot, 'engine', 'src', 'lifecycle_obs.hpp'));
}

const cmakeArgs = [
  '-S', srcRoot,
  '-B', buildRoot,
  '-G', 'Ninja',
  '-DCMAKE_BUILD_TYPE=Release',
  '-DSPEKTRALAB_REQUIRE_VULKAN=ON',
  '-DSPEKTRALAB_BUILD_NATIVE_RAW=ON',
  '-DSPEKTRALAB_BUILD_HOST=ON',
  '-DSPEKTRALAB_STATIC_RUNTIME=ON',
  '-DSPEKTRALAB_LIBRAW_OPENMP=ON',
  '-DSPEKTRALAB_BUILD_DESKTOP=OFF',
  '-DSPEKTRALAB_ENABLE_LTO=OFF',
  '-DBUILD_TESTING=OFF',
  `-DSPEKTRALAB_DEPS_DIR=${deps}`,
  `-DSPEKTRALAB_GLSLANG=${glslang}`,
  '-DCMAKE_C_COMPILER=gcc',
  '-DCMAKE_CXX_COMPILER=g++',
];
run('cmake', cmakeArgs, 300_000);
run('cmake', ['--build', buildRoot, '--target', 'clearroll-host', '--parallel', String(flags.jobs)], 3_600_000);

const exe = join(buildRoot, 'engine', 'host', 'clearroll-host.exe');
if (!existsSync(exe)) die('clearroll-host.exe missing after build');
const resources = join(buildRoot, 'engine', 'resources');
if (!existsSync(resources)) die('engine resources missing after build');
const gxx = spawnSync('g++', ['--version'], { encoding: 'utf8' });
const manifest = {
  schema: 'lifecycle-native-build/1',
  variant: flags.clean ? 'clean' : 'diagnostic',
  compiler: (gxx.stdout ?? '').split(/\r?\n/)[0].trim(),
  flags: ['-DCMAKE_BUILD_TYPE=Release'],
  cmake: [
    '-G Ninja',
    '-DSPEKTRALAB_REQUIRE_VULKAN=ON',
    '-DSPEKTRALAB_BUILD_NATIVE_RAW=ON',
    '-DSPEKTRALAB_BUILD_HOST=ON',
    '-DSPEKTRALAB_STATIC_RUNTIME=ON',
    '-DSPEKTRALAB_LIBRAW_OPENMP=ON',
    '-DSPEKTRALAB_BUILD_DESKTOP=OFF',
    '-DSPEKTRALAB_ENABLE_LTO=OFF',
    '-DBUILD_TESTING=OFF',
  ],
  depsPins: ORT_PINS,
  copiedFiles,
  skippedModelFiles,
  generated: flags.clean ? [] : manifestFiles,
  observerHeader: flags.clean ? null : { file: 'engine/src/lifecycle_obs.hpp', sha256: sha256(readFileSync(obsHeaderSrc)) },
  executable: {
    relative: 'engine/host/clearroll-host.exe',
    sha256: sha256(readFileSync(exe)),
    bytes: readFileSync(exe).length,
  },
  resourcesRelative: 'engine/resources',
  notes: [
    'Product sources are untouched; only this fresh out-of-repository copy was built.',
    'No .onnx model was copied into the generated source tree; driver points to the repository model.',
    'Read-only runtime dependencies were used from the caller-supplied deps directory.',
  ],
};
writeFileSync(join(outDir, 'build-manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
console.log(`[build] ok: variant=${manifest.variant} exeSha256=${manifest.executable.sha256} bytes=${manifest.executable.bytes}`);

function run(cmd, args, timeoutMs) {
  const res = spawnSync(cmd, args, {
    cwd: outDir,
    encoding: 'utf8',
    timeout: timeoutMs,
    maxBuffer: 64 * 1024 * 1024,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  if (res.error && res.error.code === 'ETIMEDOUT') die(`${cmd} timed out after ${timeoutMs} ms`);
  if (res.error) die(`${cmd} spawn failed (${res.error.code ?? 'error'})`);
  if (res.status !== 0) {
    const lines = `${res.stdout ?? ''}\n${res.stderr ?? ''}`.split(/\r?\n/);
    const important = lines.filter((l) =>
      /error:|fatal error:|FAILED:|CMake Error|ninja: error|undefined reference/.test(l));
    process.stderr.write((important.length ? important.slice(-60) : lines.slice(-80)).join('\n') + '\n');
    die(`${cmd} failed with status ${res.status}`);
  }
}
