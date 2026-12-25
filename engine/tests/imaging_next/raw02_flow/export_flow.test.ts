// RAW-02 preview/export request evidence, including DI and half-frame bounds.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { newHole, newPair, pairSnapshotFor } from '@shared/pair';
import { StockCatalog } from '@shared/stocks';
import type * as PlatformModule from '../../../../desktop/src/platform';
import { DEFAULT_RECIPES, type ExportRecipe } from '../../../../desktop/src/export/recipes';
import {
  captureExportFrames, exportFrame, renderProof, type FrameToExport,
} from '../../../../desktop/src/export/exporter';
import stockData from '../../../../assets/FilmStocks/StockCatalog.json';

const fake = vi.hoisted(() => ({
  request: vi.fn(), renderProof: vi.fn(), open: vi.fn(), close: vi.fn(), probe: vi.fn(),
  sidecarLoad: vi.fn(), ensureDir: vi.fn(), pathExists: vi.fn(), log: vi.fn(), pairLoad: vi.fn(),
  profileRoots: vi.fn(),
}));

vi.mock('../../../../desktop/src/ports/exportHost', () => ({
  exportHostPort: () => ({
    endpoint: () => ({ request: fake.request }), renderProof: fake.renderProof,
    open: fake.open, close: fake.close, probe: fake.probe,
  }),
}));
vi.mock('../../../../desktop/src/ports/packs', () => ({ packPort: () => ({ profileRoots: fake.profileRoots }) }));
vi.mock('../../../../desktop/src/platform', async (original) => ({
  ...(await original<typeof PlatformModule>()), platform: () => fake,
}));

const catalog = new StockCatalog(stockData.stocks);
const recipe = (): ExportRecipe => structuredClone(DEFAULT_RECIPES[0]!);
function frame(overrides: Partial<FrameToExport> = {}): FrameToExport {
  const sidecar = structuredClone(newSidecar());
  return {
    path: 'D:/photos/a.NEF', session: 'editor', params: sidecar.params, noFilm: false,
    decode: sidecar.decode, geometry: sidecar.geometry, filmGeometry: sidecar.geometry,
    filmSourceGeometry: GEOMETRY_DEFAULT, adjustments: sidecar.adjustments,
    gate: structuredClone(ALL_FEATURES), native: { width: 6000, height: 4000 },
    ...overrides,
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  fake.profileRoots.mockResolvedValue([]);
  fake.ensureDir.mockResolvedValue(undefined);
  fake.pathExists.mockResolvedValue(false);
  fake.sidecarLoad.mockResolvedValue(null);
  fake.pairLoad.mockResolvedValue(null);
  fake.probe.mockResolvedValue({ width: 6000, height: 4000, metadata: {} });
  fake.request.mockImplementation(async (_method: string, request: { path: string }) => ({
    result: { path: request.path, width: 3000, height: 2000, timings_ms: {} },
    payload: new Uint8Array(),
  }));
  fake.renderProof.mockResolvedValue({ width: 512, height: 512, data: new Uint8Array(512 * 512 * 4), proof: { generation: 1 } });
});

describe('RAW-02 PV2 preview and export', () => {
  it('sends the same PV2 process version and frozen recipe to proof and export', async () => {
    const lookLut = { id: 'org.example.look', version: '1.0.0', strength: 37 };
    const f = frame({ processVersion: 2, adjustments: { ...newSidecar().adjustments, lookLut } });
    const r = recipe();
    const control = { processVersions: [1, 2] };
    const out = await exportFrame(r, f, catalog, ['export_frame'], control);
    expect(out).toMatchObject({ kind: 'written' });
    await renderProof(r, f, catalog, ['render_proof'], 'srgb', 512, 1, control);
    const exportRequest = fake.request.mock.calls[0]![1] as Record<string, unknown>;
    const proofRequest = fake.renderProof.mock.calls[0]![0] as Record<string, unknown>;
    expect(exportRequest).toMatchObject({ process_version: 2, look_lut: lookLut });
    expect(proofRequest).toMatchObject({ process_version: 2, look_lut: lookLut });
    expect(proofRequest.params).toEqual(exportRequest.params);
    expect(proofRequest.decode).toEqual(exportRequest.decode);
    expect(proofRequest.adjustments).toEqual(exportRequest.adjustments);
  });

  it('rejects PV2 proof and export before host work on a PV1-only host', async () => {
    const f = frame({ processVersion: 2 });
    const r = recipe();
    const worker = { request: vi.fn() };
    expect(await exportFrame(r, f, catalog, ['export_frame'], { processVersions: [1], transport: worker }))
      .toMatchObject({ kind: 'failed', message: expect.stringMatching(/process version/i) });
    await expect(renderProof(r, f, catalog, ['render_proof'], 'srgb', 512, 1, { processVersions: [1] }))
      .rejects.toThrow(/process version/i);
    expect(worker.request).not.toHaveBeenCalled();
    expect(fake.renderProof).not.toHaveBeenCalled();
    expect(fake.ensureDir).not.toHaveBeenCalled();
  });
});

describe('RAW-02 DI and half-frame export boundaries', () => {
  it('keeps PV1 Digital Intermediate and half-frame exports on their supported paths', async () => {
    const diFrame = frame({ processVersion: 1 });
    diFrame.params = { ...diFrame.params, digitalIntermediate: true };
    const di = { ...recipe(), format: 'di' as const };
    expect(await exportFrame(di, diFrame, catalog, ['export_cineon'], { processVersions: [1, 2] }))
      .toMatchObject({ kind: 'written' });
    expect(fake.request).toHaveBeenLastCalledWith('export_cineon',
      expect.objectContaining({ process_version: 1 }), expect.anything());

    const pair = newPair('D:/photos');
    pair.left = newHole('D:/photos/left.NEF');
    pair.right = newHole('D:/photos/right.NEF');
    const pairFrame = frame({
      processVersion: 1, path: 'D:/photos/pair.spektrapair',
      pair: pairSnapshotFor(pair, newSidecar().params),
    });
    expect(await exportFrame(recipe(), pairFrame, catalog, ['export_frame', 'open_pair'], { processVersions: [1, 2] }))
      .toMatchObject({ kind: 'written' });
    expect(fake.request).toHaveBeenLastCalledWith('export_frame',
      expect.objectContaining({ process_version: 1 }), expect.anything());
  });

  it('reproduces a PV2 Digital Intermediate reaching the host dispatcher', async () => {
    const f = frame({ processVersion: 2 });
    f.params = { ...f.params, digitalIntermediate: true };
    const di = { ...recipe(), format: 'di' as const };
    expect(await exportFrame(di, f, catalog, ['export_cineon'], { processVersions: [1, 2] }))
      .toMatchObject({ kind: 'written' });
    expect(fake.request).toHaveBeenCalledWith('export_cineon',
      expect.objectContaining({ process_version: 2, params: expect.objectContaining({ digital_intermediate: true }) }),
      expect.anything());
  });

  it.fails('refuses a PV2 Digital Intermediate before host dispatch', async () => {
    const f = frame({ processVersion: 2 });
    f.params = { ...f.params, digitalIntermediate: true };
    const di = { ...recipe(), format: 'di' as const };
    const out = await exportFrame(di, f, catalog, ['export_cineon'], { processVersions: [1, 2] });
    expect(out).toMatchObject({ kind: 'failed', message: expect.stringMatching(/process version|Digital Intermediate|PV2/i) });
    expect(fake.request).not.toHaveBeenCalled();
  });

  it('reproduces a PV2 half-frame pair reaching the host dispatcher', async () => {
    const pair = newPair('D:/photos');
    pair.left = newHole('D:/photos/left.NEF');
    pair.right = newHole('D:/photos/right.NEF');
    const f = frame({
      processVersion: 2, path: 'D:/photos/pair.spektrapair',
      pair: pairSnapshotFor(pair, newSidecar().params),
    });
    expect(await exportFrame(recipe(), f, catalog, ['export_frame', 'open_pair'], { processVersions: [1, 2] }))
      .toMatchObject({ kind: 'written' });
    expect(fake.request).toHaveBeenCalledWith('export_frame',
      expect.objectContaining({ process_version: 2 }), expect.anything());
  });

  it.fails('refuses a PV2 half-frame pair before host dispatch', async () => {
    const pair = newPair('D:/photos');
    pair.left = newHole('D:/photos/left.NEF');
    pair.right = newHole('D:/photos/right.NEF');
    const f = frame({
      processVersion: 2, path: 'D:/photos/pair.spektrapair',
      pair: pairSnapshotFor(pair, newSidecar().params),
    });
    const out = await exportFrame(recipe(), f, catalog, ['export_frame', 'open_pair'], { processVersions: [1, 2] });
    expect(out).toMatchObject({ kind: 'failed', message: expect.stringMatching(/process version|half-frame|PV2/i) });
    expect(fake.request).not.toHaveBeenCalled();
  });

  it('refuses masked DI before starting host or file work', async () => {
    const f = frame({ processVersion: 1 });
    f.params = { ...f.params, digitalIntermediate: true };
    f.adjustments = { ...f.adjustments, local: [{ kind: 'linear', x0: 0.25, y0: 0.5, x1: 0.75, y1: 0.5, feather: 0.6, exposure: 0.5 }] };
    const di = { ...recipe(), format: 'di' as const };
    expect(await exportFrame(di, f, catalog, ['export_cineon'], { processVersions: [1, 2] }))
      .toMatchObject({ kind: 'failed', message: expect.stringContaining('local masks') });
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.ensureDir).not.toHaveBeenCalled();
  });
});
