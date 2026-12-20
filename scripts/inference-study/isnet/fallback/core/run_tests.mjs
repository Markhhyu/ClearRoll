// run_tests.mjs -- build and run the runtime-free C++ provenance selftest for
// CR-65F-AI-FALLBACK-80D7.  Uses the existing g++ toolchain only; writes every
// artifact under .local-core/fallback-core (or --out) and never touches user
// data, installed models, network or system state.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, '../../../../..');
const args = process.argv.slice(2);
let outDir = path.join(repo, '.local-core', 'fallback-core');
let keep = false;
for (let i = 0; i < args.length; i += 1) {
  if (args[i] === '--out' && args[i + 1]) outDir = path.resolve(args[i + 1]);
  else if (args[i] === '--keep') keep = true;
  else {
    console.error(`usage: node ${path.relative(repo, fileURLToPath(import.meta.url))} [--out DIR] [--keep]`);
    process.exit(2);
  }
}
if (outDir === repo || !outDir.startsWith(repo + path.sep)) {
  console.error('--out must stay inside this repository tree');
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });
const exe = path.join(outDir, process.platform === 'win32' ? 'core_selftest.exe' : 'core_selftest');
const tmp = path.join(outDir, 'tmp');

const includes = [
  'engine/host',
  'engine/include',
  'engine/src',
  'engine/src/core',
  'engine/third_party/onnxruntime/include',
  'engine/third_party/stb',
].map((p) => `-I${path.join(repo, p)}`);

const sources = [
  path.join(here, 'test_core.cpp'),
  'engine/host/subject_mask.cpp',
  'engine/host/segmentation_model.cpp',
  'engine/host/ai/ort_session.cpp',
  'engine/host/ai/ai_runtime.cpp',
  'engine/host/local_adjust.cpp',
  'engine/host/ai/inpaint_fast_ort.cpp',
  'engine/host/ai/inpaint_worker_proc.cpp',
  'engine/host/ai/inpaint_worker_client.cpp',
  'engine/src/core/json.cpp',
].map((p) => (path.isAbsolute(p) ? p : path.join(repo, p)));

const link = process.platform === 'win32'
  ? ['-static', '-lpsapi', '-lws2_32', '-lshell32', '-ldxgi', '-ldxguid', '-lole32', '-lversion']
  : ['-ldl', '-pthread'];
const platform = process.platform === 'win32' ? [] : ['-pthread'];

const compile = spawnSync('g++', [
  '-std=c++20', '-O2', '-DNDEBUG', '-w',
  ...platform,
  ...includes,
  ...sources,
  '-o', exe,
  ...link,
], { cwd: repo, encoding: 'utf8', timeout: 240_000, maxBuffer: 16 * 1024 * 1024 });

if (compile.error) {
  console.error(`g++ failed to launch: ${compile.error.message}`);
  process.exit(1);
}
if (compile.signal) {
  console.error(`g++ terminated by signal ${compile.signal}`);
  process.exit(1);
}
if (compile.status !== 0) {
  const text = `${compile.stdout ?? ''}\n${compile.stderr ?? ''}`;
  const lines = text.split(/\r?\n/).filter((line) => /error:|undefined reference|collect2:/.test(line));
  console.error((lines.length ? lines : text.split(/\r?\n/)).slice(0, 40).join('\n'));
  process.exit(compile.status ?? 1);
}

fs.rmSync(tmp, { recursive: true, force: true });
fs.mkdirSync(tmp, { recursive: true });
const run = spawnSync(exe, [tmp], { cwd: repo, encoding: 'utf8', timeout: 60_000, maxBuffer: 4 * 1024 * 1024 });
if (run.stdout) process.stdout.write(run.stdout);
if (run.stderr) process.stderr.write(run.stderr);
if (!keep) fs.rmSync(tmp, { recursive: true, force: true });
if (run.error) {
  console.error(`selftest failed to launch: ${run.error.message}`);
  process.exit(1);
}
process.exit(run.status ?? 1);
