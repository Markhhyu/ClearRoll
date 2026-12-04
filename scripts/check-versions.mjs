#!/usr/bin/env node
// Verifies that all six ClearRoll version declarations stay in lockstep.
// Usage: node scripts/check-versions.mjs [--root <dir>]

import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const SEMVER_RE = /^\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?$/;

export function readVersions(root) {
  const read = (rel) => readFileSync(join(root, rel), 'utf8');

  const tauriConf = JSON.parse(read('desktop/src-tauri/tauri.conf.json'));
  const pkg = JSON.parse(read('desktop/package.json'));
  const pkgLock = JSON.parse(read('desktop/package-lock.json'));

  const cargoToml = read('desktop/src-tauri/Cargo.toml');
  const cargoTomlMatch = cargoToml.match(
    /\[package\][\s\S]*?^name\s*=\s*"spektralab"[\s\S]*?^version\s*=\s*"([^"]+)"/m,
  );

  const cargoLock = read('desktop/src-tauri/Cargo.lock');
  const cargoLockMatch = cargoLock.match(
    /\[\[package\]\]\r?\nname\s*=\s*"spektralab"\r?\nversion\s*=\s*"([^"]+)"/,
  );

  const citation = read('CITATION.cff');
  const citationMatch = citation.match(/^version:\s*"?([^"\r\n]+)"?/m);

  return [
    { label: 'desktop/src-tauri/tauri.conf.json', version: tauriConf.version ?? null },
    { label: 'desktop/package.json', version: pkg.version ?? null },
    { label: 'desktop/package-lock.json (top)', version: pkgLock.version ?? null },
    { label: 'desktop/package-lock.json (packages[""])', version: pkgLock.packages?.['']?.version ?? null },
    { label: 'desktop/src-tauri/Cargo.toml', version: cargoTomlMatch?.[1] ?? null },
    { label: 'desktop/src-tauri/Cargo.lock', version: cargoLockMatch?.[1] ?? null },
    { label: 'CITATION.cff', version: citationMatch?.[1]?.trim() ?? null },
  ];
}

export function checkVersions(root) {
  const entries = readVersions(root);
  const errors = [];

  for (const e of entries) {
    if (!e.version) {
      errors.push(`${e.label}: missing version`);
    } else if (!SEMVER_RE.test(e.version)) {
      errors.push(`${e.label}: invalid SemVer "${e.version}"`);
    }
  }

  const distinct = [...new Set(entries.map((e) => e.version).filter(Boolean))];
  if (distinct.length > 1) {
    errors.push(`version mismatch across files: ${distinct.join(' vs ')}`);
  }

  return { ok: errors.length === 0, version: distinct[0] ?? null, entries, errors };
}

function main() {
  const idx = process.argv.indexOf('--root');
  const root =
    idx >= 0 && process.argv[idx + 1]
      ? resolve(process.argv[idx + 1])
      : resolve(dirname(fileURLToPath(import.meta.url)), '..');

  const result = checkVersions(root);
  if (!result.ok) {
    console.error('Version check FAILED:');
    for (const e of result.entries) {
      console.error(`  ${e.version ?? '<missing>'}  ${e.label}`);
    }
    for (const err of result.errors) {
      console.error(`Error: ${err}`);
    }
    process.exit(1);
  }
  console.log(`Version check OK: all ${result.entries.length} locations match ${result.version}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
