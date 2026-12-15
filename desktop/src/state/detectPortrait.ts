import type { DisplayImage } from '@shared/displayImage';
import { faceRegion } from '@shared/faceRegion';
import { locateFaces } from './locateFaces';
import { t } from '../i18n';

async function loadDetector() {
  const { FaceLandmarker } = await import('@mediapipe/tasks-vision');
  const root = new URL('/assets/portrait/', window.location.href).href;
  const response = await fetch(root + 'face_landmarker.task');
  if (!response.ok) throw new Error(t('portrait.model'));
  return FaceLandmarker.createFromOptions({
    wasmLoaderPath: root + 'vision_wasm_internal.js',
    wasmBinaryPath: root + 'vision_wasm_internal.wasm',
  }, {
    baseOptions: { modelAssetBuffer: new Uint8Array(await response.arrayBuffer()), delegate: 'CPU' },
    runningMode: 'IMAGE', numFaces: 3, minFaceDetectionConfidence: .6, minFacePresenceConfidence: .65,
  });
}

let detector: ReturnType<typeof loadDetector> | undefined;
export async function detectPortrait(print: DisplayImage) {
  const { width, height, data } = print;
  const hits = await locateFaces(print);
  if (hits.length > 1) throw new Error(t('portrait.multiple'));
  const hit = hits[0];
  if (!hit || hit.score < .8 || hit.w < 32) throw new Error(t('portrait.missing'));
  const size = Math.round(Math.min(width, height, Math.max(hit.w, hit.h) * 1.95));
  const x = Math.max(0, Math.min(width - size, Math.round(hit.x + (hit.w - size) / 2)));
  const y = Math.max(0, Math.min(height - size, Math.round(hit.y + (hit.h - size) / 2)));
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error(t('portrait.error'));
  ctx.putImageData(new ImageData(new Uint8ClampedArray(data), width, height), -x, -y);
  let faces;
  try {
    const model = await (detector ??= loadDetector());
    faces = model.detect(ctx.getImageData(0, 0, size, size)).faceLandmarks;
  } catch (e) {
    detector = undefined;
    throw new Error(t('portrait.model') + ' ' + String(e), { cause: e });
  }
  if (faces.length !== 1) throw new Error(t(faces.length ? 'portrait.multiple' : 'portrait.missing'));
  const points = faces[0]!.map(p => ({ x: (x + p.x * size) / width, y: (y + p.y * size) / height }));
  const region = faceRegion(print, points);
  if (!region || Math.abs(region.x * width / 100 - hit.x - hit.w / 2) > hit.w * .4 ||
      Math.abs(region.y * height / 100 - hit.y - hit.h / 2) > hit.h * .4) throw new Error(t('portrait.region'));
  return region;
}
