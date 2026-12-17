import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { inventory } from './assets.mjs';
import { root, verified } from './checks.mjs';

// The research browser runs independently locked packages. Check that the
// desktop build actually ships the same pair, including its renamed loader.
test('built desktop portrait files match the offline browser study', () => {
  const desktop = join(root, 'desktop');
  const lock = dir => JSON.parse(readFileSync(join(dir, 'package-lock.json'))).packages;
  const packages = lock(desktop);
  const study = lock(import.meta.dirname);
  for (const [name, alias] of [
    ['@mediapipe/tasks-vision', 'mp-patch'],
    ['onnxruntime-web', 'ort-next'],
  ]) {
    const expected = study['node_modules/' + alias].integrity;
    assert.match(expected, /^sha512-/);
    assert.equal(packages['node_modules/' + name].integrity, expected, name);
  }

  const { assets } = inventory(process.env.STUDY_MODULES || join(import.meta.dirname, 'node_modules'));
  for (const [file, source] of [
    ['ort-loader.js', 'ort-next/dist/ort-wasm-simd-threaded.mjs'],
    ['ort-wasm-simd-threaded.wasm', 'ort-next/dist/ort-wasm-simd-threaded.wasm'],
    ['vision_wasm_internal.js', 'mp-patch/wasm/vision_wasm_internal.js'],
    ['vision_wasm_internal.wasm', 'mp-patch/wasm/vision_wasm_internal.wasm'],
  ]) {
    verified(join(desktop, 'dist/assets/portrait', file), assets[source].sha256);
  }
});
