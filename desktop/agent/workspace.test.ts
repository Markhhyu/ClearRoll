import { beforeEach, describe, expect, it, vi } from 'vitest';
import { existsSync } from 'node:fs';
import { basename, dirname } from 'node:path';
import { rmdir, writeFile } from 'node:fs/promises';
import { mcpContent } from './content';
import { Workspace } from './workspace';
import { mcp } from './tools';
import retouchFixture from './fixtures/retouch-wire.json';
import { decodeRetouchOps, wireRetouchOps } from '../src/shared/retouch';
import { newSidecar, encodeSidecar } from '../src/shared/sidecar';
import { GEOMETRY_DEFAULT } from '../src/shared/geometry';
import { StockCatalog } from '../src/shared/stocks';
import { DEFAULT_RECIPES } from '../src/export/recipes';
import { newPair } from '../src/shared/pair';
import { parametricLumaPoints } from '../src/shared/adjustments';
import { createDodgeBurnLayer, createLocalAdjustment } from '../src/shared/localAdjust';
import type * as PlatformModule from '../src/platform';
import type * as FsModule from 'node:fs/promises';

const fake = vi.hoisted(() => ({ call: vi.fn(), result: vi.fn(), request: vi.fn(), ensureDir: vi.fn(), pathExists: vi.fn() }));
vi.mock('./io', () => ({
  FileService: class { call = fake.call; stop = vi.fn(); }, NativeHost: class { result = fake.result; request = fake.request; dead = false; stop = vi.fn(); },
  absolute: (p: string) => p, here: 'D:/agent',
}));
vi.mock('node:fs/promises', async (original) => ({
  ...await original<typeof FsModule>(), stat: vi.fn(async () => ({ size: 10, mtimeMs: 1, isFile: () => true })),
}));
vi.mock('../src/ports/exportHost', () => ({ exportHostPort: () => ({ endpoint: () => ({ request: fake.request }) }) }));
vi.mock('../src/platform', async (original) => ({
  ...await original<typeof PlatformModule>(), platform: () => ({ ensureDir: fake.ensureDir, pathExists: fake.pathExists, log: vi.fn() }),
}));
const catalog = new StockCatalog([
  { id: 'film', name: 'Film', stage: 'filming', use: 'still', hasPreviewLUT: false },
  { id: 'paper', name: 'Paper', stage: 'printing', use: 'still', hasPreviewLUT: false },
]);
let saved = structuredClone(newSidecar()), supportsNoFilm = true, includeWriteImage = true;
const path = 'D:/photos/a.NEF';
function workspace() { const w = new Workspace(); w.catalog = catalog; return w; }
beforeEach(() => {
  vi.resetAllMocks(); supportsNoFilm = true; includeWriteImage = true;
  saved = structuredClone(newSidecar()); saved.noFilm = true;
  saved.params.filmStock = 'film'; saved.params.printStock = 'paper';
  saved.params.filmEdge.active = true; saved.params.dateBack.active = true;
  saved.geometry.crop = { x: .1, y: .1, width: .7, height: .6 }; saved.geometry.quarterTurns = 1;
  saved.adjustments.exposure = .75;
  fake.call.mockImplementation(async (method: string) => {
    if (method === 'rendering') return { recalculateEffectsAfterCrop: false, diBlueCompensation: false };
    if (method === 'profile_stocks') return [];
    if (method === 'sidecar_load') return encodeSidecar(saved);
    if (method === 'recipes') return DEFAULT_RECIPES;
    if (method === 'binding_snapshot') return { version: 1, source: { path }, base: {}, context: {} };
    if (method === 'compare_binding') return { token: 'test-preview-token', binding: { version: 1 } };
    if (method === 'verify_binding') return { ok: true };
    if (method === 'export_target_check') return { conflict: false };
    if (method === 'sidecar_save') return {
      path: 'D:/data/Sidecars/test.json',
      state: 'saved',
      sidecar: { state: 'saved', path: 'D:/data/Sidecars/test.json', readBack: true },
      journal: { state: 'written', path: 'D:/data/Agents/changed.json' },
    };
    if (method === 'track_export') return { state: 'not_applicable', readBack: { state: 'not_applicable' } };
    return undefined;
  });
  fake.result.mockImplementation(async (method: string) => {
    if (method === 'hello') return { capabilities: { backend: {} }, view_options: supportsNoFilm ? ['no_film'] : [], methods: ['render_view', 'export_frame', 'export_cineon', ...(includeWriteImage ? ['write_image'] : [])] };
    if (method === 'probe') return { width: 6000, height: 4000, metadata: {} };
    if (method === 'open') return { session: 'agent', width: 6000, height: 4000 };
    return {};
  });
  fake.request.mockImplementation(async (method: string, params: Record<string, unknown>) => ({
    result: {
      path: method === 'export_frame' || method === 'export_cineon' ? params.path : 'D:/out/export.tif',
      width: 3000,
      height: 2000,
      bytes: 10,
    },
    payload: new Uint8Array(),
  }));
  fake.pathExists.mockResolvedValue(false);
});

describe('agent saved display mode', () => {
  it.each(['export', 'restore', 'end'])('removes the temporary preview on %s failure', async (failure) => {
    const result = fake.result.getMockImplementation()!;
    const fileCall = fake.call.getMockImplementation()!;
    let folder: string | undefined;
    fake.result.mockImplementation(async (method, request) => {
      if (method === 'export_frame') {
        folder = dirname(request.path);
        expect(existsSync(folder)).toBe(true);
        if (failure === 'export') throw new Error('export failed');
      }
      if (failure === 'restore' && method === 'open' && folder) throw new Error('restore failed');
      return result(method, request);
    });
    fake.call.mockImplementation(async (method, request) => {
      if (failure === 'end' && method === 'end') throw new Error('end failed');
      return fileCall(method, request);
    });
    fake.request.mockResolvedValue({
      result: { image: { width: 1, height: 1, format: 'rgba8', row_bytes: 4 }, tier: 'preview' },
      payload: Buffer.from([10, 20, 30, 255]),
    });
    try {
      if (failure === 'restore') includeWriteImage = false;
      const task = failure === 'restore'
        ? workspace().call('compare_preview', { path, patch: { decode: { temperature: 4700 } } })
        : workspace().call('preview_image', { path });
      await expect(task).rejects.toThrow(failure + ' failed');
      expect(folder).toBeDefined();
      expect(existsSync(folder!)).toBe(false);
    } finally {
      if (folder && basename(folder).startsWith('clearroll-agent-') && existsSync(folder)) await rmdir(folder);
    }
  });

  it.each(['restore', 'end', 'second image', 'invalid request'] as const)(
    'blocks the same implicit edit after comparison fails at %s', async (failure) => {
      const w = workspace();
      const args = { path, patch: { decode: { temperature: 4700 } }, preview: false };
      includeWriteImage = false;
      fake.request.mockResolvedValue({
        result: { image: { width: 1, height: 1, format: 'rgba8', row_bytes: 4 }, tier: 'preview' },
        payload: Buffer.from([10, 20, 30, 255]),
      });
      await w.call('compare_preview', args);
      const result = fake.result.getMockImplementation()!;
      const fileCall = fake.call.getMockImplementation()!;
      let exported = false;
      fake.result.mockImplementation(async (method, request) => {
        if (method === 'export_frame') exported = true;
        if (failure === 'restore' && exported && method === 'open') throw new Error('restore failed');
        return result(method, request);
      });
      fake.call.mockImplementation(async (method, request) => {
        if (failure === 'end' && method === 'end') throw new Error('end failed');
        return fileCall(method, request);
      });
      const reply = await mcp({
        jsonrpc: '2.0', id: 1, method: 'tools/call',
        params: { name: 'compare_preview', arguments: { ...args, preview: failure === 'invalid request' ? 'yes' : true } },
      }, (name, input) => w.call(name, input), async (r) => {
        // Only the candidate exists. The second read must fail and clean both paths.
        await writeFile(r.preview!, 'candidate');
        return mcpContent(r);
      }, (photo) => w.blockComparison(photo));
      const expected = {
        'invalid request': 'Invalid preview', 'second image': 'baseline.jpg',
        restore: 'restore failed', end: 'end failed',
      };
      expect(reply).toMatchObject({ result: { isError: true, content: [
        { text: expect.stringContaining(expected[failure]) },
      ] } });
      fake.result.mockImplementation(result);
      fake.call.mockImplementation(fileCall);
      await expect(w.call('edit_image', args)).rejects.toThrow(/Compare preview did not complete/);
      expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);
    },
  );

  it('uses host mask keys for development, preview, analysis and comparison', async () => {
    saved.noFilm = false;
    const local = [{ ...createLocalAdjustment('radial'), exposure: 1 }];
    const dodgeBurn = [{ ...createDodgeBurnLayer('linear'), ev: 0.5 }];
    Object.assign(saved.adjustments, { local, dodgeBurn });
    fake.request.mockResolvedValue({
      result: { image: { width: 1, height: 1, format: 'rgba8', row_bytes: 4 }, tier: 'preview' },
      payload: Buffer.from([10, 20, 30, 255]),
    });
    const w = workspace();
    await w.call('preview_image', { path, output: 'D:/out/preview.jpg' });
    await w.call('analyze_image', { path });
    await w.call('compare_preview', { path, patch: { adjustments: { exposure: 0.1 } }, preview: false });
    const requests = [...fake.result.mock.calls, ...fake.request.mock.calls]
      .filter(([method]) => method === 'render_view' || method === 'export_frame');
    expect(requests).toHaveLength(5);
    for (const [, params] of requests) {
      expect(params.adjustments).toMatchObject({ localAdjustments: local, opticalDodgeBurn: dodgeBurn });
      expect(params.adjustments).not.toHaveProperty('local');
      expect(params.adjustments).not.toHaveProperty('dodgeBurn');
    }
  });

  it('matches the native agent retouch fixture', () => {
    expect(wireRetouchOps(decodeRetouchOps(retouchFixture.saved))).toEqual(retouchFixture.wire);
  });

  it('syncs the sampled brush before rendering, then clears it on the same session', async () => {
    const w = workspace();
    saved.retouch = [{
      id: 'sample', mode: 'clone', source: [0.2, 0.3], seed: 7, enabled: true, feather: 0.1,
      strokes: [{ points: [[0.6, 0.5]], radius: 0.05 }],
    }];
    const ops = saved.retouch;
    await w.call('preview_image', { path, output: 'D:/out/with.jpg' });
    delete saved.retouch;
    await w.call('preview_image', { path, output: 'D:/out/without.jpg' });
    expect(fake.result.mock.calls.filter(([name]) => ['open', 'retouch_sync', 'render_view', 'export_frame'].includes(name))
      .map(([name, params]) => name === 'retouch_sync' ? params : name)).toEqual([
      'open', { session: 'agent', ops }, 'render_view', 'export_frame',
      { session: 'agent', ops: [] }, 'render_view', 'export_frame',
    ]);
  });

  it.each([undefined, 'custom', 'white', ''])('keeps unrelated pack pins when editing exposure and border %s', async (border) => {
    const pin = { id: 'org.example.styles', version: '1.2.0' };
    saved.border = 'custom';
    saved.packs = { preset: pin, border: pin, watermark: pin, lut: pin };
    const patch = { adjustments: { exposure: 1 }, ...(border === undefined ? {} : { border }) };
    await workspace().call('edit_image', { path, patch, preview: false });
    const next = fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value;
    expect(next.packs).toStrictEqual(border === undefined || border === 'custom'
      ? saved.packs : { preset: pin, watermark: pin, lut: pin });
    expect(next.adjustments.lookLut).toBeUndefined();
  });

  it('discovers active pack stocks and saves the selected profile version', async () => {
    const pin = { id: 'org.example.stock', version: '2.0.0' };
    const packed = { id: 'pack_film', name: 'Pack film', stage: 'filming', pack: pin };
    const previous = fake.call.getMockImplementation()!;
    fake.call.mockImplementation((method, params) => {
      if (method === 'profile_stocks') return Promise.resolve([packed]);
      if (method === 'profile_roots') return Promise.resolve(['D:/packs/org.example.stock/2.0.0/files']);
      return previous(method, params);
    });
    const w = workspace();
    const listed = await w.call('list_stocks', {});
    expect(listed.body).toMatchObject({ films: expect.arrayContaining([expect.objectContaining(packed)]) });
    await w.call('edit_image', { path, patch: { params: { filmStock: packed.id } }, preview: false });
    expect(fake.call).toHaveBeenCalledWith('profile_roots', { refs: [pin] });
    expect(fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value.packs).toEqual({ film: pin });
  });

  it('uses the exact saved profile version for develop, preview and export', async () => {
    const pin = { id: 'org.example.stock', version: '1.0.0' };
    const roots = ['D:/packs/org.example.stock/1.0.0/files'];
    saved.packs = { film: pin };
    saved.params.filmStock = 'pack_film';
    saved.noFilm = false;
    const previous = fake.call.getMockImplementation()!;
    fake.call.mockImplementation((method, params) => method === 'profile_roots' ? Promise.resolve(roots) : previous(method, params));

    await workspace().call('preview_image', { path, output: 'D:/out/preview.jpg' });
    expect(fake.call.mock.calls.filter(([method]) => method === 'profile_roots')).toHaveLength(1);
    await workspace().call('export_image', { path });

    expect(fake.call).toHaveBeenCalledWith('profile_roots', { refs: [pin] });
    for (const method of ['open', 'render_view', 'export_frame']) {
      expect(fake.result.mock.calls.find(([name]) => name === method)?.[1]).toMatchObject({
        profile_roots: roots, params: { film_stock: 'pack_film' },
      });
    }
    expect(fake.request).toHaveBeenCalledWith('export_frame', expect.objectContaining({ profile_roots: roots }), expect.anything());
  });

  it('refuses a missing saved profile before opening or writing the frame', async () => {
    saved.packs = { film: { id: 'org.example.stock', version: '1.0.0' } };
    saved.params.filmStock = 'pack_film';
    const previous = fake.call.getMockImplementation()!;
    fake.call.mockImplementation((method, params) => method === 'profile_roots' ? Promise.resolve([]) : previous(method, params));

    await expect(workspace().call('preview_image', { path, output: 'D:/out/preview.jpg' })).rejects.toThrow(/Pinned content pack unavailable/);
    expect(fake.result.mock.calls.some(([method]) => method === 'open' || method === 'render_view' || method === 'export_frame')).toBe(false);
    expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);
  });

  it('refuses mixed pins that could shadow either profile in the host root list', async () => {
    saved.packs = { film: { id: 'org.example.stock', version: '1.0.0' }, print: { id: 'org.example.stock', version: '2.0.0' } };
    await expect(workspace().call('preview_image', { path, output: 'D:/out/preview.jpg' })).rejects.toThrow(/different versions of the same profile pack/);
    expect(fake.result.mock.calls.some(([method]) => method === 'open' || method === 'export_frame')).toBe(false);
  });

  it('retains a profile pin during exposure edits and clears it when a built-in replaces the stock', async () => {
    const pin = { id: 'org.example.stock', version: '1.0.0' };
    saved.packs = { film: pin };
    saved.params.filmStock = 'pack_film';
    const previous = fake.call.getMockImplementation()!;
    fake.call.mockImplementation((method, params) => method === 'profile_roots'
      ? Promise.resolve(['D:/packs/org.example.stock/1.0.0/files']) : previous(method, params));

    const w = workspace();
    await w.call('edit_image', { path, patch: { adjustments: { exposure: 1 } }, preview: false });
    expect(fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value.packs).toEqual({ film: pin });

    fake.call.mockClear();
    await w.call('edit_image', { path, patch: { params: { filmStock: 'film' } }, preview: false });
    expect(fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value).not.toHaveProperty('packs');
    expect(fake.result.mock.calls.filter(([method]) => method === 'render_view').at(-1)?.[1]).toMatchObject({ profile_roots: [] });
    expect(fake.result).toHaveBeenCalledWith('close', { session: 'agent' });
  });

  it('reads capability and carries saved bypass, post grade and photo geometry through develop and preview', async () => {
    const w = workspace(); await w.start(); expect(w.gate.noFilm).toBe(true);
    await w.call('preview_image', { path, output: 'D:/out/preview.jpg' });
    expect(w.gate.noFilm).toBe(true);
    for (const method of ['render_view', 'export_frame']) {
      expect(fake.result.mock.calls.find(([name]) => name === method)?.[1]).toMatchObject({ no_film: true,
        geometry: saved.geometry, source_geometry: GEOMETRY_DEFAULT, adjustments: { exposure: .75 } });
    }
  });

  it('exports saved bypass through the same frozen exporter contract', async () => {
    await workspace().call('export_image', { path });
    expect(fake.request.mock.calls[0]?.[0]).toBe('export_frame');
    expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ no_film: true,
      geometry: saved.geometry, source_geometry: GEOMETRY_DEFAULT, adjustments: { exposure: .75 } });
  });

  it('refuses ordinary preview and export on an old host before any render or output write', async () => {
    supportsNoFilm = false;
    await expect(workspace().call('preview_image', { path, output: 'D:/out/preview.jpg' })).rejects.toThrow(/without film simulation/);
    await expect(workspace().call('export_image', { path })).rejects.toThrow(/without film simulation/);
    expect(fake.result.mock.calls.some(([method]) => method === 'render_view' || method === 'export_frame')).toBe(false);
    expect(fake.ensureDir).not.toHaveBeenCalled(); expect(fake.request).not.toHaveBeenCalled();
  });

  it('refuses DI while bypass is saved', async () => {
    supportsNoFilm = false;
    await expect(workspace().call('export_image', { path, recipe: 'HDR — Cineon DI (wide latitude)' })).rejects.toThrow('Digital Intermediate');
    expect(fake.request).not.toHaveBeenCalled();
  });

  it('rejects saved bypass for a pair before trying to open it', async () => {
    const w = workspace(); await w.load(path); w.pair = newPair('D:/photos');
    await expect(w.develop()).rejects.toThrow(/half-frame/);
    expect(fake.result.mock.calls.some(([method]) => method === 'open_pair' || method === 'render_view')).toBe(false);
  });

  it('preserves saved bypass for ordinary patches and restores film when a stock is selected', async () => {
    const w = workspace(); await w.call('edit_image', { path, patch: { adjustments: { exposure: 1 } }, preview: false });
    expect(w.sidecar.noFilm).toBe(true);
    expect(fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value.noFilm).toBe(true);
    fake.call.mockClear(); supportsNoFilm = false; w.engine = null;
    await w.call('edit_image', { path, patch: { params: { filmStock: 'film' } }, preview: false });
    expect(w.sidecar.noFilm).toBe(false);
    expect(fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value).not.toHaveProperty('noFilm');
    expect(fake.result.mock.calls.filter(([method]) => method === 'render_view').at(-1)?.[1]).not.toHaveProperty('no_film');
  });

  it('renders and saves one HSL channel while keeping the other bands and unrelated edits', async () => {
    saved.adjustments.hsl.hue[1] = -20;
    saved.adjustments.hsl.lum[7] = 45;
    const sat = [0, 0, 0, 28.5, -10, 0, 0, 0];
    await workspace().call('edit_image', { path, patch: { adjustments: { hsl: { sat } } }, preview: false });
    const expected = { hsl: { ...saved.adjustments.hsl, sat }, exposure: 0.75 };
    expect(fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value.adjustments).toMatchObject(expected);
    expect(fake.result.mock.calls.find(([method]) => method === 'render_view')?.[1].adjustments).toMatchObject(expected);
  });

  it('refuses a whole edit before saving when one HSL band is invalid', async () => {
    const patch = { adjustments: { exposure: 1, hsl: { sat: [0, 0, 0, 101, 0, 0, 0, 0] } } };
    await expect(workspace().call('edit_image', { path, patch, preview: false })).rejects.toThrow('adjustments.hsl.sat[3]');
    expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);
  });

  it('derives curves.luma.points when an agent patch only moves a parametric slider', async () => {
    const w = workspace();
    const record = { highlights: 60, lights: 0, darks: 0, shadows: 0 };
    await w.call('edit_image', { path, patch: { adjustments: { curves: { parametric: record } } }, preview: false });
    const value = fake.call.mock.calls.find(([method]) => method === 'sidecar_save')?.[1].value;
    expect(value.adjustments.curves.parametric).toEqual(record);
    expect(value.adjustments.curves.luma.points).toEqual(parametricLumaPoints(record));
    // The host render uses the derived points; `parametric` alone is never a
    // pixel input (the host ignores it).
    expect(fake.result.mock.calls.find(([method]) => method === 'render_view')?.[1].adjustments.curves.luma.points)
      .toEqual(parametricLumaPoints(record));
  });

  it.each([false, true])('restores RAW decode after the candidate preview (render failure %s)', async (fail) => {
    const pixels = {
      result: { image: { width: 1, height: 1, format: 'rgba8', row_bytes: 4 }, tier: 'preview' },
      payload: Buffer.from([10, 20, 30, 255]),
    };
    fake.request.mockResolvedValueOnce(pixels);
    if (fail) fake.request.mockRejectedValueOnce(new Error('candidate failed'));
    else fake.request.mockResolvedValueOnce(pixels);
    const result = workspace().call('compare_preview', {
      path, patch: { decode: { temperature: 4700 } }, output: 'D:/out/candidate.jpg', baseline_output: 'D:/out/baseline.jpg',
    });
    if (fail) await expect(result).rejects.toThrow('candidate failed');
    else await result;
    const calls = fake.result.mock.calls.filter(([method]) => ['open', 'close', 'redecode', 'export_frame'].includes(method));
    expect(calls.map(([method]) => method)).toEqual(['open', 'close', 'open', 'close', 'open']);
    const decodes = calls.filter(([method]) => method === 'open').map(([, request]) => request.decode);
    expect(decodes[1]).not.toEqual(decodes[0]);
    expect(decodes.at(-1)).toEqual(decodes[0]);
    expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);
  });

  it('runs read-only analyze_image and non-destructive compare_preview without saving sidecars', async () => {
    const baselinePx = Buffer.from([100, 100, 100, 255, 100, 100, 100, 255]);
    const candidatePx = Buffer.from([200, 200, 200, 255, 200, 200, 200, 255]);
    let renderCalls = 0;
    fake.request.mockImplementation(async (method: string) => {
      if (method === 'render_view') {
        renderCalls += 1;
        const payload = renderCalls === 2 ? candidatePx : baselinePx;
        return {
          result: { image: { width: 2, height: 1, format: 'rgba8', color_space: 'sRGB', row_bytes: 8 }, tier: 'preview', generation: 1, print_cached: false, timings_ms: { print: 5, post: 1, readback: 1, total: 7 } },
          payload,
        };
      }
      return { result: { path: 'D:/out/export.tif', width: 3000, height: 2000, bytes: 10 }, payload: Buffer.alloc(0) };
    });

    const analyzed = await workspace().call('analyze_image', { path, long_edge: 256 });
    expect((analyzed.body as { analytics: { meanLuma: number } }).analytics.meanLuma).toBeCloseTo(100 / 255, 3);

    renderCalls = 0;
    fake.call.mockClear();
    const compared = await workspace().call('compare_preview', {
      path,
      patch: { params: { enlargerLensBlur: 2.0 }, adjustments: { exposure: 0.5 } },
      long_edge: 256,
      preview: false,
    });
    const body = compared.body as { diff: { changedPixelFraction: number; meanLumaDelta: number }; candidateLeaves: string[] };
    expect(body.candidateLeaves).toEqual(['params.enlargerLensBlur', 'adjustments.exposure']);
    expect(body.diff.changedPixelFraction).toBe(1);
    expect(body.diff.meanLumaDelta).toBeGreaterThan(0.3);
    expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);
  });

  it('freezes the compare snapshot and blocks implicit edits after compare failure or consumption', async () => {
    const base = fake.call.getMockImplementation()!;
    const w = workspace();
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'verify_binding') return { ok: false, error: 'Compare preview state changed during comparison.' };
      return base(method, params);
    });
    await expect(w.call('compare_preview', {
      path, patch: { adjustments: { exposure: 0.3 } }, preview: false,
    })).rejects.toThrow(/changed during comparison/);
    fake.call.mockClear();
    await expect(w.call('edit_image', {
      path, patch: { adjustments: { exposure: 0.3 } }, preview: false,
    })).rejects.toThrow(/Compare preview did not complete/);
    expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);

    const w2 = workspace();
    let compareParams: Record<string, unknown> | undefined;
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'compare_binding') compareParams = params;
      return base(method, params);
    });
    await w2.call('compare_preview', {
      path, patch: { adjustments: { exposure: 0.3 } }, preview: false,
    });
    expect(compareParams?.snapshot).toBeDefined();
    const first = await w2.call('edit_image', {
      path, patch: { adjustments: { exposure: 0.3 } }, preview: false,
    });
    expect((first.body as { write: { state: string } }).write.state).toBe('saved');
    fake.call.mockClear();
    await expect(w2.call('edit_image', {
      path, patch: { adjustments: { exposure: 0.31 } }, preview: false,
    })).rejects.toThrow(/already applied/);
    expect(fake.call.mock.calls.some(([method]) => method === 'sidecar_save')).toBe(false);
  });

  it('checks every export target against protected sources before contacting the host', async () => {
    const base = fake.call.getMockImplementation()!;
    const w = workspace();
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'export_target_check') return { conflict: true };
      return base(method, params);
    });
    fake.request.mockClear();
    await expect(w.call('export_image', { path, folder: 'D:/out' })).rejects.toThrow(/source photograph cannot be overwritten/);
    expect(fake.request.mock.calls.some(([method]) => method === 'export_frame' || method === 'export_cineon')).toBe(false);
    expect(fake.call.mock.calls.some(([method]) => method === 'track_export')).toBe(false);
  });

  it.each(['wrong path', 'missing bytes'])('does not register or retry an unconfirmed export (%s) even when the requested file exists', async (reason) => {
    fake.pathExists.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    fake.request.mockImplementationOnce(async (_method, args) => ({
      result: reason === 'wrong path'
        ? { path: 'D:/other/wrong.jpg', width: 3000, height: 2000, bytes: 10 }
        : { path: args.path, width: 3000, height: 2000, content_sha256: 'a'.repeat(64) },
      payload: Buffer.alloc(0),
    }));
    await expect(workspace().call('export_image', { path, folder: 'D:/out' })).rejects.toMatchObject({
      outcome: {
        write: { state: 'unknown' },
        export: { state: 'unknown' },
        registration: { state: 'not_applicable' },
        readBack: { export: { state: 'unknown' } },
      },
    });
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.pathExists).toHaveBeenLastCalledWith(fake.request.mock.calls[0]![1].path);
    expect(fake.call.mock.calls.some(([method]) => method === 'track_export')).toBe(false);
  });

  it.each([9, 11])('does not register or retry a 10-byte file with a %i-byte receipt', async bytes => {
    fake.request.mockImplementationOnce(async (_method, args) => ({
      result: { path: args.path, width: 3000, height: 2000, bytes, content_sha256: 'a'.repeat(64) },
      payload: Buffer.alloc(0),
    }));
    await expect(workspace().call('export_image', { path, folder: 'D:/out' })).rejects.toMatchObject({
      outcome: {
        write: { state: 'unknown' },
        export: { state: 'unknown', error: expect.stringContaining('size') },
        registration: { state: 'not_applicable' },
        readBack: { export: { state: 'unknown' } },
      },
    });
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.call.mock.calls.some(([method]) => method === 'track_export')).toBe(false);
  });

  it('keeps a failed safety check separate from a lost write receipt', async () => {
    const base = fake.call.getMockImplementation()!;
    fake.call.mockImplementation(async (method, params) => {
      if (method === 'export_target_check') throw new Error('Timed out: service exited');
      return base(method, params);
    });
    await expect(workspace().call('export_image', { path, folder: 'D:/out' })).rejects.toMatchObject({
      refused: true, outcome: { write: { state: 'not_written' }, export: { state: 'not_written' } },
    });
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.pathExists).toHaveBeenCalledOnce();
  });

  it('reports unknown exports with the attempted target for empty readback or lost replies', async () => {
    const base = fake.call.getMockImplementation()!;
    const fs = await import('node:fs/promises');
    const w = workspace();
    fake.request.mockImplementationOnce(async (method: string, params: Record<string, unknown>) => ({
      result: {
        path: method === 'export_frame' || method === 'export_cineon' ? params.path : 'D:/out/export.tif',
        width: 3000,
        height: 2000,
        bytes: 123,
      },
      payload: Buffer.alloc(0),
    }));
    vi.mocked(fs.stat).mockImplementation(async (file: unknown) => (
      String(file).startsWith('D:/out/')
        ? { size: 0, isFile: () => true }
        : { size: 10, mtimeMs: 1, isFile: () => true }
    ) as never);
    let failure: (Error & { outcome?: { export?: { state?: string; path?: string }; registration?: { state?: string } } }) | undefined;
    try {
      await w.call('export_image', { path, folder: 'D:/out' });
    } catch (error) {
      failure = error as typeof failure;
    }
    expect(failure?.outcome?.export?.state).toBe('unknown');
    expect(failure?.outcome?.export?.path).toMatch(/D:[\\/]out[\\/]/);
    expect(failure?.outcome?.registration?.state).toBe('not_applicable');
    expect(fake.call.mock.calls.some(([method]) => method === 'track_export')).toBe(false);

    const w2 = workspace();
    fake.call.mockImplementation(base);
    fake.request.mockRejectedValueOnce(new Error('__transport__: ClearRoll service exited.'));
    let lost: (Error & { outcome?: { export?: { state?: string; path?: string; error?: string } } }) | undefined;
    try {
      await w2.call('export_image', { path, folder: 'D:/out' });
    } catch (error) {
      lost = error as typeof lost;
    }
    expect(lost?.outcome?.export?.state).toBe('unknown');
    expect(String(lost?.outcome?.export?.error)).not.toContain('__transport__');
    const lostPath = String(lost?.outcome?.export?.path);
    expect(lostPath).toContain('out');
    expect(lostPath).not.toContain('__transport__');
    if (process.platform === 'win32') expect(lostPath).not.toContain('/');
  });

  it('keeps a confirmed sidecar save when lease release loses its reply', async () => {
    const base = fake.call.getMockImplementation()!;
    const w = workspace();
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'end') throw Object.assign(new Error('ClearRoll service exited. Reconnect the MCP session or restart the CLI to continue.'), { code: 'unknown' });
      return base(method, params);
    });
    const result = await w.call('edit_image', { path, patch: { adjustments: { exposure: 0.2 } }, preview: false });
    expect((result.body as { write: { state: string } }).write.state).toBe('saved');
  });

  it('classifies an unconfirmed sidecar reply as unknown and keeps written export with unknown registration', async () => {
    const base = fake.call.getMockImplementation()!;
    const w = workspace();
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'sidecar_save') throw Object.assign(new Error('ClearRoll service exited. Reconnect the MCP session or restart the CLI to continue.'), { code: 'unknown' });
      return base(method, params);
    });
    let unknownWrite: (Error & { outcome?: { write?: { state?: string } } }) | undefined;
    try {
      await w.call('edit_image', { path, patch: { adjustments: { exposure: 0.2 } }, preview: false });
    } catch (error) {
      unknownWrite = error as typeof unknownWrite;
    }
    expect(unknownWrite?.outcome?.write?.state).toBe('unknown');

    const w2 = workspace();
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'track_export') throw Object.assign(new Error('ClearRoll service exited. Reconnect the MCP session or restart the CLI to continue.'), { code: 'unknown' });
      return base(method, params);
    });
    const exported = await w2.call('export_image', { path, folder: 'D:/out' });
    const body = exported.body as {
      files: string[];
      export: { state: string; path: string };
      registration: { state: string };
      readBack: { export: { state: string }; registration: { state: string } };
    };
    expect(body.export.state).toBe('written');
    expect(body.export.path).toBe(body.files[0]);
    expect(body.registration.state).toBe('unknown');
    expect(body.readBack.export).toMatchObject({ state: 'unknown', contentStatus: 'unknown' });
    expect(body.readBack.registration.state).toBe('unknown');
  });

  it('freezes Node compare base before preferences, hello, stocks and sidecar, and binds candidate before renders', async () => {
    const order: string[] = [];
    const baseCall = fake.call.getMockImplementation()!;
    fake.call.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (['binding_snapshot', 'rendering', 'profile_stocks', 'sidecar_load', 'compare_binding', 'verify_binding'].includes(method)) {
        order.push(method);
      }
      return baseCall(method, params);
    });
    const baseResult = fake.result.getMockImplementation()!;
    fake.result.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'hello' || method === 'probe') order.push(method);
      return baseResult(method, params);
    });
    const baseRequest = fake.request.getMockImplementation()!;
    fake.request.mockImplementation(async (method: string, params: Record<string, unknown>) => {
      if (method === 'render_view') order.push('render_view');
      return baseRequest(method, params);
    });
    const w = workspace();
    await w.call('compare_preview', { path, patch: { adjustments: { exposure: 0.2 } }, preview: false });
    const snapshot = order.indexOf('binding_snapshot');
    expect(snapshot).toBeGreaterThanOrEqual(0);
    for (const later of ['rendering', 'hello', 'profile_stocks', 'sidecar_load']) {
      expect(snapshot).toBeLessThan(order.indexOf(later));
    }
    const renders = order.map((value, index) => value === 'render_view' ? index : -1).filter((index) => index >= 0);
    expect(renders).toHaveLength(2);
    expect(order.indexOf('compare_binding')).toBeLessThan(renders[0]!);
    expect(order.indexOf('verify_binding')).toBeGreaterThan(renders[1]!);
  });

  it('clears a dead renderer and its session caches on the next request while preserving preview state', async () => {
    const w = workspace();
    await w.call('compare_preview', { path, patch: { adjustments: { exposure: 0.3 } }, preview: false });
    const old = w.engine!;
    old.dead = true;
    const internals = w as unknown as { sid: string; sessionKey: string; retouchKey: string };
    internals.sid = 'stale-sid';
    internals.sessionKey = 'stale-key';
    internals.retouchKey = 'stale-retouch';
    const described = await w.call('describe_image', { path });
    expect((described.body as { path: string }).path).toBe(path);
    expect(w.engine).not.toBe(old);
    expect(internals.sid).toBe('');
    expect(internals.sessionKey).toBe('');
    expect(internals.retouchKey).toBe('');
    expect(fake.result.mock.calls.filter(([method]) => method === 'hello')).toHaveLength(2);
    const edited = await w.call('edit_image', { path, patch: { adjustments: { exposure: 0.3 } }, preview: false });
    expect((edited.body as { write: { state: string } }).write.state).toBe('saved');
  });
});
