// histogram.ts — counts of the *output* (the canvas's frame: geometry and
// Layer 2 applied — AGENTS.md trap 33), off the main thread.

import { computeHistogram, type Histogram } from './histogram-core';
export { HistogramOverlay } from './HistogramOverlay';
export { computeHistogram, type Histogram };

let worker: Worker | null = null;
let workerFailed = false;
let seq = 0;
// Each request keeps its own pixels, so a worker that dies can still be answered.
const waiting = new Map<number, { px: Uint8Array; resolve: (h: Histogram) => void }>();

/** The worker failed to load or crashed: answer everything inline from now on. */
function abandonWorker() {
  workerFailed = true;
  worker?.terminate();
  worker = null;
  for (const { px, resolve } of waiting.values()) resolve(computeHistogram(px));
  waiting.clear();
}

/** In a Web Worker when one can be started; inline otherwise. */
export function histogramOf(px: Uint8Array): Promise<Histogram> {
  if (workerFailed) return Promise.resolve(computeHistogram(px));
  try {
    if (!worker) {
      worker = new Worker(new URL('./histogram.worker.ts', import.meta.url), { type: 'module' });
      worker.onmessage = (e: MessageEvent<{ id: number; h: Histogram }>) => {
        waiting.get(e.data.id)?.resolve(e.data.h);
        waiting.delete(e.data.id);
      };
      worker.onerror = abandonWorker;
      worker.onmessageerror = abandonWorker;
    }
    const id = ++seq;
    return new Promise((resolve) => {
      waiting.set(id, { px, resolve });
      const copy = px.slice();
      worker!.postMessage({ id, px: copy }, [copy.buffer]);
    });
  } catch {
    abandonWorker();
    return Promise.resolve(computeHistogram(px));
  }
}
