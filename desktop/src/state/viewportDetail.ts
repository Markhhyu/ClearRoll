import { outputSize } from '@shared/geometry';
import type { DisplayRender } from '@shared/displayImage';
import type { ViewportROI } from '@shared/protocol';
import { frameImages } from './frames';
import type { SessionState } from './session';

type Size = { width: number; height: number };
type Detail = { image: DisplayRender; region: ViewportROI; output: Size };
// A tile can never become a whole-photo preview, persistent cache entry or
// thumbnail. Its lifetime is bounded by the matching base image.
const regions = new WeakMap<DisplayRender, ViewportROI>();
// A display-cache entry can outlive the editor. Keep only the active tile
// and explicitly release it on close, even when the cached base survives.
let current: (Detail & { base: DisplayRender }) | undefined;
export function clearDetail() { current = undefined; }

let enabled = true;
export function enableViewportForTest(value: boolean) { enabled = value; }

export function planViewport(s: SessionState, padding = 192): ViewportROI | null {
  if (!enabled || !s.hello?.view_options?.includes('viewport_roi') || !s.nativeSize || s.nativeSizePending ||
      s.view.fit || s.view.zoom < 1 || s.tool === 'crop' || s.pair || s.exportOpen ||
      s.softProof.enabled || s.showingOriginal || s.comparing || s.batchExporting) return null;
  const { width, height } = outputSize(s.sidecar.geometry, s.nativeSize);
  const { canvasPx, view } = s;
  if (canvasPx.width <= 0 || canvasPx.height <= 0) return null;
  const span = (length: number, center: number, size: number): [number, number] => {
    if (size >= length * view.zoom) return [0, length];
    const radius = size / (2 * view.zoom) + padding;
    return [Math.max(0, Math.floor(length * center - radius)), Math.min(length, Math.ceil(length * center + radius))];
  };
  const [x, right] = span(width, view.cx, canvasPx.width);
  const [y, bottom] = span(height, view.cy, canvasPx.height);
  const w = right - x, h = bottom - y;
  if (w <= 0 || h <= 0 || (w === width && h === height) || Math.max(w, h) > (s.maxTextureSize ?? 16384)) return null;
  return { x, y, width: w, height: h };
}

export function markRegion(image: DisplayRender, region: ViewportROI) {
  regions.set(image, region);
}
export function publishPrint(image: DisplayRender, s: SessionState): boolean {
  const region = regions.get(image);
  if (!region) {
    clearDetail();
    frameImages.print = image;
    return true;
  }
  if (!frameImages.print || !s.nativeSize) return false;
  // Keep a covering tile on screen after a reversed pan. Its replacement
  // may carry new exposure settings, so it still needs a fresh visible draw.
  const visible = planViewport(s, 0);
  if (!visible || !covers(region, visible)) return false;
  current = { base: frameImages.print, image, region, output: outputSize(s.sidecar.geometry, s.nativeSize) };
  return true;
}
export function detailFor(base: DisplayRender | null) {
  return current?.base === base ? current : undefined;
}
function covers(tile: ViewportROI, visible: ViewportROI) {
  return tile.x <= visible.x && tile.y <= visible.y &&
    tile.x + tile.width >= visible.x + visible.width && tile.y + tile.height >= visible.y + visible.height;
}
export function needsDetail(s: SessionState) {
  const visible = planViewport(s, 0);
  if (!visible) return false;
  const tile = detailFor(frameImages.print)?.region;
  return !tile || !covers(tile, visible);
}

/** Draw a tile only if it covers every visible texel. Panning out of it
 * temporarily restores the full preview until the new detail arrives. */
export function visibleDetail(base: DisplayRender | null, layout: {
  zoom: number; offset: { x: number; y: number }; outSize: Size; viewport: Size;
}) {
  const tile = detailFor(base);
  const { zoom, offset, outSize, viewport } = layout;
  if (!tile || zoom < 1 || tile.output.width * zoom !== outSize.width ||
      tile.output.height * zoom !== outSize.height) return null;
  const { x, y, width, height } = tile.region;
  const left = offset.x + x * zoom, top = offset.y + y * zoom;
  if ((x > 0 && left > 0) || (y > 0 && top > 0) ||
      (x + width < tile.output.width && left + width * zoom < viewport.width) ||
      (y + height < tile.output.height && top + height * zoom < viewport.height)) return null;
  return {
    image: tile.image,
    offset: { x: zoom === 1 ? Math.round(left) : left, y: zoom === 1 ? Math.round(top) : top },
    outSize: { width: width * zoom, height: height * zoom },
  };
}
