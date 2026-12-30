// Synthetic saved documents. Nothing in this study writes an edit.
import assert from 'node:assert/strict';
import { product, loadProduct } from './print_style.mjs';

const api = await loadProduct(process.argv[2]);
const { StockCatalog } = api.stocks;
const catalog = new StockCatalog(api.catalogRows);
const versions = [1, 2];
const film = 'kodak_vision3_50d', left = 'kodak_2383', right = 'kodak_2393', portra = 'kodak_portra_400';
const chosen = 0.75, exposure = 0.5946035575013605;
const clone = structuredClone;
const decode = api.sidecar.decodeSidecar;
const active = doc => doc.document.variants.find(v => v.id === 'live').recipe;
const layers = raw => [raw, raw.variants[1].recipe];
const kept = s => [s.params.exposureBaselineEV, s.params.exposureCompensationEV,
  s.adjustments.exposure, s.decode.temperature];

// Before: stops, negative baseline, old compensation, post exposure, custom K.
// D and C have equal EV sums. E and A have equal EV sums, too.
const cases = {
  A: [.25, 0, 0, 0, 5500],
  B: [-1, 1, .25, -.25, 4500],
  C: [0, .25, -.5, 1, 6400],
  D: [-.5, -.75, .5, -.5, 4200],
  E: [1.25, -.5, .5, .25, 7100],
};

function document(id, processVersion) {
  const [printBrightnessStops, exposureBaselineEV, exposureCompensationEV, exposure, temperature] = cases[id];
  const source = id === 'A';
  const recipe = inner => ({
    processVersion, state: { processed: {} }, decoder: 'libraw',
    params: { filmStock: film, printStock: left, autoExposure: false, scanFilm: false,
      digitalIntermediate: false, extendedDynamicRange: false, printBrightnessStops,
      exposureBaselineEV, exposureCompensationEV, yFilterShift: source ? 0 : inner ? -.25 : .125,
      mFilterShift: source ? 0 : inner ? .5 : -.125, printEffects: true,
      preflashExposure: source ? 0 : inner ? .01 : .02,
      future: { note: id } },
    adjustments: { enabled: true, exposure, temperature: source ? 10 : inner ? 11 : -7,
      local: source ? [] : [{ id, kind: 'radial', exposure: inner ? -.75 : .25 }],
      ...(processVersion === 2 && !source ? { dodgeBurn: [{ id, kind: 'radial', ev: inner ? -.25 : .5 }] } : {}) },
    decode: { whiteBalance: 'Custom', temperature, tint: source ? 0 : inner ? 3 : -9 },
    geometry: { quarterTurns: source ? 0 : inner ? 2 : 1, angle: source ? 0 : inner ? 3 : 6 },
    packs: { border: { id: 'border-' + id, version: '4' } },
  });
  return { ...recipe(false), _spkRevision: { stamp: id }, activeVariantId: 'live',
    variants: [{ id: 'other', recipe: recipe(false) }, { id: 'live', recipe: recipe(true) }],
    snapshots: [{ id: 'saved', variantId: 'live', createdAt: '2026-10-10T12:00:00Z', recipe: recipe(true) }] };
}

function patch(raw, params) {
  const result = clone(raw);
  for (const layer of layers(result)) Object.assign(layer.params, params);
  return result;
}

function material(raw, key, kind) {
  return { id: raw.params[key], ...(raw.packs[kind] ? { pack: raw.packs[kind] } : {}) };
}
const style = raw => ({ film: material(raw, 'filmStock', 'film'), paper: material(raw, 'printStock', 'print'),
  stops: raw.params.printBrightnessStops });

function wire(s, stocks) {
  const params = api.filmEdge.resolveFilmEdgeParams(s.params, s.geometry, null, stocks);
  return api.params.fullDelta(params, undefined, stocks);
}

// Independently construct the permitted complete document. The active view
// has different local edits, trim and geometry; copying the top over it fails.
function checkProjection(a, t, stocks) {
  const before = clone([a, t]);
  const [baseline, compensation, post, temperature] = kept(t);
  const version = t.processVersion;
  const wanted = clone(t.raw);
  const source = style(a.raw);
  for (const raw of layers(wanted)) {
    raw.params.filmStock = source.film.id;
    raw.params.printStock = source.paper.id;
    raw.params.printBrightnessStops = chosen;
    if (source.film.pack) raw.packs.film = clone(source.film.pack); else delete raw.packs.film;
    if (source.paper.pack) raw.packs.print = clone(source.paper.pack); else delete raw.packs.print;
  }
  const comparison = api.printStyle.comparePrintStyle(a, t, versions, stocks);
  assert.deepEqual(comparison, { before: style(t.raw), after: source, version,
    kept: { baseline, compensation, exposure: post, temperature } });
  const projected = api.recipeProjection.previewPrintRecipe(a, t, versions);
  assert.deepEqual(projected, wanted);
  const next = decode(projected);
  for (const [old, fresh, inner] of [[t, next, false], [active(t), active(next), true]]) {
    assert.equal(fresh.processVersion, version);
    assert.deepEqual(kept(fresh), [baseline, compensation, post, temperature]);
    const actual = wire(fresh, stocks);
    assert.deepEqual(actual, { ...wire(old, stocks), film_stock: source.film.id,
      print_stock: source.paper.id, print_exposure: exposure });
    assert.deepEqual([actual.exposure_baseline_ev, actual.exposure_compensation_ev,
      actual.auto_exposure, actual.scan_film, actual.extended_dynamic_range, actual.y_filter_shift,
      actual.m_filter_shift, actual.filter_shift_scale, actual.preflash_exposure],
    [baseline, compensation, false, false, false, inner ? -.25 : .125, inner ? .5 : -.125, 40, inner ? .01 : .02]);
    assert.deepEqual(api.whiteBalance.decodeWire(fresh.decode, true), {
      white_balance: { mode: 'custom', temperature_k: temperature, tint: inner ? 3 : -9 },
    });
    const grade = api.adjustments.gradeRequest(fresh.adjustments, version);
    assert.deepEqual(grade, api.adjustments.gradeRequest(old.adjustments, version));
    const g = grade.adjustments;
    assert.deepEqual([g.exposure, g.temperature, g.localAdjustments[0].exposure,
      g.opticalDodgeBurn?.[0].ev], [post, inner ? 11 : -7, inner ? -.75 : .25,
      version === 2 ? (inner ? -.25 : .5) : undefined]);
  }
  assert.equal(api.recipeProjection.previewPrintRecipe(a, next, versions), null);
  assert.deepEqual(api.printStyle.comparePrintStyle(a, next, versions, stocks),
    { ...comparison, before: source });
  assert.deepEqual(next.raw, wanted);
  assert.deepEqual([a, t], before);
  return next;
}

function checkCopies(a, t, id) {
  const [start, ...fields] = cases[id];
  const copy = groups => {
    const x = api.clipboard.applyClip({ settings: a, sourceName: 'A', groups }, t);
    return [x.params.printStock, x.params.printBrightnessStops, ...kept(x)];
  };
  assert.deepEqual(copy(api.clipboard.DEFAULT_CLIPBOARD_GROUPS), [right, chosen, 0, 0, 0, 5500]);
  assert.deepEqual(copy(['filmAndPaper']), [right, start, ...fields]);
  assert.deepEqual(copy(['filmAndPaper', 'exposure']), [right, chosen, 0, 0, fields[2], fields[3]]);
}

// The pack entries are synthetic additions, not bundled assets or installed packs.
const pins = { film: { id: 'test-film', version: '3' }, print: { id: 'test-print', version: '7' } };
const custom = new StockCatalog([...catalog.stocks,
  { ...catalog.stock(film), id: 'test-film-stock', pack: pins.film },
  { ...catalog.stock(right), id: 'test-print-stock', pack: pins.print }]);
function packed(raw) {
  const result = patch(raw, { filmStock: 'test-film-stock', printStock: 'test-print-stock' });
  for (const layer of layers(result)) Object.assign(layer.packs, clone(pins));
  return result;
}

function refusals(a, c, v) {
  const issues = {};
  function refuse(label, source, target, issue, book = catalog) {
    const pair = [decode(source), decode(target)];
    const before = clone(pair);
    assert.deepEqual(api.printStyle.comparePrintStyle(...pair, versions, book), { issue }, label);
    assert.deepEqual(pair, before);
    issues[label] = issue;
  }
  refuse('wrongPV', a, document('C', 3 - v), 'version');
  refuse('directScan', a, patch(c, { scanFilm: true }), 'process');
  refuse('autoSource', patch(a, { autoExposure: true }), c, 'manual');
  refuse('mixedChemistry', a, patch(c, { printStock: 'ilford_multigrade_iv_rc' }), 'process');
  refuse('wrongRole', a, patch(c, { filmStock: right }), 'material');
  refuse('clamped', patch(a, { printBrightnessStops: 7 }), c, 'variant');
  refuse('missingPack', packed(a), c, 'material');
  const stale = packed(c);
  stale.variants[1].recipe.packs.print.version = '6';
  refuse('staleActivePin', a, stale, 'material', custom);
  const mismatch = clone(c);
  mismatch.variants[1].recipe.params.exposureBaselineEV = -.5;
  refuse('activeConflict', a, mismatch, 'variant');

  // Projection alone can succeed even though the effective request changes.
  for (const [stock, old, on] of [[film, portra, false], [portra, film, true]]) {
    const source = patch(a, { filmStock: stock });
    const target = patch(c, { filmStock: old, extendedDynamicRange: true });
    const t = decode(target);
    const n = decode(api.recipeProjection.previewPrintRecipe(decode(source), t, versions));
    assert.equal(n.params.extendedDynamicRange, true);
    assert.deepEqual([wire(t, catalog).extended_dynamic_range, wire(n, catalog).extended_dynamic_range], [!on, on]);
    const issue = on ? 'edrOn' : 'edrOff';
    refuse(issue, source, target, issue);
  }
  for (const [format, issue] of [['135', 'edgeText'], ['120_6x6', 'edgeFormat']]) {
    const target = patch(c, { filmStock: portra });
    target.variants[1].recipe.params.filmEdge = { active: true, format, edgeText: 'unchanged' };
    const t = decode(target);
    const n = decode(api.recipeProjection.previewPrintRecipe(decode(a), t, versions));
    assert.deepEqual(active(n).params.filmEdge, active(t).params.filmEdge);
    assert.deepEqual([wire(active(t), catalog).overscan_edge_text, wire(active(n), catalog).overscan_edge_text],
      ['KODAK PORTRA 400', 'EASTMAN 5203']);
    refuse(issue, a, target, issue);
  }
  return issues;
}

const summary = [];
for (const version of versions) {
  const opening = document('A', version);
  const a = patch(opening, { printStock: right, printBrightnessStops: cases.A[0] + .5 });
  const group = Object.keys(cases);
  const photos = Object.fromEntries(group.map(id => [id, decode(id === 'A' ? a : document(id, version))]));
  const originals = clone(photos);
  assert.equal(photos.A.processVersion, version);
  assert.deepEqual(kept(photos.A), [0, 0, 0, 5500]);
  assert.deepEqual(style(photos.A.raw), { film: { id: film }, paper: { id: right }, stops: chosen });
  const scope = ids => api.photoScope.previewPhotoScope({ group: ids, picked: ids,
    visible: ids.filter(x => x !== 'B').reverse(), current: 'C', source: 'A' });
  assert.deepEqual(scope(['A', 'B', 'C']).syncTargets, ['C']);
  const { syncTargets, hiddenPicks } = scope(group);
  assert.deepEqual(hiddenPicks, ['B']);
  assert.deepEqual(syncTargets, ['C', 'D', 'E']);
  const rows = [];
  for (const id of syncTargets) {
    const t = photos[id], start = cases[id][0];
    assert.equal(t.processVersion, version);
    assert.deepEqual(style(t.raw), { film: { id: film }, paper: { id: left }, stops: start });
    assert.deepEqual(kept(t), cases[id].slice(1));
    const n = checkProjection(photos.A, t, catalog);
    checkCopies(photos.A, t, id);
    const absolute = n.params.printBrightnessStops;
    assert.notEqual(absolute, start + .5);
    assert.equal(absolute === start + .75, id === 'C');
    rows.push({ id, start, absolute, relative: start + .5, addedAbsolute: start + .75,
      kept: kept(n), printExposure: wire(n, catalog).print_exposure });
  }
  assert.deepEqual(rows.map(r => r.absolute), [.75, .75, .75]);
  checkProjection(decode(packed(a)), photos.C, custom);
  checkProjection(photos.A, decode(packed(photos.C.raw)), custom);
  const rejected = refusals(a, photos.C.raw, version);
  assert.equal(Object.keys(rejected).length, 13);
  assert.deepEqual(photos, originals);
  summary.push({ version, hiddenPicks, rows, rejected });
}
console.log(JSON.stringify({ product, syntheticRecipesOnly: summary }, null, 2));
