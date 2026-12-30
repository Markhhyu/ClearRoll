import type { Adjustments } from '@shared/adjustments';
import type { Geometry } from '@shared/geometry';
import type { PackLut } from '../ports/packs';
import type { LinearPreviewInput } from '@shared/linearViewport';
import type { DisplaySpace } from '@shared/protocol';
import type { DisplayImage } from '@shared/displayImage';
import { GLRenderer, type DrawState } from './glRenderer';
import type { Histogram } from './histogram-core';
import { WebGPURenderer } from './webgpuRenderer';
import type { LinearPreview } from './linearPreview';

export interface CanvasRenderer {
  readonly backend: 'webgpu' | 'webgl2';
  readonly maxTexture: number;
  displaySpace: DisplaySpace;
  displayPrecision: 'float16' | 'unorm8';
  hdrMode: 'extended' | 'standard';
  supportsP3(): boolean;
  setDisplaySpace(space: DisplaySpace): DisplaySpace;
  setHdr(enabled: boolean): void;
  setImage(img: DisplayImage | null): void;
  setOriginal(img: DisplayImage | null): void;
  clear(width: number, height: number, surround: number): void;
  /** True only if a draw with the requested image was submitted. */
  draw(s: DrawState): boolean;
  prepareLinearPreview?(input: LinearPreviewInput, table?: PackLut, requestHdr?: boolean): Promise<LinearPreview>;
  drawLinearPreview?(state: DrawState, draft: LinearPreview, grade: Adjustments, geometry: Geometry): boolean;
  renderOutput(s: DrawState, width: number, height: number): Promise<Uint8Array | null> | Uint8Array | null;
  renderOutputWithHistogram?(
    s: DrawState,
    width: number,
    height: number,
    wantPixels: boolean,
  ): Promise<{ pixels: Uint8Array | null; histogram: Histogram | null }>;
  destroy(): void;
}

export interface CanvasRendererCallbacks {
  onLost?: (reason: string) => void;
  onRestored?: () => void;
}

export async function createCanvasRenderer(
  canvas: HTMLCanvasElement,
  opts?: CanvasRendererCallbacks,
): Promise<CanvasRenderer> {
  try {
    const gpuRenderer = await WebGPURenderer.create(canvas, undefined, opts?.onLost);
    if (gpuRenderer) return gpuRenderer;
  } catch {
    // WebGPU initialization or swapchain configuration failed; fall through to WebGL2.
  }
  return new GLRenderer(canvas, opts?.onLost, opts?.onRestored);
}
