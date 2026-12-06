#!/usr/bin/env node
// agent-verify.mjs — unified multi-layer verification runner for ClearRoll agents.
// Runs available C++ CTest, Python physics suites, Desktop checks, Agent bundle,
// Rust unit tests, and Live WebView2/mock-web E2E checks, enforcing AGENTS.md §6
// (做了什么 / 没做什么 / 维护者怎么自己核对) and Trap 26 (no silent skip greens).

import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const desktopDir = join(repoRoot, 'desktop');

const PHYSICS_SCRIPTS = [
  'grain_hp5_checks.py',
  'grain_stock_checks.py',
  'grain_physical_checks.py',
  'grain_color_checks.py',
  'grain_shape_checks.py',
  'bw_checks.py',
  'ecn2_push_checks.py',
  'dir_amount_checks.py',
  'vision3_50d_checks.py',
  'vision3_mtf_checks.py',
  'vision3_dir_split_checks.py',
  'negative_hue_checks.py',
  'phase1_realism_checks.py',
];

function parseArgs(argv) {
  const opts = {
    mode: 'fast',
    buildDir: null,
    python: null,
    liveExe: null,
    photo: null,
    mockWeb: false,
    out: null,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--mode') opts.mode = argv[++i] ?? 'fast';
    else if (a === '--build-dir') opts.buildDir = argv[++i] ? resolve(argv[i]) : null;
    else if (a === '--python') opts.python = argv[++i] ?? null;
    else if (a === '--live-exe') opts.liveExe = argv[++i] ?? null;
    else if (a === '--photo') opts.photo = argv[++i] ?? null;
    else if (a === '--mock-web') opts.mockWeb = true;
    else if (a === '--out') opts.out = argv[++i] ? resolve(argv[i]) : null;
    else if (a === '--help' || a === '-h') {
      console.log(`Usage: node scripts/agent-verify.mjs [options]
  --mode fast|full     'fast' runs core checks + optional --mock-web; 'full' includes all physics scripts & mock-web
  --build-dir <dir>    CMake build dir (e.g. build/engine-verify)
  --python <exe>       Python executable with numpy/scipy for engine physics checks
  --live-exe <exe>     Installed ClearRoll binary for real WebView2/Vulkan E2E verification
  --photo <path>       Optional RAW/TIFF test photo passed to live-verify
  --mock-web           Run live-verify in Vite --mock-web headless Chromium mode
  --out <dir>          Output directory for verify-report.json & verify-report.md`);
      process.exit(0);
    }
  }
  return opts;
}

function runCmd(cmd, args, cwd, envExtra = {}) {
  const started = Date.now();
  const res = spawnSync(cmd, args, {
    cwd,
    env: { ...process.env, ...envExtra },
    encoding: 'utf8',
    maxBuffer: 32 * 1024 * 1024,
    windowsHide: true,
    shell: process.platform === 'win32' && /\.(cmd|bat)$/i.test(cmd),
  });
  return {
    status: res.status ?? (res.error ? 1 : 0),
    ms: Date.now() - started,
    stdout: res.stdout ?? '',
    stderr: res.stderr ?? '',
    error: res.error ? res.error.message : null,
  };
}

function npmBin() {
  return process.platform === 'win32' ? 'npm.cmd' : 'npm';
}

function engineDllIn(buildDir) {
  const candidates = process.platform === 'win32'
    ? [join(buildDir, 'engine', 'spektrafilm_engine.dll'), join(buildDir, 'spektrafilm_engine.dll')]
    : process.platform === 'darwin'
      ? [join(buildDir, 'engine', 'libspektrafilm_engine.dylib')]
      : [join(buildDir, 'engine', 'libspektrafilm_engine.so')];
  return candidates.find((p) => existsSync(p)) ?? null;
}

function resourcesIn(buildDir) {
  const candidates = [join(buildDir, 'engine', 'resources'), join(buildDir, 'resources')];
  return candidates.find((p) => existsSync(p)) ?? null;
}

function detectBuildDir(explicit) {
  if (explicit) return existsSync(explicit) ? explicit : null;
  for (const rel of ['build/engine-verify', 'build/windows', 'build']) {
    const p = join(repoRoot, rel);
    if (existsSync(join(p, 'CTestTestfile.cmake'))) return p;
  }
  return null;
}

function detectPython(explicit) {
  if (explicit && existsSync(explicit)) return explicit;
  const cmd = process.platform === 'win32' ? 'py' : 'python3';
  const args = process.platform === 'win32' ? ['-3', '-c', 'import numpy, scipy; print("ok")'] : ['-c', 'import numpy, scipy; print("ok")'];
  const probe = runCmd(cmd, args, repoRoot);
  return probe.status === 0 ? (process.platform === 'win32' ? 'py' : 'python3') : null;
}

function hasCargo() {
  return runCmd('cargo', ['--version'], repoRoot).status === 0;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const outDir = opts.out ?? mkdtempSync(join(os.tmpdir(), 'clearroll-agent-verify-'));
  mkdirSync(outDir, { recursive: true });

  const buildDir = detectBuildDir(opts.buildDir);
  const pythonBin = detectPython(opts.python);
  const results = [];

  const pushResult = (row) => {
    results.push(row);
    console.log(`[${row.status}] ${row.id} (${row.ms} ms): ${row.summary}`);
  };

  // 1. Engine CTest
  if (buildDir && existsSync(join(buildDir, 'CTestTestfile.cmake'))) {
    const r = runCmd('ctest', ['--test-dir', buildDir, '--output-on-failure', '-j4'], repoRoot);
    const out = r.stdout + '\n' + r.stderr;
    const m = out.match(/(\d+)% tests passed,\s*(\d+)\s*tests? failed out of\s*(\d+)/)
      ?? out.match(/(100)% tests passed out of\s*(\d+)/);
    let total = 0;
    let passedCount = 0;
    if (m) {
      if (m.length === 4) {
        total = Number(m[3]);
        passedCount = total - Number(m[2]);
      } else if (m.length === 3) {
        total = Number(m[2]);
        passedCount = total;
      }
    }
    const zeroTests = total === 0 || /No tests were found/i.test(out);
    const ok = r.status === 0 && !zeroTests;
    pushResult({
      id: 'engine_ctest',
      status: ok ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: zeroTests ? '0 CTest tests registered (Trap 26)' : `${passedCount}/${total} CTest passed`,
      command: `ctest --test-dir "${buildDir}" --output-on-failure -j4`,
      metrics: { passed: passedCount, total },
      howToVerify: `ctest --test-dir "${buildDir}" --output-on-failure`,
    });
  } else {
    pushResult({
      id: 'engine_ctest',
      status: 'SKIP',
      ms: 0,
      summary: '未找到已编译的 CMake/CTest 目录（可通过 --build-dir 指定）',
      command: null,
      howToVerify: 'cmake --build <build-dir> -j4 && ctest --test-dir <build-dir> --output-on-failure',
    });
  }

  // 2. Engine Python physics suites
  const dll = buildDir ? engineDllIn(buildDir) : null;
  const resDir = buildDir ? resourcesIn(buildDir) : null;
  const physicsList = opts.mode === 'full' ? PHYSICS_SCRIPTS : [
    'grain_hp5_checks.py',
    'bw_checks.py',
    'ecn2_push_checks.py',
    'dir_amount_checks.py',
    'negative_hue_checks.py',
    'phase1_realism_checks.py',
  ];
  if (dll && resDir && pythonBin) {
    const t0 = Date.now();
    let passed = 0;
    let failedScript = null;
    let failOutput = '';
    for (const script of physicsList) {
      const pyArgs = [];
      if (pythonBin === 'py') pyArgs.push('-3');
      pyArgs.push(join(repoRoot, 'engine', 'tests', script));
      if (script === 'bw_checks.py') pyArgs.push('--dylib', dll);
      else pyArgs.push('--library', dll);
      pyArgs.push('--resources', resDir);
      const r = runCmd(pythonBin, pyArgs, repoRoot);
      if (r.status !== 0) {
        failedScript = script;
        failOutput = (r.stdout + '\n' + r.stderr).slice(-800);
        break;
      }
      passed += 1;
    }
    pushResult({
      id: 'engine_physics',
      status: failedScript ? 'FAIL' : 'PASS',
      ms: Date.now() - t0,
      summary: failedScript
        ? `Failed at ${failedScript} after ${passed}/${physicsList.length} (${failOutput.split('\n').pop()?.trim() ?? ''})`
        : `${passed}/${physicsList.length} Python physics checks passed (mode=${opts.mode})`,
      command: `${pythonBin} engine/tests/<script> --library "${dll}" --resources "${resDir}"`,
      metrics: { passed, total: physicsList.length, mode: opts.mode },
      howToVerify: `node scripts/agent-verify.mjs --mode full --build-dir "${buildDir}" --python "${pythonBin}"`,
    });
  } else {
    pushResult({
      id: 'engine_physics',
      status: 'SKIP',
      ms: 0,
      summary: `缺少引擎动态库或 Python(numpy/scipy)（dll=${Boolean(dll)}, res=${Boolean(resDir)}, python=${Boolean(pythonBin)}）`,
      command: null,
      howToVerify: `${pythonBin ?? 'py -3'} engine/tests/phase1_realism_checks.py --library <dll> --resources <res>`,
    });
  }

  // 3. Desktop npm run check
  {
    const r = runCmd(npmBin(), ['run', 'check'], desktopDir);
    const filesMatch = r.stdout.match(/Test Files\s+([^\n]+)/);
    const testsMatch = r.stdout.match(/Tests\s+([^\n]+)/);
    pushResult({
      id: 'desktop_check',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0
        ? `typecheck + eslint + arch(--strict) + vitest 通过 (${testsMatch?.[1]?.trim() ?? 'ok'})`
        : `npm run check failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: 'npm run check',
      metrics: { files: filesMatch?.[1]?.trim(), tests: testsMatch?.[1]?.trim() },
      howToVerify: 'cd desktop && npm run check',
    });
  }

  // 4. Desktop agent bundle
  {
    const r = runCmd(npmBin(), ['run', 'build:agent'], desktopDir);
    pushResult({
      id: 'agent_build',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0 ? 'desktop/agent/main.ts esbuild 打包通过' : `build:agent failed (exit ${r.status})`,
      command: 'npm run build:agent',
      howToVerify: 'cd desktop && npm run build:agent',
    });
  }

  // 5. Rust cargo test --locked
  if (hasCargo()) {
    const tauriDir = join(desktopDir, 'src-tauri');
    const r = runCmd('cargo', ['test', '--locked'], tauriDir);
    const m = (r.stdout + '\n' + r.stderr).match(/test result: ok\.\s*(\d+)\s*passed/);
    pushResult({
      id: 'rust_cargo_test',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0
        ? `cargo test --locked 通过${m ? ` (${m[1]} passed)` : ''}`
        : `cargo test failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: 'cargo test --locked',
      metrics: { passed: m ? Number(m[1]) : null },
      howToVerify: 'cd desktop/src-tauri && cargo test --locked',
    });
  } else {
    pushResult({
      id: 'rust_cargo_test',
      status: 'SKIP',
      ms: 0,
      summary: '未检测到 cargo 工具链',
      command: null,
      howToVerify: 'cd desktop/src-tauri && cargo test --locked',
    });
  }

  // 6. Live mock-web verification
  if (opts.mockWeb || opts.mode === 'full') {
    const liveOut = join(outDir, 'live-mock');
    const r = runCmd(
      process.execPath,
      [join(desktopDir, 'scripts', 'live-verify.mjs'), '--mock-web', '--suite', 'smoke,film,geometry,masks,perf', '--out', liveOut],
      desktopDir,
    );
    let auditOk = true;
    let auditNote = '';
    const measPath = join(liveOut, 'acceptance-measurements.json');
    if (r.status === 0 && pythonBin && existsSync(measPath)) {
      const ar = runCmd(
        pythonBin,
        [
          ...(pythonBin === 'py' ? ['-3'] : []),
          join(repoRoot, 'engine', 'tools', 'desktop_acceptance_audit.py'),
          measPath,
          join(liveOut, 'acceptance-audit.json'),
        ],
        repoRoot,
      );
      auditOk = ar.status === 0;
      auditNote = auditOk ? ' + acceptance_audit schema ok' : ` (audit err: ${ar.stderr.trim()})`;
    }
    pushResult({
      id: 'live_verify_mock',
      status: r.status === 0 && auditOk ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0 ? `mock-web CDP 5 suites 通过${auditNote}` : `live-verify --mock-web failed: ${(r.stderr || r.stdout).slice(-400)}`,
      command: `node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,perf --out "${liveOut}"`,
      howToVerify: 'cd desktop && node scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,perf',
    });
  } else {
    pushResult({
      id: 'live_verify_mock',
      status: 'SKIP',
      ms: 0,
      summary: 'fast 模式未传 --mock-web（跳过浏览器 mock-web E2E）',
      command: null,
      howToVerify: 'node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,perf',
    });
  }

  // 7. Live native binary verification
  if (opts.liveExe) {
    const liveOut = join(outDir, 'live-native');
    const args = [join(desktopDir, 'scripts', 'live-verify.mjs'), '--exe', resolve(opts.liveExe), '--suite', 'all', '--out', liveOut];
    if (opts.photo) args.push('--photo', resolve(opts.photo));
    const r = runCmd(process.execPath, args, desktopDir);
    pushResult({
      id: 'live_verify_native',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0 ? '真实安装包 WebView2 + Vulkan 全套件通过' : `live-verify native failed: ${(r.stderr || r.stdout).slice(-400)}`,
      command: `node desktop/scripts/live-verify.mjs --exe "${resolve(opts.liveExe)}" --suite all --out "${liveOut}"`,
      howToVerify: `node desktop/scripts/live-verify.mjs --exe "${resolve(opts.liveExe)}" --suite all`,
    });
  } else {
    pushResult({
      id: 'live_verify_native',
      status: 'SKIP',
      ms: 0,
      summary: '未提供已编译/已安装的 ClearRoll 原生桌面可执行文件（--live-exe），未运行真实 WebView2+Vulkan 桌面端 E2E',
      command: null,
      howToVerify: 'node desktop/scripts/live-verify.mjs --exe "<path-to-clearroll.exe>" --suite all [--photo "<path-to-raw>"]',
    });
  }

  const done = results.filter((r) => r.status === 'PASS' || r.status === 'FAIL');
  const skipped = results.filter((r) => r.status === 'SKIP');
  const failed = results.filter((r) => r.status === 'FAIL');

  const md = [
    '# ClearRoll Unified Verification Report',
    '',
    `- **Generated**: ${new Date().toISOString()}`,
    `- **Mode**: \`${opts.mode}\``,
    `- **Pass / Fail / Skip**: ${results.filter((r) => r.status === 'PASS').length} / ${failed.length} / ${skipped.length}`,
    '',
    '## 一、做了什么',
    ...done.map((r) => `- **[${r.status}] \`${r.id}\`** (${r.ms} ms)：${r.summary}`),
    '',
    '## 二、没做什么',
    ...(skipped.length
      ? skipped.map((r) => `- **[SKIP] \`${r.id}\`**：${r.summary}`)
      : ['- 无跳过项。']),
    '',
    '## 三、维护者怎么自己核对',
    ...results.map((r) => `- \`${r.id}\`：\`${r.howToVerify}\``),
    '',
  ].join('\n');

  const jsonPath = join(outDir, 'verify-report.json');
  const mdPath = join(outDir, 'verify-report.md');
  writeFileSync(jsonPath, JSON.stringify({ generatedAt: new Date().toISOString(), mode: opts.mode, results }, null, 2));
  writeFileSync(mdPath, md);
  console.log(`\nReport written to:\n  ${jsonPath}\n  ${mdPath}`);

  if (failed.length > 0 || done.length === 0) {
    process.exitCode = 1;
  }
}

main();
