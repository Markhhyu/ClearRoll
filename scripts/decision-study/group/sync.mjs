// The product supplies read-only recipe projection. The ownership and version
// policy here is a research model. No restore or save endpoint is invoked.
import assert from 'node:assert/strict';
import { isDeepStrictEqual as same } from 'node:util';

const ids = ['A', 'B', 'C'];
const targets = ['B', 'C'];
const clone = structuredClone;
const versions = [1, 2];
const curve = y => ({ points: [[0, 0], [0.5, y], [1, 1]] });
const summary = row => {
  const { curves, hsl, exposure } = row.raw.adjustments;
  return { midpoint: curves.rgb.points[1][1], orange: hsl.sat[1], exposure };
};

function fixture(product, returned) {
  const rows = {};
  for (const [i, id] of ids.entries()) {
    const raw = product.encodeSidecar(clone(product.newSidecar()));
    raw.adjustments.curves.rgb = curve(0.55);
    raw.adjustments.exposure = [0.8, -0.4, 0.2][i];
    raw.adjustments.hsl.sat[1] = 9;
    rows[id] = {
      raw, rev: 1,
      baseline: clone(raw.adjustments),
      follow: { curves: true, hsl: true },
    };
  }
  // A new grade, B following curves, C exercising manual edits. Both B
  // and C have independent mixer changes. No implicit rebind on equality.
  const edit = (id, field, apply) => {
    const row = rows[id];
    apply(row.raw.adjustments[field]);
    row.follow[field] = false;
    row.rev++;
  };
  edit('A', 'curves', c => { c.rgb = curve(0.69); });
  edit('A', 'hsl', h => { h.sat[1] = 18; });
  edit('B', 'hsl', h => { h.sat[1] = -7; });
  edit('C', 'hsl', h => { h.sat[1] = -12; });
  edit('C', 'curves', c => { c.rgb = curve(0.31); });
  if (returned) edit('C', 'curves', c => { c.rgb = curve(0.55); });
  return rows;
}

function plan(product, rows, mode, requested = ['curves']) {
  assert.deepEqual(Object.keys(rows).sort(), ids);
  assert.ok(requested.length && requested.every(f => ['curves', 'hsl'].includes(f)));
  const source = product.decodeSidecar(rows.A.raw);
  const changes = [];
  for (const id of targets) {
    const row = rows[id];
    const fields = requested.filter(field => {
      if (mode === 'copy') return true;
      if (mode === 'baseline') return same(row.raw.adjustments[field], row.baseline[field]);
      assert.equal(mode, 'explicit');
      return row.follow[field] === true;
    });
    if (!fields.length) continue;
    const raw = product.previewStyle(source, product.decodeSidecar(row.raw), versions, fields);
    if (!raw) continue;
    const baseline = clone(row.baseline);
    for (const field of fields) baseline[field] = clone(raw.adjustments[field]);
    changes.push({ id, before: clone(row), after: { ...clone(row), raw, baseline } });
  }
  return { revisions: Object.fromEntries(ids.map(id => [id, rows[id].rev])), changes };
}

// One atomic in-memory command, including its expected source revision.
// Undo is also version-checked and never reuses old revision numbers.
function apply(rows, command) {
  if (ids.some(id => rows[id].rev !== command.revisions[id])) return null;
  const reverse = { revisions: { ...command.revisions }, changes: [] };
  for (const { id, before, after } of command.changes) {
    rows[id] = { ...clone(after), rev: ++reverse.revisions[id] };
    reverse.changes.push({ id, before: after, after: before });
  }
  return reverse;
}

function rejectStale(rows, command) {
  for (const id of ids) {
    const concurrent = clone(rows);
    concurrent[id].raw.adjustments.exposure += 0.1;
    concurrent[id].rev++;
    const before = clone(concurrent);
    assert.equal(apply(concurrent, command), null);
    assert.deepEqual(concurrent, before);
  }
}

function exercise(product, returned, mode) {
  const rows = fixture(product, returned);
  const before = clone(rows);
  const cmd = plan(product, rows, mode);
  assert.deepEqual(rows, before);
  const overrides = mode === 'copy' || (mode === 'baseline' && returned);
  assert.deepEqual(cmd.changes.map(c => c.id), overrides ? targets : ['B']);
  rejectStale(rows, cmd);
  const undo = apply(rows, cmd);
  assert.deepEqual(rows.A, before.A);
  for (const id of targets) {
    const expected = clone(before[id].raw);
    if (id === 'B' || overrides) expected.adjustments.curves = before.A.raw.adjustments.curves;
    assert.deepEqual(rows[id].raw, expected);
  }
  const result = {
    mode, returned, before: ids.map(id => summary(before[id])), after: ids.map(id => summary(rows[id])),
    changed: cmd.changes.map(c => c.id), manualOverwrites: Number(overrides),
  };
  const after = clone(rows);
  const repeat = plan(product, rows, mode);
  assert.equal(repeat.changes.length, 0);
  assert.equal(apply(rows, repeat).changes.length, 0);
  assert.deepEqual(rows, after);
  rejectStale(rows, undo);
  const redo = apply(rows, undo);
  for (const id of ids) assert.deepEqual(rows[id], { ...before[id], rev: before[id].rev + (id === 'B' || (id === 'C' && overrides) ? 2 : 0) });
  assert.equal(apply(rows, cmd), null);
  assert.ok(apply(rows, redo));
  for (const id of ids) assert.deepEqual(rows[id], { ...after[id], rev: rows[id].rev });
  return { ...result, repeatWrites: repeat.changes.length, staleApplyRejected: ids, staleUndoRejected: ids, undoRedo: true };
}

export function verifySync(product) {
  const rows = fixture(product, false);
  const clip = { settings: product.decodeSidecar(rows.A.raw), groups: ['postGrade'], sourceName: 'A' };
  const grouped = targets.map(id => {
    const raw = product.project(clip, product.decodeSidecar(rows[id].raw), versions, s => s);
    assert.deepEqual(summary({ raw }), summary(rows.A));
    return { id, before: summary(rows[id]), after: summary({ raw }) };
  });
  // Independent ownership: C can opt into HSL alone. B may follow curves
  // while keeping HSL private. Unspecified legacy bindings default to off.
  const untouched = clone(rows);
  rows.C.follow.hsl = true;
  const split = plan(product, rows, 'explicit', ['curves', 'hsl']);
  assert.ok(apply(rows, split));
  assert.deepEqual(summary(rows.B), { ...summary(untouched.B), midpoint: 0.69 });
  assert.deepEqual(summary(rows.C), { ...summary(untouched.C), orange: 18 });
  delete untouched.B.follow.curves;
  assert.equal(plan(product, untouched, 'explicit').changes.length, 0);
  assert.throws(() => plan(product, untouched, 'explicit', ['exposure']));
  const cases = [false, true].flatMap(returned =>
    ['copy', 'baseline', 'explicit'].map(mode => exercise(product, returned, mode)));
  return { postGrade: grouped, splitFollow: targets.map(id => summary(rows[id])), cases };
}
