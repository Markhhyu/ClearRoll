import { expect, it } from 'vitest';
import { applyClip, CLIPBOARD_GROUPS, DEFAULT_CLIPBOARD_GROUPS, type ClipboardGroup } from './clipboard';
import { resolveFilmEdgeParams } from './filmEdge';
import { fullDelta } from './params';
import { comparePrintStyle } from './printStyle';
import { previewPrintRecipe } from './recipeProjection';
import { decodeSidecar, type Sidecar } from './sidecar';
import { StockCatalog } from './stocks';

const film = 'kodak_vision3_50d', left = 'kodak_2383', right = 'kodak_2393';
const versions = [1, 2], portra = 'kodak_portra_400';
const catalog = new StockCatalog([film, portra, left, right].map((id, i) => ({
  id, name: i < 2 ? 'Negative' : 'Print', stage: i < 2 ? 'filming' : 'printing',
  type: i < 2 ? 'negative' : 'paper', use: 'cine', hasPreviewLUT: false,
})));
const photo = (version: number, source: boolean) => decodeSidecar({
  processVersion: version, params: {
    filmStock: film, printStock: source ? right : left, printBrightnessStops: source ? .25 + .5 : 0,
    scanFilm: false, digitalIntermediate: false, extendedDynamicRange: false, autoExposure: false,
    exposureBaselineEV: source ? 0 : .25, exposureCompensationEV: source ? 0 : -.5,
  },
  adjustments: { exposure: source ? 0 : 1, temperature: source ? 10 : -7 },
  decode: { whiteBalance: 'Custom', temperature: source ? 5500 : 6400 },
});
const values = (s: Sidecar) => [s.params.printStock, s.params.printBrightnessStops, s.params.exposureBaselineEV,
  s.params.exposureCompensationEV, s.adjustments.exposure, s.decode.temperature];

it.each([1, 2])('ordinary clipboard groups cannot isolate a print exposure on PV%i', version => {
  const settings = photo(version, true), target = photo(version, false);
  const copy = (groups: ClipboardGroup[]) => applyClip({ settings, groups, sourceName: 'A' }, target);
  expect(values(copy([...DEFAULT_CLIPBOARD_GROUPS]))).toEqual([right, .75, 0, 0, 0, 5500]);
  expect(values(copy(['filmAndPaper']))).toEqual([right, 0, .25, -.5, 1, 6400]);
  expect(values(copy(['filmAndPaper', 'exposure']))).toEqual([right, .75, 0, 0, 1, 6400]);
  const count = 2 ** CLIPBOARD_GROUPS.length - 1;
  let print = 0, exposure = 0, exact = 0;
  for (let bits = 1; bits <= count; bits++) {
    const actual = copy(CLIPBOARD_GROUPS.filter((_, i) => bits & (1 << i)));
    const p = actual.params;
    if (p.filmStock !== film || p.printStock !== right) continue;
    print++;
    if (p.printBrightnessStops !== .75) continue;
    exposure++;
    if (p.exposureBaselineEV === .25 && p.exposureCompensationEV === -.5 &&
        actual.adjustments.exposure === 1 && actual.decode.temperature === 6400) exact++;
  }
  expect({ count, print, exposure, exact }).toEqual({ count: 8191, print: 4096, exposure: 2048, exact: 0 });
});

it.each(versions)('projects an absolute exposure, preserving the saved views independently on PV%i', version => {
  const source = photo(version, true);
  const current = photo(version, false);
  const recipe = { ...current.raw, state: { processed: {} }, future: 'preserve',
    geometry: { quarterTurns: 1, angle: 6 }, packs: { border: { id: 'border', version: '8' } },
    adjustments: { ...current.adjustments, local: [{ kind: 'subject', additional: 123 }] } };
  const other = { id: 'other', recipe: { future: true, processVersion: 99 } };
  const raw = { ...recipe, variants: [other, { id: 'own', label: 'keep', recipe }],
    activeVariantId: 'own', snapshots: [{ id: 'snap', recipe }], _spkRevision: { stamp: 'c' } };
  const target = decodeSidecar(raw);
  const untouched = structuredClone([source, target]);
  const params = { ...current.raw.params as object, printStock: right, printBrightnessStops: .75 };
  const result = previewPrintRecipe(source, target, versions)!;
  expect(result).toStrictEqual({ ...raw, params, variants: [other, { id: 'own', label: 'keep', recipe: { ...recipe, params } }] });
  const next = decodeSidecar(result);
  expect(values(next)).toEqual([right, .75, .25, -.5, 1, 6400]);
  expect(next.adjustments.temperature).toBe(-7);
  expect(fullDelta(next.params)).toEqual({ ...fullDelta(target.params),
    print_stock: right, print_exposure: 2 ** -.75 });
  expect(comparePrintStyle(source, target, versions, catalog)).toStrictEqual({
    before: { film: { id: film }, paper: { id: left }, stops: 0 },
    after: { film: { id: film }, paper: { id: right }, stops: .75 },
    version, kept: { baseline: .25, compensation: -.5, exposure: 1, temperature: 6400 },
  });
  expect([source, target]).toStrictEqual(untouched);
  expect(previewPrintRecipe(source, next, versions)).toBeNull();
  const again = decodeSidecar({ ...current.raw, params: { ...current.params,
    exposureBaselineEV: -.5, exposureCompensationEV: .5, printBrightnessStops: -.5 } });
  expect(values(decodeSidecar(previewPrintRecipe(source, again, versions)))).toEqual([right, .75, -.5, .5, 1, 6400]);
});

it('refuses a change of effective EDR in either direction even with an unchanged switch', () => {
  const source = photo(1, true), current = photo(1, false);
  const target = (stock: string) => decodeSidecar({ ...current.raw, params: { ...current.params, filmStock: stock, extendedDynamicRange: true } });
  expect(comparePrintStyle(source, target(portra), versions, catalog)).toEqual({ issue: 'edrOff' });
  expect(comparePrintStyle(target(portra), target(film), versions, catalog)).toEqual({ issue: 'edrOn' });
});

it('refuses incompatible modes, different process versions or a conflicting active recipe without normalising them', () => {
  const source = photo(2, true), current = photo(2, false);
  const check = (target: Sidecar, c = catalog) => comparePrintStyle(source, target, versions, c);
  for (const params of [{ scanFilm: true }, { digitalIntermediate: true }, { autoExposure: true }]) {
    expect(check({ ...current, params: { ...current.params, ...params } })).toHaveProperty('issue');
  }
  for (const target of [photo(1, false), { ...current, noFilm: true }, { ...current, curatedLookId: 'builtin:film' },
    { ...current, processVersion: 12 }, { ...current, placementNeedsFit: true }]) expect(check(target)).toHaveProperty('issue');
  for (const changes of [{ type: 'positive' }, { monochrome: true }, { stage: 'printing' }]) {
    expect(check(current, new StockCatalog(catalog.stocks.map(s => s.id === film ? { ...s, ...changes } : s)))).toHaveProperty('issue');
  }
  const different = decodeSidecar({ ...current.raw, activeVariantId: 'v', variants: [{ id: 'v', recipe: source.raw }] });
  expect(check(different)).toEqual({ issue: 'variant' });
});

it('requires matching material ids and intact version pins even when labels are identical', () => {
  const source = photo(1, true), target = photo(1, false);
  const print = { id: 'custom-paper', version: '2' }, negative = { id: 'custom-film', version: '9' };
  const c = new StockCatalog(catalog.stocks.map(s => ({ ...s, pack: s.id === right ? print : s.id === film ? negative : undefined })));
  const pinned = decodeSidecar({ ...source.raw, packs: { print, film: negative } });
  const other = decodeSidecar({ ...target.raw, packs: { film: negative } });
  const selected = comparePrintStyle(pinned, other, versions, c);
  expect(selected).toMatchObject({ after: { film: { id: film, pack: negative }, paper: { id: right, pack: print } } });
  expect(previewPrintRecipe(pinned, other, versions)?.packs).toEqual({ film: negative, print });
  for (const item of [null, {}, { id: print.id }, { ...print, version: '1' }, { ...print, id: 'other' }]) {
    const bad = decodeSidecar({ ...source.raw, packs: { print: item, film: negative } });
    expect(comparePrintStyle(bad, other, versions, c)).toEqual({ issue: 'material' });
  }
  for (const [a, b, stocks] of [[source, target, c], [pinned, other, catalog],
    [source, target, new StockCatalog([])]] as const) {
    expect(comparePrintStyle(a, b, versions, stocks)).toEqual({ issue: 'material' });
  }
  const broken = decodeSidecar({ ...target.raw, packs: { film: { id: 'lost' } } });
  expect(comparePrintStyle(source, broken, versions, catalog)).toEqual({ issue: 'material' });
});

it('does not present compatibility defaults or clamped print exposure as saved choices', () => {
  const source = photo(1, true), target = photo(1, false);
  const corrupt = [
    { noFilm: 'yes' }, { curatedLookId: 'unknown' }, { placementNeedsFit: 1 },
    { adjustments: { exposure: '1' } }, { decode: { temperature: '6400' } },
    ...[{ scanFilm: 1 }, { digitalIntermediate: 'on' }, { extendedDynamicRange: 'off' },
      { exposureBaselineEV: null }, { exposureCompensationEV: '0' }, { printBrightnessStops: 7 },
      { printBrightnessStops: '0.5' }, { printStock: null }, { filmStock: [] },
    ].map(patch => ({ params: { ...target.raw.params as object, ...patch } })),
  ];
  for (const patch of corrupt) {
    const bad = decodeSidecar({ ...target.raw, ...patch });
    expect(comparePrintStyle(source, bad, versions, catalog), JSON.stringify(patch)).toHaveProperty('issue');
    expect(comparePrintStyle(bad, source, versions, catalog), JSON.stringify(patch)).toHaveProperty('issue');
  }
});

it('preserves an omitted active id and refuses implicit changes inside the chosen legacy variant', () => {
  const source = photo(1, true), current = photo(1, false);
  const raw = { ...current.raw, variants: [{ id: 'legacy', recipe: current.raw }] };
  const projected = previewPrintRecipe(source, decodeSidecar(raw), versions)!;
  expect.soft(projected).not.toHaveProperty('activeVariantId');
  const target = { ...current.raw, params: { ...current.params, filmStock: portra, autoExposureMethod: 'balanced' } };
  const partial = { ...current.raw.params as Record<string, unknown> };
  delete partial.filmStock;
  const recipe = { ...current.raw, params: partial };
  const old = decodeSidecar({ ...target, variants: [{ id: 'legacy', recipe }] });
  expect(old.document?.variants[0]?.recipe.params).toMatchObject({ filmStock: portra, autoExposureMethod: 'balanced' });
  expect(comparePrintStyle(source, old, versions, catalog)).toHaveProperty('issue');
});

it.each([['120_6x6', 'edgeFormat'], ['135', 'edgeText']])('protects the resolved frame edge in %s', (format, issue) => {
  const c = new StockCatalog(catalog.stocks.map(s => ({ ...s, formats:
    s.id === film ? ['16mm', 'super8', '35mm_motion'] : ['135', '120'] })));
  const source = photo(2, true), current = photo(2, false);
  const target = decodeSidecar({ ...current.raw, params: { ...current.params, filmStock: portra, filmEdge: {
    ...current.params.filmEdge, active: true, format, edgeText: 'stored',
  } } });
  const next = decodeSidecar(previewPrintRecipe(source, target, versions));
  const wire = (s: Sidecar) => fullDelta(resolveFilmEdgeParams(s.params, s.geometry, null, c), undefined, c);
  expect(wire(next).overscan_edge_text).toBe('EASTMAN 5203');
  expect(wire(target).overscan_edge_text).not.toBe(wire(next).overscan_edge_text);
  expect(comparePrintStyle(source, target, versions, c)).toEqual({ issue });
  const hidden = decodeSidecar({ ...target.raw, params: { ...target.params, filmEdge: current.params.filmEdge },
    activeVariantId: 'edge', variants: [{ id: 'edge', recipe: target.raw }] });
  expect(comparePrintStyle(source, hidden, versions, c)).toEqual({ issue });
  const sameFilm = decodeSidecar({ ...source.raw, params: { ...source.params, filmStock: portra } });
  expect(comparePrintStyle(sameFilm, target, versions, c)).toMatchObject({ after: { paper: { id: right }, stops: .75 } });
});
