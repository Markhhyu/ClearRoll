import { describe, expect, it, vi } from 'vitest';
import { Host } from './client';
import type { Transport } from './transport';
import { ADJUSTMENTS_DEFAULT, wireAdjustments } from '@shared/adjustments';
import { createLocalAdjustment } from '@shared/localAdjust';
import { GEOMETRY_DEFAULT } from '@shared/geometry';

const options = () => ({ adjustments: structuredClone(ADJUSTMENTS_DEFAULT), geometry: structuredClone(GEOMETRY_DEFAULT),
  display: 'display-p3' as const, generation: 12 });
const response = (generation: number) => ({ result: { generation, tier: 'live', print_cached: true,
  image: { width: 1, height: 1, format: 'rgba8', color_space: 'Display P3', row_bytes: 4 } },
  payload: new Uint8Array([180, 120, 80, 255]) });
const state = async () => ({ phase: 'ready', hello: { view_formats: ['rgba8'] } });

describe('Host.renderView', () => {
  it('scopes material roots to the private open and leaves editor navigation alone', async () => {
    const request = vi.fn().mockResolvedValue({ result: { session: 'test' } });
    const host = new Host({ request, state } as unknown as Transport);
    for (const profileRoots of [['film-root'], []]) {
      await host.open('test', {}, null, 1, 'trial', { profileRoots });
      const open = request.mock.calls.at(-1)![1];
      expect(open).toMatchObject({ profile_roots: profileRoots, progress_id: 'trial' });
      expect(open).not.toHaveProperty('retain_for_reverse');
    }
    await host.open('editor', {}, null, 1, 'switch');
    expect(request.mock.calls.at(-1)![1]).toMatchObject({ retain_for_reverse: true, progress_id: 'switch' });
    expect(request.mock.calls.at(-1)![1]).not.toHaveProperty('profile_roots');
  });

  it('forwards explicit trial roots, including empty ones, without changing subsequent editor requests', async () => {
    const request = vi.fn().mockResolvedValue(response(12));
    const host = new Host({ request, state } as unknown as Transport);
    for (const roots of [['paper-root'], []]) {
      await host.renderView('trial', 'live', { ...options(), profile_roots: roots });
      expect(request.mock.calls.at(-1)![1]).toMatchObject({ session: 'trial', profile_roots: roots });
    }
    await host.renderView('editor', 'live', options());
    expect(request.mock.calls.at(-1)![1]).not.toHaveProperty('profile_roots');
  });

  it('negotiates output gamut without the RGBA8 proof path', async () => {
    const opts = { ...options(), display: 'srgb' as const, format: 'rgba16' as const, output_gamut: true };
    const request = vi.fn().mockResolvedValue({ result: { generation: 12, tier: 'full',
      image: { width: 1, height: 1, format: 'rgba16', color_space: 'sRGB', row_bytes: 8 } },
      payload: new Uint8Array(8) });
    const legacy = new Host({ request, state } as unknown as Transport);
    await expect(legacy.renderView('s1', 'full', opts)).rejects.toThrow('gamut compression');
    expect(request).not.toHaveBeenCalled();
    const hello = { view_formats: ['rgba16'], view_options: ['output_gamut'] };
    const host = new Host({ request, state: async () => ({ phase: 'ready', hello }) } as unknown as Transport);
    const view = await host.renderView('s1', 'full', opts);
    expect(request.mock.calls[0]![1]).toMatchObject({ output_gamut: true, display: 'srgb', format: 'rgba16' });
    expect(request.mock.calls[0]![1]).not.toHaveProperty('export_intent');
    expect(view.format).toBe('rgba16');
  });

  it('requires an advertised no_film option before sending a bypass request', async () => {
    const request = vi.fn().mockResolvedValue(response(12));
    const legacy = new Host({ request, state } as unknown as Transport);
    await expect(legacy.renderView('s1', 'live', { ...options(), no_film: true })).rejects.toThrow('no_film');
    expect(request).not.toHaveBeenCalled();
    const host = new Host({ request, state: async () => ({ phase: 'ready', hello: { view_options: ['no_film'] } }) } as unknown as Transport);
    await host.renderView('s1', 'live', { ...options(), no_film: true });
    expect(request).toHaveBeenLastCalledWith('render_view', expect.objectContaining({ no_film: true }), expect.anything());
  });
  it('sends display, generation, grade and geometry and preserves display metadata', async () => {
    const request = vi.fn().mockResolvedValue(response(12));
    const host = new Host({ request, state } as unknown as Transport);
    const opts = options();
    const view = await host.renderView('s1', 'live', opts);
    expect(request).toHaveBeenCalledWith('render_view',
      { session: 's1', tier: 'live', ...opts, adjustments: wireAdjustments(opts.adjustments), format: 'rgba8' },
      expect.anything());
    expect(view).toMatchObject({ colorSpace: 'Display P3', tier: 'live', reprinted: true, processedGeometry: opts.geometry });
    expect(Array.from(view.data)).toEqual([180, 120, 80, 255]);
  });

  it('sends masked local grades under the key the host parses', async () => {
    const request = vi.fn().mockResolvedValue(response(12));
    const host = new Host({ request, state } as unknown as Transport);
    const opts = options();
    opts.adjustments.local = [
      { ...createLocalAdjustment('radial'), exposure: 1.25, feather: 0.4, radius: 0.12, radiusY: 0.3 },
      { ...createLocalAdjustment('linear'), exposure: -0.5, invert: true },
    ];
    await host.renderView('s1', 'live', opts);
    const sent = request.mock.calls[0]![1] as { adjustments: Record<string, unknown> };
    expect(sent.adjustments.localAdjustments).toEqual(opts.adjustments.local);
    // The host ignores keys it does not know, so sending `local` alone is a
    // silent no-op rather than an error (v1.8.0 shipped exactly that).
    expect(sent.adjustments).not.toHaveProperty('local');
  });

  it('rejects a response belonging to another requested generation', async () => {
    const host = new Host({ request: async () => response(11), state } as unknown as Transport);
    await expect(host.renderView('s1', 'live', options())).rejects.toThrow('generation mismatch');
  });

  it('keeps the geometry snapshot from request time even if the caller later edits it', async () => {
    let resolve!: (r: ReturnType<typeof response>) => void;
    const host = new Host({ request: () => new Promise((r) => { resolve = r; }), state } as unknown as Transport);
    const opts = options();
    const pending = host.renderView('s1', 'live', opts);
    opts.geometry.crop.width = 0.5;
    await Promise.resolve();
    resolve(response(12));
    expect((await pending).processedGeometry?.crop.width).toBe(1);
  });

  it('negotiates 16-bit display only when the host advertises it', async () => {
    const r = response(12);
    const request = vi.fn().mockResolvedValue({ result: { ...r.result,
      image: { ...r.result.image, format: 'rgba16', row_bytes: 8 } }, payload: new Uint8Array(8) });
    const host = new Host({ request, state: async () => ({ phase: 'ready', hello: { view_formats: ['rgba8', 'rgba16'] } }) } as unknown as Transport);
    expect((await host.renderView('s1', 'live', options())).format).toBe('rgba16');
    expect(request.mock.calls[0]![1].format).toBe('rgba16');
  });

  it('honours an explicit rgba8 format request even when the host supports rgba16', async () => {
    const request = vi.fn().mockResolvedValue(response(12));
    const host = new Host({ request, state: async () => ({ phase: 'ready', hello: { view_formats: ['rgba8', 'rgba16'] } }) } as unknown as Transport);
    expect((await host.renderView('s1', 'live', { ...options(), format: 'rgba8' })).format).toBe('rgba8');
    expect(request.mock.calls[0]![1].format).toBe('rgba8');
  });
});
