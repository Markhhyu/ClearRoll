#!/usr/bin/env node
// agent-verify.mjs — unified multi-layer verification runner for ClearRoll agents.
// Runs available C++ CTest, Python physics suites, Desktop checks, Agent bundle,
// Rust unit tests, and Live WebView2/mock-web E2E checks, following AGENTS.md §6
// (做了什么 / 没做什么 / 维护者怎么自己核对) and Trap 26 (no silent skip greens).

import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { verifyEdits } from './verify-edits.mjs';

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
  'halation_stock_checks.py',
  'reciprocity_checks.py',
  'phase2_microtexture_checks.py',
  'phase3_ceiling_checks.py',
];

const MIGRATION_SMOKE_PY = `
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

exe = sys.argv[1]
tmp = Path(tempfile.mkdtemp(prefix='clearroll-mig-gate-'))
try:
    roaming = tmp / 'roaming'
    local = tmp / 'local'
    leg_r = roaming / 'app.spektralab.desktop'
    leg_l = local / 'app.spektralab.desktop'
    for d in ('Agents', 'Sidecars', 'Catalog', 'Packs'):
        (leg_r / d).mkdir(parents=True, exist_ok=True)
    (leg_l / 'Frames-v1').mkdir(parents=True, exist_ok=True)
    (leg_r / 'Agents' / 'access.json').write_text('{"enabled":true}', encoding='utf-8')
    (leg_r / 'Sidecars' / 'test.spektra.json').write_text('{"version":1,"test":true}', encoding='utf-8')
    (leg_r / 'Catalog' / 'sentinel.txt').write_text('catalog-ok', encoding='utf-8')
    (leg_r / 'Packs' / 'sentinel.txt').write_text('packs-ok', encoding='utf-8')
    (leg_l / 'Frames-v1' / 'sample.spfc').write_text('cache-ok', encoding='utf-8')

    env = os.environ.copy()
    env['APPDATA'] = str(roaming)
    env['LOCALAPPDATA'] = str(local)
    env['XDG_DATA_HOME'] = str(roaming)
    env['XDG_CACHE_HOME'] = str(local)

    for run_idx in (1, 2):
        proc = subprocess.run(
            [exe, '--agent-files'],
            input='{"id":1,"method":"status","params":{}}\\n',
            text=True,
            encoding='utf-8',
            capture_output=True,
            env=env,
            timeout=30,
        )
        assert proc.returncode == 0, f'run {run_idx} rc={proc.returncode} stderr={proc.stderr}'
        resp = json.loads(proc.stdout.strip().splitlines()[-1])
        assert resp.get('ok') is True, resp
        res = resp['result']
        assert res['appData'].endswith('app.clearroll.desktop'), res['appData']
        servers = res['mcp_config']['mcpServers']
        assert 'clearroll' in servers and 'spektralab' not in servers, servers

    cur_r = roaming / 'app.clearroll.desktop'
    cur_l = local / 'app.clearroll.desktop'
    assert json.loads((cur_r / 'Agents' / 'access.json').read_text(encoding='utf-8'))['enabled'] is True
    assert (cur_r / 'Sidecars' / 'test.spektra.json').read_text(encoding='utf-8') == '{"version":1,"test":true}'
    assert (cur_r / 'Catalog' / 'sentinel.txt').read_text(encoding='utf-8') == 'catalog-ok'
    assert (cur_r / 'Packs' / 'sentinel.txt').read_text(encoding='utf-8') == 'packs-ok'
    assert (cur_r / '.migrated-from-spektralab.json').exists()
    assert (cur_l / 'Frames-v1' / 'sample.spfc').read_text(encoding='utf-8') == 'cache-ok'
    assert (cur_l / '.migrated-from-spektralab.json').exists()
    print('Legacy migration gate PASS (Roaming + Local + receipts + idempotency)')
finally:
    shutil.rmtree(tmp, ignore_errors=True)
`.trim();

function parseArgs(argv) {
  const opts = {
    mode: 'fast',
    base: null,
    require: [],
    buildDir: null,
    hostDir: null,
    python: null,
    liveExe: null,
    photo: null,
    mockWeb: false,
    e2e: false,
    out: null,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (['--mode', '--base', '--require', '--build-dir', '--host-dir', '--python', '--live-exe', '--photo', '--out'].includes(a)
        && (!argv[i + 1] || argv[i + 1].startsWith('--'))) throw new Error(a + ' requires a value');
    if (a === '--mode') opts.mode = argv[++i];
    else if (a === '--base') opts.base = argv[++i];
    else if (a === '--require') opts.require.push(argv[++i]);
    else if (a === '--build-dir') opts.buildDir = argv[++i] ? resolve(argv[i]) : null;
    else if (a === '--host-dir') opts.hostDir = argv[++i] ? resolve(argv[i]) : null;
    else if (a === '--python') opts.python = argv[++i] ?? null;
    else if (a === '--live-exe') opts.liveExe = argv[++i] ?? null;
    else if (a === '--photo') opts.photo = argv[++i] ?? null;
    else if (a === '--mock-web') opts.mockWeb = true;
    else if (a === '--e2e') opts.e2e = true;
    else if (a === '--out') opts.out = argv[++i] ? resolve(argv[i]) : null;
    else if (a === '--help' || a === '-h') {
      console.log(`Usage: node scripts/agent-verify.mjs [options]
  --mode fast|full|edit  fast and full report skips. edit requires selected native edit regressions.
  --base <ref>         edit only. Compare from merge base (default origin/main), including local edits
  --require <suite>    edit only, repeat to add rejected_edit, print_geometry or overscan_grid
  --build-dir <dir>    CMake build dir (e.g. build/windows)
  --host-dir <dir>     Staged host for fast/full. In edit this must match <build-dir>/engine/host
  --python <exe>       Python executable with numpy/scipy for engine physics checks
  --live-exe <exe>     Installed ClearRoll binary for real WebView2/Vulkan & migration checks
  --photo <path>       Optional RAW/TIFF test photo passed to live-verify
  --mock-web           Run live-verify in Vite --mock-web headless Chromium mode
  --e2e                Include the Playwright UI E2E suite (also enabled by --mode full)
  --out <dir>          Output directory for verify-report.json & verify-report.md`);
      process.exit(0);
    } else throw new Error('Unknown verification option ' + a);
  }
  if (!['fast', 'full', 'edit'].includes(opts.mode)) throw new Error('Unknown mode ' + opts.mode);
  if (opts.mode !== 'edit' && (opts.base || opts.require.length)) throw new Error('--base and --require need --mode edit');
  return opts;
}

function runCmd(cmd, args, cwd, envExtra = {}, timeout) {
  const started = Date.now();
  const res = spawnSync(cmd, args, {
    cwd,
    env: { ...process.env, ...envExtra },
    encoding: 'utf8',
    maxBuffer: 32 * 1024 * 1024,
    windowsHide: true,
    timeout,
    shell: process.platform === 'win32' && /\.(cmd|bat)$/i.test(cmd),
  });
  return {
    status: res.status ?? 1,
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
    : [join(buildDir, 'engine', 'spektrafilm_engine.so'), join(buildDir, 'engine', 'libspektrafilm_engine.so')];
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

function hasHostExe(dir) {
  const names = process.platform === 'win32'
    ? ['clearroll-host.exe', 'spektralab-host.exe']
    : ['clearroll-host', 'spektralab-host'];
  return names.find((n) => existsSync(join(dir, n))) ?? null;
}

function detectHostDir(explicit) {
  if (explicit && existsSync(explicit) && hasHostExe(explicit) && existsSync(join(explicit, 'engine'))) {
    return explicit;
  }
  const candidates = process.platform === 'win32'
    ? ['build/host-win-x64-slim', 'build/host-win-x64']
    : ['build/host-linux-x64', 'build/host-win-x64-slim'];
  for (const rel of candidates) {
    const p = join(repoRoot, rel);
    if (existsSync(p) && hasHostExe(p) && existsSync(join(p, 'engine'))) return p;
  }
  return null;
}

function hasCargo() {
  return runCmd('cargo', ['--version'], repoRoot).status === 0;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const outDir = opts.out ?? mkdtempSync(join(os.tmpdir(), 'clearroll-agent-verify-'));
  mkdirSync(outDir, { recursive: true });

  const results = [];

  const pushResult = (row) => {
    results.push(row);
    console.log(`[${row.status}] ${row.id} (${row.ms} ms): ${row.summary}`);
  };

  // 1. Repo guardrails (versions, privacy hygiene, release/import/guardrail unit tests)
  {
    const t0 = Date.now();
    const rVer = runCmd(process.execPath, ['scripts/check-versions.mjs'], repoRoot);
    const rHyg = runCmd(process.execPath, ['scripts/check-hygiene.mjs'], repoRoot);
    const tests = ['--test', 'scripts/guardrails.test.mjs', 'scripts/verify-edits.test.mjs',
      '.github/scripts/windows-release.test.mjs', 'desktop/scripts/windows-imports.test.mjs'];
    const command = 'node scripts/check-versions.mjs && node scripts/check-hygiene.mjs && node ' + tests.join(' ');
    const rTests = runCmd(process.execPath, tests, repoRoot);
    const ok = rVer.status === 0 && rHyg.status === 0 && rTests.status === 0;
    const passMatch = rTests.stdout.match(/pass\s+(\d+)/);
    pushResult({
      id: 'guardrails',
      status: ok ? 'PASS' : 'FAIL',
      ms: Date.now() - t0,
      summary: ok
        ? `versions + hygiene + ${passMatch?.[1] ?? 'all'} guardrail unit tests passed`
        : `Guardrails failed (ver=${rVer.status}, hyg=${rHyg.status}, tests=${rTests.status})`,
      command,
      howToVerify: command,
    });
  }

  if (opts.mode === 'edit') {
    verifyEdits(repoRoot, opts, (cmd, args) => runCmd(cmd, args, repoRoot, {}, 210_000), pushResult);
    return writeReport(opts, results, outDir);
  }

  const buildDir = detectBuildDir(opts.buildDir);
  const hostDir = detectHostDir(opts.hostDir);
  const pythonBin = detectPython(opts.python);

  // 2. Engine CTest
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

  // 3. Engine Python physics suites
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

  // 4. Desktop npm run check
  {
    const r = runCmd(npmBin(), ['run', 'check'], desktopDir);
    const filesMatch = r.stdout.match(/Test Files\s+([^\n]+)/);
    const testsMatch = r.stdout.match(/Tests\s+([^\n]+)/);
    pushResult({
      id: 'desktop_check',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0
        ? `typecheck + eslint + arch(--strict) + knip + vitest 通过 (${testsMatch?.[1]?.trim() ?? 'ok'})`
        : `npm run check failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: 'npm run check',
      metrics: { files: filesMatch?.[1]?.trim(), tests: testsMatch?.[1]?.trim() },
      howToVerify: 'cd desktop && npm run check',
    });
  }

  // 5. Desktop agent bundle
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

  // 6. Rust cargo test --locked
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

  // 7. RealHost end-to-end TIFF/DNG export check
  if (hostDir && pythonBin && (opts.mode === 'full' || opts.hostDir)) {
    const r = runCmd(
      npmBin(),
      ['exec', '--', 'vitest', 'run', 'src/export/realhost.test.ts'],
      desktopDir,
      { CLEARROLL_HOST_DIR: hostDir, CLEARROLL_PYTHON: pythonBin },
    );
    const passMatch = (r.stdout + '\n' + r.stderr).match(/Tests\s+([^\n]+)/);
    const skippedOnly = /skipped/i.test(passMatch?.[1] ?? '') && !/passed/i.test(passMatch?.[1] ?? '');
    const ok = r.status === 0 && !skippedOnly;
    pushResult({
      id: 'realhost_export',
      status: ok ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: ok
        ? `realhost.test.ts 通过 (${passMatch?.[1]?.trim() ?? 'ok'})`
        : `realhost.test.ts failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: `CLEARROLL_HOST_DIR="${hostDir}" npm exec -- vitest run src/export/realhost.test.ts`,
      howToVerify: `CLEARROLL_HOST_DIR="${hostDir}" npm --prefix desktop exec -- vitest run src/export/realhost.test.ts`,
    });
  } else {
    pushResult({
      id: 'realhost_export',
      status: 'SKIP',
      ms: 0,
      summary: `缺少已 staged 宿主目录或 Python（hostDir=${Boolean(hostDir)}, python=${Boolean(pythonBin)}, mode=${opts.mode}）`,
      command: null,
      howToVerify: 'CLEARROLL_HOST_DIR="<host-dir>" npm --prefix desktop exec -- vitest run src/export/realhost.test.ts',
    });
  }

  // 8. Headless Agent CLI / MCP smoke test
  const agentsDir = join(desktopDir, 'agent-dist', 'agents');
  const hostExeName = hostDir ? hasHostExe(hostDir) : null;
  if (opts.mode === 'full' && opts.liveExe && existsSync(opts.liveExe) && hostDir && hostExeName && pythonBin && existsSync(agentsDir)) {
    const pyArgs = [];
    if (pythonBin === 'py') pyArgs.push('-3');
    pyArgs.push(
      join(desktopDir, 'agent', 'smoke.py'),
      '--app', dirname(resolve(opts.liveExe)),
      '--exe', resolve(opts.liveExe),
      '--host', join(hostDir, hostExeName),
      '--resources', join(hostDir, 'engine'),
      '--agents', agentsDir,
    );
    const r = runCmd(pythonBin, pyArgs, repoRoot);
    pushResult({
      id: 'agent_cli_smoke',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0
        ? 'desktop/agent/smoke.py 35 项 MCP 工具发现与真机宿主链路通过'
        : `smoke.py failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: `${pythonBin} desktop/agent/smoke.py --exe "${resolve(opts.liveExe)}"`,
      howToVerify: `${pythonBin} desktop/agent/smoke.py --app "${dirname(resolve(opts.liveExe))}" --exe "${resolve(opts.liveExe)}" --host "${join(hostDir, hostExeName)}" --resources "${join(hostDir, 'engine')}" --agents "${agentsDir}"`,
    });
  } else {
    pushResult({
      id: 'agent_cli_smoke',
      status: 'SKIP',
      ms: 0,
      summary: `需要 --mode full、--live-exe、hostDir、agent-dist/agents 与 Python`,
      command: null,
      howToVerify: 'python desktop/agent/smoke.py --app <exe-dir> --exe <clearroll.exe> --host <clearroll-host.exe> --resources <engine-dir> --agents desktop/agent-dist/agents',
    });
  }

  // 9. Isolated legacy app.spektralab.desktop -> app.clearroll.desktop migration smoke test
  if (opts.liveExe && existsSync(opts.liveExe) && pythonBin) {
    const pyArgs = [];
    if (pythonBin === 'py') pyArgs.push('-3');
    pyArgs.push('-c', MIGRATION_SMOKE_PY, resolve(opts.liveExe));
    const r = runCmd(pythonBin, pyArgs, repoRoot);
    pushResult({
      id: 'legacy_migration',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0
        ? '隔离环境 app.spektralab.desktop -> app.clearroll.desktop 迁移与幂等性通过'
        : `legacy_migration failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: `${pythonBin} -c <legacy-migration-smoke> "${resolve(opts.liveExe)}"`,
      howToVerify: `node scripts/agent-verify.mjs --mode full --live-exe "${resolve(opts.liveExe)}" --python "${pythonBin}"`,
    });
  } else {
    pushResult({
      id: 'legacy_migration',
      status: 'SKIP',
      ms: 0,
      summary: '未提供 --live-exe 或 Python，未运行隔离环境旧数据目录迁移冒烟测试',
      command: null,
      howToVerify: 'node scripts/agent-verify.mjs --mode full --live-exe "<path-to-clearroll.exe>" --python "<python-exe>"',
    });
  }

  // 10. Playwright mock-host UI E2E
  if (opts.e2e || opts.mode === 'full') {
    const r = runCmd(npmBin(), ['run', 'test:e2e', '--', '--workers=2', '--reporter=line'], desktopDir);
    const passMatch = (r.stdout + '\n' + r.stderr).match(/(\d+)\s+passed/);
    const zeroPassed = !passMatch || Number(passMatch[1]) === 0;
    const ok = r.status === 0 && !zeroPassed;
    pushResult({
      id: 'playwright_e2e',
      status: ok ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: ok
        ? `Playwright UI E2E 通过 (${passMatch[1]} passed)`
        : `Playwright E2E failed (exit ${r.status}): ${(r.stderr || r.stdout).slice(-400)}`,
      command: 'npm run test:e2e -- --workers=2 --reporter=line',
      howToVerify: 'cd desktop && npm run test:e2e -- --workers=2 --reporter=line',
    });
  } else {
    pushResult({
      id: 'playwright_e2e',
      status: 'SKIP',
      ms: 0,
      summary: 'fast 模式未传 --e2e（跳过 Playwright 浏览器 UI 套件）',
      command: null,
      howToVerify: 'cd desktop && npm run test:e2e -- --workers=2 --reporter=line',
    });
  }

  // 11. Live mock-web verification (CDP)
  if (opts.mockWeb || opts.mode === 'full') {
    const liveOut = join(outDir, 'live-mock');
    const mockSuites = 'smoke,film,geometry,masks,library,presets,creative,system,perf';
    const r = runCmd(
      process.execPath,
      [join(desktopDir, 'scripts', 'live-verify.mjs'), '--mock-web', '--suite', mockSuites, '--out', liveOut],
      desktopDir,
    );
    let auditOk = true;
    let auditNote = '';
    const measPath = join(liveOut, 'acceptance-measurements.json');
    const auditPath = join(liveOut, 'acceptance-audit.json');
    if (r.status === 0 && pythonBin && existsSync(measPath)) {
      rmSync(auditPath, { force: true });
      const ar = runCmd(
        pythonBin,
        [
          ...(pythonBin === 'py' ? ['-3'] : []),
          join(repoRoot, 'engine', 'tools', 'desktop_acceptance_audit.py'),
          measPath,
          auditPath,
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
      summary: r.status === 0 ? `mock-web CDP 9 suites 通过${auditNote}` : `live-verify --mock-web failed: ${(r.stderr || r.stdout).slice(-400)}`,
      command: `node desktop/scripts/live-verify.mjs --mock-web --suite ${mockSuites} --out "${liveOut}"`,
      howToVerify: `cd desktop && node scripts/live-verify.mjs --mock-web --suite ${mockSuites}`,
    });
  } else {
    pushResult({
      id: 'live_verify_mock',
      status: 'SKIP',
      ms: 0,
      summary: 'fast 模式未传 --mock-web（跳过浏览器 mock-web E2E）',
      command: null,
      howToVerify: 'node desktop/scripts/live-verify.mjs --mock-web --suite smoke,film,geometry,masks,library,presets,creative,system,perf',
    });
  }

  // 12. Live native binary verification (--suite all)
  if (opts.liveExe) {
    const liveOut = join(outDir, 'live-native');
    const args = [join(desktopDir, 'scripts', 'live-verify.mjs'), '--exe', resolve(opts.liveExe), '--suite', 'all', '--out', liveOut];
    if (opts.photo) args.push('--photo', resolve(opts.photo));
    const r = runCmd(process.execPath, args, desktopDir);
    pushResult({
      id: 'live_verify_native',
      status: r.status === 0 ? 'PASS' : 'FAIL',
      ms: r.ms,
      summary: r.status === 0 ? '原生桌面应用 WebView2 + Vulkan 验证通过（--suite all）' : `live-verify native failed: ${(r.stderr || r.stdout).slice(-400)}`,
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

  writeReport(opts, results, outDir);
}

function writeReport(opts, results, outDir) {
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
    ...done.map((r) => `- **[${r.status}] \`${r.id}\`** (${r.ms} ms)：${r.summary}` +
      (opts.mode === 'edit' && r.command ? `\n  - \`${r.command}\`` : '')),
    '',
    '## 二、没做什么',
    ...(opts.mode === 'edit' ? ['- 本次仅检查编辑回归，不含实拍、桌面或全量验收。'] : []),
    ...(skipped.length
      ? skipped.map((r) => `- **[SKIP] \`${r.id}\`**：${r.summary}`)
      : opts.mode === 'edit' ? ['- 必验项缺失、禁用或被跳过均计为失败。'] : ['- 无跳过项。']),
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
