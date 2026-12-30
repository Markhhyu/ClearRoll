import { afterEach, expect, it } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { frameImages } from './frames';
import type { SessionState } from './session';
import { clearDetail, detailFor, markRegion, needsDetail, planViewport, publishPrint, visibleDetail } from './viewportDetail';

const state = () => ({
  hello: { view_options: ['viewport_roi'] },
  nativeSize: { width: 9504, height: 6336 },
  sidecar: { geometry: GEOMETRY_DEFAULT },
  canvasPx: { width: 1200, height: 800 }, maxTextureSize: 8192,
  view: { zoom: 1, fit: false, cx: 0.5, cy: 0.5 }, softProof: { enabled: false },
}) as unknown as SessionState;

afterEach(() => { frameImages.print = null; });

it('keeps native texels beyond the whole-frame texture cap and isolates the tile from the base', () => {
  const s = state();
  const region = planViewport(s)!;
  expect(region).toEqual({ x: 3960, y: 2576, width: 1584, height: 1184 });
  const base = { width: 2560 } as NonNullable<typeof frameImages.print>;
  const tile = { ...base, width: region.width, height: region.height };
  publishPrint(base, s);
  markRegion(tile, region);
  expect(publishPrint(tile, s)).toBe(true);
  expect(frameImages.print).toBe(base);
  const layout = { zoom: 1, offset: { x: -4152.3, y: -2768.4 }, outSize: s.nativeSize!, viewport: s.canvasPx };
  expect(visibleDetail(base, layout)?.offset).toEqual({ x: -192, y: -192 });
  expect(needsDetail(s)).toBe(false);
  s.view = { ...s.view, cx: 0.75 };
  expect(needsDetail(s)).toBe(true);
  expect(visibleDetail(base, { ...layout, offset: { x: -6528, y: -2768 } })).toBeNull();
  const late = { ...tile };
  markRegion(late, planViewport(s)!);
  s.view = { ...s.view, cx: 0.5 };
  expect(publishPrint(late, s)).toBe(false);
  expect(detailFor(base)?.image).toBe(tile);
  clearDetail();
  expect(detailFor(base)).toBeUndefined();
  publishPrint({ ...base }, s);
  expect(detailFor(frameImages.print)).toBeUndefined();
});

it('clips the overscan at the image edge and refuses proof, half-source and old-host reads', () => {
  const s = state();
  s.view = { ...s.view, cx: 1, cy: 0, zoom: 2 };
  expect(planViewport(s)).toEqual({ x: 9012, y: 0, width: 492, height: 392 });
  expect(planViewport({ ...s, nativeSizePending: true })).toBeNull();
  expect(planViewport({ ...s, hello: null })).toBeNull();
  expect(planViewport({ ...s, softProof: { ...s.softProof, enabled: true } })).toBeNull();
});
