// Read-only checks on the two saved native snapshots used by the R-05 print trial.
// No store access or save token leaves this module. Use a fresh loadProduct() scope.
import assert from 'node:assert/strict';

function saved(api, snapshot) {
  const { raw, token } = snapshot;
  assert.ok(token?.stamp && typeof token.stamp === 'string' && raw?.params);
  if (raw._spkRevision) assert.equal(raw._spkRevision.stamp, token.stamp);
  return api.sidecar.decodeSidecar(structuredClone(raw));
}

function levels(sidecar) {
  const doc = sidecar.document;
  if (!doc) return [sidecar];
  const current = doc.variants.filter(v => v.id === doc.activeVariantId);
  assert.equal(current.length, 1);
  return [sidecar, current[0].recipe];
}

function desired(raw) {
  const expected = structuredClone(raw);
  const change = r => {
    assert.equal(r.params.filmStock, 'kodak_vision3_50d');
    assert.equal(r.params.printStock, 'kodak_2383');
    assert.equal(r.params.printBrightnessStops, 1.25);
    r.params.printStock = 'kodak_2393';
    r.params.printBrightnessStops = 0.75;
  };
  change(expected);
  if (expected.variants?.length) {
    const row = expected.variants.find(v => v.id === expected.activeVariantId);
    assert.ok(row);
    change(row.recipe);
  }
  return expected;
}

function checkRequest(api, before, after, catalog) {
  const wire = s => api.params.fullDelta(
    api.filmEdge.resolveFilmEdgeParams(s.params, s.geometry, null, catalog), undefined, catalog);
  assert.deepEqual(wire(after), { ...wire(before), print_stock: 'kodak_2393',
    print_exposure: 0.5946035575013605 });
  assert.deepEqual(api.whiteBalance.decodeWire(after.decode, true),
    { white_balance: { mode: 'custom', temperature_k: 6400, tint: 3 } });
  assert.deepEqual(api.adjustments.gradeRequest(after.adjustments, 1),
    api.adjustments.gradeRequest(before.adjustments, 1));
  assert.deepEqual(after.geometry, before.geometry);
  assert.deepEqual(after.decode, before.decode);
  assert.deepEqual(after.adjustments, before.adjustments);
  assert.deepEqual(after.params, { ...before.params, printStock: 'kodak_2393', printBrightnessStops: 0.75 });
}

export function project(api, sourceSnapshot, targetSnapshot, versions, resultSnapshot) {
  assert.ok(versions.includes(1));
  // The native stamp is process-local. Bind cross-launch reads to the
  // actual input and edit file identities, not a stamp inequality.
  for (const snapshot of [sourceSnapshot, targetSnapshot]) {
    assert.equal(snapshot.identity?.length, 2);
    for (const id of snapshot.identity) assert.equal(id.length, 5);
  }
  assert.notDeepEqual(sourceSnapshot.identity[0], targetSnapshot.identity[0]);
  assert.notDeepEqual(sourceSnapshot.identity[1], targetSnapshot.identity[1]);
  const a = saved(api, sourceSnapshot), t = saved(api, targetSnapshot);
  const original = structuredClone([a, t]);
  const catalog = new api.stocks.StockCatalog(api.catalogRows);
  const review = api.printStyle.comparePrintStyle(a, t, versions, catalog);
  const values = (paper, stops) => ({
    film: { id: 'kodak_vision3_50d' }, paper: { id: paper }, stops,
  });
  assert.deepEqual(review, {
    version: 1, before: values('kodak_2383', 1.25), after: values('kodak_2393', 0.75),
    kept: { baseline: -0.5, compensation: 0.5, exposure: 0.25, temperature: 6400 },
  });
  assert.deepEqual([a.params.exposureBaselineEV, a.params.exposureCompensationEV,
    a.adjustments.exposure], [0, 0, 0]);
  const raw = api.recipeProjection.previewPrintRecipe(a, t, versions);
  assert.deepEqual(raw, desired(t.raw));
  const expected = api.sidecar.decodeSidecar(raw);
  const actual = resultSnapshot ? saved(api, resultSnapshot) : expected;
  if (resultSnapshot) assert.deepEqual(resultSnapshot.identity[0], targetSnapshot.identity[0]);
  assert.equal(api.recipeProjection.previewPrintRecipe(a, actual, versions), null);
  assert.deepEqual(api.printStyle.comparePrintStyle(a, actual, versions, catalog),
    { ...review, before: review.after });
  assert.equal(levels(t).length, levels(actual).length);
  levels(t).forEach((prior, i) => checkRequest(api, prior, levels(actual)[i], catalog));
  assert.deepEqual([a, t], original);
  const { filmStock, printStock, printBrightnessStops } = expected.params;
  return { filmStock, printStock, printBrightnessStops };
}
