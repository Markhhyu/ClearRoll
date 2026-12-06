// displayImage.ts - the picture shape the app passes around: encoded display
// pixels plus the metadata the host attached to them.
//
// It lives in shared/ so the state layer, the ports and the tests can name it
// without importing the Tauri adapter. The host client aliases its RgbaImage to
// this type; nothing here knows where the pixels came from.

import type { Geometry } from './geometry';
import type { PairInfo } from './protocol';

/** The user's preview gamut preference; 'auto' follows the display. */
export type PreviewGamut = 'auto' | 'srgb' | 'display-p3';

export interface DisplayImage {
  width: number;
  height: number;
  data: Uint8Array;
  format?: 'rgba8' | 'rgba16';
  colorSpace: string;
  /** Geometry already committed by render_view; undefined for legacy/raw previews. */
  processedGeometry?: Geometry;
  nativeSize?: { width: number; height: number };
  pairInfo?: PairInfo;
  /** Written by the display cache only: the decoded source size for editing. */
  cachedSourceSize?: { width: number; height: number } | null;
}

export interface DisplayRender extends DisplayImage {
  tier: 'live' | 'preview' | 'full';
  reprinted: boolean;
  ms: number;
}

const transportFrameIds = new WeakMap<Uint8Array, number>();

export function tagFrameTransportId(data: Uint8Array, frameId: number): void {
  transportFrameIds.set(data, frameId);
}

export function getFrameTransportId(data: Uint8Array): number | undefined {
  return transportFrameIds.get(data);
}
