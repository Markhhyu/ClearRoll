import { expect, it, vi } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult, OpenResult } from '@shared/protocol';
import { newSidecar } from '@shared/sidecar';
import type { FrameToExport } from '../export/exporter';
import type { RenderReply } from '../ports/host';
import { renderTrialPair, trialPair, trialPoint, trialRegion } from './trialDetail';

const hello = { capabilities: { raw_navigation_v2: true }, view_options: ['viewport_roi'],
  process_versions: [1, 2], methods: ['render_view', 'cancel'] } as HelloResult;
const native = { width: 6000, height: 4000 };
const opened = { ...native, session: 'sheet', full_resolution: true, process_version: 2 } as OpenResult;
const recipe = newSidecar();
function sample(patch: Partial<FrameToExport> = {}) {
  const frame: FrameToExport = { path: 'A.ARW', session: 'sheet', processVersion: 2, native,
    geometry: GEOMETRY_DEFAULT, filmGeometry: GEOMETRY_DEFAULT, filmSourceGeometry: GEOMETRY_DEFAULT,
    params: recipe.params, gate: ALL_FEATURES, adjustments: recipe.adjustments, decode: recipe.decode,
    noFilm: false, ...patch };
  return { width: 800, height: 533, data: new Uint8Array(), colorSpace: 'sRGB', frame };
}

it('accepts the full private session only, requiring region, cancellation and version support', () => {
  const a = sample(), b = sample();
  expect(trialPair(hello, opened, a, b)?.b).toBe(b.frame);
  for (const invalid of [null, { ...hello, capabilities: {} }, { ...hello, methods: ['render_view'] },
    { ...hello, view_options: [] }, { ...hello, process_versions: [1] }])
    expect(trialPair(invalid, opened, a, b)).toBeNull();
  for (const invalid of [null, { ...opened, full_resolution: false }, { ...opened, full_resolution: undefined },
    { ...opened, process_version: 1 }, { ...opened, width: 3000 }, { ...opened, session: 'editor' }])
    expect(trialPair(hello, invalid, a, b)).toBeNull();
});

it('rejects mismatched framing and unavailable or proof-only samples', () => {
  const a = sample();
  const different = { ...GEOMETRY_DEFAULT, flipH: true };
  for (const invalid of [undefined, { error: 'no sample' }, { ...a, frame: undefined }, { ...a, width: 400 },
    sample({ path: 'B.ARW' }), sample({ geometry: different }), sample({ sourceGeometry: different }),
    sample({ scenePlacement: {} }), sample({ noFilm: true })]) {
    expect(trialPair(hello, opened, a, invalid)).toBeNull();
    expect(trialPair(hello, opened, invalid, a)).toBeNull();
  }
});

it('uses transformed canvas bounds, rejects empty bars, and clamps a common physical tile at the edge', () => {
  const rect = { left: -50, top: -20, width: 420, height: 280 };
  expect(trialPoint(rect, 55, 190)).toEqual({ x: .25, y: .75 });
  expect(trialPoint(rect, 370, 100)).toBeNull();
  expect(trialPoint(rect, 200, -21)).toBeNull();
  expect(trialPoint({ ...rect, width: 0 }, -50, 30)).toBeNull();
  const panel = { width: 1920, height: 1200 };
  expect(trialRegion(GEOMETRY_DEFAULT, native, panel, { x: .99, y: .01 }))
    .toEqual({ x: 4976, y: 0, width: 1024, height: 1024 });
  const small = { width: 240, height: 150 };
  expect(trialRegion(GEOMETRY_DEFAULT, small, panel, { x: .5, y: .5 })).toEqual({ x: 0, y: 0, ...small });
});

const region = { x: 12, y: 32, width: 100, height: 50 };
const tile: RenderReply = { width: 100, height: 50, nativeSize: native, tier: 'full', reprinted: false, ms: 0,
  data: new Uint8Array(100 * 50 * 4), colorSpace: 'sRGB', format: 'rgba8' };
it('does not start B after cancellation, or render an identical A and B twice', async () => {
  const a = sample(), b = sample();
  const render = vi.fn().mockResolvedValue(tile);
  await expect(renderTrialPair(trialPair(hello, opened, a, b)!, region, render, () => render.mock.calls.length === 0))
    .resolves.toBeNull();
  expect(render).toHaveBeenCalledExactlyOnceWith(a.frame, region);
  render.mockClear();
  const images = await renderTrialPair(trialPair(hello, opened, a, a)!, region, render, () => true);
  expect(images?.[0]).toBe(images?.[1]);
  expect(render).toHaveBeenCalledOnce();
});

it.each([{ tier: 'live' }, { nativeSize: undefined }, { nativeSize: { ...native, width: 3000 } }, { width: 50 },
  { colorSpace: 'Display P3' }, { format: 'rgba16' }, { data: new Uint8Array(80) }])(
  'never publishes A alongside an unverified B (%j)', async patch => {
    const render = vi.fn().mockResolvedValueOnce(tile).mockResolvedValueOnce({ ...tile, ...patch });
    await expect(renderTrialPair(trialPair(hello, opened, sample(), sample())!, region, render, () => true))
      .rejects.toThrow();
    expect(render).toHaveBeenCalledTimes(2);
  },
);
