#!/usr/bin/env node
// Updates all six ClearRoll version files in lockstep.
// Usage: node scripts/bump-version.mjs <X.Y.Z> [--dry-run] [--root <dir>]

import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkVersions } from './check-versions.mjs';

const SEMVER_RE = /^\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?$/;

function replaceOnce(text, pattern, nextVersion, label) {
  let count = 0;
  const next = text.replace(pattern, (_match, prefix, _old, suffix) => {
    count += 1;
    return `${prefix}${nextVersion}${suffix}`;
  });
  if (count !== 1) {
    throw new Error(`${label}: expected 1 version match, found ${count}`);
  }
  return next;
}

export function bumpVersion(root, nextVersion, { dryRun = false } = {}) {
  if (!SEMVER_RE.test(nextVersion)) {
    throw new Error(`Invalid SemVer "${nextVersion}" (expected X.Y.Z or X.Y.Z-{alpha|beta|rc}.N)`);
  }

  const updates = [
    {
      rel: 'desktop/src-tauri/tauri.conf.json',
      apply: (s) =>
        replaceOnce(
          s,
          /("mainBinaryName":\s*"spektralab",\r?\n\s*"version":\s*")([^"]+)(")/,
          nextVersion,
          'tauri.conf.json',
        ),
    },
    {
      rel: 'desktop/package.json',
      apply: (s) =>
        replaceOnce(
          s,
          /("productName":\s*"ClearRoll",\r?\n\s*"version":\s*")([^"]+)(")/,
          nextVersion,
          'package.json',
        ),
    },
    {
      rel: 'desktop/package-lock.json',
      apply: (s) => {
        let out = replaceOnce(
          s,
          /("name":\s*"spektralab",\r?\n\s*"version":\s*")([^"]+)(")/,
          nextVersion,
          'package-lock.json (top)',
        );
        out = replaceOnce(
          out,
          /("":\s*\{\r?\n\s*"name":\s*"spektralab",\r?\n\s*"version":\s*")([^"]+)(")/,
          nextVersion,
          'package-lock.json (packages[""])',
        );
        return out;
      },
    },
    {
      rel: 'desktop/src-tauri/Cargo.toml',
      apply: (s) =>
        replaceOnce(
          s,
          /(\[package\]\r?\nname\s*=\s*"spektralab"\r?\nversion\s*=\s*")([^"]+)(")/,
          nextVersion,
          'Cargo.toml',
        ),
    },
    {
      rel: 'desktop/src-tauri/Cargo.lock',
      apply: (s) =>
        replaceOnce(
          s,
          /(\[\[package\]\]\r?\nname\s*=\s*"spektralab"\r?\nversion\s*=\s*")([^"]+)(")/,
          nextVersion,
          'Cargo.lock',
        ),
    },
    {
      rel: 'CITATION.cff',
      apply: (s) =>
        replaceOnce(s, /^(version:\s*")([^"]+)(")/m, nextVersion, 'CITATION.cff'),
    },
  ];

  const changed = [];
  for (const u of updates) {
    const abs = join(root, u.rel);
    const before = readFileSync(abs, 'utf8');
    const after = u.apply(before);
    if (after !== before) {
      changed.push(u.rel);
      if (!dryRun) writeFileSync(abs, after, 'utf8');
    }
  }

  if (!dryRun) {
    const check = checkVersions(root);
    if (!check.ok || check.version !== nextVersion) {
      throw new Error(`Post-bump verification failed: ${check.errors.join('; ')}`);
    }
  }
  return changed;
}

function main() {
  const args = process.argv.slice(2);
  const dryRun = args.includes('--dry-run');
  const rootIdx = args.indexOf('--root');
  const root =
    rootIdx >= 0 && args[rootIdx + 1]
      ? resolve(args[rootIdx + 1])
      : resolve(dirname(fileURLToPath(import.meta.url)), '..');
  const positional = args.filter(
    (a, i) => a !== '--dry-run' && a !== '--root' && (rootIdx < 0 || i !== rootIdx + 1),
  );
  const nextVersion = positional[0];
  if (!nextVersion) {
    console.error('Usage: node scripts/bump-version.mjs <X.Y.Z> [--dry-run] [--root <dir>]');
    process.exit(2);
  }
  const changed = bumpVersion(root, nextVersion, { dryRun });
  const mode = dryRun ? '[dry-run] would update' : 'updated';
  console.log(`${mode} ${changed.length} file(s) to ${nextVersion}:`);
  for (const rel of changed) console.log(`  - ${rel}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
