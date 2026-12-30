import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ALL_FEATURES, featureGate, fullDelta } from '@shared/params';
import { wireAdjustments } from '@shared/adjustments';
import { createLocalAdjustment } from '@shared/localAdjust';
import { copyPhotoVariant, encodeSidecar, newSidecar } from '@shared/sidecar';
import { StockCatalog, type Stock } from '@shared/stocks';
import { captureExportFrames, ExportTargets, exportFrame, renderProof, hostWrites, type FrameToExport } from './exporter';
import { DEFAULT_RECIPES } from './recipes';
import { registerPackPaperStyles, type InstantPaperStyle } from '@shared/instantFrame';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { newHole, newPair, pairFitRegion } from '@shared/pair';
import type * as PlatformModule from '../platform';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';

const fake = vi.hoisted(() => ({
  request: vi.fn(), renderProof: vi.fn(), open: vi.fn(), close: vi.fn(), probe: vi.fn(),
  sidecarLoad: vi.fn(), ensureDir: vi.fn(), pathExists: vi.fn(), log: vi.fn(),
  pairLoad: vi.fn(),
}));
vi.mock('../ports/exportHost', () => ({ exportHostPort: () => ({
  endpoint: () => ({ request: fake.request }), renderProof: fake.renderProof, open: fake.open, close: fake.close, probe: fake.probe,
}) }));
const packFake = vi.hoisted(() => ({ profileRoots: vi.fn() }));
vi.mock('../ports/packs', () => ({ packPort: () => packFake }));
vi.mock('../platform', async (original) => ({
  ...await original<typeof PlatformModule>(), platform: () => fake,
}));
const catalog = new StockCatalog([
  { id: 'slide', name: 'Slide', stage: 'filming', type: 'positive', use: 'still', hasPreviewLUT: true },
]);
function frame(): FrameToExport {
  const s = structuredClone(newSidecar());
  return { path: 'D:/photos/a.NEF', session: 'editor', params: s.params, noFilm: false,
    decode: s.decode, geometry: s.geometry, filmGeometry: s.geometry, filmSourceGeometry: GEOMETRY_DEFAULT, adjustments: s.adjustments,
    gate: structuredClone(ALL_FEATURES), native: { width: 6000, height: 4000 } };
}
function recipe() { return structuredClone(DEFAULT_RECIPES[0]!); }
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}
beforeEach(() => {
  vi.resetAllMocks();
  registerPackPaperStyles([]);
  packFake.profileRoots.mockResolvedValue([]);
  fake.ensureDir.mockResolvedValue(undefined);
  fake.pathExists.mockResolvedValue(false);
  fake.sidecarLoad.mockResolvedValue(null);
  fake.probe.mockResolvedValue({ width: 6000, height: 4000, metadata: { datetime_original: '2026-10-01T12:00:00' } });
  fake.open.mockResolvedValue({ session: 'private-di', width: 6000, height: 4000 });
  fake.close.mockResolvedValue(undefined);
  fake.request.mockImplementation(async (_method, request) => ({
    result: { path: request.path, width: 3000, height: 2000, bytes: 123, timings_ms: { total: 123 } }, payload: new Uint8Array(),
  }));
});

it('delivers the frozen PV2 LUT pin to both proof and export outside the ordinary grade', async () => {
  const lookLut = { id: 'org.example.look', version: '1.0.0', strength: 37 };
  const f = frame();
  f.processVersion = 2;
  f.adjustments = { ...f.adjustments, lookLut };
  const control = { processVersions: [1, 2] };
  await exportFrame(recipe(), f, catalog, ['export_frame'], control);
  await renderProof(recipe(), f, catalog, ['render_proof'], 'srgb', 512, 1, control);
  for (const req of [fake.request.mock.calls[0]![1], fake.renderProof.mock.calls[0]![0]]) {
    expect(req).toMatchObject({ process_version: 2, look_lut: lookLut });
    expect(req).not.toHaveProperty('adjustments.lookLut');
  }
});

it.each([
  { processVersions: undefined }, { processVersions: [1] }, { processVersions: [] },
])('rejects PV2 before proof or export on a host reporting $processVersions', async (control) => {
  const f = { ...frame(), processVersion: 2 };
  const worker = { request: vi.fn() };
  expect(await exportFrame(recipe(), f, catalog, ['export_frame'], { ...control, transport: worker }))
    .toMatchObject({ kind: 'failed', message: expect.stringMatching(/process version/i) });
  await expect(renderProof(recipe(), f, catalog, ['render_proof'], 'srgb', 512, 1, control))
    .rejects.toThrow(/process version/i);
  expect(fake.ensureDir).not.toHaveBeenCalled();
  expect(fake.pathExists).not.toHaveBeenCalled();
  expect(worker.request).not.toHaveBeenCalled();
  expect(fake.renderProof).not.toHaveBeenCalled();
});

it('refuses an unsupported frozen process version before export touches the destination', async () => {
  const frozen = { ...frame(), processVersion: 99 };
  expect(await exportFrame(recipe(), frozen, catalog, ['export_frame'])).toMatchObject({
    kind: 'failed', message: expect.stringMatching(/process version/i),
  });
  await expect(renderProof(recipe(), frozen, catalog, ['render_proof'], 'srgb', 640, 1)).rejects.toThrow(/process version/i);
  expect(fake.ensureDir).not.toHaveBeenCalled();
  expect(fake.request).not.toHaveBeenCalled();
  expect(fake.renderProof).not.toHaveBeenCalled();
});

describe('frozen PV2 output', () => {
  const stocks = new StockCatalog(stockData.stocks);
  const methods = ['export_frame', 'export_cineon', 'render_proof', 'open_pair'];
  const control = { processVersions: [1, 2] };

  function negative() {
    const f = frame();
    f.processVersion = 2;
    f.params.filmStock = 'kodak_vision3_50d';
    f.params.printStock = 'kodak_2383';
    f.params.scanFilm = false;
    return f;
  }

  it.each(['digital intermediate', 'Cineon file', 'pair flag', 'pair source', 'pair path'])(
    'rejects a queued PV2 conflict before proof, worker dispatch or file access (%s)', async kind => {
      const f = negative(), r = recipe();
      if (kind === 'digital intermediate') f.params.digitalIntermediate = true;
      if (kind === 'Cineon file') r.format = 'di';
      if (kind === 'pair flag') f.params.filmEdge.pair = true;
      if (kind === 'pair path') f.path = 'D:/photos/pair.spektrapair';
      if (kind === 'pair source') {
        f.gate.overscan = false;
        f.pair = { ...newPair('pair'), left: newHole('left.NEF'), right: newHole('right.NEF') };
      }
      const before = structuredClone({ f, r });
      const worker = { request: vi.fn().mockResolvedValue({ result: { path: 'out.jpg', width: 300, height: 200, bytes: 123 }, payload: new Uint8Array() }) };
      const reason = kind.startsWith('pair') ? /half.frame/i : /digital intermediate/i;
      const outcome = await exportFrame(r, f, stocks, methods, { ...control, transport: worker });
      expect(outcome).toMatchObject({ kind: 'failed', message: expect.stringMatching(reason) });
      await expect(renderProof(r, f, stocks, methods, 'srgb', 320, 7, control)).rejects.toThrow(reason);
      expect(worker.request).not.toHaveBeenCalled();
      expect(fake.renderProof).not.toHaveBeenCalled();
      expect(fake.request).not.toHaveBeenCalled();
      expect(fake.ensureDir).not.toHaveBeenCalled();
      expect(fake.pathExists).not.toHaveBeenCalled();
      expect({ f, r }).toEqual(before);
    },
  );

  it('never assumes an older pinned film is positive because the current catalog says so', async () => {
    const f = negative();
    f.params.filmStock = 'slide';
    f.params.digitalIntermediate = true;
    f.packs = { film: { id: 'org.example.retained', version: '1.0.0' } };
    packFake.profileRoots.mockResolvedValue(['C:/Packs/org.example.retained/1.0.0/files']);
    expect(await exportFrame(recipe(), f, catalog, methods, control)).toMatchObject({
      kind: 'failed', message: expect.stringMatching(/slide.*unavailable/i),
    });
    await expect(renderProof(recipe(), f, catalog, methods, 'srgb', 512, 1, control)).rejects.toThrow(/slide.*unavailable/i);
    expect(fake.ensureDir).not.toHaveBeenCalled();
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.renderProof).not.toHaveBeenCalled();
  });

  it('keeps a rejected queued frame separate from a newly captured compatible frame', async () => {
    const s = structuredClone(newSidecar());
    s.processVersion = 2;
    s.params = { ...negative().params, digitalIntermediate: true };
    const capture = async () => {
      const [item] = await captureExportFrames(['A.NEF'], {
        path: 'A.NEF', sidecar: s, native: { width: 384, height: 256 }, metadata: {},
      }, stocks, ALL_FEATURES, false);
      if (!item || 'error' in item) throw new Error('Missing frame');
      return item.frame;
    };
    const queued = await capture();
    s.params.digitalIntermediate = false;
    const refreshed = await capture();
    fake.pathExists.mockResolvedValue(true);
    const r = { ...recipe(), existing: 'overwrite' as const };
    expect(await exportFrame(r, queued, stocks, methods, control)).toMatchObject({ kind: 'failed' });
    expect(fake.pathExists).not.toHaveBeenCalled();
    expect(await exportFrame(r, refreshed, stocks, methods, control)).toMatchObject({ kind: 'written' });
    expect(await exportFrame(r, queued, stocks, methods, control)).toMatchObject({ kind: 'failed' });
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.request.mock.calls[0]![1]).toMatchObject({
      process_version: 2, params: { digital_intermediate: false }, overwrite: true,
    });
    expect(queued.params.digitalIntermediate).toBe(true);
  });

  it.each(['PV1', 'PV1 default', 'bypass', 'positive', 'scan', 'gated DI', 'gated pair', 'half format'])(
    'keeps compatible proof and file requests available (%s)', async kind => {
      const f = negative();
      f.params.digitalIntermediate = !['gated pair', 'half format'].includes(kind);
      if (kind === 'PV1') f.processVersion = 1;
      if (kind === 'PV1 default') delete f.processVersion;
      if (kind === 'bypass') f.noFilm = true;
      if (kind === 'positive') f.params.filmStock = 'kodak_ektachrome_100';
      if (kind === 'scan') f.params.scanFilm = true;
      if (kind === 'gated DI') f.gate.digitalIntermediate = false;
      if (kind === 'gated pair') { f.params.filmEdge.pair = true; f.gate.overscan = false; }
      if (kind === 'half format') f.params.filmEdge.format = '135_half';
      await renderProof(recipe(), f, stocks, methods, 'srgb', 512, 1, control);
      expect(await exportFrame(recipe(), f, stocks, methods, control)).toMatchObject({ kind: 'written' });
      expect(fake.renderProof).toHaveBeenCalledOnce();
      expect(fake.request).toHaveBeenCalledOnce();
      for (const sent of [fake.renderProof.mock.calls[0]![0], fake.request.mock.calls[0]![1]]) {
        expect(sent.process_version).toBe(f.processVersion ?? 1);
        expect(sent.params.digital_intermediate).toBe(kind === 'gated DI' ? undefined : f.params.digitalIntermediate);
        expect(sent.params.overscan_pair).toBe(kind === 'gated pair' ? undefined : false);
      }
    },
  );
});

describe('delivery protection', () => {
  const output = () => ({ ...recipe(), existing: 'overwrite' as const, folder: { kind: 'fixed' as const, path: 'D:/out' },
    subfolder: '', naming: { ...recipe().naming, tokens: ['originalName' as const] } });
  const send = (targets = new ExportTargets(), path = frame().path) =>
    exportFrame(output(), { ...frame(), path }, catalog, ['export_frame'], { targets });

  it.each(['missing right', 'first probe failed', 'sidecar failed', 'unsupported process', 'active pair'])(
    'protects both known inputs of a refused pair before other lanes start (%s)', async (scenario) => {
      const path = 'D:/photos/pair.spektrapair';
      const pair = { ...newPair('D:/out'), left: newHole('D:/out/A.jpg'),
        right: scenario === 'missing right' ? null : newHole('D:/out/B.jpg') };
      const active = scenario === 'active pair' ? { path, pair, sidecar: { ...newSidecar(), processVersion: 2 } } : null;
      fake.pairLoad.mockResolvedValue(pair);
      if (scenario === 'first probe failed') fake.probe.mockRejectedValueOnce(new Error('unreadable'));
      if (scenario === 'sidecar failed') fake.sidecarLoad.mockRejectedValueOnce(new Error('bad sidecar'));
      if (scenario === 'unsupported process') fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
      const prepared = await captureExportFrames([path], active, catalog, ALL_FEATURES, false,
        undefined, undefined, undefined, undefined, { format: 'jpeg', processVersions: [1] });
      expect(prepared[0]).toHaveProperty('error');
      if (active) expect(fake.pairLoad).not.toHaveBeenCalled();
      if (active || scenario === 'unsupported process') expect(fake.probe).not.toHaveBeenCalled();
      const targets = new ExportTargets(prepared);
      fake.pathExists.mockResolvedValue(true);
      expect(await send(targets)).toMatchObject({ kind: 'failed', message: expect.stringContaining('Cannot overwrite an input') });
      if (pair.right) expect(await send(targets, 'D:/photos/b.NEF')).toMatchObject({ kind: 'failed' });
      expect(fake.request).not.toHaveBeenCalled();
      fake.pathExists.mockResolvedValue(false);
      expect(await exportFrame({ ...output(), existing: 'addSuffix' }, frame(), catalog, ['export_frame'], { targets }))
        .toMatchObject({ kind: 'written', path: 'D:/out/a-2.jpg' });
      expect(fake.request.mock.calls[0]![1].overwrite).toBe(false);
    });

  it('does not replace existing files when the pair itself cannot be read, but allows new files', async () => {
    fake.pairLoad.mockRejectedValueOnce(new Error('unreadable pair'));
    const prepared = await captureExportFrames(['D:/photos/pair.spektrapair'], null, catalog, ALL_FEATURES, false);
    const targets = new ExportTargets(prepared);
    fake.pathExists.mockResolvedValueOnce(true);
    expect(await send(targets)).toMatchObject({ kind: 'failed' });
    expect(fake.request).not.toHaveBeenCalled();
    expect(await send(targets, 'D:/photos/new.NEF')).toMatchObject({ kind: 'written', path: 'D:/out/new.jpg' });
    expect(fake.request.mock.calls[0]![1].overwrite).toBe(false);
  });

  it('never escalates a late destination conflict to overwrite', async () => {
    fake.request.mockRejectedValueOnce(Object.assign(new Error('destination exists'), { code: 'destination_exists' }));
    expect(await send()).toMatchObject({ kind: 'failed' });
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.request.mock.calls[0]![1].overwrite).toBe(false);
  });

  it('keeps a late arrival safe from the next overwrite lane too', async () => {
    const targets = new ExportTargets();
    fake.pathExists.mockResolvedValueOnce(false).mockResolvedValue(true);
    fake.request.mockRejectedValueOnce(Object.assign(new Error('destination exists: D:/out/a.jpg'), { code: 'io_error' }));
    await send(targets);
    expect(await send(targets, 'E:/other/a.NEF')).toMatchObject({ kind: 'failed' });
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('does not claim failure when the host cannot stat a file after committing it', async () => {
    fake.pathExists.mockResolvedValueOnce(false).mockResolvedValue(true);
    fake.request.mockRejectedValueOnce(Object.assign(new Error('cannot stat written file: D:/out/a.jpg'), { code: 'io_error' }));
    expect(await send()).toMatchObject({ kind: 'unconfirmed', observation: 'present' });
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('protects a same-batch output even with explicit overwrite and differing Windows case', async () => {
    const targets = new ExportTargets();
    fake.pathExists.mockResolvedValue(true);
    const results = await Promise.all([send(targets), send(targets, 'E:/photos/A.NEF')]);
    expect(results.map(r => r.kind).sort()).toEqual(['failed', 'written']);
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.request.mock.calls[0]![1].overwrite).toBe(true);
  });

  it('protects the source and other inputs before a lane starts', async () => {
    fake.pathExists.mockResolvedValue(true);
    expect(await send(undefined, 'd:\\OUT\\a.jpg')).toMatchObject({ kind: 'failed' });
    const targets = new ExportTargets([{ path: 'D:/out/./A.jpg', error: 'offline' }]);
    expect(await send(targets)).toMatchObject({ kind: 'failed' });
    expect(fake.request).not.toHaveBeenCalled();
  });

  it.each(['timeout', 'host_exited'])('checks the exact path on %s and keeps the name blocked', async code => {
    fake.pathExists.mockResolvedValueOnce(false).mockResolvedValue(true);
    fake.request.mockRejectedValueOnce(Object.assign(new Error(code), { code }));
    const targets = new ExportTargets();
    expect(await send(targets)).toMatchObject({ kind: 'unconfirmed', path: 'D:/out/a.jpg', observation: 'present' });
    expect(fake.pathExists.mock.calls).toEqual([['D:/out/a.jpg'], ['D:/out/a.jpg']]);
    expect(await send(targets, 'E:/other/a.NEF')).toMatchObject({ kind: 'failed' });
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('does not confuse an existing file with a successful replacement', async () => {
    fake.pathExists.mockResolvedValue(true);
    fake.request.mockRejectedValueOnce(new Error('broken IPC'));
    expect(await send()).toMatchObject({ kind: 'unconfirmed', observation: 'existing' });
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('does not trust a different receipt path or use it for file access', async () => {
    fake.request.mockResolvedValueOnce({ result: { path: 'D:/wrong.jpg', width: 5, height: 3, bytes: 123 }, payload: new Uint8Array() });
    fake.pathExists.mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('stat failed'));
    expect(await send()).toMatchObject({ kind: 'unconfirmed', path: 'D:/out/a.jpg', observation: 'unavailable' });
    expect(fake.pathExists.mock.calls).toEqual([['D:/out/a.jpg'], ['D:/out/a.jpg']]);
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('normalizes Windows aliases without walking above the drive or share', () => {
    const targets = new ExportTargets();
    targets.hold('D:/out/a.jpg');
    targets.hold('\\\\server\\share\\out\\b.jpg');
    expect(targets.has('d:/../OUT/a.jpg')).toBe(true);
    expect(targets.has('\\\\?\\D:\\out\\A.jpg')).toBe(true);
    expect(targets.has('\\\\?\\UNC\\server\\share\\..\\out\\B.jpg')).toBe(true);
  });

  it('keeps the content digest on a complete receipt', async () => {
    const digest = 'a'.repeat(64);
    fake.request.mockResolvedValueOnce({
      result: { path: 'D:/out/a.jpg', width: 8, height: 6, bytes: 123, content_sha256: digest },
      payload: new Uint8Array(),
    });
    expect(await send()).toMatchObject({ kind: 'written', contentSha256: digest });
  });

  it('treats a file receipt missing its required byte count as uncertain without retrying', async () => {
    const targets = new ExportTargets();
    fake.request.mockResolvedValueOnce({
      result: { path: 'D:/out/a.jpg', width: 8, height: 6, content_sha256: 'a'.repeat(64) },
      payload: new Uint8Array(),
    });
    expect(await send(targets)).toMatchObject({ kind: 'unconfirmed', path: 'D:/out/a.jpg' });
    expect(await exportFrame({ ...output(), existing: 'skip' }, frame(), catalog, ['export_frame'], { targets }))
      .toMatchObject({ kind: 'skipped', reserved: true });
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('treats a zero-byte receipt as uncertain and skips another attempt at that name', async () => {
    const targets = new ExportTargets();
    fake.request.mockResolvedValueOnce({ result: { path: 'D:/out/a.jpg', width: 8, height: 6, bytes: 0 }, payload: new Uint8Array() });
    expect(await send(targets)).toMatchObject({ kind: 'unconfirmed' });
    expect(await exportFrame({ ...output(), existing: 'skip' }, frame(), catalog, ['export_frame'], { targets }))
      .toMatchObject({ kind: 'skipped', reserved: true });
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('keeps distinct POSIX names and protects both pair inputs', () => {
    const targets = new ExportTargets();
    targets.protect({ ...frame(), pair: { ...newPair('/out'), left: newHole('/out/A.jpg'), right: newHole('/out/B.jpg') } });
    expect(targets.has('/out/A.jpg')).toBe(true);
    expect(targets.has('/out/B.jpg')).toBe(true);
    expect(targets.has('/out/a.jpg')).toBe(false);
  });

  it('holds an uncertain suffix even when a late write is not visible yet', async () => {
    const targets = new ExportTargets();
    fake.request.mockResolvedValueOnce({ result: { path: 'D:/out/a.jpg', width: NaN, height: 3, bytes: 123 }, payload: new Uint8Array() });
    const write = () => exportFrame({ ...output(), existing: 'addSuffix' }, frame(), catalog, ['export_frame'], { targets });
    expect(await write()).toMatchObject({ kind: 'unconfirmed', observation: 'unseen' });
    expect(await write()).toMatchObject({ kind: 'written', path: 'D:/out/a-2.jpg' });
    expect(fake.request).toHaveBeenCalledTimes(2);
  });
});

it('retries with a suffix when a destination appears after name resolution', async () => {
  const r = { ...recipe(), folder: { kind: 'fixed' as const, path: 'D:/out' }, subfolder: '',
    naming: { ...recipe().naming, tokens: ['originalName' as const] } };
  fake.request.mockRejectedValueOnce(Object.assign(new Error('destination exists: D:/out/a.jpg'), { code: 'destination_exists' }));
  fake.request.mockImplementation(async (_method, request: { path: string }) => ({
    result: { path: request.path, width: 3000, height: 2000, bytes: 123 }, payload: new Uint8Array(),
  }));
  expect(await exportFrame(r, frame(), catalog, ['export_frame'])).toMatchObject({ kind: 'written', path: 'D:/out/a-2.jpg' });
  expect(fake.request.mock.calls.map(([, request]) => request.path)).toEqual(['D:/out/a.jpg', 'D:/out/a-2.jpg']);
  expect(fake.request.mock.calls.every(([, request]) => request.overwrite === false)).toBe(true);
});

it('reserves different names for lanes while an earlier write is still pending', async () => {
  const targets = new ExportTargets();
  const gate = deferred<void>();
  const r = { ...recipe(), folder: { kind: 'fixed' as const, path: 'D:/out' }, subfolder: '',
    naming: { ...recipe().naming, tokens: ['originalName' as const] } };
  fake.request.mockImplementation(async (_method, request: { path: string }) => {
    await gate.promise;
    return { result: { path: request.path, width: 3000, height: 2000, bytes: 123 }, payload: new Uint8Array() };
  });
  const batch = Promise.all([
    exportFrame(r, frame(), catalog, ['export_frame'], { targets }),
    exportFrame(r, { ...frame(), path: 'E:/other/A.NEF' }, catalog, ['export_frame'], { targets }),
  ]);
  try {
    await vi.waitFor(() => expect(fake.request).toHaveBeenCalledTimes(2));
    expect(fake.request.mock.calls.map(([, request]) => request.path.toLowerCase()).sort()).toEqual(['d:/out/a-2.jpg', 'd:/out/a.jpg']);
  } finally {
    gate.resolve();
  }
  expect((await batch).map((result) => result.kind)).toEqual(['written', 'written']);
});

it('allows a same-name skip job to write when the earlier lane fails', async () => {
  const targets = new ExportTargets();
  const gate = deferred<void>();
  const r = { ...recipe(), existing: 'skip' as const, folder: { kind: 'fixed' as const, path: 'D:/out' }, subfolder: '' };
  fake.request.mockImplementationOnce(async () => {
    await gate.promise;
    throw Object.assign(new Error('permission denied'), { code: 'io_error' });
  });
  const batch = Promise.all([
    exportFrame(r, frame(), catalog, ['export_frame'], { targets }),
    exportFrame(r, { ...frame(), path: 'E:/other/a.NEF' }, catalog, ['export_frame'], { targets }),
  ]);
  await vi.waitFor(() => expect(fake.request).toHaveBeenCalledTimes(1));
  expect(fake.pathExists).toHaveBeenCalledTimes(1);
  gate.resolve();
  expect((await batch).map((result) => result.kind)).toEqual(['failed', 'written']);
});

describe('export with content packs', () => {
  it('sends the pinned version roots with the export request', async () => {
    const film: Stock = { id: 'portra_pack', name: 'Portra pack', stage: 'filming', use: 'still',
      type: 'negative', hasPreviewLUT: false, pack: { id: 'org.example.p', version: '1.0.0' } };
    const local = new StockCatalog([film]);
    const f = frame();
    f.params = { ...f.params, filmStock: 'portra_pack' };
    f.packs = { film: { id: 'org.example.p', version: '0.9.0' } };
    packFake.profileRoots.mockResolvedValue(['C:/Packs/org.example.p/0.9.0/files']);
    await exportFrame(recipe(), f, local, ['export_frame']);
    expect(packFake.profileRoots).toHaveBeenCalledWith([{ id: 'org.example.p', version: '0.9.0' }]);
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ profile_roots: ['C:/Packs/org.example.p/0.9.0/files'] });
  });

  it('does not use active profile metadata to rewrite a retained offline version', async () => {
    const retained = { id: 'org.example.retained', version: '1.0.0' };
    const active = { ...retained, version: '2.0.0' };
    const local = new StockCatalog([
      { id: 'versioned_stock', name: 'Version 2', stage: 'filming', use: 'still',
        type: 'positive', monochrome: true, hasPreviewLUT: false, targetPrint: 'silver', pack: active },
      { id: 'silver', name: 'Silver', stage: 'printing', use: 'still', monochrome: true, hasPreviewLUT: false },
      { id: 'my-paper', name: 'Old colour paper', stage: 'printing', use: 'still', hasPreviewLUT: false },
    ]);
    const sidecar = newSidecar();
    sidecar.params = { ...sidecar.params, filmStock: 'versioned_stock', printStock: 'my-paper', scanFilm: false,
      grainActive: true, effects: { ...sidecar.params.effects, grainLayered: true } };
    sidecar.packs = { film: retained };
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(sidecar));
    packFake.profileRoots.mockResolvedValue(['C:/Packs/org.example.retained/1.0.0/files']);
    const [result] = await captureExportFrames(['D:/photos/retained.NEF'], null, local, ALL_FEATURES, false);
    if (!result || 'error' in result) throw new Error('expected an immutable export frame');
    expect(result.frame.params).toMatchObject({ scanFilm: false, printStock: 'my-paper' });
    await exportFrame(recipe(), result.frame, local, ['export_frame']);
    expect(fake.request.mock.calls[0]?.[1]).toMatchObject({
      profile_roots: ['C:/Packs/org.example.retained/1.0.0/files'],
      params: { scan_film: false, print_stock: 'my-paper', grain_sublayers_active: true },
    });
  });

  it('gives built-in frames an explicit empty roots list rather than inheriting the editor’s paths', async () => {
    const f = frame();
    await exportFrame(recipe(), f, catalog, ['export_frame']);
    expect(fake.request.mock.calls[0]![1]).toHaveProperty('profile_roots', []);
    fake.renderProof.mockResolvedValue({ proof: { generation: 1 } });
    await renderProof(recipe(), f, catalog, ['render_proof'], 'srgb', 512, 1);
    expect(fake.renderProof.mock.calls[0]![0]).toHaveProperty('profile_roots', []);
    expect(packFake.profileRoots).not.toHaveBeenCalled();
  });

  it('exports a retained exact pin even when the compatible stock picker has no row', async () => {
    const pin = { id: 'org.example.profile', version: '1.0.0' };
    const f = frame();
    f.params = { ...f.params, filmStock: 'retained_profile' };
    f.packs = { film: pin };
    packFake.profileRoots.mockResolvedValue(['C:/Packs/profile/1.0.0/files']);
    expect(await exportFrame(recipe(), f, catalog, ['export_frame'])).toMatchObject({ kind: 'written' });
    expect(packFake.profileRoots).toHaveBeenCalledWith([pin]);
    expect(fake.request.mock.calls[0]?.[1]).toMatchObject({
      profile_roots: ['C:/Packs/profile/1.0.0/files'], params: { film_stock: 'retained_profile' },
    });
  });

  it('fails the frame when the pinned version is gone', async () => {
    const film: Stock = { id: 'portra_pack', name: 'Portra pack', stage: 'filming', use: 'still',
      type: 'negative', hasPreviewLUT: false, pack: { id: 'org.example.p', version: '1.0.0' } };
    const local = new StockCatalog([film]);
    const f = frame();
    f.params = { ...f.params, filmStock: 'portra_pack' };
    f.packs = { film: { id: 'org.example.p', version: '0.9.0' } };
    packFake.profileRoots.mockResolvedValue([]);
    const outcome = await exportFrame(recipe(), f, local, ['export_frame']);
    expect(outcome).toMatchObject({ kind: 'failed' });
    expect(fake.request).not.toHaveBeenCalled();
  });
});

describe('an instant border pinned to a content pack', () => {
  const pinned = { id: 'org.example.border', version: '1.0.0' };
  const active = { ...pinned, version: '2.0.0' };
  const bias = (pack: typeof pinned, red: number): InstantPaperStyle => ({
    id: 'custom-card', name: { en: 'Card', zh: '卡片' }, group: 'classic',
    base: [red, 70, 80], accent: [1, 2, 3], ink: [4, 5, 6],
    pattern: 'solid', frequency: 0, duty: 0, pack,
  });
  const f = (pack = pinned) => {
    const photo = frame();
    photo.params.filmStock = 'polaroid_600';
    photo.paper = 'custom-card';
    photo.packs = { border: pack };
    return photo;
  };
  const r = () => ({ ...recipe(), instantFrame: true });

  it('refuses a missing pinned border, but allows explicit export without the card', async () => {
    registerPackPaperStyles([bias(active, 222)]);
    const result = await exportFrame(r(), f(), catalog, ['export_frame']);
    expect(result).toMatchObject({ kind: 'failed', message: expect.stringContaining('org.example.border') });
    expect(fake.request).not.toHaveBeenCalled();
    await expect(renderProof(r(), f(), catalog, ['render_proof'], 'srgb', 512, 1)).rejects.toThrow('1.0.0');
    expect(fake.renderProof).not.toHaveBeenCalled();
    expect(await exportFrame({ ...r(), instantFrame: false }, f(), catalog, ['export_frame'])).toMatchObject({ kind: 'written' });
    expect(fake.request.mock.calls[0]?.[1].instant_frame).toBeUndefined();
  });

  it('sends each frame’s exact retained style as numbers, never an unknown built-in id', async () => {
    registerPackPaperStyles([bias(active, 222)], [bias(pinned, 111)]);
    await exportFrame(r(), f(), catalog, ['export_frame']);
    await exportFrame(r(), f(active), catalog, ['export_frame']);
    const requests = fake.request.mock.calls.map(([, payload]) => payload.instant_frame);
    expect(requests.map((request) => request.paper_style.base)).toEqual([[111, 70, 80], [222, 70, 80]]);
    expect(requests.every((request) => !('paper' in request))).toBe(true);
  });
});

describe('export without film simulation', () => {
  it('omits the bypass wire key entirely for ordinary film output and proof', async () => {
    const f = frame();
    await exportFrame(recipe(), f, catalog, ['export_frame']);
    expect(fake.request.mock.calls[0]![1]).not.toHaveProperty('no_film');
    fake.renderProof.mockResolvedValue({ proof: { generation: 1 } });
    await renderProof(recipe(), f, catalog, ['render_proof'], 'srgb', 512, 1);
    expect(fake.renderProof.mock.calls[0]![0]).not.toHaveProperty('no_film');
  });

  it('freezes selected and background bypass settings with photo geometry and separate film geometry', async () => {
    const current = structuredClone(newSidecar()), background = structuredClone(newSidecar());
    for (const sc of [current, background]) {
      sc.noFilm = true;
      sc.params.filmEdge.active = true; sc.params.dateBack.active = true;
      sc.geometry.crop = { x: .1, y: .2, width: .7, height: .6 };
      sc.geometry.quarterTurns = 1; sc.geometry.flipH = true;
      sc.adjustments.exposure = 1.25;
    }
    const frozen = structuredClone(current), saved = encodeSidecar(background);
    const pending = deferred<unknown>(); fake.sidecarLoad.mockReturnValueOnce(pending.promise);
    const capture = captureExportFrames(['background.NEF', 'current.NEF'], {
      path: 'current.NEF', sidecar: current, session: 'editor', native: { width: 6000, height: 4000 }, metadata: {},
    }, catalog, ALL_FEATURES, false);
    current.noFilm = false; current.geometry.crop.width = 1; current.adjustments.exposure = 4;
    pending.resolve(saved);
    const frames = await capture;
    background.noFilm = false; background.geometry.quarterTurns = 2;
    expect(frames).toHaveLength(2);
    for (const item of frames) {
      if ('error' in item) throw new Error(item.error);
      expect(item.frame).toMatchObject({ noFilm: true, geometry: frozen.geometry, sourceGeometry: GEOMETRY_DEFAULT,
        filmGeometry: GEOMETRY_DEFAULT, filmSourceGeometry: frozen.geometry, adjustments: { exposure: 1.25 } });
      await exportFrame(recipe(), item.frame, catalog, ['export_frame']);
    }
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_path: 'background.NEF', session: undefined,
      no_film: true, geometry: frozen.geometry, source_geometry: GEOMETRY_DEFAULT, adjustments: { exposure: 1.25 } });
    expect(fake.request.mock.calls[1]![1]).toMatchObject({ source_path: 'current.NEF', session: 'editor', no_film: true });
  });

  it('freezes bypass before naming yields and skips film placement fitting for ordinary export and proof', async () => {
    const sc = structuredClone(newSidecar()); sc.noFilm = true; sc.placementNeedsFit = true;
    sc.params.sceneLatitude.highlightPullBack = 2;
    sc.geometry.crop = { x: .2, y: .1, width: .6, height: .7 }; sc.geometry.quarterTurns = 1;
    sc.adjustments.exposure = .75;
    const [item] = await captureExportFrames(['a.NEF'], { path: 'a.NEF', sidecar: sc, native: { width: 6000, height: 4000 }, metadata: {} }, catalog, ALL_FEATURES, false);
    if (!item || 'error' in item) throw new Error('missing snapshot');
    const pending = deferred<void>(); fake.ensureDir.mockReturnValueOnce(pending.promise);
    const exported = exportFrame(recipe(), item.frame, catalog, ['export_frame']);
    item.frame.noFilm = false; item.frame.gate.noFilm = false;
    pending.resolve();
    expect(await exported).toMatchObject({ kind: 'written' });
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ no_film: true, geometry: sc.geometry,
      source_geometry: GEOMETRY_DEFAULT, adjustments: { exposure: .75 } });
    expect(fake.request.mock.calls[0]![1].scene_placement).toBeUndefined();
    item.frame.noFilm = true; item.frame.gate.noFilm = true;
    fake.renderProof.mockResolvedValue({ proof: { generation: 7 } });
    await renderProof(recipe(), item.frame, catalog, ['render_proof'], 'display-p3', 512, 7);
    expect(fake.renderProof.mock.calls[0]![0]).toMatchObject({ no_film: true, geometry: sc.geometry,
      source_geometry: GEOMETRY_DEFAULT, adjustments: { exposure: .75 }, long_edge: 0 });
    expect(fake.renderProof.mock.calls[0]![0].scene_placement).toBeUndefined();
  });

  it('rejects ordinary bypass export and proof on a host without the capability before any file work', async () => {
    const f = { ...frame(), noFilm: true, gate: { ...ALL_FEATURES, noFilm: false } };
    expect(await exportFrame(recipe(), f, catalog, ['export_frame'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('without film simulation') });
    await expect(renderProof(recipe(), f, catalog, ['render_proof'], 'srgb', 512, 1)).rejects.toThrow('without film simulation');
    expect(fake.ensureDir).not.toHaveBeenCalled(); expect(fake.request).not.toHaveBeenCalled(); expect(fake.renderProof).not.toHaveBeenCalled();
  });

  it('refuses masked DI proof and export before starting any host or file work', async () => {
    const f = frame();
    f.adjustments.local = [createLocalAdjustment('linear')];
    const di = { ...recipe(), format: 'di' as const };
    const methods = ['render_proof', 'export_cineon'];
    await expect(renderProof(di, f, catalog, methods, 'srgb', 512, 1)).rejects.toThrow('local masks');
    expect(await exportFrame(di, f, catalog, methods)).toMatchObject({ kind: 'failed', message: expect.stringContaining('local masks') });
    expect(fake.ensureDir).not.toHaveBeenCalled();
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.renderProof).not.toHaveBeenCalled();
  });

  it('rejects bypass for pairs even with both host capabilities, and dedicated DI refuses bypass', async () => {
    const f = { ...frame(), noFilm: true, pair: newPair('D:/photos'), path: 'D:/photos/pair.spektrapair' };
    expect(await exportFrame(recipe(), f, catalog, ['export_frame', 'open_pair'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('half-frame') });
    await expect(renderProof(recipe(), f, catalog, ['render_proof', 'open_pair'], 'srgb', 512, 1)).rejects.toThrow('half-frame');
    expect(fake.request).not.toHaveBeenCalled(); expect(fake.renderProof).not.toHaveBeenCalled();
    const di = { ...recipe(), format: 'di' as const };
    expect(await exportFrame(di, f, catalog, ['export_cineon', 'open_pair'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('Digital Intermediate') });
    expect(fake.request).not.toHaveBeenCalled();
  });

  it('keeps Cineon film-edge geometry and placement after film simulation is restored', async () => {
    const sc = structuredClone(newSidecar()); sc.noFilm = false;
    sc.params.filmEdge.active = true; sc.params.dateBack.active = true; sc.placementNeedsFit = true;
    sc.geometry.crop = { x: .1, y: .2, width: .6, height: .7 }; sc.geometry.quarterTurns = 1;
    const [item] = await captureExportFrames(['a.NEF'], { path: 'a.NEF', sidecar: sc, native: { width: 6000, height: 4000 }, metadata: {} }, catalog,
      { ...ALL_FEATURES, noFilm: false }, false);
    if (!item || 'error' in item) throw new Error('missing snapshot');
    const di = { ...recipe(), format: 'di' as const, longEdge: 3000 };
    expect(await exportFrame(di, item.frame, catalog, ['export_cineon'])).toMatchObject({ kind: 'written', carriesEdits: false });
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_geometry: sc.geometry, geometry: GEOMETRY_DEFAULT,
      scene_placement: item.frame.scenePlacement, long_edge: 0 });
    expect(fake.request.mock.calls[0]![1].no_film).not.toBe(true);
    fake.renderProof.mockResolvedValue({ proof: { generation: 2 } });
    await renderProof(di, item.frame, catalog, ['render_proof', 'export_cineon'], 'srgb', 512, 2);
    expect(fake.renderProof.mock.calls[0]![0]).toMatchObject({ format: 'di', source_geometry: sc.geometry,
      geometry: GEOMETRY_DEFAULT, scene_placement: item.frame.scenePlacement, long_edge: 0 });
    expect(fake.renderProof.mock.calls[0]![0].no_film).not.toBe(true);
  });
});

describe('host frame export', () => {
  it('requires the complete frame capability and never silently falls back to print-only export', async () => {
    expect(hostWrites(['write_image', 'export_image'])).toBe(false);
    expect(hostWrites(['export_frame'])).toBe(true);
    const outcome = await exportFrame(recipe(), frame(), catalog, ['write_image', 'export_image']);
    expect(outcome).toMatchObject({ kind: 'failed', message: expect.stringContaining('export_frame') });
    expect(fake.ensureDir).not.toHaveBeenCalled();
    expect(fake.request).not.toHaveBeenCalled();
  });
  it('sends only an immutable JSON snapshot with gated params, decode, grade and geometry', async () => {
    const f = frame(), r = recipe();
    f.gate = featureGate(['scene_latitude_mapping', 'overscan', 'date_imprint', 'contrast_mask']);
    f.decode = { ...f.decode, whiteBalance: 'Custom', temperature: 6200, tint: 13 };
    f.adjustments.exposure = 1.25;
    f.adjustments.curves.red.points = [[0, 0], [0.4, 0.6], [1, 1]];
    f.geometry.quarterTurns = 1;
    f.geometry.crop = { x: 0.1, y: 0.2, width: 0.6, height: 0.7 };
    r.longEdge = 3000;
    r.existing = 'overwrite';
    fake.pathExists.mockResolvedValue(true);
    const expected = structuredClone(f);
    const pending = deferred<void>();
    fake.ensureDir.mockReturnValue(pending.promise);
    const run = exportFrame(r, f, catalog, ['export_frame']);
    f.adjustments.exposure = 4;
    f.geometry.crop.width = 1;
    f.params.exposureCompensationEV = 3;
    f.decode.temperature = 2000;
    r.quality = 10;
    pending.resolve();
    expect(await run).toEqual({ kind: 'written', path: fake.request.mock.calls[0]![1].path, width: 3000, height: 2000, carriesEdits: true });
    expect(fake.request).toHaveBeenCalledOnce();
    const [method, args, options] = fake.request.mock.calls[0]!;
    expect(method).toBe('export_frame');
    expect(args).toMatchObject({ session: 'editor', source_path: expected.path,
      params: fullDelta(expected.params, expected.gate), adjustments: wireAdjustments(expected.adjustments), geometry: expected.geometry,
      decode: { white_balance: { mode: 'custom', temperature_k: 6200, tint: 13 } },
      color_space: 'display-p3', format: 'jpeg', quality: 92, long_edge: 3000, overwrite: true,
      progress_id: expect.stringMatching(/^export-/) });
    expect(args.params).not.toHaveProperty('scene_latitude_active');
    expect(options).not.toHaveProperty('payload');
    expect(fake.open).not.toHaveBeenCalled();
  });
  it('sends masked local grades under the key the host parses, on export and on proof', async () => {
    const f = frame();
    f.adjustments.local = [{ ...createLocalAdjustment('linear'), exposure: -0.75, contrast: 20 },
      { ...createLocalAdjustment('radial'), cx: .35, cy: .4, radius: .12, radiusY: .2, exposure: .5 }];
    await exportFrame(recipe(), f, catalog, ['export_frame']);
    const sent = fake.request.mock.calls[0]![1] as { adjustments: Record<string, unknown> };
    expect(sent.adjustments.localAdjustments).toEqual(f.adjustments.local);
    expect(sent.adjustments).not.toHaveProperty('local');
    fake.renderProof.mockResolvedValue({ proof: { generation: 1 } });
    await renderProof(recipe(), f, catalog, ['render_proof'], 'srgb', 512, 1);
    const proof = fake.renderProof.mock.calls[0]![0] as { adjustments: Record<string, unknown> };
    expect(proof.adjustments.localAdjustments).toEqual(f.adjustments.local);
    expect(proof.adjustments).not.toHaveProperty('local');
  });
  it('does not send an editor-owned session to another host during a two-frame batch', async () => {
    const editorFrame = frame();
    const otherFrame = { ...frame(), path: 'D:/photos/b.NEF', session: undefined };
    const laneRequest = vi.fn<typeof fake.request>().mockImplementation(async (_method, args) => {
      if (args.session !== undefined) throw new Error(`no session '${args.session}'`);
      return { result: { path: args.path, width: 3000, height: 2000, bytes: 123 }, payload: new Uint8Array() };
    });
    const active = vi.fn();
    const outcomes = await Promise.all([editorFrame, otherFrame].map((item) =>
      exportFrame(recipe(), item, catalog, ['export_frame'], { active, transport: { request: laneRequest } })));
    expect(outcomes.map((outcome) => outcome.kind)).toEqual(['written', 'written']);
    expect(laneRequest.mock.calls.map(([, args]) => args.source_path)).toEqual([editorFrame.path, otherFrame.path]);
    expect(active).toHaveBeenCalledWith({ session: '', progressId: expect.any(String) });
    expect(editorFrame.session).toBe('editor');
  });

  it('uses source_path for a private job and exposes an empty session cancellation key', async () => {
    const f = frame(); delete f.session;
    const active = vi.fn();
    await exportFrame(recipe(), f, catalog, ['export_frame'], { active });
    expect(active).toHaveBeenNthCalledWith(1, { session: '', progressId: expect.any(String) });
    expect(fake.request.mock.calls[0]![1].session).toBeUndefined();
    expect(active).toHaveBeenLastCalledWith(null);
  });
  it('keeps skip policy and stops before submitting a cancelled job', async () => {
    const r = recipe(); r.existing = 'skip';
    fake.pathExists.mockResolvedValue(true);
    expect(await exportFrame(r, frame(), catalog, ['export_frame'])).toMatchObject({ kind: 'skipped' });
    expect(await exportFrame(r, frame(), catalog, ['export_frame'], { cancelled: () => true })).toEqual({ kind: 'cancelled' });
    expect(fake.request).not.toHaveBeenCalled();
  });
  it('reports a cancelled host job and clears its progress identity', async () => {
    let cancelled = false;
    fake.request.mockImplementation(async () => { cancelled = true; throw Object.assign(new Error('cancelled'), { code: 'cancelled' }); });
    const active = vi.fn();
    expect(await exportFrame(recipe(), frame(), catalog, ['export_frame'], { active, cancelled: () => cancelled })).toEqual({ kind: 'cancelled' });
    expect(active).toHaveBeenLastCalledWith(null);
  });
  it('does not send decode settings for a raster source', async () => {
    const f = frame(); f.path = 'D:/photos/photo.tif';
    await exportFrame(recipe(), f, catalog, ['export_frame']);
    expect(fake.request.mock.calls[0]![1].decode).toBeUndefined();
  });
  it('checks the requested path when a file receipt unexpectedly carries pixels', async () => {
    fake.request.mockResolvedValue({ result: { path: 'x', width: 1, height: 1, bytes: 123 }, payload: new Uint8Array(8) });
    expect(await exportFrame(recipe(), frame(), catalog, ['export_frame'])).toMatchObject({ kind: 'unconfirmed', observation: 'unseen' });
  });
  it('sends a frozen Cineon export to the dedicated host path and reports disk failure', async () => {
    const r = recipe(); r.format = 'di'; r.existing = 'overwrite';
    fake.pathExists.mockResolvedValue(true);
    const f = frame(); f.params.exposureCompensationEV = 2;
    fake.request.mockRejectedValue(Object.assign(new Error('disk full'), { code: 'io_error' }));
    expect(await exportFrame(r, f, catalog, ['export_cineon'])).toEqual({ kind: 'failed', message: 'disk full' });
    expect(fake.request).toHaveBeenCalledWith('export_cineon', expect.objectContaining({ session: 'editor', overwrite: true,
      params: fullDelta(f.params, f.gate, catalog), geometry: f.geometry, long_edge: 0 }), expect.anything());
    expect(fake.open).not.toHaveBeenCalled();
    expect(fake.close).not.toHaveBeenCalled();
    expect(await exportFrame(r, f, catalog, ['export_di'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('Cineon') });
  });
});

describe('batch snapshots', () => {
  it('uses each saved instant finish and takes a private snapshot of the current photo', async () => {
    const stocks = new StockCatalog(stockData.stocks);
    const saved = newSidecar();
    saved.params = { ...saved.params, filmStock: 'polaroid_600' };
    saved.border = 'black';
    saved.instant = { captionEnabled: true, captionText: 'Saved frame', development: .4, gloss: .2 };
    const current = structuredClone(saved);
    current.border = 'checker';
    current.instant = { captionEnabled: true, captionText: 'Live frame', development: 1, gloss: .8 };
    const pending = deferred<unknown>();
    fake.sidecarLoad.mockImplementation(async (path: string) => path === 'saved.NEF' ? pending.promise : null);
    const caption = { enabled: true, custom: 'Legacy default' };
    const finish = { development: .9, gloss: .35, paper: 'auto' };
    const batch = captureExportFrames(['saved.NEF', 'active.NEF', 'unmodified.NEF'], {
      path: 'active.NEF', sidecar: current, native: { width: 6000, height: 4000 }, metadata: {},
    }, stocks, ALL_FEATURES, false, () => false, undefined, caption, finish);
    current.instant.captionText = 'Edit after batch starts';
    caption.custom = 'New default after batch starts';
    finish.gloss = 1;
    pending.resolve(encodeSidecar(saved));
    const [savedItem, activeItem, defaultItem] = await batch;
    expect(savedItem).toMatchObject({ frame: { caption: 'Saved frame', development: .4, gloss: .2, paper: 'black' } });
    expect(activeItem).toMatchObject({ frame: { caption: 'Live frame', development: 1, gloss: .8, paper: 'checker' } });
    expect(defaultItem).toMatchObject({ frame: { caption: 'Legacy default', development: .9, gloss: .35, paper: 'auto' } });
  });

  it('freezes new-photo defaults for untouched batch frames and retains existing edits', async () => {
    const stocks = new StockCatalog(stockData.stocks);
    const defaults = { newPhotoFilmStock: 'kodak_gold_200', newPhotoPrintStock: 'kodak_2383' };
    const saved = structuredClone(newSidecar());
    saved.params.filmStock = 'kodak_ektar_100'; saved.adjustments.exposure = 1.5;
    const first = deferred<unknown>();
    fake.sidecarLoad.mockImplementation(async (path: string) => path === 'new.NEF' ? first.promise : encodeSidecar(saved));
    const pending = captureExportFrames(['new.NEF', 'saved.NEF'], null, stocks, ALL_FEATURES, false, () => false, defaults);
    defaults.newPhotoFilmStock = 'kodak_tri_x_400';
    first.resolve(null);
    const [newFrame, oldFrame] = await pending;
    if (!newFrame || !('frame' in newFrame) || !oldFrame || !('frame' in oldFrame)) throw new Error('missing batch frames');
    expect(newFrame.frame.params).toMatchObject({ filmStock: 'kodak_gold_200', printStock: 'kodak_2383' });
    expect(oldFrame.frame.params).toMatchObject({ filmStock: 'kodak_ektar_100', printStock: saved.params.printStock });
    expect(oldFrame.frame.adjustments.exposure).toBe(1.5);
  });

  it('freezes selected unsaved edits before loading other sidecars, without loading the selected sidecar', async () => {
    const sidecar = structuredClone(newSidecar()); sidecar.adjustments.exposure = 1;
    const saved = structuredClone(newSidecar()); saved.params.filmStock = 'slide'; saved.params.scanFilm = false;
    saved.geometry.crop = { x: 0.1, y: 0, width: 0.8, height: 1 };
    saved.adjustments.saturation = 23;
    const pending = deferred<unknown>(); fake.sidecarLoad.mockReturnValue(pending.promise);
    const gate = structuredClone(ALL_FEATURES);
    const job = captureExportFrames(['other.NEF', 'current.NEF'], {
      path: 'current.NEF', sidecar, session: 'editor', native: { width: 6000, height: 4000 },
      dateTaken: '2020-01-02',
      metadata: {},
    }, catalog, gate, false);
    sidecar.adjustments.exposure = 4; sidecar.params.filmStock = 'changed'; gate.overscan = false;
    pending.resolve(encodeSidecar(saved));
    const frames = await job;
    expect(fake.sidecarLoad).toHaveBeenCalledExactlyOnceWith('other.NEF');
    expect(fake.probe).toHaveBeenCalledExactlyOnceWith('other.NEF');
    expect(frames[0]).toMatchObject({ path: 'other.NEF', frame: { session: undefined,
      params: { filmStock: 'slide', scanFilm: true }, adjustments: { saturation: 23 }, geometry: saved.geometry,
      dateTaken: '2026-10-01T12:00:00', gate: { overscan: true } } });
    expect(frames[1]).toMatchObject({ path: 'current.NEF', frame: { session: 'editor',
      adjustments: { exposure: 1 }, params: { filmStock: newSidecar().params.filmStock }, dateTaken: '2020-01-02' } });
    expect(saved.params.scanFilm).toBe(false);
    expect(fake.open).not.toHaveBeenCalled(); expect(fake.request).not.toHaveBeenCalled();
  });
  it('preserves a failed sidecar read instead of exporting defaults', async () => {
    fake.sidecarLoad.mockRejectedValueOnce(new Error('sidecar unavailable')).mockResolvedValueOnce(null);
    const frames = await captureExportFrames(['bad.NEF', 'new.NEF'], null, catalog, ALL_FEATURES, false);
    expect(frames[0]).toEqual({ path: 'bad.NEF', error: 'sidecar unavailable' });
    expect(frames[1]).toMatchObject({ path: 'new.NEF', frame: { params: { filmFormatMM: 36 } } });
    expect(fake.probe).toHaveBeenCalledOnce();
  });
  it('derives grain format from the same crop preference as the editor without mutating the sidecar', async () => {
    const sidecar = structuredClone(newSidecar());
    sidecar.geometry.crop = { x: 0, y: 0, width: 0.5, height: 0.5 };
    const current = { path: 'a.NEF', sidecar, native: { width: 6000, height: 4000 } };
    const frames = await captureExportFrames(['a.NEF'], current, catalog, ALL_FEATURES, true);
    expect(frames[0]).toMatchObject({ frame: { params: { filmFormatMM: 72 } } });
    expect(sidecar.params.filmFormatMM).toBe(36);
  });
  it('stops snapshot preparation without opening or exporting any frame', async () => {
    expect(await captureExportFrames(['a.NEF'], null, catalog, ALL_FEATURES, false, () => true)).toEqual([]);
    expect(fake.sidecarLoad).not.toHaveBeenCalled(); expect(fake.open).not.toHaveBeenCalled();
  });
  it('freezes film-edge source geometry and capture-date metadata, then clears post geometry', async () => {
    const sidecar = structuredClone(newSidecar());
    sidecar.params.filmEdge.active = true;
    sidecar.params.dateBack.active = true;
    sidecar.geometry.crop = { x: 0.1, y: 0.15, width: 0.8, height: 0.7 };
    sidecar.geometry.quarterTurns = 1;
    fake.probe.mockResolvedValue({ width: 6000, height: 4000, metadata: { datetime_original: '2020:02:03 04:05:06' } });
    const [item] = await captureExportFrames(['a.NEF'], { path: 'a.NEF', sidecar, native: { width: 6000, height: 4000 } }, catalog, ALL_FEATURES, false);
    if (!item || !('frame' in item)) throw new Error('missing frame');
    expect(fake.probe).toHaveBeenCalledExactlyOnceWith('a.NEF');
    expect(item.frame.geometry).toEqual(GEOMETRY_DEFAULT);
    expect(item.frame.sourceGeometry).toEqual(sidecar.geometry);
    expect(item.frame.params.dateBack.text).toContain('20');
    await exportFrame(recipe(), item.frame, catalog, ['export_frame']);
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_geometry: sidecar.geometry, geometry: GEOMETRY_DEFAULT });
    fake.renderProof.mockResolvedValue({ proof: { generation: 3 } });
    await renderProof(recipe(), item.frame, catalog, ['render_proof'], 'srgb', 512, 3);
    expect(fake.renderProof.mock.calls[0]![0]).toMatchObject({ source_geometry: sidecar.geometry, geometry: GEOMETRY_DEFAULT });
    expect(sidecar.params.dateBack.text).toBe('');
  });
});
import { latitudeRequest } from '@shared/latitude';
it('carries target-fit placement intent through frozen batch and proof requests', async () => {
  const sidecar = structuredClone(newSidecar());
  sidecar.placementNeedsFit = true;
  sidecar.params.sceneLatitude.highlightPullBack = 2;
  const wanted = latitudeRequest(sidecar.params.sceneLatitude);
  const [item] = await captureExportFrames(['D:/photos/a.NEF'], { path: 'D:/photos/a.NEF', sidecar,
    session: 'editor', native: { width: 6000, height: 4000 } }, catalog, ALL_FEATURES, false);
  expect(item && 'frame' in item).toBe(true);
  if (!item || !('frame' in item)) throw new Error('missing snapshot');
  sidecar.params.sceneLatitude.highlightPullBack = 5;
  expect(item.frame.scenePlacement).toEqual(wanted);
  await exportFrame(recipe(), item.frame, catalog, ['export_frame']);
  expect(fake.request.mock.calls[0]![1].scene_placement).toEqual(wanted);
  fake.renderProof.mockResolvedValue({ proof: { generation: 3 } });
  await renderProof(recipe(), item.frame, catalog, ['render_proof'], 'srgb', 512, 3);
  expect(fake.renderProof.mock.calls[0]![0].scene_placement).toEqual(wanted);
  expect(fake.renderProof.mock.calls[0]![0]).not.toHaveProperty('path');
});
it('refuses proof on old hosts without showing a misleading editor image', async () => {
  await expect(renderProof(recipe(), frame(), catalog, ['export_frame'], 'srgb', 512, 1)).rejects.toThrow('soft proof');
  expect(fake.renderProof).not.toHaveBeenCalled();
});


it('gates TIFF options and freezes explicit compression/preview settings into direct export', async () => {
  const r = { ...recipe(), format: 'tiff' as const, tiffCompression: 'lzw' as const, embedsPreview: true };
  expect(await exportFrame(r, frame(), catalog, ['export_frame'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('TIFF') });
  expect(fake.request).not.toHaveBeenCalled();
  expect(await exportFrame(r, frame(), catalog, ['export_frame'], { tiffOptions: ['lzw', 'preview-page'] })).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ tiff_compression: 'lzw', embed_preview: true });
});

it('requires explicit PNG16 support and keeps export and proof on the same wire format', async () => {
  const png = { ...recipe(), format: 'png' as const, bitDepth: 16 as const };
  expect(await exportFrame(png, frame(), catalog, ['export_frame'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('16-bit PNG') });
  await expect(renderProof(png, frame(), catalog, ['render_proof'], 'srgb', 512, 1)).rejects.toThrow('16-bit PNG');
  expect(fake.request).not.toHaveBeenCalled();
  expect(fake.renderProof).not.toHaveBeenCalled();

  const options = { outputFormats: ['png', 'png16'] as const };
  expect(await exportFrame(png, frame(), catalog, ['export_frame'], options)).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ format: 'png16' });
  fake.renderProof.mockResolvedValue({ proof: { generation: 1 } });
  await renderProof(png, frame(), catalog, ['render_proof'], 'srgb', 512, 1, options);
  expect(fake.renderProof.mock.calls[0]?.[0]).toMatchObject({ format: 'png16' });
});

it('uses lossless WebP for both export and proof when the host advertises support', async () => {
  const webp = { ...recipe(), format: 'webp' as const, bitDepth: 8 as const };
  expect(await exportFrame(webp, frame(), catalog, ['export_frame']))
    .toMatchObject({ kind: 'failed', message: expect.stringContaining('WebP') });
  expect(fake.request).not.toHaveBeenCalled();
  const control = { outputFormats: ['webp'] as const };
  expect(await exportFrame(webp, frame(), catalog, ['export_frame'], control)).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ format: 'webp', path: expect.stringMatching(/\.webp$/) });
  fake.renderProof.mockResolvedValue({ proof: { generation: 1 } });
  await renderProof(webp, frame(), catalog, ['render_proof'], 'srgb', 512, 1, control);
  expect(fake.renderProof.mock.calls[0]?.[0]).toMatchObject({ format: 'webp' });
});

it('requires native AVIF capability and writes the .avif extension', async () => {
  const avif = { ...recipe(), format: 'avif' as const, bitDepth: 12 as const };
  const disabled = await exportFrame(avif, frame(), catalog, ['export_frame'], { outputFormats: ['webp'] });
  expect(disabled).toMatchObject({ kind: 'failed', message: expect.stringContaining('AVIF') });
  const control = { outputFormats: ['avif'] as const };
  expect(await exportFrame(avif, frame(), catalog, ['export_frame'], control)).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ format: 'avif', path: expect.stringMatching(/\.avif$/) });
});

it('routes lossless 16-bit JPEG XL through the advertised host format', async () => {
  const jxl = { ...recipe(), format: 'jxl' as const, bitDepth: 16 as const };
  expect(await exportFrame(jxl, frame(), catalog, ['export_frame']))
    .toMatchObject({ kind: 'failed', message: expect.stringContaining('JPEG XL') });
  const control = { outputFormats: ['jxl'] as const };
  expect(await exportFrame(jxl, frame(), catalog, ['export_frame'], control)).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ format: 'jxl', path: expect.stringMatching(/\.jxl$/) });
});

it('exports float OpenEXR with the host capability and a .exr filename', async () => {
  const exr = { ...recipe(), format: 'exr' as const, bitDepth: 32 as const,
    watermark: { text: 'Draft', position: 'center' as const, opacity: .5, size: .05 } };
  expect(await exportFrame(exr, frame(), catalog, ['export_frame']))
    .toMatchObject({ kind: 'failed', message: expect.stringContaining('OpenEXR') });
  const control = { outputFormats: ['exr'] as const };
  expect(await exportFrame(exr, frame(), catalog, ['export_frame'], control)).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ format: 'exr', path: expect.stringMatching(/\.exr$/) });
  expect(fake.request.mock.calls[0]?.[1]?.watermark).toBeUndefined();
});

it('gates Deflate TIFF independently from LZW and forwards it to export_frame', async () => {
  const r = { ...recipe(), format: 'tiff' as const, tiffCompression: 'deflate' as const, embedsPreview: false };
  expect(await exportFrame(r, frame(), catalog, ['export_frame'], { tiffOptions: ['lzw', 'preview-page'] })).toMatchObject({ kind: 'failed', message: expect.stringContaining('TIFF') });
  expect(fake.request).not.toHaveBeenCalled();
  expect(await exportFrame(r, frame(), catalog, ['export_frame'], { tiffOptions: ['lzw', 'deflate', 'preview-page'] })).toMatchObject({ kind: 'written' });
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ tiff_compression: 'deflate' });
  expect(fake.request.mock.calls[0]?.[1]).not.toHaveProperty('embed_preview', true);
});


it('freezes both pair source recipes and per-hole grades for export and proof', async () => {
  const pair = newPair('D:/photos'); pair.left = newHole('D:/photos/left.NEF'); pair.right = newHole('D:/photos/right.NEF');
  pair.left.print = { brightnessStops: 1.1, yFilterShift: 4, mFilterShift: -2, preflashExposure: .01 };
  pair.left.meteredEV = .7; pair.left.meteredFor = 'opaque-left-source';
  const sidecar = newSidecar(); pair.right.adjustments = { ...sidecar.adjustments, exposure: .4 };
  sidecar.placementNeedsFit = true; sidecar.params.placementIsRight = true;
  sidecar.params.sceneLatitude.highlightPullBack = 2;
  const path = 'D:/photos/pair.spektrapair';
  const [item] = await captureExportFrames([path], { path, pair, sidecar, session: 'pair-session',
    pairInfo: { left: { width: 6000, height: 4000, available: true, metadata: {} },
      right: { width: 4000, height: 6000, available: true, metadata: {} } } }, catalog, ALL_FEATURES, true);
  expect(item).toBeDefined(); if (!item || 'error' in item) throw new Error('pair preparation failed');
  expect(item.frame.params.autoExposure).toBe(false);
  expect(item.frame.params.filmFormatMM).toBeCloseTo(37);
  expect(item.frame.scenePlacementSide).toBe('right');
  expect(item.frame.scenePlacement).toEqual({ ...latitudeRequest(sidecar.params.sceneLatitude), region: pairFitRegion(pair, true) });
  pair.left.exposureEV = 3; pair.left.print.brightnessStops = -2; pair.left.meteredEV = 2; pair.left.meteredFor = 'new-source';
  expect(item.frame.pair?.left?.exposureEV).toBe(0);
  expect(item.frame.pair?.left?.print?.brightnessStops).toBe(1.1);
  expect(item.frame.pair?.left).toMatchObject({ meteredEV: .7, meteredFor: 'opaque-left-source' });
  expect(await exportFrame(recipe(), item.frame, catalog, ['export_frame'])).toMatchObject({ kind: 'failed', message: expect.stringContaining('half-frame') });
  expect(fake.request).not.toHaveBeenCalled();
  await exportFrame(recipe(), item.frame, catalog, ['export_frame', 'open_pair']);
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ pair: item.frame.pair, params: { auto_exposure: false, overscan_pair: true }, scene_placement_side: 'right', scene_placement: item.frame.scenePlacement });
  fake.renderProof.mockResolvedValue({ width: 17, height: 12, data: new Uint8Array(17 * 12 * 4) });
  await renderProof(recipe(), item.frame, catalog, ['render_proof', 'open_pair'], 'srgb', 128, 9);
  expect(fake.renderProof.mock.calls[0]?.[0]).toMatchObject({ pair: item.frame.pair });
  await expect(renderProof(recipe(), item.frame, catalog, ['render_proof'], 'srgb', 128, 9)).rejects.toThrow('half-frame');
});

it('loads offline pair recipes once and refuses missing holes before writing', async () => {
  const pair = newPair('D:/photos'); pair.left = newHole('D:/photos/left.NEF');
  fake.pairLoad.mockResolvedValue(pair);
  const [item] = await captureExportFrames(['D:/photos/pair.spektrapair'], null, catalog, ALL_FEATURES, false);
  expect(item).toMatchObject({ error: expect.stringContaining('both half-frame') });
  expect(fake.pairLoad).toHaveBeenCalledOnce(); expect(fake.request).not.toHaveBeenCalled();
});

it('carries offline persisted hole meter readings into private export and proof snapshots', async () => {
  const pair = newPair('D:/photos'); pair.left = newHole('D:/photos/left.NEF'); pair.right = newHole('D:/photos/right.NEF');
  pair.left.meteredEV = -.6; pair.left.meteredFor = 'source-decode-geometry-method';
  fake.pairLoad.mockResolvedValue(pair);
  fake.probe.mockResolvedValue({ width: 900, height: 600, metadata: {}, pair_info: {
    left: { width: 600, height: 400, available: true, metadata: {} }, right: { width: 400, height: 600, available: true, metadata: {} },
  } });
  const [item] = await captureExportFrames(['D:/photos/offline.spektrapair'], null, catalog, ALL_FEATURES, false);
  if (!item || 'error' in item) throw new Error('offline pair preparation failed');
  pair.left.meteredEV = 5;
  await exportFrame(recipe(), item.frame, catalog, ['export_frame', 'open_pair']);
  expect(fake.request.mock.calls[0]?.[1]).toMatchObject({ source_path: 'D:/photos/offline.spektrapair', pair: { left: { meteredEV: -.6, meteredFor: 'source-decode-geometry-method' } } });
  fake.renderProof.mockResolvedValue({ width: 2, height: 2, data: new Uint8Array(16) });
  await renderProof(recipe(), item.frame, catalog, ['render_proof', 'open_pair'], 'srgb', 128, 1);
  expect(fake.renderProof.mock.calls[0]?.[0]).toMatchObject({ pair: { left: { meteredEV: -.6, meteredFor: 'source-decode-geometry-method' } } });
});

it("freezes Don't Apply Film Simulation and sends no_film only to a host that advertises it", async () => {
  const sidecar = structuredClone(newSidecar());
  sidecar.noFilm = true;
  const [item] = await captureExportFrames(['D:/photos/a.NEF'], { path: 'D:/photos/a.NEF', sidecar,
    session: 'editor', native: { width: 6000, height: 4000 } }, catalog, ALL_FEATURES, false);
  if (!item || !('frame' in item)) throw new Error('missing snapshot');
  expect(item.frame.noFilm).toBe(true);
  // A host that would ignore the unknown field writes the film print: refused, nothing sent.
  const refused = await exportFrame(recipe(), item.frame, catalog, ['export_frame'], { frameOptions: [] });
  expect(refused).toMatchObject({ kind: 'failed', message: expect.stringContaining('without film simulation') });
  expect(fake.request).not.toHaveBeenCalled();
  await expect(renderProof(recipe(), item.frame, catalog, ['render_proof'], 'srgb', 512, 3, { frameOptions: [] })).rejects.toThrow('without film simulation');
  // The Digital Intermediate is the film's negative: refused even where no_film is supported.
  const di = DEFAULT_RECIPES.find((r) => r.format === 'di')!;
  expect(await exportFrame(di, item.frame, catalog, ['export_frame', 'export_cineon'], { frameOptions: ['no-film'] }))
    .toMatchObject({ kind: 'failed', message: expect.stringContaining('Digital Intermediate') });
  await exportFrame(recipe(), item.frame, catalog, ['export_frame'], { frameOptions: ['no-film'] });
  expect(fake.request.mock.calls[0]![1].no_film).toBe(true);
  fake.renderProof.mockResolvedValue({ proof: { generation: 3 } });
  await renderProof(recipe(), item.frame, catalog, ['render_proof'], 'srgb', 512, 3, { frameOptions: ['no-film'] });
  expect(fake.renderProof.mock.calls[0]![0].no_film).toBe(true);
  // Off, the field is not sent at all, so an older host sees the request it always did.
  await exportFrame(recipe(), frame(), catalog, ['export_frame']);
  expect(JSON.parse(JSON.stringify(fake.request.mock.calls[1]![1]))).not.toHaveProperty('no_film');
});

it('reports export failures in Simplified Chinese when the interface is (1.3.4 Exporter.chineseDescription)', async () => {
  vi.stubGlobal('document', { documentElement: {} });
  const { setLanguage } = await import('../i18n');
  setLanguage('simplifiedChinese');
  try {
    expect(await exportFrame(recipe(), frame(), catalog, ['write_image']))
      .toMatchObject({ kind: 'failed', message: '此引擎不支持完整画面导出（export_frame），请更新引擎后再导出。' });
    await expect(renderProof(recipe(), frame(), catalog, ['export_frame'], 'srgb', 512, 1)).rejects.toThrow('此引擎不支持导出软打样');
  } finally { setLanguage('english'); vi.unstubAllGlobals(); }
});

it('freezes the grade identity for both the active editor and the other saved batch frames', async () => {
  const active = copyPhotoVariant(newSidecar(), 'v1', 'Day');
  const disk = copyPhotoVariant(newSidecar(), 'v2', 'Night');
  fake.sidecarLoad.mockResolvedValue(encodeSidecar(disk));
  const frames = await captureExportFrames(['current.ARW', 'other.ARW'], {
    path: 'current.ARW', sidecar: active, native: { width: 200, height: 100 },
  }, catalog, ALL_FEATURES, false);
  active.document!.variants[1]!.name = 'Later change';
  expect(frames.map((item) => 'frame' in item && item.frame.variant)).toEqual([
    { id: 'v1', name: 'Day' }, { id: 'v2', name: 'Night' },
  ]);
});
