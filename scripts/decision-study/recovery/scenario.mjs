import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { constants, copyFileSync, existsSync, readdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { crc32, deflateSync } from 'node:zlib';

const [bundle, strategy, scenario, phase] = process.argv.slice(2);
assert.equal(process.cwd(), join(dirname(bundle), strategy + '-' + scenario));
if (phase === 'write') assert.deepEqual(readdirSync('.'), []);
else assert(existsSync('catalog.sqlite'));
const { projectExports, projectSource, recordOutputs, decodeProject, markPublication, readDrafts } =
  createRequire(import.meta.url)(bundle);
const db = new DatabaseSync('catalog.sqlite');
const original = resolve('delivery.png');
const target = strategy === 'C' ? resolve('delivery-v2.png') : original;
const frame = { path: resolve('source.png'), variant: { id: 'new' }, noFilm: true };
const source = frame.path.toLowerCase();
const ref = [{ path: original, exportedAt: 1 }];
const digest = path => createHash('sha256').update(readFileSync(path)).digest('hex');
const interrupted = scenario.startsWith('interrupt');

function png(gray) {
  function uint(n) {
    const data = Buffer.alloc(4);
    data.writeUInt32BE(n);
    return data;
  }
  function chunk(name, data) {
    const bytes = Buffer.concat([Buffer.from(name), data]);
    return Buffer.concat([uint(data.length), bytes, uint(crc32(bytes))]);
  }
  const header = Buffer.concat([uint(1), uint(1), Buffer.from([8, 0, 0, 0, 0])]);
  return Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', header),
    chunk('IDAT', deflateSync(Buffer.from([0, gray]))), chunk('IEND', Buffer.alloc(0))]);
}

function read() {
  const c = JSON.parse(db.prepare("SELECT json FROM collections WHERE id='p'").get().json);
  return { ...c, project: decodeProject(c.project, c.paths) };
}

function save(collection) {
  db.prepare("INSERT OR REPLACE INTO collections VALUES('p', ?)").run(JSON.stringify(collection));
}

function register(receipt, expected) {
  db.exec('BEGIN IMMEDIATE');
  const [collection] = recordOutputs({ collections: [read()] }, [receipt]).collections;
  save(collection);
  if (strategy !== 'A') {
    assert.equal(digest(receipt.path), expected);
    db.prepare('INSERT OR REPLACE INTO verified VALUES(?, ?, ?)').run(receipt.path, receipt.exportedAt, expected);
    db.exec('DELETE FROM pending');
  }
  db.exec('COMMIT');
}

function seed() {
  db.exec('PRAGMA journal_mode=WAL; CREATE TABLE collections (id TEXT PRIMARY KEY, json TEXT NOT NULL)');
  writeFileSync(frame.path, png(10), { flag: 'wx' });
  writeFileSync(original, png(20), { flag: 'wx' });
  if (strategy !== 'A') {
    db.exec('CREATE TABLE verified(path TEXT PRIMARY KEY, ts INTEGER, hash TEXT); CREATE TABLE pending(json TEXT, hash TEXT)');
    db.prepare('INSERT INTO verified VALUES(?, 1, ?)').run(original, digest(original));
  }
  const old = { ...ref[0], source, width: 1, height: 1, grade: { id: 'old', name: '', film: null, paper: null } };
  const project = markPublication({
    brief: '', shots: [{ id: 's', title: 'shot', paths: [source] }], outputs: [old],
    drafts: readDrafts({ rednote: { title: 'keep me', media: ref } }, [old]),
  }, ref, 'rednote', true);
  save({ id: 'p', name: 'p', createdAt: 1, paths: [source], project });
  assert.deepEqual(read().project.outputs[0].publishedOn, ['rednote']);
  assert.deepEqual(read().project.drafts.rednote.media, ref);
}

async function write() {
  seed();
  if (scenario === 'external') return;
  const batch = projectExports();
  writeFileSync('stage', png(30), { flag: 'wx', flush: true });
  const hash = digest('stage');
  const outcome = { kind: 'written', path: target, width: 1, height: 1, carriesEdits: true };
  const proposed = { ...projectSource(frame), path: target, width: 1, height: 1, exportedAt: Date.now() };
  if (strategy === 'B') db.prepare('INSERT INTO pending VALUES(?, ?)').run(JSON.stringify(proposed), hash);
  if (scenario === 'cancel') {
    batch.add(frame, { kind: 'cancelled' });
    assert.deepEqual(await batch.flush(), []);
    if (strategy === 'B') db.exec('DELETE FROM pending');
    return;
  }
  if (strategy === 'C') copyFileSync('stage', target, constants.COPYFILE_EXCL);
  else renameSync('stage', target);
  batch.add(frame, outcome);
  if (interrupted) process.exit(86); // No batch.flush(), SQLite close or finally.
  const receipts = await batch.flush();
  assert.equal(receipts.length, 1);
  assert.deepEqual({ ...receipts[0], exportedAt: proposed.exportedAt }, proposed);
  register(strategy === 'B' ? proposed : receipts[0], hash);
}

function recover() {
  assert.equal(db.prepare('PRAGMA integrity_check').get().integrity_check, 'ok');
  const pending = () => strategy === 'B' && db.prepare('SELECT * FROM pending').get();
  const intent = pending();
  if (phase === 'restart') assert.equal(!!intent, strategy === 'B' && interrupted);
  if (intent) {
    const receipt = JSON.parse(intent.json);
    if (digest(receipt.path) === intent.hash) register(receipt, intent.hash);
  }
  const { project, paths } = read();
  // B/C expose only verified versions. Preserve disputed rows and intent for manual review.
  const outputs = strategy === 'A' ? project.outputs : project.outputs.filter(o =>
    db.prepare('SELECT hash FROM verified WHERE path=? AND ts=?').get(o.path, o.exportedAt)?.hash === digest(o.path));
  const visible = decodeProject({ ...project, outputs }, paths);
  const orphan = strategy === 'C' && existsSync(target) && !outputs.some(o => o.path === target);
  if (phase === 'retry' && orphan) {
    assert.throws(() => copyFileSync('stage', target, constants.COPYFILE_EXCL), { code: 'EEXIST' });
  }
  return { visible, orphan, pending: !!pending() };
}

function verify() {
  const replaced = scenario === 'interrupt-replaced';
  const external = scenario === 'external';
  if (phase === 'restart' && (external || replaced)) {
    writeFileSync('other', png(40), { flag: 'wx' });
    renameSync('other', external ? original : target);
  }
  const { visible, orphan, pending } = recover();
  const { outputs, drafts } = visible;
  const stale = strategy === 'A' && (interrupted || external);
  const keepOld = scenario === 'cancel' || stale || (strategy === 'C' && !external);
  const hasNew = scenario === 'normal' || (scenario === 'interrupt' && strategy === 'B');
  assert.equal(outputs.length, Number(keepOld) + Number(hasNew));
  assert.equal(drafts.rednote.title, 'keep me');
  assert.deepEqual(drafts.rednote.media, keepOld ? ref : []);
  assert.equal(!!markPublication(visible, ref, 'douyin', true), keepOld);
  assert.equal(orphan, strategy === 'C' && interrupted);
  assert.equal(pending, strategy === 'B' && replaced);
  if (keepOld) assert.deepEqual(outputs.find(o => o.exportedAt === 1).publishedOn, ['rednote']);
  if (hasNew) {
    const fresh = outputs.find(o => o.grade.id === 'new');
    assert.equal(fresh.path, target);
    assert.equal(fresh.publishedOn, undefined);
    assert.deepEqual(readFileSync(target), png(30));
  }
  assert.deepEqual(readFileSync(frame.path), png(10));
  const oldGray = external ? 40 : strategy === 'C' || scenario === 'cancel' ? 20 : replaced ? 40 : 30;
  assert.deepEqual(readFileSync(original), png(oldGray));
  if (strategy === 'C' && !external && scenario !== 'cancel') {
    assert.deepEqual(readFileSync(target), png(replaced ? 40 : 30));
  }
  const wrong = outputs.filter(o => !readFileSync(o.path).equals(png(o.grade.id === 'old' ? 20 : 30))).length;
  assert.equal(wrong, Number(stale));
  return { visible: outputs.map(o => o.grade.id).join('+'), draft: drafts.rednote.media.length, wrong, orphan, pending };
}

if (phase === 'write') await write();
else console.log(JSON.stringify(verify()));
db.close();
