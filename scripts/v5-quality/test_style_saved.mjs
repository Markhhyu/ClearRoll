// Recheck the saved recipes in local evidence without launching the desktop.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { loadProduct } from './print_style.mjs';
import { project } from './style_proof.mjs';

const [run, lab] = process.argv.slice(2);
const data = JSON.parse(readFileSync(join(run, 'report.json'), 'utf8'));
assert.equal(data.ok, true);
assert.equal(data.cases.length, 8);
const api = await loadProduct(lab);
const catalog = new api.stocks.StockCatalog(api.catalogRows);
const check = (a, t, end) => project(api, a, t, [1, 2], end);
const source = data.original, target = data.prior;
const patch = check(source, target);
assert.deepEqual(data.patch, patch);
for (const row of data.cases) {
  if (['U16', 'W16', 'K16'].includes(row.id)) {
    assert.throws(() => check(source, target, row.saved));
  } else {
    assert.deepEqual(check(source, target, row.saved), patch);
  }
}
for (const change of [
  r => { r.params.exposureBaselineEV = 0; r.params.exposureCompensationEV = 0; },
  r => { r.decode.temperature = 5500; },
  r => { r.adjustments.exposure = 0; },
  r => { r.params.printBrightnessStops = 1.75; },
  r => { r.processVersion = 2; },
]) {
  const candidate = structuredClone(data.applied);
  change(candidate.raw);
  assert.throws(() => check(source, target, candidate));
}
console.log('Saved recipes: 5 valid deliveries, 3 deliberate controls, 5 mutations rejected');

// This exact capture has four initial exports and four single controls.
// Match live frames to saved values. The raw member may still be the
// pre-save edit document even when the live token has advanced.
const states = data.states;
assert.equal(states.length, 45);
const stamp = s => s.doc.raw._spkRevision.stamp;
function content(s) {
  // sidecar.ts omits an empty held crop on write and decodes it as null.
  const { raw, heldCrop = null, ...other } = s.doc;
  assert.equal(heldCrop, null);
  return other;
}
const base = content(states[7]);
assert.deepEqual(content(states[6]), base);
assert.deepEqual(content(states[9]), content(states[10]));
assert.deepEqual(content(states[40]), content(states[41]));
assert.equal(content(states[1]).params.printStock, 'kodak_2393');
assert.equal(content(states[1]).params.printBrightnessStops, .75);
assert.notEqual(states[1].sel, states[7].sel);
assert.deepEqual(states[1].size, { width: 1200, height: 800 });
for (const [before, after] of [[7, 9], [20, 22], [26, 28], [32, 34], [38, 40]]) {
  // Both states in each pair were captured by one application instance.
  assert.ok(stamp(states[before]) && stamp(states[after]));
  assert.notEqual(stamp(states[before]), stamp(states[after]));
}
const pairs = [[12, 13], [14, 15], [16, 17], [18, 19], [24, 25], [30, 31], [36, 37], [43, 44]];
for (const [i, [first, last]] of pairs.entries()) {
  const a = states[first], b = states[last], row = data.cases[i];
  const saved = api.sidecar.decodeSidecar(row.saved.raw);
  const wire = api.params.fullDelta(
    api.filmEdge.resolveFilmEdgeParams(saved.params, saved.geometry, null, catalog), undefined, catalog);
  assert.deepEqual([wire.film_stock, wire.print_stock, wire.print_exposure,
    wire.exposure_baseline_ev, wire.exposure_compensation_ev, wire.auto_exposure],
  ['kodak_vision3_50d', row.paper, 2 ** -row.stops, -.5, .5, false]);
  assert.equal(api.adjustments.gradeRequest(saved.adjustments, 1).adjustments.exposure, .25);
  assert.deepEqual(api.whiteBalance.decodeWire(saved.decode, true),
    { white_balance: { mode: 'custom', temperature_k: 6400, tint: 3 } });
  assert.ok(!saved.document, 'This capture uses one top-level recipe per photo');
  assert.equal(a.session, b.session);
  assert.deepEqual(a.doc, b.doc);
  assert.equal(stamp(a), row.stamp);
  assert.equal(row.stamp, row.saved.token.stamp);
  assert.deepEqual(row.saved.identity[0], target.identity[0]);
  assert.equal(a.sel, states[7].sel);
  assert.equal(a.doc.decoder, 'libraw');
  for (const x of [a, b]) {
    assert.deepEqual(x.size, { width: 7028, height: 4688 });
    assert.ok(x.pv === 1 && x.supported && x.source && x.session);
    assert.deepEqual([x.print.tier, x.print.format, x.print.colorSpace], ['full', 'rgba16', 'sRGB']);
  }
  const params = { ...base.params, printStock: row.paper, printBrightnessStops: row.stops };
  assert.deepEqual(content(a), { ...base, params });
}
console.log('Live and saved target: 5 in-process edits, 3 reopens and 8 export pairs checked');
