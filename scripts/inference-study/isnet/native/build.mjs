// Build the standalone ISNet probe. Product sources stay untouched: instrumented
// copies of a few translation units are generated under a caller-supplied fresh
// out-of-repository build directory, every anchor is matched exactly once and
// counted, and only then is g++ invoked. No directory or file is ever deleted.
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { copyFileSync, lstatSync, mkdirSync, readFileSync, realpathSync, statSync, writeFileSync } from 'node:fs';
import { basename, dirname, join, resolve, sep } from 'node:path';

const here = import.meta.dirname;
const cli = process.argv.slice(2);
if (cli.length !== 1 || cli[0].startsWith('--')) {
  console.error('usage: node build.mjs <fresh-out-of-repo-build-dir>');
  process.exit(2);
}
const repo = realpathSync(resolve(here, '../../../..'));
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
    name: 'reject failing setter statuses on the same options object',
    find: `    auto ignore = [&](OrtStatus* opt) {
        if (opt) api->ReleaseStatus(opt);
    };
    ignore(api->SetIntraOpNumThreads(options, threads));
    ignore(api->SetInterOpNumThreads(options, 1));
`,
    to: `    auto setter_failure = [&](const char* name, int value, OrtStatus* st) -> bool {
        std::string message;
        if (st) {
            const char* raw = api->GetErrorMessage(st);
            message = raw ? raw : "unknown error";
        } else {
            std::string injected;
            if (probe_obs::take_injected_failure(name, injected)) {
                probe_obs::record_setter(name, value, false, injected);
                error = std::string(name) + " failed: " + injected;
                if (options) {
                    api->ReleaseSessionOptions(options);
                    options = nullptr;
                }
                return true;
            }
            probe_obs::record_setter(name, value, true, "");
            return false;
        }
        probe_obs::record_setter(name, value, false, message);
        error = std::string(name) + " failed: " + message;
        api->ReleaseStatus(st);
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
    name: 'reject failing graph optimization setter',
    find: '    ignore(api->SetSessionGraphOptimizationLevel(options, opt_level));\n',
    to: '    if (setter_failure("graphOpt", int(opt_level), api->SetSessionGraphOptimizationLevel(options, opt_level))) return false;\n',
    expect: [
      ['absent', 'ignore(api->SetSessionGraphOptimizationLevel', 0],
      ['absent', 'auto ignore = ', 0],
    ],
  },
  {
    name: 'observe session open provider/threads',
    find: `    provider_ = provider;
    available_ = true;
    touch();
`,
    to: `    provider_ = provider;
    available_ = true;
    probe_obs::record_open(provider_, threads_);
    touch();
`,
  },
  {
    name: 'observe raw output before assignment (reference mode only)',
    find: `    out.assign(values, values + count);
    if (out_dims) *out_dims = queried_dims;
`,
    to: `    probe_obs::observe_run_output(values, count, queried_dims);
    out.assign(values, values + count);
    if (out_dims) *out_dims = queried_dims;
`,
  },
  {
    name: 'count a successful Run immediately after the real api_->Run status is known null',
    find: `    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    api_->ReleaseValue(input_value);
`,
    to: `    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    if (!st) probe_obs::record_run_success();
    api_->ReleaseValue(input_value);
`,
  },
  {
    name: 'observe fallback attempts in both runners',
    find: '    const std::string failed = provider_;\n',
    replaceCount: 2,
    to: '    probe_obs::record_fallback_attempt(provider_);\n    const std::string failed = provider_;\n',
  },
];
const ortOut = apply(ortSession, ortPatches, 'engine/host/ai/ort_session.cpp');
if (countOf(ortOut.text, 'probe_obs::record_setter') !== 3) {
  throw new Error('ort_session: expected exactly 3 record_setter sites');
}
if (countOf(ortOut.text, 'probe_obs::record_run_success') !== 1) {
  throw new Error('ort_session: expected exactly 1 Run-success hook');
}

const subjectMask = readLf('engine/host/subject_mask.cpp');
const subjectMaskPatches = [
  {
    name: 'include observer',
    find: '#include "subject_mask.hpp"\n\n#include "local_adjust.hpp"\n',
    to: '#include "subject_mask.hpp"\n#include "probe_observer.hpp"\n\n#include "local_adjust.hpp"\n',
  },
  {
    name: 'capture frozen smooth>=0.5f threshold mask stage directly',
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

const segmentation = readLf('engine/host/segmentation_model.cpp');
const segmentationPatches = [
  {
    name: 'export production normalize_probability for measure-mode phase timing',
    find: '}  // namespace spkhost\n',
    to: `bool probe_normalize_probability(const std::vector<float>& raw, int edge, bool use_sigmoid,
                                 std::vector<float>& probability, std::string& error) {
    return normalize_probability(raw, edge, use_sigmoid, probability, error);
}

}  // namespace spkhost
`,
  },
];
const segmentationOut = apply(segmentation, segmentationPatches, 'engine/host/segmentation_model.cpp');

const aiRuntime = readLf('engine/host/ai/ai_runtime.cpp');
const aiRuntimePatches = [
  {
    name: 'pin strict no-fallback policy in reference production entry (CPU success path unchanged)',
    find: '    cfg.allow_fallback = true;\n',
    to: '    cfg.allow_fallback = false;  // probe: strict CPU-only policy, no EP fallback\n',
  },
];
const aiRuntimeOut = apply(aiRuntime, aiRuntimePatches, 'engine/host/ai/ai_runtime.cpp');
if (countOf(aiRuntimeOut.text, 'cfg.allow_fallback = false;') !== 1) {
  throw new Error('ai_runtime: expected exactly 1 allow_fallback pin');
}

// ---------------------------------------------------------------------------
// Materialize generated copies and compile (buildDir/gen are fresh; nothing is deleted).
// ---------------------------------------------------------------------------
const headerSrc = join(here, 'probe_observer.hpp');
copyFileSync(headerSrc, join(buildDir, 'probe_observer.hpp'));

const generated = [
  ['gen/ort_session.cpp', 'engine/host/ai/ort_session.cpp', ortOut, ortPatches.map((p) => p.name)],
  ['gen/subject_mask.cpp', 'engine/host/subject_mask.cpp', subjectMaskOut, subjectMaskPatches.map((p) => p.name)],
  ['gen/segmentation_model.cpp', 'engine/host/segmentation_model.cpp', segmentationOut, segmentationPatches.map((p) => p.name)],
  ['gen/ai_runtime.cpp', 'engine/host/ai/ai_runtime.cpp', aiRuntimeOut, aiRuntimePatches.map((p) => p.name)],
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
  join(buildDir, 'gen/ai_runtime.cpp'),
  join(repo, 'engine/host/local_adjust.cpp'),
  join(repo, 'engine/host/ai/inpaint_fast_ort.cpp'),
  join(repo, 'engine/host/ai/inpaint_worker_proc.cpp'),
  join(repo, 'engine/host/ai/inpaint_worker_client.cpp'),
  join(repo, 'engine/src/core/json.cpp'),
];
const link = ['-static', '-lpsapi', '-lws2_32', '-lshell32'];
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
  // Third-party header macro-redefinition warnings are noisy; surface errors first.
  const text = `${res.stdout ?? ''}\n${res.stderr ?? ''}`;
  const errors = text.split(/\r?\n/).filter((l) => /error:|fatal error:|undefined reference|collect2:/.test(l));
  process.stderr.write(errors.slice(-40).join('\n') + '\n');
  if (!errors.length) process.stderr.write(text.slice(-6000) + '\n');
  throw new Error(`g++ failed with status ${res.status}`);
}

const gxx = spawnSync('g++', ['--version'], { encoding: 'utf8' });
const manifest = {
  schema: 1,
  compiler: (gxx.stdout ?? '').split(/\r?\n/)[0].trim(),
  flags: ['-O2', '-DNDEBUG'],
  standard: 'c++20',
  linkFlags: ['-static', '-lpsapi', '-lws2_32', '-lshell32'],
  sources: [
    'scripts/inference-study/isnet/native/probe.cpp',
    '<build-dir>/gen/ort_session.cpp',
    '<build-dir>/gen/subject_mask.cpp',
    '<build-dir>/gen/segmentation_model.cpp',
    '<build-dir>/gen/ai_runtime.cpp',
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
    'ort_session.cpp copy: setter statuses on the real options object are observed and failures reject the session; observation hooks only otherwise.',
    'Run-success count increments immediately after the real st = api_->Run(...) returns null (one increment per successful Run).',
    'subject_mask.cpp copy: captures the smooth>=0.5f threshold mask directly at the production stage; no algorithm change.',
    'segmentation_model.cpp copy: adds an exported wrapper around the existing normalize_probability function; existing paths unchanged.',
    'ai_runtime.cpp copy: reference path only, cfg.allow_fallback is set to false to match the frozen no-fallback CPU policy; CPU success path is identical.',
  ],
};
writeFileSync(join(buildDir, 'build-manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
console.log(`[build] ok: probe.exe sha256=${manifest.executable.sha256} bytes=${manifest.executable.bytes}`);
