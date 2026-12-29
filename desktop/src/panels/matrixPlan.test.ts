import { describe, expect, it } from 'vitest';
import { createDodgeBurnLayer, createLocalAdjustment, createMaskComponent } from '@shared/localAdjust';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { matrixIssue, matrixRecipe, matrixSelection, switchRow } from './matrixPlan';

const film = 'kodak_vision3_50d', left = 'kodak_2383', right = 'kodak_2393';
const catalog = new StockCatalog([film, 'portra', left, right].map((name, i) => ({
  id: name, name, stage: i < 2 ? 'filming' : 'printing', use: 'cine', type: 'negative', hasPreviewLUT: false,
  pack: i === 0 || i === 3 ? { id: name + '-pack', version: '2' } : undefined,
})));
const photo = (version: number, stops: number, stock = film) => {
  const sc = structuredClone(newSidecar());
  sc.processVersion = version;
  Object.assign(sc.params, { filmStock: stock, printStock: left, autoExposure: false,
    exposureBaselineEV: .25, exposureCompensationEV: -.5, printBrightnessStops: stops });
  sc.adjustments.exposure = 1;
  sc.decode.temperature = 6400;
  sc.geometry = { ...sc.geometry, flipH: true, quarterTurns: 1 };
  return sc;
};

describe('read-only print matrix', () => {
  it('keeps three trial rows independent of focus, filters, picks and permissions', () => {
    const start = matrixSelection({ source: 'A', current: 'B', visible: ['A', 'B', 'C', 'D'],
      gridMarks: ['C'], hiddenPicks: [] });
    expect(start.rows).toEqual(['A', 'B', 'C']);
    const after = matrixSelection({ source: 'A', current: 'C', visible: ['C', 'A'], gridMarks: ['C'], hiddenPicks: [] });
    expect(after).toMatchObject({ visible: 2, selected: 1, writable: 0, rows: null });
    const swapped = switchRow(start.rows!, 0, 'C');
    expect(swapped).toEqual(['C', 'B', 'A']);
    expect(switchRow(swapped, 2, 'D')).toEqual(['C', 'B', 'D']);
    expect(start.rows).toEqual(['A', 'B', 'C']);
  });

  it.each([1, 2])('changes only the two versioned materials on all three PV%i rows', version => {
    const rows = [photo(version, .25), photo(version, -.5), photo(version, 0, 'portra')];
    const before = structuredClone(rows);
    for (const [i, row] of rows.entries()) {
      expect(matrixIssue('shot-' + i, row, catalog, [1, 2], ALL_FEATURES)).toBeNull();
      for (const col of [0, 1] as const) {
        const actual = matrixRecipe(row, rows[0]!, col, catalog);
        const expected = structuredClone(before[i]!);
        expected.params.filmStock = film;
        expected.params.printStock = col ? right : left;
        expected.packs = { film: { id: film + '-pack', version: '2' } };
        if (col) expected.packs.print = { id: right + '-pack', version: '2' };
        expect(actual).toStrictEqual(expected);
      }
    }
    expect(rows).toStrictEqual(before);
  });

  it('keeps sampled brush edits but rejects every active edit that may load an additional model', () => {
    const a = photo(1, .25);
    const check = () => matrixIssue('A', a, catalog, [1, 2], ALL_FEATURES);
    for (const mode of ['clone', 'heal', 'smart', 'fast'] as const) {
      a.retouch = [{ id: 'spot', enabled: true, mode, seed: 7, feather: 0.2, source: [.1, .3],
        strokes: [{ points: [[.5, .5]], radius: .04 }] }];
      expect(check()).toBe(mode === 'clone' || mode === 'heal' ? null : 'localRetouch');
      a.retouch[0]!.protectSubject = true;
      expect(check()).toBe('localRetouch');
      a.retouch[0]!.enabled = false;
      expect(check()).toBeNull();
    }
  });

  it.each([1, 2])('rejects enabled subject masks only when the process can use them (PV%i)', version => {
    const a = photo(version, .25);
    const check = () => matrixIssue('A', a, catalog, [1, 2], ALL_FEATURES);
    const subject = { ...createLocalAdjustment('subject'), invert: true };
    delete subject.enabled;
    a.adjustments.local = [subject];
    expect(check()).toBe('subject');
    a.adjustments.local = [{ ...subject, enabled: false }, createLocalAdjustment('brush')];
    expect(check()).toBeNull();
    for (const op of ['union', 'intersect', 'subtract'] as const) {
      const components = [createMaskComponent('subject', op)];
      a.adjustments.local = [{ ...createLocalAdjustment('linear'), components }];
      expect(check()).toBe('subject');
      a.adjustments.local = [];
      for (const layer of [createDodgeBurnLayer('subject'), { ...createDodgeBurnLayer('radial'), components }]) {
        a.adjustments.dodgeBurn = [{ ...layer, ev: .25 }];
        expect(check()).toBe(version === 2 ? 'subject' : null);
        a.adjustments.dodgeBurn = [{ ...layer, ev: .25, enabled: false }, { ...layer, ev: 0 }];
        expect(check()).toBeNull();
      }
    }
  });

  it('rejects a missing column, different pack revision, an unsupported process and scan or bypass modes', () => {
    const a = photo(1, .25);
    const check = (row: typeof a) => matrixIssue('A', row, catalog, [1, 2], ALL_FEATURES);
    expect(matrixRecipe(a, a, 1, new StockCatalog(catalog.stocks.slice(0, 3)))).toBeNull();
    expect(check({ ...a, packs: { film: { id: film + '-pack', version: '1' } } })).toBe('material');
    expect(check({ ...a, processVersion: 11 })).toBe('unsupported');
    expect(check({ ...a, params: { ...a.params, scanFilm: true } })).toBe('unsupported');
    expect(check({ ...a, noFilm: true })).toBe('unsupported');
    expect(check({ ...a, placementNeedsFit: true })).toBe('unsupported');
    expect(check({ ...a, raw: { variants: [{}], activeVariantId: 'missing' } })).toBe('unsupported');
  });
});
