// Copy the two local inference runtimes. Model weights are separate data.
import { copyFileSync, mkdirSync, readdirSync } from 'node:fs';

const dir = new URL('../public/assets/portrait/', import.meta.url);
mkdirSync(dir, { recursive: true });
if (readdirSync(dir).some(file => /\.(onnx|task)$/i.test(file))) {
  throw new Error('Move legacy model weights out of public/assets/portrait before building. Use the content pack.');
}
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
