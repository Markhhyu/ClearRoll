// Build the standalone ISNet DirectML probe. Product sources stay untouched:
// instrumented copies of three translation units are generated under a
// caller-supplied fresh out-of-repository build directory, every anchor is
// matched exactly and counted, and only then is g++ invoked. No directory or
// file is ever deleted.
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { copyFileSync, lstatSync, mkdirSync, readFileSync, realpathSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve, sep } from 'node:path';

const here = import.meta.dirname;
const cli = process.argv.slice(2);
if (cli.length !== 1 || cli[0].startsWith('--')) {
  console.error('usage: node build.mjs <fresh-out-of-repo-build-dir>');
  process.exit(2);
}
const repo = realpathSync(resolve(here, '../../../../..'));
const buildDir = resolve(process.cwd(), cli[0]);
const parent = dirname(buildDir);
let parentReal;
try {
  if (!statSync(parent).isDirectory()) throw new Error('parent is not a directory');
  parentReal = realpathSync(parent);
} catch (e) {
  console.error(`[build] parent directory must already exist: ${e.message}`);
  process.exit(2);
}
if (parentReal === repo || parentReal.startsWith(repo + sep)) {
  console.error('[build] build directory parent must resolve outside the repository');
  process.exit(2);
}
try {
  lstatSync(buildDir);
  console.error('[build] build directory already exists; refusing to overwrite');
  process.exit(2);
} catch (e) {
  if (e.code !== 'ENOENT') throw e;
}
try {
  mkdirSync(buildDir, { recursive: false });
} catch (e) {
  console.error(`[build] could not create fresh single-layer build directory: ${e.message}`);
  process.exit(2);
}
const genDir = join(buildDir, 'gen');
const outExe = join(buildDir, 'probe.exe');
mkdirSync(genDir, { recursive: false });

const sha256 = (buf) => createHash('sha256').update(buf).digest('hex');
const readLf = (rel) => readFileSync(join(repo, rel), 'utf8').replace(/\r\n/g, '\n');
const countOf = (text, needle) => {
  let n = 0;
  let at = 0;
  for (;;) {
    const hit = text.indexOf(needle, at);
    if (hit < 0) return n;
    n += 1;
    at = hit + needle.length;
  }
};

function apply(text, patches, file) {
  const applied = [];
  for (const patch of patches) {
    for (const [op, needle, expected] of [
      ['replace', patch.find, patch.replaceCount ?? 1],
      ...(patch.expect ?? []).map(([kind, needle, expected]) => [kind, needle, expected]),
    ]) {
      if (op === 'replace') {
        const got = countOf(text, needle);
        if (got !== expected) {
          throw new Error(`${file}: anchor ${patch.name}: found ${got}, expected ${expected}`);
        }
        text = text.split(needle).join(patch.to);
        applied.push({ name: patch.name, matches: got });
      } else if (op === 'absent') {
        const got = countOf(text, needle);
        if (got !== expected) {
          throw new Error(`${file}: post-check ${needle}: found ${got}, expected ${expected}`);
        }
      }
    }
  }
  return { text, applied };
}

// ---------------------------------------------------------------------------
// Anchors. Every find string must match exactly (count checked by apply()).
// ---------------------------------------------------------------------------
const ortSession = readLf('engine/host/ai/ort_session.cpp');
const ortPatches = [
  {
    name: 'include observer',
    find: '#include "ai/ort_session.hpp"\n#include "ai/ort_compat.hpp"\n',
    to: '#include "ai/ort_session.hpp"\n#include "ai/ort_compat.hpp"\n#include "probe_observer.hpp"\n',
  },
  {
    name: 'observe setter statuses on the real options object and reject failures',
    find: `    auto ignore = [&](OrtStatus* opt) {
        if (opt) api->ReleaseStatus(opt);
    };
    ignore(api->SetIntraOpNumThreads(options, threads));
    ignore(api->SetInterOpNumThreads(options, 1));
`,
    to: `    auto setter_failure = [&](const char* name, int value, OrtStatus* st) -> bool {
        if (!st) {
            probe_obs::record_setter(name, value, true, "");
            return false;
        }
        const char* raw = api->GetErrorMessage(st);
        const std::string message = raw ? raw : "unknown error";
        probe_obs::record_setter(name, value, false, message);
        api->ReleaseStatus(st);
        error = std::string(name) + " failed: " + message;
        if (options) {
            api->ReleaseSessionOptions(options);
            options = nullptr;
        }
        return true;
    };
    if (setter_failure("intraOp", threads, api->SetIntraOpNumThreads(options, threads))) return false;
    if (setter_failure("interOp", 1, api->SetInterOpNumThreads(options, 1))) return false;
`,
    expect: [
      ['absent', 'ignore(api->SetIntraOpNumThreads', 0],
      ['absent', 'ignore(api->SetInterOpNumThreads', 0],
    ],
  },
  {
    name: 'observe graph setter, arm strict node no-CPU config and profile prefix',
    find: `    ignore(api->SetSessionGraphOptimizationLevel(options, opt_level));
    return true;
}
`,
    to: `    if (setter_failure("graphOpt", int(opt_level), api->SetSessionGraphOptimizationLevel(options, opt_level))) return false;
    if (probe_obs::strict_node_no_cpu_armed()) {
        probe_obs::record_strict_config_attempt();
        OrtStatus* cst = api->AddSessionConfigEntry(options, "session.disable_cpu_ep_fallback", "1");
        if (!cst) {
            probe_obs::record_strict_config_set(true, "");
            if (api->GetSessionConfigEntry) {
                char value[64]{};
                size_t value_size = sizeof(value);
                OrtStatus* gst = api->GetSessionConfigEntry(options, "session.disable_cpu_ep_fallback", value, &value_size);
                if (!gst) {
                    probe_obs::record_strict_config_readback(true, value);
                } else {
                    const char* raw = api->GetErrorMessage(gst);
                    probe_obs::record_strict_config_readback(false, raw ? raw : "readback failed");
                    api->ReleaseStatus(gst);
                }
            }
        } else {
            const char* raw = api->GetErrorMessage(cst);
            probe_obs::record_strict_config_set(false, raw ? raw : "AddSessionConfigEntry failed");
            api->ReleaseStatus(cst);
        }
    }
    if (!probe_obs::profile_prefix_wide().empty()) {
        OrtStatus* pst = api->EnableProfiling(options, probe_obs::profile_prefix_wide().c_str());
        if (!pst) {
            probe_obs::record_profile_enable(true, "");
        } else {
            const char* raw = api->GetErrorMessage(pst);
            probe_obs::record_profile_enable(false, raw ? raw : "EnableProfiling failed");
            api->ReleaseStatus(pst);
        }
    }
    return true;
}
`,
    expect: [
      ['absent', 'ignore(api->SetSessionGraphOptimizationLevel', 0],
      ['absent', 'auto ignore = ', 0],
    ],
  },
  {
    name: 'observe DML provider option calls',
    find: `        OrtStatus* st = api->DisableMemPattern(options);
        if (st) { note = ort_error(api, st); return false; }
        st = api->SetSessionExecutionMode(options, ORT_SEQUENTIAL);
        if (st) { note = ort_error(api, st); return false; }
        auto append = detail::dll_proc<AppendDmlFn>(reinterpret_cast<HMODULE>(module), "OrtSessionOptionsAppendExecutionProvider_DML");
        if (!append) {
            if (explain) {
                note = "OrtSessionOptionsAppendExecutionProvider_DML is not exported by this onnxruntime.dll";
            }
            return false;
        }
        st = append(options, device_id);
        if (st) { note = ort_error(api, st); return false; }
`,
    to: `        OrtStatus* st = api->DisableMemPattern(options);
        probe_obs::record_dml_option("disable_mem_pattern", st == nullptr, st ? api->GetErrorMessage(st) : nullptr);
        if (st) { note = ort_error(api, st); return false; }
        st = api->SetSessionExecutionMode(options, ORT_SEQUENTIAL);
        probe_obs::record_dml_option("execution_sequential", st == nullptr, st ? api->GetErrorMessage(st) : nullptr);
        if (st) { note = ort_error(api, st); return false; }
        auto append = detail::dll_proc<AppendDmlFn>(reinterpret_cast<HMODULE>(module), "OrtSessionOptionsAppendExecutionProvider_DML");
        if (!append) {
            probe_obs::record_dml_append(false, "OrtSessionOptionsAppendExecutionProvider_DML is not exported by this onnxruntime.dll");
            if (explain) {
                note = "OrtSessionOptionsAppendExecutionProvider_DML is not exported by this onnxruntime.dll";
            }
            return false;
        }
        st = append(options, device_id);
        probe_obs::record_dml_append(st == nullptr, st ? api->GetErrorMessage(st) : nullptr);
        if (st) { note = ort_error(api, st); return false; }
`,
  },
  {
    name: 'observe provider append and session creation attempts',
    find: `    void* mod = OrtDllLoader::instance().native_handle();
    for (int i = 0; i < ntries && !session_; ++i) {
        std::string got, why;
        const bool explain = want_ != "auto";
        if (!append_provider(api_, mod, options, tries[i], device_id_, explain, got, why)) {
`,
    to: `    void* mod = OrtDllLoader::instance().native_handle();
    for (int i = 0; i < ntries && !session_; ++i) {
        std::string got, why;
        const bool explain = want_ != "auto";
        const bool provider_appended = append_provider(api_, mod, options, tries[i], device_id_, explain, got, why);
        probe_obs::record_provider_attempt(tries[i], provider_appended ? got : why, provider_appended);
        if (!provider_appended) {
`,
  },
  {
    name: 'observe CPU CreateSession result in rebuild_cpu',
    find: `    OrtStatus* st = api_->CreateSession(env_, model.c_str(), options, &session_);
    api_->ReleaseSessionOptions(options);
    if (st) {
        error = ort_error(api_, st);
        session_ = nullptr;
        return false;
    }
`,
    to: `    OrtStatus* st = api_->CreateSession(env_, model.c_str(), options, &session_);
    api_->ReleaseSessionOptions(options);
    if (st) {
        const char* raw = api_->GetErrorMessage(st);
        probe_obs::record_session_create("CPU", false, raw ? raw : "unknown error");
        error = ort_error(api_, st);
        session_ = nullptr;
        return false;
    }
    probe_obs::record_session_create("CPU", true, nullptr);
`,
  },
  {
    name: 'observe DirectML CreateSession result',
    find: `        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (!st) {
            provider = got;
            break;
        }
        provider_note = got + " session failed (" + ort_error(api_, st) + ")";
`,
    to: `        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (!st) {
            probe_obs::record_session_create(got, true, nullptr);
            provider = got;
            break;
        }
        {
            const char* raw = api_->GetErrorMessage(st);
            probe_obs::record_session_create(got, false, raw ? raw : "unknown error");
        }
        provider_note = got + " session failed (" + ort_error(api_, st) + ")";
    `,
  },
  {
    name: 'observe CPU fallback CreateSession result in open_impl (including invalid mode)',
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
    to: `        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (st) {
            const char* raw = api_->GetErrorMessage(st);
            probe_obs::record_session_create("CPU", false, raw ? raw : "unknown error");
            const std::string message = ort_error(api_, st);
            api_->ReleaseSessionOptions(options);
            release();
            attempted_ = true;
            status_ = message;
            error = message;
            return false;
        }
        probe_obs::record_session_create("CPU", true, nullptr);
        provider = "CPU";
`,
  },
  {
    name: 'observe session open provider/threads/want/device/fallback policy',
    find: `    provider_ = provider;
    available_ = true;
    touch();
`,
    to: `    provider_ = provider;
    available_ = true;
    probe_obs::record_open(provider_, threads_, want_, device_id_, allow_fallback_);
    touch();
`,
  },
  {
    name: 'observe Run success/failure immediately after real api_->Run with buffer reuse flag',
    find: `    const bool reused_output = persistent_output_ != nullptr;
    OrtValue* output_value = persistent_output_;
    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    api_->ReleaseValue(input_value);
`,
    to: `    const bool reused_output = persistent_output_ != nullptr;
    OrtValue* output_value = persistent_output_;
    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    probe_obs::record_run(provider_, reused_output, st == nullptr);
    api_->ReleaseValue(input_value);
`,
  },
  {
    name: 'observe fallback attempts in both runners',
    find: '    const std::string failed = provider_;\n',
    replaceCount: 2,
    to: '    probe_obs::record_fallback_attempt(provider_);\n    const std::string failed = provider_;\n',
  },
  {
    name: 'end real ORT profiling before session release in profile mode',
    find: `void OrtSessionWrapper::release() {
    if (api_) {
`,
    to: `void OrtSessionWrapper::release() {
    if (api_ && session_ && probe_obs::profiling_armed()) {
        probe_obs::record_profile_begin_end();
        OrtAllocator* allocator = nullptr;
        OrtStatus* ast = api_->GetAllocatorWithDefaultOptions(&allocator);
        if (!ast && allocator) {
            char* profile_name = nullptr;
            OrtStatus* pst = api_->SessionEndProfiling(session_, allocator, &profile_name);
            if (!pst && profile_name) {
                probe_obs::record_profile_file(profile_name);
            } else {
                const char* raw = pst ? api_->GetErrorMessage(pst) : "empty profile filename";
                probe_obs::record_profile_end_error(raw ? raw : "profiling end failed");
            }
            if (pst) api_->ReleaseStatus(pst);
            if (profile_name) allocator->Free(allocator, profile_name);
        } else {
            probe_obs::record_profile_end_error(ast ? api_->GetErrorMessage(ast) : "allocator unavailable");
            if (ast) api_->ReleaseStatus(ast);
        }
    }
    if (api_) {
`,
  },
];
const ortOut = apply(ortSession, ortPatches, 'engine/host/ai/ort_session.cpp');
if (countOf(ortOut.text, 'probe_obs::record_setter') !== 2) {
  throw new Error('ort_session: expected exactly 2 record_setter sites');
}
if (countOf(ortOut.text, 'probe_obs::record_run(') !== 1) {
  throw new Error('ort_session: expected exactly 1 Run observation hook');
}
if (countOf(ortOut.text, 'probe_obs::record_session_create(') !== 6) {
  throw new Error('ort_session: expected exactly 6 CreateSession observation hooks');
}
if (countOf(ortOut.text, 'probe_obs::record_session_create("CPU"') !== 4 ||
    countOf(ortOut.text, 'probe_obs::record_session_create(got') !== 2) {
  throw new Error('ort_session: expected CPU and provider CreateSession observations in both success/failure paths');
}

const subjectMask = readLf('engine/host/subject_mask.cpp');
const subjectMaskPatches = [
  {
    name: 'include observer',
    find: '#include "subject_mask.hpp"\n\n#include "local_adjust.hpp"\n',
    to: '#include "subject_mask.hpp"\n#include "probe_observer.hpp"\n\n#include "local_adjust.hpp"\n',
  },
  {
    name: 'record ellipse fallback substitution',
    find: 'SubjectMask ellipse_mask(uint32_t w, uint32_t h) {\n',
    to: 'SubjectMask ellipse_mask(uint32_t w, uint32_t h) {\n    probe_obs::record_ellipse_fallback();\n',
  },
  {
    name: 'capture frozen smooth>=0.5f pre-morphology threshold mask stage directly',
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
    probe_obs::capture_threshold_mask(mask, mw, mh);
`,
  },
];
const subjectMaskOut = apply(subjectMask, subjectMaskPatches, 'engine/host/subject_mask.cpp');
if (countOf(subjectMaskOut.text, 'probe_obs::capture_threshold_mask') !== 1) {
  throw new Error('subject_mask: expected exactly 1 capture hook');
}
if (countOf(subjectMaskOut.text, 'probe_obs::record_ellipse_fallback') !== 1) {
  throw new Error('subject_mask: expected exactly 1 ellipse hook');
}

const segmentation = readLf('engine/host/segmentation_model.cpp');
const segmentationPatches = [
  {
    name: 'export production normalize_probability and to_square_input wrappers',
    find: '}  // namespace spkhost\n',
    to: `bool probe_normalize_probability(const std::vector<float>& raw, int edge, bool use_sigmoid,
                                 std::vector<float>& probability, std::string& error) {
    return normalize_probability(raw, edge, use_sigmoid, probability, error);
}

bool probe_to_square_input(const float* rgb, uint32_t width, uint32_t height, bool encoded,
                           const std::string& model_path, std::vector<float>& input) {
    const SegmentPreprocess prep = resolve_preprocess(nullptr, model_path);
    return to_square_input(rgb, width, height, encoded, prep, input);
}

}  // namespace spkhost
`,
  },
];
const segmentationOut = apply(segmentation, segmentationPatches, 'engine/host/segmentation_model.cpp');

// ---------------------------------------------------------------------------
// Materialize generated copies and compile (buildDir/gen are fresh; nothing is deleted).
// ---------------------------------------------------------------------------
const headerSrc = join(here, 'probe_observer.hpp');
copyFileSync(headerSrc, join(buildDir, 'probe_observer.hpp'));

const generated = [
  ['gen/ort_session.cpp', 'engine/host/ai/ort_session.cpp', ortOut, ortPatches.map((p) => p.name)],
  ['gen/subject_mask.cpp', 'engine/host/subject_mask.cpp', subjectMaskOut, subjectMaskPatches.map((p) => p.name)],
  ['gen/segmentation_model.cpp', 'engine/host/segmentation_model.cpp', segmentationOut,
    segmentationPatches.map((p) => p.name)],
];
const manifestGenerated = [];
for (const [rel, source, out] of generated) {
  const target = join(buildDir, rel);
  writeFileSync(target, out.text);
  manifestGenerated.push({
    file: rel,
    source,
    sourceSha256: sha256(readFileSync(join(repo, source))),
    generatedSha256: sha256(Buffer.from(out.text)),
    anchors: out.applied,
  });
}

const flags = ['-std=c++20', '-O2', '-DNDEBUG'];
const includes = [
  '-I' + join(buildDir),
  '-I' + join(repo, 'engine/host'),
  '-I' + join(repo, 'engine/include'),
  '-I' + join(repo, 'engine/src'),
  '-I' + join(repo, 'engine/src/core'),
  '-I' + join(repo, 'engine/third_party/onnxruntime/include'),
  '-I' + join(repo, 'engine/third_party/stb'),
];
const sources = [
  join(here, 'probe.cpp'),
  join(buildDir, 'gen/ort_session.cpp'),
  join(buildDir, 'gen/subject_mask.cpp'),
  join(buildDir, 'gen/segmentation_model.cpp'),
  join(repo, 'engine/host/ai/ai_runtime.cpp'),
  join(repo, 'engine/host/local_adjust.cpp'),
  join(repo, 'engine/host/ai/inpaint_fast_ort.cpp'),
  join(repo, 'engine/host/ai/inpaint_worker_proc.cpp'),
  join(repo, 'engine/host/ai/inpaint_worker_client.cpp'),
  join(repo, 'engine/src/core/json.cpp'),
];
const link = ['-static', '-lpsapi', '-lws2_32', '-lshell32', '-ldxgi', '-ldxguid', '-lole32', '-lversion'];
const args = [...flags, ...includes, ...sources, '-o', outExe, ...link];
const COMPILE_TIMEOUT_MS = 180_000;
console.log(`[build] generated ${generated.length} instrumented copies under <build-dir>/gen`);
console.log(`[build] g++ ${flags.join(' ')} ... -o <build-dir>/probe.exe`);
const res = spawnSync('g++', args, {
  cwd: repo,
  encoding: 'utf8',
  timeout: COMPILE_TIMEOUT_MS,
  maxBuffer: 32 * 1024 * 1024,
  stdio: ['ignore', 'pipe', 'pipe'],
});
if (res.error && res.error.code === 'ETIMEDOUT') {
  throw new Error(`g++ timed out after ${COMPILE_TIMEOUT_MS} ms`);
}
if (res.error) throw res.error;
if (res.signal) throw new Error(`g++ terminated by signal ${res.signal}`);
if (res.status !== 0) {
  const text = `${res.stdout ?? ''}\n${res.stderr ?? ''}`;
  const errors = text.split(/\r?\n/).filter((l) => /error:|fatal error:|undefined reference|collect2:/.test(l));
  process.stderr.write(errors.slice(-50).join('\n') + '\n');
  if (!errors.length) process.stderr.write(text.slice(-6000) + '\n');
  throw new Error(`g++ failed with status ${res.status}`);
}

const gxx = spawnSync('g++', ['--version'], { encoding: 'utf8' });
const manifest = {
  schema: 1,
  compiler: (gxx.stdout ?? '').split(/\r?\n/)[0].trim(),
  flags: ['-O2', '-DNDEBUG'],
  standard: 'c++20',
  linkFlags: ['-static', '-lpsapi', '-lws2_32', '-lshell32', '-ldxgi', '-ldxguid', '-lole32', '-lversion'],
  sources: [
    'scripts/inference-study/isnet/dml/native/probe.cpp',
    '<build-dir>/gen/ort_session.cpp',
    '<build-dir>/gen/subject_mask.cpp',
    '<build-dir>/gen/segmentation_model.cpp',
    'engine/host/ai/ai_runtime.cpp',
    'engine/host/local_adjust.cpp',
    'engine/host/ai/inpaint_fast_ort.cpp',
    'engine/host/ai/inpaint_worker_proc.cpp',
    'engine/host/ai/inpaint_worker_client.cpp',
    'engine/src/core/json.cpp',
  ],
  generated: manifestGenerated,
  observerHeader: { file: 'probe_observer.hpp', sha256: sha256(readFileSync(headerSrc)) },
  executable: { name: 'probe.exe', sha256: sha256(readFileSync(outExe)), bytes: readFileSync(outExe).length },
  notes: [
    'All product source files remain unmodified.',
    'The caller must pass a fresh out-of-repository build directory whose parent already exists; build.mjs creates only that single layer and never deletes or overwrites anything.',
    'ort_session.cpp copy: observes the three real options-object setter statuses and rejects failures; observes DML EP option calls (DisableMemPattern, ORT_SEQUENTIAL, append), provider/session attempts (including real CPU CreateSession in rebuild_cpu and in the open_impl CPU/no-EP fallback branch, with failures recorded as ok=false plus error and never as successes), open provider/want/device/threads/fallback policy, each real api_->Run outcome with buffer-reuse flag, and mid-run fallback attempts; when armed by the probe only, sets session.disable_cpu_ep_fallback=1 with readback (strict mode) and EnableProfiling with the output-dir prefix (profile mode), and calls SessionEndProfiling before session release.',
    'subject_mask.cpp copy: captures the smooth>=0.5f threshold mask directly at the production pre-morphology stage and notes any centred-ellipse fallback; algorithms otherwise unchanged.',
    'segmentation_model.cpp copy: exports wrappers around the existing normalize_probability and to_square_input functions; existing paths unchanged.',
  ],
};
writeFileSync(join(buildDir, 'build-manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
console.log(`[build] ok: probe.exe sha256=${manifest.executable.sha256} bytes=${manifest.executable.bytes}`);
