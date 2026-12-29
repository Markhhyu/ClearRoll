import type { DisplayImage } from '@shared/displayImage';
import { edgeEffective } from '@shared/filmEdge';
import { isIdentity, outputSize, type Geometry, type Point, type Size } from '@shared/geometry';
import { jsonEqual } from '@shared/params';
import type { HelloResult, OpenResult, ViewportROI } from '@shared/protocol';
import type { FrameToExport } from '../export/exporter';
import type { RenderReply } from '../ports/host';

// Keep the exact snapshot used for the live render. The proof-only path
// (pairs and placement fitting) has no equivalent native viewport.
export type TrialSample = (DisplayImage & { frame?: FrameToExport }) | { error: string };
export interface TrialPair {
  a: FrameToExport;
  b: FrameToExport;
  source: Size;
  geometry: Geometry;
}

// A live tier may round a subsampled dimension. A differently framed
// print must not be treated as the same coordinate system.
export function matchesTrialGeometry(sample: Size, frame: FrameToExport) {
  if (!frame.native || ![sample.width, sample.height].every(n => Number.isSafeInteger(n) && n > 0)) return false;
  const out = outputSize(frame.geometry, frame.native);
  return Math.abs(sample.width * out.height - sample.height * out.width) <= out.width + out.height;
}

export function trialPair(hello: HelloResult | null, opened: OpenResult | null,
  left?: TrialSample, right?: TrialSample): TrialPair | null {
  if (!hello?.capabilities?.raw_navigation_v2 || !hello.view_options?.includes('viewport_roi') ||
      !hello.methods?.includes('cancel') || !hello.methods.includes('render_view') ||
      !opened?.session || opened.full_resolution !== true || !opened.process_version ||
      !hello.process_versions?.includes(opened.process_version) ||
      ![opened.width, opened.height].every(n => Number.isSafeInteger(n) && n > 0 && n <= 65536)) return null;
  const eligible = (sample?: TrialSample) => {
    if (!sample || 'error' in sample || !sample.frame) return null;
    const frame = sample.frame;
    if (frame.session !== opened.session || frame.processVersion !== opened.process_version ||
        frame.native?.width !== opened.width || frame.native.height !== opened.height ||
        frame.pair || frame.scenePlacement || frame.noFilm || edgeEffective(frame.params.filmEdge, frame.gate) ||
        (frame.sourceGeometry && !isIdentity(frame.sourceGeometry)) ||
        (frame.retouch?.length && !hello.methods?.includes('retouch_sync'))) return null;
    return matchesTrialGeometry(sample, frame) ? frame : null;
  };
  const a = eligible(left), b = eligible(right);
  if (!a || !b || a.path !== b.path || !jsonEqual(a.geometry, b.geometry)) return null;
  return { a, b, geometry: a.geometry, source: { width: opened.width, height: opened.height } };
}

// Use the actual preview canvas, including its 2× transform. Both views
// already contain the crop, turns and flips. Never invert those a second time.
export function trialPoint(rect: Size & { left: number; top: number }, x: number, y: number): Point | null {
  const u = (x - rect.left) / rect.width, v = (y - rect.top) / rect.height;
  return u >= 0 && u < 1 && v >= 0 && v < 1 ? { x: u, y: v } : null;
}

/** One shared rectangle in final display pixels. At most two 4 MiB RGBA8
 * tiles will be held for a comparison, regardless of screen scale. */
export function trialRegion(geometry: Geometry, source: Size, viewport: Size, point: Point): ViewportROI {
  const out = outputSize(geometry, source);
  const width = Math.min(out.width, viewport.width, 1024);
  const height = Math.min(out.height, viewport.height, 1024);
  const axis = (length: number, span: number, centre: number) =>
    Math.max(0, Math.min(length - span, Math.round(centre * length - span / 2)));
  return { x: axis(out.width, width, point.x), y: axis(out.height, height, point.y), width, height };
}

export type Tiles = readonly [RenderReply, RenderReply];

/** A and B install different recipes on the same private trial session.
 * Never parallelize the calls or publish half a comparison. The host client
 * checks the echoed generation and viewport before returning either image. */
export async function renderTrialPair(pair: TrialPair, region: ViewportROI,
  render: (frame: FrameToExport, region: ViewportROI) => Promise<RenderReply>, current: () => boolean): Promise<Tiles | null> {
  async function tile(frame: FrameToExport) {
    const image = await render(frame, region);
    if (image.tier !== 'full' || image.format !== 'rgba8' || !image.colorSpace ||
        image.nativeSize?.width !== pair.source.width || image.nativeSize.height !== pair.source.height ||
        image.width !== region.width || image.height !== region.height ||
        image.data.byteLength !== region.width * region.height * 4)
      throw Error('Invalid trial detail');
    return image;
  }
  if (!current()) return null;
  const a = await tile(pair.a);
  if (!current()) return null;
  const b = pair.b === pair.a ? a : await tile(pair.b);
  if (a.colorSpace !== b.colorSpace) throw Error('Inconsistent trial colour spaces');
  return current() ? [a, b] : null;
}
