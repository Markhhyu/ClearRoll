// Copy the two local inference runtimes. Model weights are separate data.
import { copyFileSync, mkdirSync } from 'node:fs';

const dir = new URL('../public/assets/portrait/', import.meta.url);
mkdirSync(dir, { recursive: true });
const vision = '@mediapipe/tasks-vision/wasm/';
const ort = 'onnxruntime-web/dist/';
for (const [source, output] of [
  [vision + 'vision_wasm_internal.js', 'vision_wasm_internal.js'],
  [vision + 'vision_wasm_internal.wasm', 'vision_wasm_internal.wasm'],
  [ort + 'ort-wasm-simd-threaded.mjs', 'ort-loader.js'],
  [ort + 'ort-wasm-simd-threaded.wasm', 'ort-wasm-simd-threaded.wasm'],
]) {
  copyFileSync(new URL('../node_modules/' + source, import.meta.url), new URL(output, dir));
}
