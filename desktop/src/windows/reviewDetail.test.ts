import { expect, it, vi } from 'vitest';
import type { HelloResult } from '@shared/protocol';
import { previewPoint, readReviewDetail, reviewRegion, supportsReviewDetail } from './reviewDetail';

const landscape = { width: 6000, height: 4000 };
const portrait = { width: 4000, height: 6000 };
const center = { x: .5, y: .5 };

it('maps clicks inside a turned portrait without rotating twice or including the side bars', () => {
  const box = { width: 1000, height: 600 };
  const image = { width: 1000, height: 1500 };
  expect(previewPoint(image, box, { x: 299, y: 200 })).toBeNull();
  expect(previewPoint(image, box, { x: 700, y: 200 })).toBeNull();
  const point = previewPoint(image, box, { x: 400, y: 450 })!;
  expect(point).toEqual({ x: .25, y: .75 });
  expect(reviewRegion(portrait, { width: 1250, height: 750 }, point))
    .toEqual({ x: 375, y: 4125, width: 1250, height: 750 });
});

it('keeps edge crops on the source grid, limits readback and never enlarges small originals', () => {
  const big = { width: 3840, height: 2160 };
  expect(reviewRegion(landscape, big, { x: 0, y: 0 })).toEqual({ x: 0, y: 0, width: 2048, height: 2048 });
  expect(reviewRegion(landscape, big, { x: .999, y: .999 })).toEqual({ x: 3952, y: 1952, width: 2048, height: 2048 });
  const small = { width: 641, height: 421 };
  expect(reviewRegion(small, big, center)).toEqual({ x: 0, y: 0, ...small });
  expect(previewPoint(landscape, { width: 0, height: 0 }, { x: 0, y: 0 })).toBeNull();
});

it('requires the advertised native display and cancellation path for a single source', () => {
  const hello = { capabilities: { raw_navigation_v2: true }, view_options: ['no_film', 'viewport_roi'],
    methods: ['open', 'render_view', 'close', 'cancel'], process_versions: [1] } as HelloResult;
  expect(supportsReviewDetail(hello, 'image.ARW')).toBe(true);
  expect(supportsReviewDetail(hello, 'image.SPEKTRAPAIR')).toBeFalsy();
  for (const unsupported of [null, { ...hello, view_options: ['no_film'] }, { ...hello, view_options: ['viewport_roi'] },
    { ...hello, capabilities: {} }, { ...hello, process_versions: [2] }, { ...hello, methods: ['open', 'render_view'] }])
    expect(supportsReviewDetail(unsupported, 'image.jpeg')).toBeFalsy();
});

function fixture() {
  const controller = new AbortController();
  const request = { path: 'a.jpg', display: 'srgb' as const, viewport: { width: 100, height: 80 },
    point: center, preview: { width: 1600, height: 1067 }, signal: controller.signal, sameHost: () => true };
  const opened = { session: 'private', ...landscape, full_resolution: true, process_version: 1 };
  const tile = { tier: 'full', format: 'rgba8', colorSpace: 'sRGB', ...request.viewport,
    nativeSize: landscape, data: new Uint8Array(100 * 80 * 4) };
  const host = { open: vi.fn().mockResolvedValue(opened), renderView: vi.fn().mockResolvedValue(tile),
    cancel: vi.fn().mockResolvedValue(true), close: vi.fn().mockResolvedValue(undefined) };
  return { host, request, controller, opened, tile };
}

it.each([{ full_resolution: false }, { full_resolution: undefined }, { process_version: 2 },
  { width: 0 }, { width: 6000.5 }, portrait, { width: 6000, height: 3375 }])(
  'will not label an unverified decode or different framing as 100% (%j)', async (patch) => {
    const { host, request, opened } = fixture();
    host.open.mockResolvedValue({ ...opened, ...patch });
    await expect(readReviewDetail(host, request)).rejects.toThrow();
    expect(host.renderView).not.toHaveBeenCalled();
    expect(host.close).toHaveBeenCalledExactlyOnceWith('private');
  },
);

it.each([{ tier: 'preview' }, { nativeSize: portrait }, { nativeSize: undefined }, { width: 90 },
  { format: 'rgba16' }, { data: new Uint8Array(12) }])('rejects a mismatched tile (%j)', async (patch) => {
  const { host, request, tile } = fixture();
  host.renderView.mockResolvedValue({ ...tile, ...patch });
  await expect(readReviewDetail(host, request)).rejects.toThrow(/tile/);
  expect(host.close).toHaveBeenCalledExactlyOnceWith('private');
});

it('serializes panels through close, skips cancelled queued opens and recovers from a failed view', async () => {
  const first = fixture(), second = fixture(), third = fixture();
  let closing!: () => void;
  const started = new Promise<void>((resolve) => { closing = resolve; });
  let finish!: () => void;
  first.host.close.mockImplementation(() => new Promise<void>((resolve) => { finish = resolve; closing(); }));
  first.host.renderView.mockRejectedValue(new Error('region rejected'));
  const rejected = readReviewDetail(first.host, first.request);
  const skipped = readReviewDetail(second.host, second.request);
  const accepted = readReviewDetail(third.host, third.request);
  await started;
  second.controller.abort();
  expect(second.host.open).not.toHaveBeenCalled();
  expect(third.host.open).not.toHaveBeenCalled();
  finish();
  await expect(rejected).rejects.toThrow('region rejected');
  await expect(skipped).resolves.toBeNull();
  await expect(accepted).resolves.toMatchObject({ region: { x: 2950, y: 1960, width: 100, height: 80 } });
  expect(second.host.open).not.toHaveBeenCalled();
  expect(third.host.open).toHaveBeenCalledWith('a.jpg', {}, undefined, 1, expect.any(String));
  expect(third.host.close).toHaveBeenCalledOnce();
});
