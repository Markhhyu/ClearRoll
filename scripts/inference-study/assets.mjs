import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { sha } from './checks.mjs';

export function inventory(modules) {
  const versions = {
    'ort-base': '1.22.0',
    'ort-next': '1.31.1',
    'mp-base': '0.10.32',
    'mp-patch': '0.10.35',
    'mp-next': '1.4.0',
  };
  const files = {};
  const assets = {};
  for (const [lib, version] of Object.entries(versions)) {
    const dir = join(modules, lib);
    const pkg = JSON.parse(readFileSync(join(dir, 'package.json')));
    assert.equal(pkg.version, version);
    const vision = lib.startsWith('mp');
    assert.equal(pkg.name, vision ? '@mediapipe/tasks-vision' : 'onnxruntime-web');
    const plan = vision
      ? ['vision_bundle.mjs', 'wasm/vision_wasm_internal.js', 'wasm/vision_wasm_internal.wasm']
      : [
          'dist/ort.wasm.min.mjs',
          'dist/ort.webgpu.min.mjs',
          ...['', lib === 'ort-base' ? '.jsep' : '.asyncify'].flatMap((suffix) =>
            ['.mjs', '.wasm'].map((ext) => 'dist/ort-wasm-simd-threaded' + suffix + ext),
          ),
        ];
    files[lib] = new Map();
    for (const file of plan) {
      const data = readFileSync(join(dir, file));
      if (file.endsWith('.wasm')) assert(WebAssembly.validate(data), 'invalid WASM');
      assets[lib + '/' + file] = { sha256: sha(data), size: data.length };
      files[lib].set('/' + file.split('/').at(-1), data);
    }
  }
  return { versions, files, assets };
}
