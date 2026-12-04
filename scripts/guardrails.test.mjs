import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { checkVersions } from './check-versions.mjs';
import { bumpVersion } from './bump-version.mjs';
import { scanContent, scanFileList } from './check-hygiene.mjs';

function makeVersionTree(version = '3.0.1') {
  const dir = mkdtempSync(join(tmpdir(), 'clearroll-ver-'));
  mkdirSync(join(dir, 'desktop', 'src-tauri'), { recursive: true });
  writeFileSync(
    join(dir, 'desktop', 'src-tauri', 'tauri.conf.json'),
    JSON.stringify({ productName: 'ClearRoll', mainBinaryName: 'spektralab', version }, null, 2) + '\n',
  );
  writeFileSync(
    join(dir, 'desktop', 'package.json'),
    JSON.stringify({ name: 'spektralab', productName: 'ClearRoll', version }, null, 2) + '\n',
  );
  writeFileSync(
    join(dir, 'desktop', 'package-lock.json'),
    JSON.stringify(
      { name: 'spektralab', version, packages: { '': { name: 'spektralab', version } } },
      null,
      2,
    ) + '\n',
  );
  writeFileSync(
    join(dir, 'desktop', 'src-tauri', 'Cargo.toml'),
    `[package]\nname = "spektralab"\nversion = "${version}"\n`,
  );
  writeFileSync(
    join(dir, 'desktop', 'src-tauri', 'Cargo.lock'),
    `[[package]]\nname = "spektralab"\nversion = "${version}"\n`,
  );
  writeFileSync(join(dir, 'CITATION.cff'), `cff-version: 1.2.0\nversion: "${version}"\n`);
  return dir;
}

test('checkVersions passes on synced tree and fails on drift', () => {
  const dir = makeVersionTree('3.0.1');
  try {
    assert.equal(checkVersions(dir).ok, true);
    writeFileSync(join(dir, 'CITATION.cff'), 'cff-version: 1.2.0\nversion: "2.3.0"\n');
    const bad = checkVersions(dir);
    assert.equal(bad.ok, false);
    assert.match(bad.errors.join(' '), /mismatch/i);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('bumpVersion updates all 6 files atomically and supports dry-run', () => {
  const dir = makeVersionTree('3.0.1');
  try {
    const dry = bumpVersion(dir, '3.1.0', { dryRun: true });
    assert.equal(dry.length, 6);
    assert.equal(checkVersions(dir).version, '3.0.1');

    const real = bumpVersion(dir, '3.1.0');
    assert.equal(real.length, 6);
    assert.equal(checkVersions(dir).ok, true);
    assert.equal(checkVersions(dir).version, '3.1.0');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('scanContent catches personal paths, hostnames, proxy ports, and tokens', () => {
  assert.equal(scanContent('docs/ok.md', 'Use C:\\Users\\me\\Downloads or <deps>').length, 0);
  assert.equal(scanContent('docs/bad.md', 'Host: DESKTOP-K4T5FH6').length, 1);
  assert.equal(scanContent('docs/bad.md', 'Path: E:\\deepseekHerness\\deps').length, 1);
  assert.equal(scanContent('docs/bad.md', 'Path: C:\\Users\\alice\\Desktop').length, 1);
  assert.equal(scanContent('docs/bad.md', 'Proxy: http://127.0.0.1:17890').length, 1);
  assert.equal(scanContent('docs/bad.md', 'Token: ghp_1234567890abcdefghij1234').length, 1);
});

test('scanFileList rejects machine-local and secret files', () => {
  assert.equal(scanFileList(['AGENTS.md', '.env.example']).length, 0);
  assert.equal(scanFileList(['AGENTS.local.md', '.env', 'cert.pem']).length, 3);
});
