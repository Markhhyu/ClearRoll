// Local-only MediaPipe runtime. Builds never fetch the model implicitly.
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
const dir = new URL('../public/assets/portrait/', import.meta.url);
const model = new URL('face_landmarker.task', dir);
const source = 'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';
const sha = '64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff';
mkdirSync(dir, { recursive: true });
if (process.argv.includes('--fetch-model') || existsSync(model)) {
  const bytes = existsSync(model) ? readFileSync(model) : Buffer.from(await (await fetch(source)).arrayBuffer());
  if (createHash('sha256').update(bytes).digest('hex') !== sha) throw new Error('Invalid Face Landmarker model');
  if (!existsSync(model)) writeFileSync(model, bytes);
  for (const extension of ['js', 'wasm']) {
    const name = 'vision_wasm_internal.' + extension;
    copyFileSync(new URL('../node_modules/@mediapipe/tasks-vision/wasm/' + name, import.meta.url), new URL(name, dir));
  }
  const zoo = 'opencv/opencv_zoo/main/models/face_detection_yunet/';
  for (const [name, url, digest] of [
    ['yunet.onnx', 'https://media.githubusercontent.com/media/' + zoo + 'face_detection_yunet_2023mar.onnx',
      '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'],
    ['yunet-LICENSE.txt', 'https://raw.githubusercontent.com/' + zoo + 'LICENSE',
      'c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958'],
  ]) {
    const file = new URL(name, dir);
    if (!existsSync(file) && !process.argv.includes('--fetch-model')) throw new Error('Run portrait-assets.mjs --fetch-model');
    const data = existsSync(file) ? readFileSync(file) : Buffer.from(await (await fetch(url)).arrayBuffer());
    if (createHash('sha256').update(data).digest('hex') !== digest) throw new Error('Invalid ' + name);
    if (!existsSync(file)) writeFileSync(file, data);
  }
  copyFileSync(new URL('../node_modules/onnxruntime-web/dist/ort-wasm-simd-threaded.mjs', import.meta.url),
    new URL('ort-loader.js', dir));
  const wasm = 'ort-wasm-simd-threaded.wasm';
  copyFileSync(new URL('../node_modules/onnxruntime-web/dist/' + wasm, import.meta.url), new URL(wasm, dir));
  console.log('Verified YuNet and Face Landmarker');
} else {
  console.warn('Auto portrait unavailable. Run node scripts/portrait-assets.mjs --fetch-model to enable it.');
}
