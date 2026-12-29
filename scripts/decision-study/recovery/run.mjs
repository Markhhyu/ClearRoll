// All paths written by this driver live in a newly created synthetic lab.
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, statfsSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const [product, output] = process.argv.slice(2);
assert(product && output, 'node run.mjs <clean product checkout> <new lab directory>');
const revision = 'f98c4c0e6016cb910ac0b2d26c5a2e4e83c1dfa5';
const root = resolve(product);
const lab = resolve(output);
if (process.platform === 'win32') {
  execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', `
    Add-Type -AssemblyName System.Windows.Forms
    if ([System.Windows.Forms.SystemInformation]::PowerStatus.PowerLineStatus -eq 'Offline') { exit 2 }
    if (Get-Process -Name clearroll,clearroll-host,clearroll-inpaint-worker,ctest,cargo -ErrorAction Ignore) { exit 3 }
    exit 0`], { timeout: 10000, windowsHide: true });
}
assert(process.availableMemory() > 256 * 1024 ** 2);
const disk = statfsSync(resolve(lab, '..'));
assert(disk.bavail * disk.bsize > 64 * 1024 ** 2);
const git = (...args) => execFileSync('git', ['-C', root, ...args], { timeout: 15000, encoding: 'utf8' }).trim();
assert.equal(git('rev-parse', 'HEAD'), revision);
const files = ['shared/creativeProject', 'shared/publication', 'export/projectExports'];
git('diff', '--exit-code', revision, '--', ...files.map(f => 'desktop/src/' + f + '.ts'));
mkdirSync(lab);
for (const name of ['CLEARROLL_TEST_DATA_DIR', 'APPDATA', 'LOCALAPPDATA', 'WEBVIEW2_USER_DATA_FOLDER']) {
  process.env[name] = join(lab, name);
  mkdirSync(process.env[name]);
}

// Collect the actual batch receipts. The test owns the SQLite persistence boundary.
const desktop = join(root, 'desktop');
const esbuild = createRequire(join(desktop, 'package.json'))('esbuild');
const bundle = join(lab, 'product.cjs');
await esbuild.build({
  stdin: {
    resolveDir: join(desktop, 'src'),
    contents: files.map(f => `export * from './${f}.ts';`).join('\n'),
  },
  platform: 'node', bundle: true, format: 'cjs', outfile: bundle,
  plugins: [{
    name: 'capture-receipts',
    setup(build) {
      build.onResolve({ filter: /^\.\.\/state\/library$/ }, () => ({ path: 'stub', namespace: 'capture' }));
      build.onLoad({ filter: /.*/, namespace: 'capture' },
        () => ({ contents: 'export const saveProjectOutputs = receipts => receipts;' }));
    },
  }],
});
esbuild.stop();

const worker = fileURLToPath(new URL('./scenario.mjs', import.meta.url));
const cases = ['normal', 'cancel', 'interrupt', 'interrupt-replaced', 'external'];
const results = [];
for (const strategy of ['A', 'B', 'C']) {
  for (const scenario of cases) {
    const cwd = join(lab, strategy + '-' + scenario);
    mkdirSync(cwd);
    function launch(phase, expectedStatus = 0) {
      const child = spawnSync(process.execPath, [worker, bundle, strategy, scenario, phase],
        { cwd, encoding: 'utf8', timeout: 10000, windowsHide: true });
      if (child.stderr) process.stderr.write(child.stderr);
      if (child.error) throw child.error;
      assert.equal(child.status, expectedStatus, [strategy, scenario, phase, child.signal].join(' '));
      return child.stdout;
    }
    const status = scenario.startsWith('interrupt') ? 86 : 0;
    launch('write', status);
    const first = JSON.parse(launch('restart'));
    const retry = JSON.parse(launch('retry'));
    assert.deepEqual(retry, first, 'second restart must be idempotent');
    results.push({ strategy, scenario, status, ...first });
  }
}
const report = { revision, node: process.version, esbuild: esbuild.version, results };
writeFileSync(join(lab, 'report.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
console.table(results);
