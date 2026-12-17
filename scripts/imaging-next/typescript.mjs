// Run both CLIs without changing what ESLint, Knip and arch-check import.
import { strict as assert } from 'node:assert';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { isAbsolute, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const desktop = fileURLToPath(new URL('../../desktop/', import.meta.url));
const api = createRequire(join(desktop, 'scripts/arch-check.mjs'))('typescript');
assert.equal(typeof api.createSourceFile, 'function');
const compilers = ['typescript', 'typescript-native'].map(pkg => join(desktop, 'node_modules', pkg, 'bin/tsc'));
const projects = ['node', 'web', 'agent'];
const hash = value => createHash('sha256').update(value).digest('hex');

function tsc(bin, ...args) {
  return execFileSync(process.execPath, [bin, ...args], {
    cwd: desktop, timeout: 180_000, encoding: 'utf8', maxBuffer: 8 * 1024 * 1024,
    stdio: ['ignore', 'pipe', 'inherit'],
  });
}

function check(bin, project, ...args) {
  try {
    return tsc(bin, '--pretty', 'false', '--noEmit', '-p', `tsconfig.${project}.json`, ...args);
  } catch (error) {
    console.error(error.stdout);
    throw error;
  }
}

function inventory(bin, project) {
  const lines = check(bin, project, '--listFiles', '--extendedDiagnostics').split(/\r?\n/);
  const files = lines.filter(isAbsolute).filter(path => !path.split(/[\\/]/).includes('node_modules'))
    .map(path => relative(desktop, path).split(sep).join('/')).sort();
  assert(files.some(f => f.endsWith('.ts')), `empty ${project} project`);
  assert(lines.some(s => /^Check time:\s+[\d.]+s/.test(s)), 'missing checker diagnostics');
  return files;
}

const versions = compilers.map(bin => tsc(bin, '--version').trim());
assert.deepEqual(versions, [`Version ${api.version}`, 'Version 7.0.2']);
assert.equal(api.versionMajorMinor, '6.0');
const sources = {};
for (const project of projects) {
  const [before, after] = compilers.map(bin => inventory(bin, project));
  assert.deepEqual(after, before, `${project} application input drift`);
  sources[project] = {
    count: before.length,
    sha256: hash(JSON.stringify(before.map(path => [path, hash(readFileSync(join(desktop, path)))]))),
  };
}

// Each sample is the whole three-project command, including CLI startup.
// The inventory checks above warm both compilers, outside the measured runs.
const samples = [];
for (const index of [0, 1, 1, 0, 0, 1]) {
  const begin = performance.now();
  for (const project of projects) check(compilers[index], project);
  samples.push({ version: versions[index], ms: Math.round(performance.now() - begin) });
}
const medianMs = versions.map(v => samples.filter(s => s.version === v)
  .map(s => s.ms).sort((a, b) => a - b)[1]);
console.log(JSON.stringify({ node: process.version, versions, sources, samples, medianMs }, null, 2));
