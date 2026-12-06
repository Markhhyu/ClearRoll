// output.ts — the canvas's output, small (geometry + Layer 2 applied), for the
// surfaces that must show the canvas's frame: the navigator (and the
// histogram, which `Canvas` computes from the same pixels).

import { useSyncExternalStore } from 'react';
import type { Histogram } from './histogram-core';

export interface OutputImage {
  width: number;
  height: number;
  data: Uint8Array;
  colorSpace?: 'srgb' | 'display-p3';
}

let current: OutputImage | null = null;
const listeners = new Set<() => void>();

let currentHistogram: Histogram | null = null;
const histogramListeners = new Set<() => void>();

export function hasOutputSubscribers(): boolean {
  return listeners.size > 0;
}

export function getCurrentOutput(): OutputImage | null {
  return current;
}

export function getCurrentHistogram(): Histogram | null {
  return currentHistogram;
}

export function publishOutput(img: OutputImage | null) {
  current = img;
  for (const l of listeners) l();
}

export function useOutput(): OutputImage | null {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => current,
  );
}

export function publishHistogram(h: Histogram | null) {
  currentHistogram = h;
  for (const l of histogramListeners) l();
}

export function useHistogram(): Histogram | null {
  return useSyncExternalStore(
    (cb) => {
      histogramListeners.add(cb);
      return () => histogramListeners.delete(cb);
    },
    () => currentHistogram,
  );
}
