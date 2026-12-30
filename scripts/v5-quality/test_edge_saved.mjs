// Offline checks on the one complete private R-05 film edge/EDR capture.
// Read from disk only. Never print the captured documents or file identities.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { loadProduct } from './print_style.mjs';

const [run, scratch, flag] = process.argv.slice(2);
assert.ok(flag === undefined || flag === '--parity');
const parity = flag === '--parity';
const api = await loadProduct(scratch);
const catalog = new api.stocks.StockCatalog(api.catalogRows);
const f = 'kodak_vision3_50d', p = 'kodak_portra_400';
const left = 'kodak_2383', right = 'kodak_2393';
const held = { x: .08, y: .16, width: .74, height: .68 };
const data = JSON.parse(readFileSync(join(run, 'report.json'), 'utf8'));
const { reviews, restored, cases, opens } = data;
const decode = record => api.sidecar.decodeSidecar(structuredClone(record.raw));
const style = (source, target, versions) =>
  api.printStyle.comparePrintStyle(decode(source), decode(target), versions, catalog);
function wire(doc, frame) {
  assert.equal(frame.gate.overscan, true);
  const params = api.filmEdge.resolveFilmEdgeParams(doc.params, doc.geometry,
    frame.metadata, catalog, frame.size);
  return api.params.fullDelta(params, frame.gate, catalog);
}
function binding(record, frame) {
  assert.deepEqual(frame.size, { width: 7028, height: 4688 });
  assert.ok(frame.session && frame.pv === 1 && frame.supported && frame.source);
  assert.deepEqual([frame.print.tier, frame.print.format, frame.print.colorSpace],
    ['full', 'rgba16', 'sRGB']);
  assert.ok(record.content && record.token.stamp);
  assert.equal(frame.doc.raw._spkRevision.stamp, record.token.stamp);
  assert.deepEqual(record.identity[0], reviews.A.prior.identity[0]);
  const saved = decode(record);
  assert.ok(!saved.document && !saved.noFilm && saved.decoder === 'libraw');
  for (const key of ['geometry', 'decode', 'adjustments', 'params']) {
    // The bridge stores JSON. For example absent lookLut decodes to undefined.
    assert.deepEqual(frame.doc[key], JSON.parse(JSON.stringify(saved[key])));
  }
  assert.deepEqual(frame.doc.heldCrop ?? null, saved.heldCrop ?? null);
  return saved;
}
function check(frame, record, group, before, number, edr) {
  const a = group === 'A';
  const saved = binding(record, frame);
  const req = wire(saved, frame);
  const stops = before ? 1.25 : .75;
  assert.deepEqual(saved.heldCrop, data.beforeEdge.doc.geometry);
  assert.deepEqual(saved.heldCrop.crop, held);
  assert.notDeepEqual(saved.geometry.crop, held);
  assert.equal(saved.geometry.lockedRatio, a ? 1.5 : 1);
  assert.equal(saved.params.extendedDynamicRange, edr);
  assert.equal(saved.params.filmEdge.seeded, true);
  assert.equal(api.adjustments.gradeRequest(saved.adjustments, 1).adjustments.exposure, .25);
  assert.deepEqual(api.whiteBalance.decodeWire(saved.decode, true),
    { white_balance: { mode: 'custom', temperature_k: 6400, tint: 3 } });
  const expected = {
    film_stock: a ? f : p, print_stock: before ? left : right, print_exposure: 2 ** -stops,
    exposure_baseline_ev: -.5, exposure_compensation_ev: .5, auto_exposure: false,
    y_filter_shift: .125, m_filter_shift: -.125, preflash_exposure: .01,
    extended_dynamic_range: edr, overscan_active: true, overscan_pair: false,
    overscan_format: a ? '135' : '120_6x6', overscan_mode: 'strip',
    overscan_gate: 'auto', overscan_holes: 'white', overscan_camera_seed: 43,
    overscan_frame_seed: 211, overscan_frame_number: number, overscan_fog: 1,
    overscan_falloff: .25, overscan_leaks: 0, overscan_f_number: frame.metadata.aperture,
    overscan_edge_text: a ? 'EASTMAN 5203' : 'KODAK PORTRA 400',
  };
  assert.ok(expected.overscan_f_number > 0);
  for (const [key, value] of Object.entries(expected)) assert.equal(req[key], value, key);
  return req;
}

function unchanged(before, after, params) {
  const t = decode(before), a = decode(after);
  assert.deepEqual(a.params, params);
  for (const key of ['decode', 'geometry', 'adjustments', 'heldCrop', 'noFilm', 'decoder']) {
    assert.deepEqual(a[key], t[key], key);
  }
}

function verify() {
  assert.equal(data.ok, true);
  assert.deepEqual(data.errors, []);
  assert.deepEqual(Object.keys(reviews), parity ? ['A'] : ['A', 'edrOff', 'edgeText', 'edgeFormat', 'B', 'edrOn']);
  assert.equal(opens.length, parity ? 6 : 16);
  let replaced = 0;
  for (const { prior, next, view } of opens) {
    assert.deepEqual(prior.raw, next.raw);
    assert.deepEqual(prior.identity[0], next.identity[0]);
    assert.equal(prior.content, next.content);
    if (prior.identity[1][1] !== next.identity[1][1]) ++replaced;
    binding(next, view);
  }
  const versions = reviews.A.s.versions;
  assert.ok(versions.includes(1));
  for (const [id, row] of Object.entries(reviews)) {
    const { source, prior, result, s, end } = row;
    assert.deepEqual(s.versions, versions);
    assert.deepEqual(s.doc, end.doc);
    assert.equal(s.session, end.session);
    binding(prior, end);
    assert.notDeepEqual(source.identity[0], prior.identity[0]);
    assert.notDeepEqual(source.identity[1], prior.identity[1]);
    const src = decode(source), t = binding(prior, s);
    assert.deepEqual([src.params.filmStock, src.params.printStock, src.params.printBrightnessStops],
      [id === 'B' || id === 'edrOn' ? p : f, right, .75]);
    assert.deepEqual(style(source, prior, versions), result);
    const raw = api.recipeProjection.previewPrintRecipe(src, t, versions);
    assert.ok(raw);
    const projected = api.sidecar.decodeSidecar(raw);
    const old = wire(t, s), next = wire(projected, s);
    if (id === 'A' || id === 'B') {
      const film = id === 'A' ? f : p;
      assert.deepEqual(result, {
        version: 1, before: { film: { id: film }, paper: { id: left }, stops: 1.25 },
        after: { film: { id: film }, paper: { id: right }, stops: .75 },
        kept: { baseline: -.5, compensation: .5, exposure: .25, temperature: 6400 },
      });
      check(s, prior, id, true, 12, id === 'B');
      const expected = { ...old, print_stock: right, print_exposure: 2 ** -.75 };
      assert.deepEqual(next, expected);
      assert.deepEqual(check(row.live, row.applied, id, false, 12, id === 'B'), expected);
      assert.notEqual(prior.token.stamp, row.applied.token.stamp);
      assert.equal(row.live.session, s.session);
      unchanged(prior, row.applied, { ...t.params, printStock: right, printBrightnessStops: .75 });
      assert.equal(api.recipeProjection.previewPrintRecipe(src, decode(row.applied), versions), null);
      if (!parity) {
        assert.deepEqual(restored[id].doc.geometry, data.beforeEdge.doc.geometry);
        assert.ok(!restored[id].doc.heldCrop && !restored[id].doc.params.filmEdge.active);
      }
    } else {
      assert.deepEqual(result, { issue: id });
      assert.ok(!row.applied && !row.live);
      assert.deepEqual(projected.params.filmEdge, t.params.filmEdge);
      assert.equal(projected.params.extendedDynamicRange, t.params.extendedDynamicRange);
      if (id.startsWith('edr')) {
        assert.equal(t.params.extendedDynamicRange, true);
        assert.equal(old.overscan_active, false);
        assert.deepEqual([old.extended_dynamic_range, next.extended_dynamic_range],
          [id === 'edrOff', id === 'edrOn']);
      } else {
        assert.equal(t.params.extendedDynamicRange, false);
        assert.equal(old.overscan_active, true);
        assert.equal(old.overscan_format, id === 'edgeText' ? '135' : '120_6x6');
        assert.equal(api.filmEdge.stockSupportsEdge(catalog.stock(f), old.overscan_format), id === 'edgeText');
        if (id === 'edgeText') assert.deepEqual([old.overscan_edge_text, next.overscan_edge_text],
          ['KODAK PORTRA 400', 'EASTMAN 5203']);
      }
    }
  }

  assert.deepEqual(cases.map(c => c.id), parity ? ['A16', 'N16', 'R16'] : [
    'XA16', 'A16', 'A8', 'AJ95', 'N16', 'R16', 'XB16', 'B16', 'B8', 'BJ95', 'O16', 'S16',
  ]);
  for (const [i, c] of cases.entries()) {
    const id = i < 6 ? 'A' : 'B', group = reviews[id];
    const before = c.id.startsWith('X'), number = c.id === 'N16' ? (parity ? 13 : 28) : 12;
    const edr = id === 'B' && c.id !== 'O16';
    assert.deepEqual([c.paper, c.stops], before ? [left, 1.25] : [right, .75]);
    assert.equal(c.st.session, c.end.session);
    assert.equal(c.stamp, c.saved.token.stamp);
    assert.deepEqual(c.st.doc, c.end.doc);
    assert.deepEqual(c.src.raw, group.source.raw);
    assert.deepEqual(c.src.identity, group.source.identity);
    const req = check(c.st, c.saved, id, before, number, edr);
    assert.deepEqual(check(c.end, c.saved, id, before, number, edr), req);
    const ref = before ? group.prior : group.applied;
    const params = structuredClone(decode(ref).params);
    params.filmEdge.frameNumber = number;
    params.extendedDynamicRange = edr;
    unchanged(ref, c.saved, params);
    if (parity ? i === 0 : i % 6 <= 3) {
      assert.equal(c.saved.content, ref.content);
      assert.deepEqual(c.saved.raw, ref.raw);
    }
    assert.deepEqual(req, { ...wire(decode(ref), c.st),
      overscan_frame_number: number, extended_dynamic_range: edr });
  }
  console.log(parity ? 'One application and three independent export pairs verified'
    : 'Two applications, four refusals, two crop restores, twelve export pairs verified');
  console.log('Reopens:', opens.length, 'changed edit-file IDs with matching content digests:', replaced);
}

verify();
