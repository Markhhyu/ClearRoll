// Decode the three YuNet heads as in OpenCV FaceDetectorYN. The model
// consumes unscaled planar BGR. Keep aspect ratio and pad the short side.
import type { DisplayImage } from '@shared/displayImage';
type Box = { x: number; y: number; w: number; h: number; score: number };
const size = 640;

async function load() {
  const ort = await import('onnxruntime-web/wasm');
  const base = new URL('/assets/portrait/', window.location.href).href;
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: base + 'ort-wasm-simd-threaded.wasm', mjs: base + 'ort-loader.js' };
  const data = await fetch(base + 'yunet.onnx');
  if (!data.ok) throw new Error('YuNet unavailable');
  const session = await ort.InferenceSession.create(new Uint8Array(await data.arrayBuffer()), { executionProviders: ['wasm'] });
  return { ort, session };
}
let runtime: ReturnType<typeof load> | undefined;

export function distinctFaces(candidates: Box[]) {
  const result: Box[] = [];
  for (const b of candidates.sort((a, b) => b.score - a.score)) {
    if (result.some(a => {
      const w = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
      const h = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
      return w * h / (a.w * a.h + b.w * b.h - w * h) > .3;
    })) continue;
    result.push(b);
  }
  return result;
}

export async function locateFaces({ width, height, data }: DisplayImage) {
  const { ort, session } = await (runtime ??= load().catch(e => { runtime = undefined; throw e; }));
  const scale = size / Math.max(width, height);
  const area = size * size;
  const plane = new Float32Array(3 * area);
  for (let y = 0; y < Math.round(height * scale); y++) {
    for (let x = 0; x < Math.round(width * scale); x++) {
      const p = 4 * (Math.floor(y / scale) * width + Math.floor(x / scale));
      const i = y * size + x;
      plane[i] = data[p + 2]!;
      plane[i + area] = data[p + 1]!;
      plane[i + 2 * area] = data[p]!;
    }
  }
  const input = new ort.Tensor('float32', plane, [1, 3, size, size]);
  const out = await session.run({ [session.inputNames[0]!]: input });
  const boxes: Box[] = [];
  for (const stride of [8, 16, 32]) {
    const cls = out['cls_' + stride]!.data as Float32Array;
    const obj = out['obj_' + stride]!.data as Float32Array;
    const rect = out['bbox_' + stride]!.data as Float32Array;
    const cols = size / stride, step = stride / scale;
    for (let i = 0; i < cls.length; i++) {
      const score = Math.sqrt(Math.max(0, cls[i]! * obj[i]!));
      if (score < .72) continue;
      const w = Math.exp(rect[i * 4 + 2]!) * step, h = Math.exp(rect[i * 4 + 3]!) * step;
      const x = (i % cols + rect[i * 4]!) * step - w / 2;
      const y = (Math.floor(i / cols) + rect[i * 4 + 1]!) * step - h / 2;
      if (x + w / 2 < width && y + h / 2 < height) boxes.push({ x, y, w, h, score });
    }
  }
  return distinctFaces(boxes);
}
