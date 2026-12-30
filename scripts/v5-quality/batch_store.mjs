// Two lab-only persistence candidates for one frozen three-photo workspace.
// The caller supplies the exclusive workspace lease. No production storage paths here.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

export const targets = ['B', 'C'];
export const digest = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');

export function openStudy(dir, kind, create, timeout = 0) {
  assert.ok(['json', 'sqlite'].includes(kind));
  const file = join(dir, 'study.' + kind);
  assert.equal(existsSync(file), !create, 'never recreate missing history on recovery');
  if (kind === 'json') {
    return {
      initialized() { return existsSync(file); },
      // In this arm the native sidecar is the only current document.
      save(state) {
        const tmp = file + '.new';
        writeFileSync(tmp, JSON.stringify(state), { flag: 'wx', flush: true });
        renameSync(tmp, file);
      },
      read() { return JSON.parse(readFileSync(file, 'utf8')); },
      close() {},
    };
  }
  const db = new DatabaseSync(file, { timeout });
  db.exec('PRAGMA synchronous=FULL; PRAGMA journal_mode=DELETE;');
  if (create) db.exec(`
    CREATE TABLE operation (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
    CREATE TABLE current (photo TEXT PRIMARY KEY, generation TEXT NOT NULL, value TEXT NOT NULL);
  `);
  const head = db.prepare('INSERT OR REPLACE INTO operation VALUES (1, ?)');
  const put = db.prepare('INSERT OR REPLACE INTO current VALUES (?, ?, ?)');
  return {
    initialized() { return !!db.prepare('SELECT 1 FROM operation WHERE id=1').get(); },
    // One transaction couples the operation record and the authoritative recipe.
    // The desktop sidecar is published afterwards and may lag.
    save(state, changes = {}, interrupt) {
      db.exec('BEGIN IMMEDIATE');
      try {
        for (const [id, raw] of Object.entries(changes)) {
          put.run(id, state.rows[id].generation, JSON.stringify(raw));
        }
        interrupt?.();
        head.run(JSON.stringify(state));
        db.exec('COMMIT');
      } catch (error) {
        db.exec('ROLLBACK');
        throw error;
      }
    },
    read() {
      assert.equal(db.prepare('PRAGMA integrity_check').get().integrity_check, 'ok');
      const state = JSON.parse(db.prepare('SELECT value FROM operation WHERE id=1').get().value);
      const docs = db.prepare('SELECT photo, generation, value FROM current ORDER BY photo').all();
      assert.deepEqual(docs.map(d => d.photo), targets);
      for (const { photo, generation, value } of docs) {
        const row = state.rows[photo];
        assert.equal(generation, row.generation);
        assert.equal(digest(JSON.parse(value)), row.current);
      }
      return state;
    },
    document(id) {
      return JSON.parse(db.prepare('SELECT value FROM current WHERE photo=?').get(id).value);
    },
    close() { db.close(); },
  };
}

export function project(api, before, versions) {
  const catalog = new api.stocks.StockCatalog(api.catalogRows);
  const decode = raw => api.sidecar.decodeSidecar(structuredClone(raw));
  const source = decode(before.A.raw);
  assert.equal(source.params.printStock, 'kodak_2393');
  assert.equal(source.params.printBrightnessStops, .75);
  assert.equal(new Set(Object.values(before).map(x => x.photo)).size, 3);
  assert.equal(new Set(Object.values(before).map(x => x.receipt)).size, 3);
  const outputs = {};
  for (const id of targets) {
    const t = decode(before[id].raw);
    assert.ok(!source.document && !t.document);
    const result = api.printStyle.comparePrintStyle(source, t, versions, catalog);
    assert.equal(result.version, 1);
    assert.equal(result.before.stops, id === 'B' ? 1.25 : -.5);
    assert.equal(result.before.paper.id, 'kodak_2383');
    assert.equal(result.before.film.id, 'kodak_vision3_50d');
    assert.equal(result.after.film.id, result.before.film.id);
    const next = api.recipeProjection.previewPrintRecipe(source, t, versions);
    const expected = structuredClone(before[id].raw);
    // Independent oracle: every field except these two must stay intact.
    Object.assign(expected.params, { printStock: 'kodak_2393', printBrightnessStops: .75 });
    assert.deepEqual(next, expected);
    assert.equal(api.recipeProjection.previewPrintRecipe(source, decode(next), versions), null);
    outputs[id] = next;
  }
  const b = decode(before.B.raw), c = decode(before.C.raw);
  assert.deepEqual([b.params.exposureBaselineEV, b.params.exposureCompensationEV,
    b.adjustments.exposure, b.decode.temperature, b.decode.tint], [-.5, .5, .25, 6400, 3]);
  const [mask] = c.adjustments.local;
  assert.equal(c.adjustments.local.length, 1);
  assert.deepEqual([mask.kind, mask.exposure, mask.cx, mask.cy, mask.radius], ['radial', .5, .4, .6, .25]);
  return outputs;
}
