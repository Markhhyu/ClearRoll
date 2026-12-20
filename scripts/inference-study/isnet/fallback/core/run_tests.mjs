// run_tests.mjs -- build and run the runtime-free C++ provenance selftest for
// CR-65F-AI-FALLBACK-80D7.  Uses the existing g++ toolchain only; creates a
// fresh exclusive mkdtemp run directory under a verified in-repo base and
// removes only that new directory.  Never reuses or deletes pre-existing paths.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, '../../../../..');
const repoReal = fs.realpathSync(repo);
const args = process.argv.slice(2);
let outArg = null;
let keep = false;
for (let i = 0; i < args.length; i += 1) {
  if (args[i] === '--out' && args[i + 1] && i + 1 < args.length) {
    outArg = args[++i];
  } else if (args[i] === '--keep') {
    keep = true;
  } else {
    console.error(`usage: node ${path.relative(repo, fileURLToPath(import.meta.url))} [--out EXISTING_IN_REPO_DIR] [--keep]`);
    process.exit(2);
  }
}

function inside(parent, child) {
  const rel = path.relative(parent, child);
  return rel !== '' && rel !== '..' && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel);
}

let base;
if (outArg !== null) {
  base = path.resolve(outArg);
  let st;
  try {
    st = fs.lstatSync(base);
  } catch {
    console.error('--out must name an existing real directory inside this repository tree');
    process.exit(2);
  }
  if (st.isSymbolicLink() || !st.isDirectory()) {
    console.error('--out must be a real directory, not a symlink or file');
    process.exit(2);
  }
} else {
  base = path.join(repoReal, '.local-core');
  try {
    const st = fs.lstatSync(base);
    if (st.isSymbolicLink() || !st.isDirectory()) {
      console.error('refusing .local-core: expected a real directory');
      process.exit(2);
    }
  } catch (err) {
    if (err?.code !== 'ENOENT') throw err;
    fs.mkdirSync(base, { mode: 0o700 });
  }
}
const baseReal = fs.realpathSync(base);
if (!inside(repoReal, baseReal)) {
  console.error('--out must resolve inside this repository tree (not the repo root itself)');
  process.exit(2);
}
const baseStat = fs.lstatSync(baseReal);
if (baseStat.isSymbolicLink() || !baseStat.isDirectory()) {
  console.error('output base is not a real directory');
  process.exit(2);
}

// Exclusive new directory; never reuse or delete anything pre-existing.
const runDir = fs.mkdtempSync(path.join(baseReal, 'fallback-core-'));
const runStat = fs.lstatSync(runDir);
if (runStat.isSymbolicLink() || !runStat.isDirectory() ||
    fs.realpathSync(runDir) !== runDir || path.dirname(runDir) !== baseReal) {
  console.error('created run directory failed isolation checks');
  process.exit(2);
}
if (!keep) {
  process.on('exit', () => {
    try {
      const st = fs.lstatSync(runDir);
      if (st.isSymbolicLink() || !st.isDirectory()) return;
      if (path.dirname(runDir) !== baseReal) return;
      if (!path.basename(runDir).startsWith('fallback-core-')) return;
      if (fs.realpathSync(runDir) !== runDir) return;
      fs.rmSync(runDir, { recursive: true, force: false });
    } catch {
      // Cleanup only ever touches this newly created directory.
    }
  });
}

const exe = path.join(runDir, process.platform === 'win32' ? 'core_selftest.exe' : 'core_selftest');
const tmp = path.join(runDir, 'tmp');
fs.mkdirSync(tmp);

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

const run = spawnSync(exe, [tmp], { cwd: repo, encoding: 'utf8', timeout: 60_000, maxBuffer: 4 * 1024 * 1024 });
if (run.stdout) process.stdout.write(run.stdout);
if (run.stderr) process.stderr.write(run.stderr);
if (run.error) {
  console.error(`selftest failed to launch: ${run.error.message}`);
  process.exit(1);
}
process.exit(run.status ?? 1);
