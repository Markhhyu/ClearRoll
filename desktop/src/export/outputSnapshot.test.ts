import { describe, expect, it } from 'vitest';
import { createLocalAdjustment } from '@shared/localAdjust';
import { newHole, newPair } from '@shared/pair';
import { ALL_FEATURES, fullDelta } from '@shared/params';
import { copyPhotoVariant, newSidecar, type Sidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
import { captureExportFrames, type FrameToExport } from './exporter';
import { OutputSnapshot } from './outputSnapshot';
import { DEFAULT_RECIPES } from './recipes';

const catalog = new StockCatalog(stockData.stocks);
const versions = [1, 2];
const jpeg = DEFAULT_RECIPES[0]!;
const cineon = DEFAULT_RECIPES.find(r => r.format === 'di')!;

function photo() {
  const sidecar = structuredClone(newSidecar());
  sidecar.processVersion = 2;
  Object.assign(sidecar.params, {
    filmStock: 'kodak_vision3_50d', printStock: 'kodak_2383', scanFilm: false,
  });
  return sidecar;
}

// Supply dimensions and metadata so the real capture path needs no file or host.
async function capture(sidecar: Sidecar = photo()): Promise<FrameToExport> {
  const path = 'A.NEF';
  const [item] = await captureExportFrames([path], {
    path, sidecar, native: { width: 384, height: 256 }, metadata: {}, session: 'editor',
  }, catalog, ALL_FEATURES, false);
  if (!item || 'error' in item) throw new Error(item?.error ?? 'Missing frame');
  return item.frame;
}

describe('proof and delivery inputs', () => {
  it('keeps the queued conflict after re-selecting paper fixes the current photo', async () => {
    const sidecar = photo();
    sidecar.params.digitalIntermediate = true;
    const old = await capture(sidecar);
    const queued = new OutputSnapshot(old, jpeg);
    sidecar.params.digitalIntermediate = false;
    const fresh = await capture(sidecar);
    const current = new OutputSnapshot(fresh, jpeg);
    expect(fullDelta(old.params, old.gate, catalog).digital_intermediate).toBe(true);
    expect(fullDelta(fresh.params, fresh.gate, catalog).digital_intermediate).toBe(false);
    expect(current.changesSince(queued)).toEqual({ frame: ['params'], proof: [], exportOnly: [] });
    expect(current.conflicts(catalog, versions)).toEqual([]);
    expect(queued.conflicts(catalog, versions)).toEqual(['pv2-digital-intermediate']);
  });

  it('notices a different variant at the same path, and the same settings on a different photo', async () => {
    const sidecar = photo();
    const frame = await capture(sidecar);
    const original = new OutputSnapshot(frame, jpeg);
    const copy = await capture(copyPhotoVariant(sidecar, 'second', ''));
    expect(new OutputSnapshot(copy, jpeg).changesSince(original).frame).toEqual(['variant']);
    frame.path = 'B.NEF';
    expect(new OutputSnapshot(frame, jpeg).changesSince(original).frame).toEqual(['path']);
  });

  it('detaches nested edits, material pins and naming from both caller objects', async () => {
    const frame = await capture();
    frame.packs = { film: { id: 'film', version: '1.0.0' } };
    const recipe = structuredClone(jpeg);
    const original = new OutputSnapshot(frame, recipe);
    frame.packs.film!.version = '2.0.0';
    frame.adjustments.exposure += 1;
    frame.geometry = { ...frame.geometry, crop: { ...frame.geometry.crop, width: 0.5 } };
    frame.decode.temperature += 200;
    recipe.naming.tokens.pop();
    const diff = new OutputSnapshot(frame, recipe).changesSince(original);
    expect(diff.frame.sort()).toEqual(['adjustments', 'decode', 'geometry', 'packs']);
    expect(diff.exportOnly).toEqual(['naming']);
    expect(diff.proof).toEqual([]);
  });

  it('separates proof settings from compression, file conflicts and destination', async () => {
    const frame = await capture();
    const original = new OutputSnapshot(frame, jpeg);
    const changed = new OutputSnapshot(frame, {
      ...jpeg, longEdge: 1600, colorSpace: 'sRGB', quality: 75,
      existing: 'skip', folder: { kind: 'fixed', path: 'proofs' },
    });
    const diff = changed.changesSince(original);
    expect(diff.proof.sort()).toEqual(['colorSpace', 'longEdge']);
    expect(diff.exportOnly.sort()).toEqual(['existing', 'folder', 'quality']);
    expect(diff.frame).toEqual([]);
  });

  it('ignores interactive session IDs and resolves legacy defaults before comparison', async () => {
    const frame = await capture();
    const first = new OutputSnapshot({ ...frame, processVersion: undefined }, jpeg);
    const worker = new OutputSnapshot({ ...frame, processVersion: 1, session: undefined },
      { ...jpeg, id: 'copy', name: 'Copy', tiffCompression: 'none', embedsPreview: false });
    expect(worker.changesSince(first)).toEqual({ frame: [], proof: [], exportOnly: [] });
    expect(new OutputSnapshot(frame, jpeg).changesSince(first).frame).toEqual(['processVersion']);
  });

  it('finds a replacement for an undefined nested key even when the key count is unchanged', async () => {
    const frame = await capture();
    const first = new OutputSnapshot({ ...frame, scenePlacement: { old: undefined } }, jpeg);
    const next = new OutputSnapshot({ ...frame, scenePlacement: { offset: 1 } }, jpeg);
    expect(next.changesSince(first).frame).toEqual(['scenePlacement']);
    expect(first.changesSince(next).frame).toEqual(['scenePlacement']);
  });
});

describe('conflicts in the captured recipe', () => {
  it('uses PV1 when omitted and checks the receiving host again on retry', async () => {
    const frame = await capture();
    frame.params.digitalIntermediate = true;
    const queued = new OutputSnapshot(frame, jpeg);
    frame.params.digitalIntermediate = false;
    expect(queued.conflicts(catalog)).toEqual(['unsupported-version', 'pv2-digital-intermediate']);
    expect(queued.conflicts(catalog, versions)).toEqual(['pv2-digital-intermediate']);
    expect(new OutputSnapshot({ ...frame, processVersion: 99 }, jpeg).conflicts(catalog, [99])).toEqual(['unknown-version']);
    frame.params.digitalIntermediate = true;
    expect(new OutputSnapshot({ ...frame, processVersion: undefined }, jpeg).conflicts(catalog)).toEqual([]);
  });

  it.each(['bypass', 'scan', 'positive', 'feature off'])('does not mistake inactive DI for a conflict (%s)', async mode => {
    const frame = await capture();
    frame.params.digitalIntermediate = true;
    if (mode === 'bypass') frame.noFilm = true;
    if (mode === 'scan') frame.params.scanFilm = true;
    if (mode === 'positive') frame.params.filmStock = 'kodak_ektachrome_100';
    if (mode === 'feature off') frame.gate.digitalIntermediate = false;
    expect(new OutputSnapshot(frame, jpeg).conflicts(catalog, versions)).toEqual([]);
  });

  it('does not infer polarity from an unknown stock or a different pack version', async () => {
    const frame = await capture();
    frame.params.digitalIntermediate = true;
    const film = catalog.stock(frame.params.filmStock)!;
    frame.packs = { film: { id: 'film', version: '1' } };
    const snapshot = new OutputSnapshot(frame, jpeg);
    expect(snapshot.conflicts(new StockCatalog([]), versions)).toEqual(['unknown-film-type']);
    const installed = (version: string) => new StockCatalog([{ ...film, pack: { id: 'film', version } }]);
    expect(snapshot.conflicts(installed('2'), versions)).toEqual(['unknown-film-type']);
    expect(snapshot.conflicts(installed('1'), versions)).toEqual(['pv2-digital-intermediate']);
  });

  it('checks Cineon output even without a digital-intermediate marker', async () => {
    const frame = await capture();
    expect(frame.params.digitalIntermediate).toBe(false);
    expect(new OutputSnapshot(frame, cineon).conflicts(catalog, versions)).toEqual(['pv2-cineon']);
    frame.processVersion = 1;
    expect(new OutputSnapshot(frame, cineon).conflicts(catalog)).toEqual([]);
    frame.noFilm = true;
    frame.adjustments.local = [createLocalAdjustment('linear')];
    expect(new OutputSnapshot(frame, cineon).conflicts(catalog)).toEqual(['cineon-local-masks', 'no-film-cineon']);
  });

  it('flags a disabled Cineon export on PV1 without rejecting ordinary JPEG', async () => {
    const frame = await capture();
    frame.processVersion = 1;
    frame.gate.digitalIntermediate = false;
    expect(new OutputSnapshot(frame, cineon).conflicts(catalog)).toEqual(['cineon-export-disabled']);
    expect(new OutputSnapshot(frame, jpeg).conflicts(catalog)).toEqual([]);
  });

  it('checks a pair marker without visible edges and a two-source pair without a marker', async () => {
    const frame = await capture();
    frame.params.filmEdge.pair = true;
    expect(fullDelta(frame.params, frame.gate, catalog)).toMatchObject({ overscan_active: false, overscan_pair: true });
    expect(new OutputSnapshot(frame, jpeg).conflicts(catalog, versions)).toEqual(['pv2-pair']);
    frame.gate.overscan = false;
    expect(fullDelta(frame.params, frame.gate, catalog)).not.toHaveProperty('overscan_pair');
    expect(new OutputSnapshot(frame, jpeg).conflicts(catalog, versions)).toEqual([]);
    frame.params.filmEdge.pair = false;
    frame.pair = { ...newPair('pair'), left: newHole('A.NEF'), right: newHole('B.NEF') };
    expect(new OutputSnapshot(frame, jpeg).conflicts(catalog, versions)).toEqual(['pv2-pair']);
  });

  it('retains the desktop no-film refusal for a pair path or a disabled pair capability', async () => {
    const frame = await capture();
    frame.noFilm = true;
    frame.processVersion = 1;
    const pair = new OutputSnapshot({ ...frame, path: 'C.spektrapair' }, jpeg);
    expect(pair.conflicts(catalog)).toEqual(['no-film-pair']);
    frame.gate.overscan = false;
    frame.params.filmEdge.pair = true;
    expect(new OutputSnapshot(frame, jpeg).conflicts(catalog)).toEqual(['no-film-pair']);
  });
});
