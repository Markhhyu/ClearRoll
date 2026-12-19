#!/usr/bin/env node
/**
 * Independent ground-truth oracle, acceptance suite, and mutation verifier for
 * CR-65F-BROWSE-AB-80D7 (Round 1, frozen prior to candidate implementation).
 *
 * Pure Node 26 ESM, zero external dependencies:
 * - Directly loads real `desktop/src/shared/catalog.ts` via Node 26 native TS
 *   stripping + `registerHooks`.
 * - Runs an independent clean-room SQLite engine (`node:sqlite` DatabaseSync)
 *   mirroring `desktop/src-tauri/src/catalog_db.rs`.
 * - Verifies Arm A (native 500-page browse + browseResult recompute) vs Arm B
 *   (skip native query ONLY when a complete SQLite snapshot is loaded and at
 *   the same persisted version and Arm A would originally query, invalidating
 *   in-flight generation and clearing stale browseResult).
 *
 * Usage:
 *   node browse_oracle.mjs --self-test [--report <path>]
 *   node browse_oracle.mjs --runner <adapter.mjs> [--report <path>]
 */

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { dirname, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const TASK_ID = 'CR-65F-BROWSE-AB-80D7';
export const ROUND = 'R1';
export const BASE_COMMIT = '2d0fa95f820c566c50aa9a74d9d60a02c350c825';
export const NATIVE_PAGE_LIMIT = 500;
export const SNAPSHOT_PAGE_LIMIT = 1000;

const VALID_FLAGS = new Set(['none', 'pick', 'reject']);
const VALID_LABELS = new Set(['none', 'red', 'yellow', 'green', 'blue', 'purple']);

const REFERENCE_PRODUCT_FILES = [
  'desktop/src/windows/LibraryView.tsx',
  'desktop/src/state/library.ts',
  'desktop/src/shared/catalog.ts',
  'desktop/src/adapters/catalog/sqliteCatalog.ts',
];

// ---------------------------------------------------------------------------
// Real desktop/src/shared/catalog.ts loader (zero external deps)
// ---------------------------------------------------------------------------

let cachedCatalogMod = null;
let hooksRegistered = false;

export function repoRoot() {
  const here = dirname(fileURLToPath(import.meta.url));
  return resolve(here, '../../../../..');
}

export async function loadRealTsCatalog() {
  if (cachedCatalogMod) return cachedCatalogMod;
  const sharedDir = resolve(repoRoot(), 'desktop/src/shared');
  const target = resolve(sharedDir, 'catalog.ts');
  if (!existsSync(target)) {
    throw new Error(`Cannot locate real desktop/src/shared/catalog.ts at ${target}`);
  }
  if (!hooksRegistered) {
    registerHooks({
      resolve(specifier, context, nextResolve) {
        if (
          (specifier.startsWith('./') || specifier.startsWith('../')) &&
          !specifier.endsWith('.ts') &&
          !specifier.endsWith('.js') &&
          context.parentURL?.startsWith('file:')
        ) {
          const tsPath = resolve(dirname(fileURLToPath(context.parentURL)), `${specifier}.ts`);
          if (tsPath.startsWith(sharedDir) && existsSync(tsPath)) {
            return { url: pathToFileURL(tsPath).href, shortCircuit: true };
          }
        }
        return nextResolve(specifier, context);
      },
    });
    hooksRegistered = true;
  }
  cachedCatalogMod = await import(pathToFileURL(target).href);
  for (const fn of ['decodeCatalog', 'encodeCatalog', 'filterEntries', 'sourceEntries', 'sortEntries', 'folderContains']) {
    if (typeof cachedCatalogMod[fn] !== 'function') {
      throw new Error(`Loaded catalog.ts missing expected export: ${fn}`);
    }
  }
  return cachedCatalogMod;
}

export function fingerprintReferenceSources() {
  const root = repoRoot();
  const out = {};
  for (const rel of REFERENCE_PRODUCT_FILES) {
    const abs = resolve(root, rel);
    const buf = readFileSync(abs);
    out[rel] = createHash('sha256').update(buf).digest('hex');
  }
  return out;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function sha256Json(value) {
  return createHash('sha256').update(JSON.stringify(value)).digest('hex');
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function deepEqual(a, b, path = '$') {
  if (Object.is(a, b)) return null;
  if (a === null || b === null || typeof a !== typeof b) {
    return `${path}: mismatch actual=${JSON.stringify(a)} expected=${JSON.stringify(b)}`;
  }
  if (typeof a !== 'object') {
    return `${path}: mismatch actual=${JSON.stringify(a)} expected=${JSON.stringify(b)}`;
  }
  if (Array.isArray(a) !== Array.isArray(b)) {
    return `${path}: array/object mismatch`;
  }
  if (Array.isArray(a)) {
    if (a.length !== b.length) {
      return `${path}: length actual=${a.length} expected=${b.length}`;
    }
    for (let i = 0; i < a.length; i += 1) {
      const diff = deepEqual(a[i], b[i], `${path}[${i}]`);
      if (diff) return diff;
    }
    return null;
  }
  const ak = Object.keys(a).sort();
  const bk = Object.keys(b).sort();
  if (ak.length !== bk.length || ak.some((k, i) => k !== bk[i])) {
    return `${path}: keys actual=${JSON.stringify(ak)} expected=${JSON.stringify(bk)}`;
  }
  for (const k of bk) {
    const diff = deepEqual(a[k], b[k], `${path}.${k}`);
    if (diff) return diff;
  }
  return null;
}

function assertEq(actual, expected, label) {
  const diff = deepEqual(actual, expected, label);
  if (diff) throw new Error(diff);
}

function assertTrue(cond, message) {
  if (!cond) throw new Error(message);
}

export function makeEntry(path, overrides = {}) {
  const normalized = path.replaceAll('\\', '/');
  const idx = normalized.lastIndexOf('/');
  const defaultFolder = idx > 0 ? path.slice(0, idx) : '/photos';
  const defaultName = path.split(/[\\/]/).pop() || path;
  return {
    path,
    name: overrides.name ?? defaultName,
    folder: overrides.folder ?? defaultFolder,
    size: 4096,
    mtimeMs: 1700000000000,
    importedAt: 1700000000000,
    rating: 0,
    flag: 'none',
    keywords: [],
    edited: false,
    thumb: false,
    label: 'none',
    title: '',
    caption: '',
    ...overrides,
  };
}

export function makeCatalog(entries, overrides = {}) {
  const folderSet = new Map();
  for (const e of entries) {
    const key = e.folder.toLowerCase();
    if (!folderSet.has(key)) folderSet.set(key, { path: e.folder, addedAt: e.importedAt ?? 1700000000000 });
  }
  return {
    version: 1,
    folders: overrides.folders ?? [...folderSet.values()],
    entries,
    collections: overrides.collections ?? [],
    smartCollections: overrides.smartCollections ?? [],
    lastView: overrides.lastView ?? 'library',
    lastSelection: overrides.lastSelection ?? null,
    updatedAt: overrides.updatedAt ?? 1700000000000,
    ...(overrides.agentRevision ? { agentRevision: overrides.agentRevision } : {}),
  };
}

function deferred() {
  let resolveFn;
  let rejectFn;
  const promise = new Promise((res, rej) => {
    resolveFn = res;
    rejectFn = rej;
  });
  return { promise, resolve: resolveFn, reject: rejectFn };
}

// ---------------------------------------------------------------------------
// Independent Clean-Room SQLite Engine mirroring desktop/src-tauri/src/catalog_db.rs
// ---------------------------------------------------------------------------

export class OracleSqliteDb {
  constructor() {
    this.db = new DatabaseSync(':memory:');
    this.initialized = false;
    this.db.function('catalog_key', { deterministic: true }, (value) => {
      if (typeof value !== 'string') throw new Error('catalog_key expects text');
      return value.toLowerCase();
    });
    this.db.function('catalog_folder_contains', { deterministic: true }, (folder, entry) => {
      if (typeof folder !== 'string' || typeof entry !== 'string') {
        throw new Error('catalog_folder_contains expects text');
      }
      const norm = (p) => p.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
      const f = norm(folder);
      const e = norm(entry);
      return e === f || (e.startsWith(f) && e.slice(f.length).startsWith('/')) ? 1 : 0;
    });
  }

  close() {
    this.db.close();
  }

  ensureSchema() {
    if (this.initialized) return;
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS entries (
        path TEXT PRIMARY KEY,
        folder TEXT NOT NULL,
        name TEXT NOT NULL,
        rating INTEGER NOT NULL DEFAULT 0,
        flag TEXT NOT NULL DEFAULT 'none',
        label TEXT NOT NULL DEFAULT 'none',
        captured_at TEXT NOT NULL DEFAULT '',
        edited INTEGER NOT NULL DEFAULT 0,
        json TEXT NOT NULL,
        camera TEXT GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.camera')) = 'text' THEN json_extract(json, '$.shooting.camera') END END) VIRTUAL,
        lens TEXT GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.lens')) = 'text' THEN json_extract(json, '$.shooting.lens') END END) VIRTUAL,
        focal_mm REAL GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.focalMm')) IN ('real','integer') AND json_extract(json, '$.shooting.focalMm') > 0 THEN json_extract(json, '$.shooting.focalMm') END END) VIRTUAL,
        aperture REAL GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.aperture')) IN ('real','integer') AND json_extract(json, '$.shooting.aperture') > 0 THEN json_extract(json, '$.shooting.aperture') END END) VIRTUAL,
        shutter_seconds REAL GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.shutterSeconds')) IN ('real','integer') AND json_extract(json, '$.shooting.shutterSeconds') > 0 THEN json_extract(json, '$.shooting.shutterSeconds') END END) VIRTUAL,
        iso REAL GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.iso')) IN ('real','integer') AND json_extract(json, '$.shooting.iso') > 0 THEN json_extract(json, '$.shooting.iso') END END) VIRTUAL,
        file_format TEXT GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.fileFormat')) = 'text' THEN json_extract(json, '$.shooting.fileFormat') END END) VIRTUAL,
        film_stock TEXT GENERATED ALWAYS AS (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.filmStock')) = 'text' THEN json_extract(json, '$.filmStock') END END) VIRTUAL
      );
      CREATE TABLE IF NOT EXISTS folders (path TEXT PRIMARY KEY, json TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS smart_collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS entries_folder ON entries(folder);
      CREATE INDEX IF NOT EXISTS entries_rating ON entries(rating);
      CREATE INDEX IF NOT EXISTS entries_flag ON entries(flag);
      CREATE INDEX IF NOT EXISTS entries_label ON entries(label);
      CREATE INDEX IF NOT EXISTS entries_edited ON entries(edited);
      CREATE INDEX IF NOT EXISTS entries_captured_at ON entries(captured_at);
      CREATE INDEX IF NOT EXISTS entries_camera ON entries(camera);
      CREATE INDEX IF NOT EXISTS entries_lens_iso_path ON entries(lens, iso, path);
      CREATE INDEX IF NOT EXISTS entries_iso_path ON entries(iso, path);
      CREATE INDEX IF NOT EXISTS entries_focal_mm ON entries(focal_mm);
      CREATE INDEX IF NOT EXISTS entries_aperture ON entries(aperture);
      CREATE INDEX IF NOT EXISTS entries_shutter_seconds ON entries(shutter_seconds);
      CREATE INDEX IF NOT EXISTS entries_file_format ON entries(file_format);
      CREATE INDEX IF NOT EXISTS entries_film_stock_path ON entries(film_stock, path) WHERE film_stock IS NOT NULL;
    `);
    this.putMeta('schema_version', '3');
    this.initialized = true;
  }

  putMeta(key, value) {
    this.db.prepare(
      'INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
    ).run(key, typeof value === 'string' ? value : JSON.stringify(value));
  }

  getMeta(key) {
    const row = this.db.prepare('SELECT value FROM meta WHERE key = ?').get(key);
    return row ? row.value : null;
  }

  agentRevision() {
    if (!this.initialized) return 0;
    const raw = this.getMeta('agentRevision');
    if (raw === null) return 0;
    const n = Number(JSON.parse(raw));
    return Number.isSafeInteger(n) && n >= 0 ? n : 0;
  }

  checkRevision(expected) {
    const current = this.agentRevision();
    if (current !== (expected ?? 0)) {
      throw new Error('Agent changed the library');
    }
  }

  entryColumns(row) {
    const path = typeof row.path === 'string' ? row.path : '';
    const folder = typeof row.folder === 'string' ? row.folder : '';
    const name = typeof row.name === 'string' ? row.name : '';
    const rawRating = typeof row.rating === 'number' && Number.isFinite(row.rating) ? Math.round(row.rating) : 0;
    const rating = rawRating >= 0 && rawRating <= 5 ? rawRating : 0;
    const flag = VALID_FLAGS.has(row.flag) ? row.flag : 'none';
    const label = VALID_LABELS.has(row.label) ? row.label : 'none';
    const capturedAt = typeof row.capturedAt === 'string' ? row.capturedAt : '';
    const edited = row.edited === true ? 1 : 0;
    return [path, folder, name, rating, flag, label, capturedAt, edited, JSON.stringify(row)];
  }

  saveInto(catalog) {
    this.ensureSchema();
    this.db.exec('BEGIN IMMEDIATE');
    try {
      this.checkRevision(catalog.agentRevision ?? 0);
      const keepEntries = new Set();
      const upsertEntry = this.db.prepare(`
        INSERT INTO entries(path, folder, name, rating, flag, label, captured_at, edited, json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
          folder=excluded.folder, name=excluded.name, rating=excluded.rating,
          flag=excluded.flag, label=excluded.label, captured_at=excluded.captured_at,
          edited=excluded.edited, json=excluded.json
      `);
      for (const row of catalog.entries ?? []) {
        const cols = this.entryColumns(row);
        if (!cols[0]) continue;
        keepEntries.add(cols[0]);
        upsertEntry.run(...cols);
      }
      for (const r of this.db.prepare('SELECT path FROM entries').all()) {
        if (!keepEntries.has(r.path)) this.db.prepare('DELETE FROM entries WHERE path = ?').run(r.path);
      }
      const syncJsonTable = (table, keyCol, rows) => {
        const keep = new Set();
        const stmt = this.db.prepare(
          `INSERT INTO ${table}(${keyCol}, json) VALUES (?, ?) ON CONFLICT(${keyCol}) DO UPDATE SET json=excluded.json`,
        );
        for (const row of rows ?? []) {
          const id = typeof row[keyCol] === 'string' ? row[keyCol] : '';
          if (!id) continue;
          keep.add(id);
          stmt.run(id, JSON.stringify(row));
        }
        for (const r of this.db.prepare(`SELECT ${keyCol} AS k FROM ${table}`).all()) {
          if (!keep.has(r.k)) this.db.prepare(`DELETE FROM ${table} WHERE ${keyCol} = ?`).run(r.k);
        }
      };
      syncJsonTable('folders', 'path', catalog.folders);
      syncJsonTable('collections', 'id', catalog.collections);
      syncJsonTable('smart_collections', 'id', catalog.smartCollections);
      this.putMeta('version', catalog.version ?? 1);
      this.putMeta('lastView', catalog.lastView ?? 'library');
      this.putMeta('lastSelection', catalog.lastSelection ?? null);
      this.putMeta('updatedAt', catalog.updatedAt ?? 0);
      this.db.exec('COMMIT');
    } catch (err) {
      this.db.exec('ROLLBACK');
      throw err;
    }
  }

  upsertEntries(entries, updatedAt, revision = 0) {
    if (!this.initialized) throw new Error('catalog database is not initialized');
    this.db.exec('BEGIN IMMEDIATE');
    try {
      this.checkRevision(revision);
      const stmt = this.db.prepare(`
        INSERT INTO entries(path, folder, name, rating, flag, label, captured_at, edited, json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
          folder=excluded.folder, name=excluded.name, rating=excluded.rating,
          flag=excluded.flag, label=excluded.label, captured_at=excluded.captured_at,
          edited=excluded.edited, json=excluded.json
      `);
      for (const row of entries) {
        const cols = this.entryColumns(row);
        if (!cols[0]) continue;
        stmt.run(...cols);
      }
      this.putMeta('updatedAt', Math.trunc(updatedAt));
      this.db.exec('COMMIT');
    } catch (err) {
      this.db.exec('ROLLBACK');
      throw err;
    }
  }

  deleteEntries(paths, updatedAt, revision = 0) {
    if (!this.initialized) throw new Error('catalog database is not initialized');
    this.db.exec('BEGIN IMMEDIATE');
    try {
      this.checkRevision(revision);
      const stmt = this.db.prepare('DELETE FROM entries WHERE path = ?');
      for (const p of paths) {
        if (p) stmt.run(p);
      }
      this.putMeta('updatedAt', Math.trunc(updatedAt));
      this.db.exec('COMMIT');
    } catch (err) {
      this.db.exec('ROLLBACK');
      throw err;
    }
  }

  /** Simulates an external CLI/agent write bumping agentRevision in SQLite. */
  externalAgentWrite(mutator) {
    this.ensureSchema();
    const currentRev = this.agentRevision();
    const doc = this.loadFullDocument();
    const nextDoc = mutator(doc);
    const nextRev = currentRev + 1;
    this.saveInto({ ...nextDoc, agentRevision: currentRev });
    this.putMeta('agentRevision', nextRev);
    return nextRev;
  }

  columnJson(table) {
    const out = [];
    for (const row of this.db.prepare(`SELECT json FROM ${table}`).all()) {
      try {
        out.push(JSON.parse(row.json));
      } catch {
        // Invalid JSON skipped, mirroring column_json in catalog_db.rs
      }
    }
    return out;
  }

  loadFullDocument() {
    if (!this.initialized) return null;
    const metaJson = (key, fallback) => {
      const raw = this.getMeta(key);
      if (raw === null) return fallback;
      try {
        return JSON.parse(raw);
      } catch {
        return fallback;
      }
    };
    return {
      version: metaJson('version', 1),
      folders: this.columnJson('folders'),
      entries: this.columnJson('entries'),
      collections: this.columnJson('collections'),
      smartCollections: this.columnJson('smart_collections'),
      lastView: metaJson('lastView', 'library'),
      lastSelection: metaJson('lastSelection', null),
      updatedAt: metaJson('updatedAt', 0),
      agentRevision: this.agentRevision(),
    };
  }

  loadPage(limit = SNAPSHOT_PAGE_LIMIT, afterRow = 0) {
    if (!this.initialized) return null;
    if (!Number.isInteger(limit) || limit < 1 || limit > 1000 || afterRow < 0) {
      throw new Error('catalog snapshot limit must be 1\u20131000 with a nonnegative cursor');
    }
    const rows = this.db
      .prepare('SELECT rowid, json FROM entries WHERE rowid > ? AND json_valid(json) ORDER BY rowid LIMIT ?')
      .all(afterRow, limit + 1);
    const entries = [];
    let last = afterRow;
    let nextRow = null;
    for (const r of rows) {
      if (entries.length === limit) {
        nextRow = last;
        break;
      }
      entries.push(JSON.parse(r.json));
      last = r.rowid;
    }
    const page =
      afterRow === 0
        ? { ...this.loadFullDocument(), entries, nextRow, agentRevision: this.agentRevision() }
        : { entries, nextRow, agentRevision: this.agentRevision() };
    return page;
  }

  queryEntries(q) {
    const limit = q.limit ?? 200;
    if (!Number.isInteger(limit) || limit < 1 || limit > 1000) {
      throw new Error('catalog query limit must be 1\u20131000');
    }
    if (q.ratingMin !== undefined && (!Number.isInteger(q.ratingMin) || q.ratingMin < 0 || q.ratingMin > 5)) {
      throw new Error('catalog rating must be 0\u20135');
    }
    if (q.iso !== undefined && (typeof q.iso !== 'number' || !Number.isFinite(q.iso) || q.iso <= 0)) {
      throw new Error('catalog ISO must be positive and finite');
    }
    if (q.flag !== undefined && !VALID_FLAGS.has(q.flag)) {
      throw new Error('invalid catalog flag filter');
    }
    if (q.label !== undefined && !VALID_LABELS.has(q.label)) {
      throw new Error('invalid catalog label filter');
    }
    if (!this.initialized) return { entries: [], nextCursor: null };

    const args = [q.after ?? ''];
    let sql = 'SELECT e.path, e.json FROM entries e WHERE e.path > ?1 AND json_valid(e.json)';
    const push = (val) => {
      args.push(val);
      return args.length;
    };
    if (q.folder !== undefined) {
      const idx = push(q.folder);
      sql += ` AND catalog_folder_contains(?${idx}, e.folder)`;
    }
    if (q.ratingMin !== undefined && q.ratingMin > 0) {
      const idx = push(q.ratingMin);
      sql += ` AND e.rating >= ?${idx}`;
    }
    if (q.flag !== undefined) {
      const idx = push(q.flag);
      sql += ` AND e.flag = ?${idx}`;
    }
    if (q.label !== undefined) {
      const idx = push(q.label);
      sql += ` AND e.label = ?${idx}`;
    }
    if (q.editedOnly === true) {
      sql += ' AND e.edited = 1';
    }
    if (q.lens !== undefined && q.lens !== '') {
      const idx = push(q.lens);
      sql += ` AND e.lens = ?${idx}`;
    }
    if (q.iso !== undefined) {
      const idx = push(q.iso);
      sql += ` AND e.iso = ?${idx}`;
    }
    if (q.filmStock !== undefined && q.filmStock !== '') {
      const idx = push(q.filmStock);
      sql += ` AND e.film_stock = ?${idx}`;
    }
    if (q.collectionId !== undefined) {
      const idx = push(q.collectionId);
      sql += ` AND catalog_key(e.path) IN (
        SELECT catalog_key(member.value) FROM collections c,
          json_each(CASE WHEN json_valid(c.json) THEN c.json ELSE '{}' END, '$.paths') AS member
        WHERE c.id = ?${idx} AND member.type = 'text')`;
    }
    const limitIdx = push(limit + 1);
    sql += ` ORDER BY e.path LIMIT ?${limitIdx}`;

    const rows = this.db.prepare(sql).all(...args);
    const entries = [];
    let lastPath = null;
    let nextCursor = null;
    for (const r of rows) {
      if (entries.length === limit) {
        nextCursor = lastPath;
        break;
      }
      entries.push(JSON.parse(r.json));
      lastPath = r.path;
    }
    return { entries, nextCursor };
  }
}

// ---------------------------------------------------------------------------
// Independent Ground-Truth Computations
// ---------------------------------------------------------------------------

export function buildExpectedNativeQuery(state) {
  const { catalog, filters, open, persistedCatalog, supportsNativeQuery } = state;
  if (!open || catalog !== persistedCatalog || !supportsNativeQuery) return null;
  if (filters.smartId || filters.keyword || filters.search.trim()) return null;
  const { folder, ratingMin, collectionId, flag, label, editedOnly, lens, iso, filmStock } = filters;
  const hasFlag = flag !== 'all';
  const hasLabel = label !== 'all';
  if (!folder && !ratingMin && !collectionId && !hasFlag && !hasLabel && !editedOnly && !lens && iso === undefined && !filmStock) {
    return null;
  }
  if (collectionId && !catalog.collections.some((c) => c.id === collectionId)) return null;
  return {
    limit: NATIVE_PAGE_LIMIT,
    ...(folder ? { folder } : {}),
    ...(ratingMin ? { ratingMin } : {}),
    ...(hasFlag ? { flag } : {}),
    ...(hasLabel ? { label } : {}),
    ...(editedOnly ? { editedOnly: true } : {}),
    ...(collectionId ? { collectionId } : {}),
    ...(lens ? { lens } : {}),
    ...(iso !== undefined ? { iso } : {}),
    ...(filmStock ? { filmStock } : {}),
  };
}

export function computeExpectedNativePagination(db, query, realCatalogMod) {
  if (!query) return { pages: [], totalQueries: 0, paths: new Set(), cursors: [] };
  const pages = [];
  const paths = new Set();
  const cursors = [];
  let after = null;
  for (;;) {
    const req = after === null ? { ...query } : { ...query, after };
    const rawPage = db.queryEntries(req);
    const decoded = realCatalogMod.decodeCatalog({ entries: rawPage.entries }).entries;
    for (const e of decoded) paths.add(e.path);
    pages.push({ req, count: decoded.length, paths: decoded.map((e) => e.path), nextCursor: rawPage.nextCursor });
    if (rawPage.nextCursor !== null) cursors.push(rawPage.nextCursor);
    after = rawPage.nextCursor;
    if (after === null) break;
  }
  return { pages, totalQueries: pages.length, paths, cursors };
}

export function computeTruthVisible(realCatalogMod, catalog, filters, sort) {
  const candidates = realCatalogMod.filterEntries(realCatalogMod.sourceEntries(catalog, filters), filters);
  return realCatalogMod.sortEntries(candidates, sort);
}

/** Independent oracle for selection, Shift-range, keyboard move, openSelection & ExportPage targets. */
export function computeTruthInteractionSequence(visibleEntries, catalogEntries, columns) {
  const visiblePaths = visibleEntries.map((e) => e.path);
  const out = {};

  // 1. selectOnly + forward selectRange + backward selectRange
  if (visiblePaths.length >= 4) {
    const anchor = visiblePaths[1];
    out.forwardRange = {
      selection: visiblePaths.slice(1, 4),
      anchor, // anchor must NOT change during selectRange
    };
    out.backwardRange = {
      selection: visiblePaths.slice(0, 2),
      anchor, // still unchanged
    };
  }
  // 2. selectRange with null anchor -> defaults to visible[0]
  if (visiblePaths.length >= 3) {
    out.nullAnchorRange = {
      selection: visiblePaths.slice(0, 3),
      anchor: null,
    };
  }
  // 3. selectRange with out-of-view anchor -> falls back to selectOnly(target)
  if (visiblePaths.length >= 2) {
    out.outOfViewAnchorRange = {
      selection: [visiblePaths[1]],
      anchor: visiblePaths[1],
    };
  }
  // 4. selectAll
  out.selectAll = [...visiblePaths];

  // 5. Keyboard moveSelection(delta, skip?)
  const move = (currentSelection, delta, skip) => {
    const idx = visiblePaths.indexOf(currentSelection.at(-1));
    let next = Math.max(0, Math.min(visiblePaths.length - 1, idx < 0 ? 0 : idx + delta));
    if (skip && visiblePaths[next] === skip) next += Math.sign(delta);
    const entry = visiblePaths[next];
    return entry ? { selection: [entry], anchor: entry } : { selection: [...currentSelection], anchor: currentSelection.at(-1) ?? null };
  };
  if (visiblePaths.length >= 6) {
    const s0 = move([], 1); // unselected -> index 0
    const s1 = move(s0.selection, 1); // right -> index 1
    const s2 = move(s1.selection, columns); // down -> min(len-1, 1 + columns)
    const s3 = move(s2.selection, -columns); // up -> back to index 1
    const s4 = move(s3.selection, -1); // left -> index 0
    const s5 = move([visiblePaths[0]], 1, visiblePaths[1]); // skip ref at index 1 -> index 2
    out.keyboard = { s0, s1, s2, s3, s4, s5 };
  }

  // 6. Export targets via openSelection + ModuleBar.showModule('export') + ExportPage
  if (visiblePaths.length >= 3) {
    const hiddenPath = catalogEntries.find((e) => !visiblePaths.includes(e.path))?.path ?? '/photos/__not_in_view__.ARW';
    const rawSelection = [visiblePaths[2], hiddenPath, visiblePaths[0]];
    const anchor = visiblePaths[2];
    const focus = rawSelection.includes(anchor) ? anchor : rawSelection[rawSelection.length - 1];
    const browsable = new Set(visiblePaths);
    const picked = rawSelection.filter((p) => browsable.has(p));
    const active = picked.includes(focus) ? focus : picked[picked.length - 1];
    const focusEntry = visibleEntries.find((e) => e.path === active) ?? visibleEntries[0];
    out.exportHandoff = {
      rawSelection,
      anchor,
      folder: focusEntry.folder,
      filmstripPaths: [...visiblePaths],
      active,
      picked,
      exportSelectedScope: picked.length ? picked : active ? [active] : [],
      exportCurrentScope: active ? [active] : [],
    };
  }
  return out;
}

// ---------------------------------------------------------------------------
// Reference Browse Runtime (Arm A & Arm B) + 28 Controlled Mutants
// ---------------------------------------------------------------------------

/**
 * Reference implementation of the desktop browse state machine used ONLY for
 * `--self-test` and mutation proof. In R2 integrated verification, `--runner`
 * plugs in the real frozen Arm A / Arm B candidate adapter instead.
 */
export async function createReferenceAdapter(arm, options = {}) {
  const realMod = options.realCatalogMod ?? (await loadRealTsCatalog());
  const mutant = options.mutant ?? null;
  const db = options.db ?? new OracleSqliteDb();

  let currentArm = arm; // 'A' | 'B'
  let sqliteReady = false;
  let snapshotComplete = false; // true ONLY after full SQLite snapshot load/save without staleness
  let persistedSnapshotRef = null; // exact Catalog ref known to be complete & persisted in SQLite
  let externalConflictStale = false;
  let supportsNativeOverride = null;

  let queryHooks = {
    failAtCall: new Map(), // 1-based call index -> Error
    deferAll: false,
    deferredQueue: [],
    duplicateCursorAtCall: new Map(), // 1-based call index -> forced cursor string
    failLoadAtPage: new Map(), // 1-based page index -> Error
    nextSaveError: null,
    deferSave: false,
    deferredSaves: [],
  };

  let state = {
    catalog: realMod.emptyCatalog(),
    persistedCatalog: null,
    browseResult: null,
    filters: { ...realMod.FILTERS_DEFAULT },
    sort: { ...realMod.SORT_DEFAULT },
    selection: [],
    anchor: null,
    referencePath: null,
    ready: false,
    open: false,
    error: null,
    libraryScope: 'all',
  };

  let browseGeneration = 0;
  let totalQueryCalls = 0;
  let lastRefreshStats = {
    queryCalls: 0,
    skippedNativeQuery: false,
    fallbackUsed: false,
    browseResultPublished: false,
    errors: 0,
    recordedQueries: [],
  };
  let lastOpenCollection = null;
  let visibleCache = undefined;
  let saveQueue = Promise.resolve();
  let abaLeakedSkip = false;

  const portSupportsNative = () => {
    if (supportsNativeOverride !== null) return supportsNativeOverride;
    return sqliteReady;
  };

  const resetQueryHooks = () => {
    queryHooks = {
      failAtCall: new Map(),
      deferAll: false,
      deferredQueue: [],
      duplicateCursorAtCall: new Map(),
      failLoadAtPage: new Map(),
      nextSaveError: null,
      deferSave: false,
      deferredSaves: [],
    };
  };

  const port = {
    supportsNativeQuery: () => portSupportsNative(),
    agentRevision: async () => db.agentRevision(),
    async load() {
      sqliteReady = false;
      snapshotComplete = false;
      persistedSnapshotRef = null;
      let pageIdx = 1;
      if (queryHooks.failLoadAtPage.has(pageIdx)) {
        const err = queryHooks.failLoadAtPage.get(pageIdx);
        queryHooks.failLoadAtPage.delete(pageIdx);
        throw err;
      }
      const doc = db.loadPage(SNAPSHOT_PAGE_LIMIT, 0);
      if (!doc) {
        return realMod.emptyCatalog();
      }
      const entries = [...doc.entries];
      let afterRow = 0;
      let nextRow = doc.nextRow;
      while (nextRow != null) {
        pageIdx += 1;
        if (queryHooks.failLoadAtPage.has(pageIdx)) {
          const err = queryHooks.failLoadAtPage.get(pageIdx);
          queryHooks.failLoadAtPage.delete(pageIdx);
          if (mutant === 'M06_armB_skips_after_failed_reload') {
            snapshotComplete = true;
          }
          throw err;
        }
        if (!Number.isSafeInteger(nextRow) || nextRow <= afterRow) {
          throw new Error('Invalid catalogue snapshot cursor');
        }
        afterRow = nextRow;
        const page = db.loadPage(SNAPSHOT_PAGE_LIMIT, afterRow);
        if (!page) throw new Error('The catalogue snapshot disappeared during loading');
        if (page.agentRevision !== doc.agentRevision) throw new Error('Agent changed catalogue during loading');
        entries.push(...page.entries);
        nextRow = page.nextRow;
      }
      sqliteReady = true;
      snapshotComplete = true;
      externalConflictStale = false;
      const decoded = realMod.decodeCatalog({ ...doc, entries });
      persistedSnapshotRef = decoded;
      return decoded;
    },
    async query(q) {
      totalQueryCalls += 1;
      lastRefreshStats.queryCalls += 1;
      lastRefreshStats.recordedQueries.push(clone(q));
      const callNum = lastRefreshStats.queryCalls;

      const exec = () => {
        if (queryHooks.failAtCall.has(callNum)) {
          const err = queryHooks.failAtCall.get(callNum);
          queryHooks.failAtCall.delete(callNum);
          throw err;
        }
        const raw = db.queryEntries(q);
        let decodedEntries = realMod.decodeCatalog({ entries: raw.entries }).entries;
        let nextCursor = raw.nextCursor;
        if (mutant === 'M15_page_boundary_off_by_one_500' && q.limit === 500) {
          if (decodedEntries.length === 500 && nextCursor === null) {
            nextCursor = decodedEntries[499].path;
          } else if (decodedEntries.length === 500 && nextCursor !== null) {
            nextCursor = null;
          }
        }
        if (queryHooks.duplicateCursorAtCall.has(callNum)) {
          nextCursor = queryHooks.duplicateCursorAtCall.get(callNum);
        }
        return { entries: decodedEntries, nextCursor };
      };

      if (queryHooks.deferAll) {
        const d = deferred();
        queryHooks.deferredQueue.push({
          q: clone(q),
          resolve: () => {
            try {
              d.resolve(exec());
            } catch (e) {
              d.reject(e);
            }
          },
          resolveCustom: (page) => d.resolve(page),
          reject: (e) => d.reject(e),
        });
        return d.promise;
      }
      return exec();
    },
    async save(catalog) {
      if (queryHooks.deferSave) {
        const d = deferred();
        queryHooks.deferredSaves.push({
          finish: () => {
            try {
              if (queryHooks.nextSaveError) {
                const e = queryHooks.nextSaveError;
                queryHooks.nextSaveError = null;
                throw e;
              }
              db.saveInto(realMod.encodeCatalog(catalog));
              sqliteReady = true;
              snapshotComplete = true;
              externalConflictStale = false;
              d.resolve();
            } catch (err) {
              d.reject(err);
            }
          },
          reject: (err) => d.reject(err),
        });
        return d.promise;
      }
      if (queryHooks.nextSaveError) {
        const e = queryHooks.nextSaveError;
        queryHooks.nextSaveError = null;
        throw e;
      }
      db.saveInto(realMod.encodeCatalog(catalog));
      sqliteReady = true;
      snapshotComplete = true;
      externalConflictStale = false;
    },
    async upsertEntries(entries, updatedAt, revision) {
      if (queryHooks.deferSave) {
        const d = deferred();
        queryHooks.deferredSaves.push({
          finish: () => {
            try {
              if (queryHooks.nextSaveError) {
                const e = queryHooks.nextSaveError;
                queryHooks.nextSaveError = null;
                throw e;
              }
              db.upsertEntries(entries, updatedAt, revision);
              d.resolve();
            } catch (err) {
              d.reject(err);
            }
          },
          reject: (err) => d.reject(err),
        });
        return d.promise;
      }
      if (queryHooks.nextSaveError) {
        const e = queryHooks.nextSaveError;
        queryHooks.nextSaveError = null;
        throw e;
      }
      db.upsertEntries(entries, updatedAt, revision);
    },
    async deleteEntries(paths, updatedAt, revision) {
      if (queryHooks.deferSave) {
        const d = deferred();
        queryHooks.deferredSaves.push({
          finish: () => {
            try {
              if (queryHooks.nextSaveError) {
                const e = queryHooks.nextSaveError;
                queryHooks.nextSaveError = null;
                throw e;
              }
              db.deleteEntries(paths, updatedAt, revision);
              d.resolve();
            } catch (err) {
              d.reject(err);
            }
          },
          reject: (err) => d.reject(err),
        });
        return d.promise;
      }
      if (queryHooks.nextSaveError) {
        const e = queryHooks.nextSaveError;
        queryHooks.nextSaveError = null;
        throw e;
      }
      db.deleteEntries(paths, updatedAt, revision);
    },
  };

  function set(patch) {
    state = { ...state, ...patch };
  }

  function mutantFilterEntries(entries, filters) {
    if (mutant === 'M14_folder_prefix_bug' && filters.folder) {
      const f = filters.folder.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
      return entries.filter((e) => {
        const ef = e.folder.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
        return ef.startsWith(f) && realMod.filterEntries([e], { ...filters, folder: null }).length === 1;
      });
    }
    if (mutant === 'M21_flag_none_ignored' && filters.flag === 'none') {
      return realMod.filterEntries(entries, { ...filters, flag: 'all' });
    }
    return realMod.filterEntries(entries, filters);
  }

  function mutantSourceEntries(catalog, filters) {
    if (mutant === 'M28_unicode_case_collection_miss' && filters.collectionId) {
      const col = catalog.collections.find((c) => c.id === filters.collectionId);
      if (col) {
        const wanted = new Set(col.paths);
        return catalog.entries.filter((e) => wanted.has(e.path)); // missing .toLowerCase()
      }
    }
    return realMod.sourceEntries(catalog, filters);
  }

  function mutantSortEntries(entries, sort) {
    if (mutant === 'M09_sort_uses_sqlite_path_order') {
      const byPath = [...entries].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
      return realMod.sortEntries(byPath, sort);
    }
    if (mutant === 'M10_name_sort_non_numeric' && sort.key === 'name') {
      const dir = sort.descending ? -1 : 1;
      return [...entries].sort((a, b) => dir * a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
    }
    if (mutant === 'M11_name_sort_case_sensitive' && sort.key === 'name') {
      const dir = sort.descending ? -1 : 1;
      return [...entries].sort((a, b) => dir * a.name.localeCompare(b.name, undefined, { numeric: true }));
    }
    if (mutant === 'M12_rating_tie_desc_name' && (sort.key === 'rating' || sort.key === 'date')) {
      const dir = sort.descending ? -1 : 1;
      return [...entries].sort((a, b) => {
        const primary = sort.key === 'rating' ? a.rating - b.rating : a.mtimeMs - b.mtimeMs;
        return dir * (primary || a.name.localeCompare(b.name));
      });
    }
    if (mutant === 'M13_captured_no_mtime_fallback' && sort.key === 'captured') {
      const dir = sort.descending ? -1 : 1;
      const cap = (e) => {
        if (!e.capturedAt) return 0;
        const ms = Date.parse(e.capturedAt.replace(/^(\d{4}):(\d{2}):(\d{2})/, '$1-$2-$3').replace(' ', 'T'));
        return Number.isFinite(ms) ? ms : 0;
      };
      return [...entries].sort((a, b) => dir * (cap(a) - cap(b)) || a.name.localeCompare(b.name));
    }
    return realMod.sortEntries(entries, sort);
  }

  function visibleEntries() {
    const { catalog, filters, sort, browseResult } = state;
    let paths =
      browseResult?.catalog === catalog && browseResult.filters === filters ? browseResult.paths : null;
    if (mutant === 'M08_armB_ignores_unsaved_edit' && currentArm === 'B' && state.persistedCatalog && catalog !== state.persistedCatalog) {
      return mutantSortEntries(mutantFilterEntries(mutantSourceEntries(state.persistedCatalog, filters), filters), sort);
    }
    if (
      visibleCache?.catalog === catalog &&
      visibleCache.filters === filters &&
      visibleCache.sort === sort &&
      visibleCache.paths === paths
    ) {
      return visibleCache.entries;
    }
    const candidates = paths
      ? catalog.entries.filter((entry) => paths.has(entry.path))
      : mutantFilterEntries(mutantSourceEntries(catalog, filters), filters);
    const entries = mutantSortEntries(candidates, sort);
    visibleCache = { catalog, filters, sort, paths, entries };
    return entries;
  }

  function isCompletePersistedSnapshot(catalog) {
    if (mutant === 'M05_armB_skips_incomplete_snapshot') return true;
    if (mutant === 'M06_armB_skips_after_failed_reload') return snapshotComplete;
    if (mutant === 'M07_armB_skips_after_agent_conflict_rollback') {
      return snapshotComplete && persistedSnapshotRef === catalog;
    }
    return snapshotComplete && !externalConflictStale && persistedSnapshotRef === catalog;
  }

  async function refreshCatalogBrowse() {
    const effectiveArm = mutant === 'M27_aba_rollback_leaks_state' && abaLeakedSkip ? 'B' : currentArm;
    lastRefreshStats = {
      queryCalls: 0,
      skippedNativeQuery: false,
      fallbackUsed: false,
      browseResultPublished: false,
      errors: 0,
      recordedQueries: [],
    };

    const { catalog, filters, open, persistedCatalog, browseResult } = state;

    // Mutant M03: Arm B returns early BEFORE incrementing browseGeneration!
    const willBCheckEarly = effectiveArm === 'B' && mutant === 'M03_armB_no_gen_invalidation';
    let generation;
    if (!willBCheckEarly) {
      generation = ++browseGeneration;
    }

    const shouldClearStale = browseResult && (browseResult.catalog !== catalog || browseResult.filters !== filters || !open);
    if (shouldClearStale && !(mutant === 'M26_reopen_retains_stale_browseResult' && !open)) {
      if (!(effectiveArm === 'B' && mutant === 'M04_armB_keeps_stale_browseResult')) {
        set({ browseResult: null });
      }
    }

    if (!open || catalog !== persistedCatalog || !port.supportsNativeQuery()) return lastRefreshStats;
    const searchActive = mutant === 'M20_whitespace_search_blocks_query' ? filters.search.length > 0 : filters.search.trim().length > 0;
    if (filters.smartId || filters.keyword || searchActive) return lastRefreshStats;

    const { folder, ratingMin, collectionId, flag, label, editedOnly, lens, iso, filmStock } = filters;
    const hasFlag = mutant === 'M21_flag_none_ignored' ? flag === 'pick' || flag === 'reject' : flag !== 'all';
    const hasLabel = label !== 'all';
    if (!folder && !ratingMin && !collectionId && !hasFlag && !hasLabel && !editedOnly && !lens && iso === undefined && !filmStock) {
      return lastRefreshStats;
    }
    if (mutant !== 'M22_missing_collection_queries_db') {
      if (collectionId && !catalog.collections.some((c) => c.id === collectionId)) return lastRefreshStats;
    }

    // Mutant M01: Arm A falls back to memory (cheating both-arms-fallback)
    if (effectiveArm === 'A' && mutant === 'M01_both_arms_fallback') {
      lastRefreshStats.fallbackUsed = true;
      return lastRefreshStats;
    }

    // Arm B skip decision
    if (effectiveArm === 'B' && mutant !== 'M02_armB_never_skips') {
      if (isCompletePersistedSnapshot(catalog)) {
        if (mutant !== 'M04_armB_keeps_stale_browseResult' && state.browseResult !== null) {
          set({ browseResult: null });
        }
        lastRefreshStats.skippedNativeQuery = true;
        return lastRefreshStats;
      }
    }

    if (willBCheckEarly) {
      generation = ++browseGeneration;
    }

    const query = {
      limit: NATIVE_PAGE_LIMIT,
      ...(folder ? { folder } : {}),
      ...(ratingMin ? { ratingMin } : {}),
      ...(hasFlag ? { flag } : {}),
      ...(hasLabel ? { label } : {}),
      ...(editedOnly ? { editedOnly: true } : {}),
      ...(collectionId ? { collectionId } : {}),
      ...(lens ? { lens } : {}),
      ...(iso !== undefined ? { iso } : {}),
      ...(filmStock ? { filmStock } : {}),
    };

    const current = () => {
      const live = state;
      if (mutant === 'M18_stale_response_overwrites_rapid_switch') {
        return live.open && live.catalog === catalog && live.persistedCatalog === catalog;
      }
      if (mutant === 'M19_stale_response_when_closed') {
        return generation === browseGeneration && live.catalog === catalog && live.persistedCatalog === catalog && live.filters === filters;
      }
      return (
        generation === browseGeneration &&
        live.open &&
        live.catalog === catalog &&
        live.persistedCatalog === catalog &&
        live.filters === filters
      );
    };

    const paths = new Set();
    const cursors = new Set();
    try {
      let after = null;
      do {
        const page = await port.query(after === null ? query : { ...query, after });
        if (!current()) return lastRefreshStats;
        for (const entry of page.entries) paths.add(entry.path);
        after = page.nextCursor;
        if (after !== null) {
          if (cursors.has(after)) {
            if (mutant === 'M17_partial_publish_on_duplicate_cursor') {
              set({ browseResult: { catalog, filters, paths } });
              lastRefreshStats.browseResultPublished = true;
            }
            return lastRefreshStats;
          }
          cursors.add(after);
        }
      } while (after !== null);
      set({ browseResult: { catalog, filters, paths } });
      lastRefreshStats.browseResultPublished = true;
    } catch {
      lastRefreshStats.errors += 1;
      lastRefreshStats.fallbackUsed = true;
      if (mutant === 'M16_partial_publish_on_page2_error' && paths.size > 0) {
        set({ browseResult: { catalog, filters, paths } });
        lastRefreshStats.browseResultPublished = true;
      }
    }
    return lastRefreshStats;
  }

  function saveError(catalog, error) {
    const message = String(error);
    const { persistedCatalog } = state;
    if (message.includes('Agent changed the library') && state.catalog === catalog && persistedCatalog) {
      externalConflictStale = true;
      set({ catalog: persistedCatalog, browseResult: null });
    }
    set({ error: `Could not save the catalog: ${message}` });
  }

  function persistFull() {
    const catalog = state.catalog;
    saveQueue = saveQueue
      .then(async () => {
        await port.save(catalog);
        // R1a: snapshot binding is strictly limited to the exact Catalog object
        // returned by a complete SQLite load(); a newly saved object falls back to A.
        if (mutant === 'M29_armB_skips_post_save_new_object') persistedSnapshotRef = catalog;
        set({ persistedCatalog: catalog });
      })
      .catch((e) => saveError(catalog, e));
    return saveQueue;
  }

  function persistEntries(paths) {
    if (paths.length === 0) return Promise.resolve();
    const catalog = state.catalog;
    const wanted = new Set(paths);
    const entries = catalog.entries.filter((e) => wanted.has(e.path));
    if (entries.length === 0) return Promise.resolve();
    const wasComplete = snapshotComplete && !externalConflictStale && persistedSnapshotRef === state.persistedCatalog;
    saveQueue = saveQueue
      .then(async () => {
        if (port.supportsNativeQuery()) {
          await port.upsertEntries(entries, catalog.updatedAt || Date.now(), catalog.agentRevision ?? 0);
          if (mutant === 'M29_armB_skips_post_save_new_object' && wasComplete) persistedSnapshotRef = catalog;
          set({ persistedCatalog: catalog });
          return;
        }
        await port.save(catalog);
        if (mutant === 'M29_armB_skips_post_save_new_object') persistedSnapshotRef = catalog;
        set({ persistedCatalog: catalog });
      })
      .catch((e) => saveError(catalog, e));
    return saveQueue;
  }

  function persistDeletedEntries(paths) {
    if (paths.length === 0) return Promise.resolve();
    const catalog = state.catalog;
    const wasComplete = snapshotComplete && !externalConflictStale && persistedSnapshotRef === state.persistedCatalog;
    saveQueue = saveQueue
      .then(async () => {
        if (port.supportsNativeQuery()) {
          await port.deleteEntries(paths, catalog.updatedAt || Date.now(), catalog.agentRevision ?? 0);
          if (mutant === 'M29_armB_skips_post_save_new_object' && wasComplete) persistedSnapshotRef = catalog;
          set({ persistedCatalog: catalog });
          return;
        }
        await port.save(catalog);
        if (mutant === 'M29_armB_skips_post_save_new_object') persistedSnapshotRef = catalog;
        set({ persistedCatalog: catalog });
      })
      .catch((e) => saveError(catalog, e));
    return saveQueue;
  }

  function scopeString(filters) {
    if (filters.folder) return `folder:${filters.folder}`;
    if (filters.collectionId) return `collection:${filters.collectionId}`;
    if (filters.smartId) return `smart:${filters.smartId}`;
    return 'all';
  }

  function resolveScope(catalog, raw) {
    if (raw.startsWith('folder:')) {
      const folder = raw.slice('folder:'.length);
      const exists =
        !!folder &&
        (catalog.folders.some((f) => f.path === folder) ||
          catalog.entries.some((e) => realMod.folderContains(folder, e.folder)));
      return exists ? { folder, collectionId: null, smartId: null } : null;
    }
    if (raw.startsWith('collection:')) {
      const id = raw.slice('collection:'.length);
      return catalog.collections.some((c) => c.id === id) ? { collectionId: id, folder: null, smartId: null } : null;
    }
    if (raw.startsWith('smart:')) {
      const id = raw.slice('smart:'.length);
      return catalog.smartCollections.some((c) => c.id === id) ? { smartId: id, folder: null, collectionId: null } : null;
    }
    return null;
  }

  return {
    get arm() {
      return currentArm;
    },
    setArm(nextArm) {
      if (currentArm === 'B' && nextArm === 'A' && mutant === 'M27_aba_rollback_leaks_state') {
        abaLeakedSkip = true;
      }
      currentArm = nextArm;
    },
    db,
    queryHooks,
    resetQueryHooks,
    setSupportsNativeOverride(val) {
      supportsNativeOverride = val;
    },
    injectIncompleteSnapshot(partialCatalog) {
      // Simulates sqliteReady=true while in-memory catalog is NOT a complete loaded snapshot.
      sqliteReady = true;
      snapshotComplete = false;
      persistedSnapshotRef = null;
      set({
        catalog: partialCatalog,
        persistedCatalog: partialCatalog,
        browseResult: null,
        ready: true,
        open: true,
      });
    },
    seedBrowseResult(browseResult) {
      set({ browseResult });
    },
    async bootFromDb(initialCatalog, opts = {}) {
      if (initialCatalog) db.saveInto(realMod.encodeCatalog(initialCatalog));
      const loaded = await port.load();
      set({
        catalog: loaded,
        persistedCatalog: loaded,
        browseResult: null,
        ready: true,
        open: opts.open ?? (loaded.entries.length > 0 || loaded.collections.some((c) => c.project)),
        filters: opts.filters ? { ...realMod.FILTERS_DEFAULT, ...opts.filters } : { ...realMod.FILTERS_DEFAULT },
        sort: opts.sort ? { ...opts.sort } : { ...realMod.SORT_DEFAULT },
        selection: [],
        anchor: null,
        error: null,
      });
      return loaded;
    },
    async refreshAgentProjects() {
      const { catalog } = state;
      const clean = () =>
        state.ready && state.catalog === catalog && state.persistedCatalog === catalog;
      if (!clean()) return false;
      const rev = await port.agentRevision();
      if (rev > (catalog.agentRevision ?? 0) && clean()) {
        const next = await port.load();
        if (next.agentRevision === rev && clean()) {
          set({ catalog: next, persistedCatalog: next, browseResult: null });
          return true;
        }
      }
      return false;
    },
    setFilters(patch, exactObject = null) {
      const next = exactObject ?? { ...state.filters, ...patch };
      set({ filters: next });
      if (patch && ('folder' in patch || 'collectionId' in patch || 'smartId' in patch)) {
        set({ libraryScope: scopeString(next) });
      }
      return next;
    },
    setSort(sort) {
      set({ sort: { ...sort } });
    },
    setLibraryOpen(open) {
      set({ open });
      if (!open) return;
      const { catalog, filters } = state;
      if (!filters.folder && !filters.collectionId && !filters.smartId) {
        const saved = resolveScope(catalog, state.libraryScope);
        if (saved) set({ filters: { ...filters, ...saved } });
      }
    },
    refreshCatalogBrowse,
    visibleEntries,
    visiblePaths: () => visibleEntries().map((e) => e.path),
    selectOnly(path) {
      set({ selection: [path], anchor: path });
    },
    toggleSelection(path) {
      const has = state.selection.includes(path);
      set({ selection: has ? state.selection.filter((p) => p !== path) : [...state.selection, path], anchor: path });
    },
    selectRange(path) {
      const visible = visibleEntries();
      const anchor = state.anchor ?? visible[0]?.path ?? path;
      const from = visible.findIndex((e) => e.path === anchor);
      const to = visible.findIndex((e) => e.path === path);
      if (from < 0 || to < 0) {
        set({ selection: [path], anchor: path });
        return;
      }
      const [lo, hi] = from <= to ? [from, to] : [to, from];
      const nextSel = visible.slice(lo, hi + 1).map((e) => e.path);
      if (mutant === 'M23_range_mutates_anchor') {
        set({ selection: nextSel, anchor: path });
      } else {
        set({ selection: nextSel });
      }
    },
    selectAll() {
      set({ selection: visibleEntries().map((e) => e.path) });
    },
    clearSelection() {
      set({ selection: [], anchor: null });
    },
    selectVisiblePaths(paths) {
      const allowed = new Set(visibleEntries().map((e) => e.path));
      if (paths.some((p) => !allowed.has(p))) throw new Error('Photo is outside current view');
      set({ selection: [...paths], anchor: paths.at(-1) ?? null });
    },
    moveSelection(delta, skip) {
      const list = visibleEntries();
      const idx = list.findIndex((e) => e.path === state.selection.at(-1));
      const effDelta = mutant === 'M24_keyboard_wrong_column_stride' && Math.abs(delta) > 1 ? Math.sign(delta) * (Math.abs(delta) + 1) : delta;
      let next = Math.max(0, Math.min(list.length - 1, idx < 0 ? 0 : idx + effDelta));
      if (skip && list[next]?.path === skip) next += Math.sign(effDelta);
      const entry = list[next];
      if (!entry) return;
      set({ selection: [entry.path], anchor: entry.path });
    },
    openSelectionForExport(paths = state.selection, focusPath) {
      if (paths.length === 0) return null;
      const wanted = new Set(paths);
      const visible = visibleEntries();
      const collection = visible.length > 0 ? visible : state.catalog.entries.filter((e) => wanted.has(e.path));
      if (collection.length === 0) return null;
      const focus = focusPath ?? state.anchor ?? paths[paths.length - 1];
      const folder = (collection.find((e) => e.path === focus) ?? collection[0]).folder;
      const browsable = new Set(collection.map((e) => e.path));
      const picked = mutant === 'M25_export_includes_hidden_or_wrong_order' ? [...paths] : paths.filter((p) => browsable.has(p));
      const active = picked.includes(focus) ? focus : picked[picked.length - 1];
      if (!active) return null;
      set({ open: false, selection: picked, anchor: active });
      lastOpenCollection = {
        folder,
        filmstripPaths: collection.map((e) => e.path),
        active,
        picked,
        exportSelectedScope: picked.length ? picked : active ? [active] : [],
        exportCurrentScope: active ? [active] : [],
      };
      return lastOpenCollection;
    },
    setFlag(flag, paths = state.selection) {
      if (paths.length === 0) return Promise.resolve();
      set({ catalog: realMod.updateEntries(state.catalog, paths, { flag }) });
      return persistEntries(paths);
    },
    setRating(rating, paths = state.selection) {
      if (paths.length === 0) return Promise.resolve();
      set({ catalog: realMod.updateEntries(state.catalog, paths, { rating }) });
      return persistEntries(paths);
    },
    setColorLabel(label, paths = state.selection) {
      if (paths.length === 0) return Promise.resolve();
      set({ catalog: realMod.updateEntries(state.catalog, paths, { label }) });
      return persistEntries(paths);
    },
    setEntryMetadata(path, patch) {
      set({ catalog: realMod.updateEntries(state.catalog, [path], patch) });
      return persistEntries([path]);
    },
    removeFromCatalog(paths = state.selection) {
      if (paths.length === 0) return Promise.resolve();
      const removed = new Set(paths.map((p) => p.toLowerCase()));
      const membershipChanged = state.catalog.collections.some((c) => c.paths.some((p) => removed.has(p)));
      set({ catalog: realMod.removeEntries(state.catalog, paths), selection: [], anchor: null });
      return membershipChanged ? persistFull() : persistDeletedEntries(paths);
    },
    renameEntryFile(fromPath, toPath) {
      const selection = state.selection.map((p) => (p === fromPath ? toPath : p));
      const anchor = state.anchor === fromPath ? toPath : state.anchor;
      set({ catalog: realMod.renameEntry(state.catalog, fromPath, toPath), selection, anchor });
      return persistFull();
    },
    createCollectionFromSelection(name, paths = state.selection) {
      const { catalog, collection } = realMod.createCollection(state.catalog, name, paths, 1700000009999);
      if (!collection) return { collection: null, savePromise: Promise.resolve() };
      set({ catalog, filters: { ...state.filters, collectionId: collection.id, smartId: null, folder: null } });
      return { collection, savePromise: persistFull() };
    },
    getState: () => ({
      ...state,
      browseGeneration,
      totalQueryCalls,
      lastRefreshStats: clone(lastRefreshStats),
      lastOpenCollection: lastOpenCollection ? clone(lastOpenCollection) : null,
      snapshotComplete: isCompletePersistedSnapshot(state.catalog),
      sqliteReady,
    }),
    close() {
      db.close();
    },
  };
}

// ---------------------------------------------------------------------------
// Frozen Acceptance Scenarios (T01 - T25)
// ---------------------------------------------------------------------------

async function createPair(factory, realCatalogMod, catalogDoc, opts = {}) {
  const dbA = new OracleSqliteDb();
  const dbB = new OracleSqliteDb();
  const a = await factory('A', { db: dbA, realCatalogMod });
  const b = await factory('B', { db: dbB, realCatalogMod });
  await a.bootFromDb(catalogDoc, opts);
  await b.bootFromDb(catalogDoc, opts);
  return {
    a,
    b,
    close() {
      a.close();
      b.close();
    },
  };
}

function assertArmsMatchTruth({ a, b, realMod, expectQueryA, expectSkipB, expectedPagesA }) {
  const sa = a.getState();
  const sb = b.getState();
  const truth = computeTruthVisible(realMod, sa.catalog, sa.filters, sa.sort).map((e) => e.path);
  const pathsA = a.visiblePaths();
  const pathsB = b.visiblePaths();

  assertEq(pathsA, truth, 'Arm A visiblePaths vs ground truth');
  assertEq(pathsB, truth, 'Arm B visiblePaths vs ground truth');
  assertEq(pathsB, pathsA, 'Arm B vs Arm A visiblePaths');

  if (expectQueryA) {
    assertTrue(
      sa.lastRefreshStats.queryCalls === expectedPagesA,
      `Anti-cheat/pagination: Arm A expected ${expectedPagesA} native query call(s), got ${sa.lastRefreshStats.queryCalls}`,
    );
    assertTrue(!sa.lastRefreshStats.fallbackUsed, 'Anti-cheat: Arm A unexpectedly fell back instead of completing native query');
    assertTrue(sa.browseResult !== null, 'Arm A must publish browseResult after eligible native query');
    assertEq(
      [...sa.browseResult.paths].sort(),
      [...new Set(truth)].sort(),
      'Arm A browseResult.paths set vs truth set',
    );
  } else {
    assertEq(sa.lastRefreshStats.queryCalls, 0, 'Arm A should not query on non-eligible path');
  }

  if (expectSkipB) {
    assertEq(sb.lastRefreshStats.queryCalls, 0, 'Arm B must skip native query (0 calls)');
    assertTrue(sb.lastRefreshStats.skippedNativeQuery, 'Arm B must report skippedNativeQuery=true');
    assertTrue(sb.browseResult === null, 'Arm B must clear/leave browseResult=null when skipping');
  } else if (expectQueryA && expectSkipB === false) {
    // Non-complete snapshot fallback case: Arm B MUST fall back to native query
    assertEq(sb.lastRefreshStats.queryCalls, expectedPagesA, 'Arm B must NOT skip on ineligible/incomplete snapshot');
    assertTrue(!sb.lastRefreshStats.skippedNativeQuery, 'Arm B skippedNativeQuery must be false when ineligible');
  } else {
    assertEq(sb.lastRefreshStats.queryCalls, 0, 'Arm B must not query on non-native path');
    assertTrue(sb.browseResult === null, 'Arm B must not retain stale browseResult');
  }
}

export function buildAcceptanceScenarios(realMod) {
  return [
    {
      id: 'T01_boundary_0',
      description: 'Page boundary: 0 matching entries (A: 1 empty page, B: 0 queries)',
      async run(factory) {
        const entries = Array.from({ length: 12 }, (_, i) =>
          makeEntry(`/photos/zero_${String(i).padStart(3, '0')}.ARW`, { flag: 'none', mtimeMs: 1000 + i }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.a.visiblePaths().length, 0, 'T01 count');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T02_boundary_499',
      description: 'Page boundary: 499 matching entries (A: 1 page nextCursor=null, B: 0 queries)',
      async run(factory) {
        const entries = Array.from({ length: 520 }, (_, i) =>
          makeEntry(`/photos/b499_${String(i).padStart(4, '0')}.ARW`, {
            flag: i < 499 ? 'pick' : 'none',
            mtimeMs: 2000 + (i % 7),
          }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.a.visiblePaths().length, 499, 'T02 count');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T03_boundary_500',
      description: 'Page boundary: exact 500 matching entries (A: 1 page lookahead nextCursor=null, B: 0 queries)',
      async run(factory) {
        const entries = Array.from({ length: 520 }, (_, i) =>
          makeEntry(`/photos/b500_${String(i).padStart(4, '0')}.ARW`, {
            flag: i < 500 ? 'pick' : 'none',
            mtimeMs: 3000 + (i % 5),
          }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.a.visiblePaths().length, 500, 'T03 count');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T04_boundary_501_and_1001',
      description: 'Page boundaries: 501 (2 pages) and 1001 (3 pages) exact cursor progression',
      async run(factory) {
        const entries = Array.from({ length: 1020 }, (_, i) =>
          makeEntry(`/photos/b1001_${String(i).padStart(4, '0')}.ARW`, {
            flag: i < 1001 ? 'pick' : 'none',
            rating: i < 501 ? 5 : 2,
            mtimeMs: 4000 + (i % 11),
          }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          // 501 matches
          pair.a.setFilters({ flag: 'pick', ratingMin: 5 });
          pair.b.setFilters({ flag: 'pick', ratingMin: 5 });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          const exp501 = computeExpectedNativePagination(pair.a.db, { limit: 500, flag: 'pick', ratingMin: 5 }, realMod);
          assertEq(exp501.totalQueries, 2, 'oracle 501 page count');
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 2 });
          assertEq(pair.a.getState().lastRefreshStats.recordedQueries[1].after, exp501.cursors[0], '501 page-2 cursor');
          assertEq(pair.a.visiblePaths().length, 501, 'T04 501 count');

          // 1001 matches
          pair.a.setFilters({ flag: 'pick', ratingMin: 0 });
          pair.b.setFilters({ flag: 'pick', ratingMin: 0 });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          const exp1001 = computeExpectedNativePagination(pair.a.db, { limit: 500, flag: 'pick' }, realMod);
          assertEq(exp1001.totalQueries, 3, 'oracle 1001 page count');
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 3 });
          assertEq(pair.a.getState().lastRefreshStats.recordedQueries[1].after, exp1001.cursors[0], '1001 cursor 1');
          assertEq(pair.a.getState().lastRefreshStats.recordedQueries[2].after, exp1001.cursors[1], '1001 cursor 2');
          assertEq(pair.a.visiblePaths().length, 1001, 'T04 1001 count');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T05_sort_name_numeric_and_base_ties',
      description: 'Sort key `name` asc/desc: numeric collation + sensitivity=base ties preserving insertion order',
      async run(factory) {
        // Deliberately inserted in REVERSE path order so SQLite e.path order would FLIP every tie!
        const entries = [
          makeEntry('/z_dir/IMG_10.ARW', { name: 'IMG_10.ARW', flag: 'pick' }),
          makeEntry('/z_dir/photo.arw', { name: 'photo.arw', flag: 'pick' }),
          makeEntry('/a_dir/PHOTO.ARW', { name: 'PHOTO.ARW', flag: 'pick' }),
          makeEntry('/y_dir/café.arw', { name: 'café.arw', flag: 'pick' }),
          makeEntry('/b_dir/cafe.arw', { name: 'cafe.arw', flag: 'pick' }),
          makeEntry('/m_dir/IMG_2.ARW', { name: 'IMG_2.ARW', flag: 'pick' }),
          makeEntry('/c_dir/IMG_1.ARW', { name: 'IMG_1.ARW', flag: 'pick' }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          for (const descending of [false, true]) {
            pair.a.setFilters({ flag: 'pick' });
            pair.b.setFilters({ flag: 'pick' });
            pair.a.setSort({ key: 'name', descending });
            pair.b.setSort({ key: 'name', descending });
            await pair.a.refreshCatalogBrowse();
            await pair.b.refreshCatalogBrowse();
            assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
            const paths = pair.b.visiblePaths();
            // Verify insertion order tie preserved: /z_dir/photo.arw MUST precede /a_dir/PHOTO.ARW!
            assertTrue(
              paths.indexOf('/z_dir/photo.arw') < paths.indexOf('/a_dir/PHOTO.ARW'),
              `Insertion order lost for base-sensitivity tie (desc=${descending}): ${JSON.stringify(paths)}`,
            );
            assertTrue(
              paths.indexOf('/y_dir/café.arw') < paths.indexOf('/b_dir/cafe.arw'),
              `Insertion order lost for diacritic base tie (desc=${descending}): ${JSON.stringify(paths)}`,
            );
            if (!descending) {
              assertTrue(
                paths.indexOf('/m_dir/IMG_2.ARW') < paths.indexOf('/z_dir/IMG_10.ARW'),
                'Numeric sort failed: IMG_2 must precede IMG_10',
              );
            }
          }
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T06_sort_rating_date_imported_ties',
      description: 'Sort keys `rating`/`date`/`imported` asc/desc: ascending secondary name + insertion-order tertiary tie',
      async run(factory) {
        // Same rating/mtimeMs/importedAt and identical filename across folders in reverse path order
        const entries = [
          makeEntry('/z_folder/same.ARW', { name: 'same.ARW', flag: 'pick', rating: 4, mtimeMs: 5000, importedAt: 9000 }),
          makeEntry('/a_folder/same.ARW', { name: 'same.ARW', flag: 'pick', rating: 4, mtimeMs: 5000, importedAt: 9000 }),
          makeEntry('/m_folder/beta.ARW', { name: 'beta.ARW', flag: 'pick', rating: 4, mtimeMs: 5000, importedAt: 9000 }),
          makeEntry('/b_folder/alpha.ARW', { name: 'alpha.ARW', flag: 'pick', rating: 4, mtimeMs: 5000, importedAt: 9000 }),
          makeEntry('/c_folder/top.ARW', { name: 'top.ARW', flag: 'pick', rating: 5, mtimeMs: 6000, importedAt: 9500 }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          for (const key of ['rating', 'date', 'imported']) {
            for (const descending of [true, false]) {
              pair.a.setFilters({ flag: 'pick' });
              pair.b.setFilters({ flag: 'pick' });
              pair.a.setSort({ key, descending });
              pair.b.setSort({ key, descending });
              await pair.a.refreshCatalogBrowse();
              await pair.b.refreshCatalogBrowse();
              assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
              const paths = pair.b.visiblePaths();
              // Secondary name is always ascending even when descending=true
              assertTrue(
                paths.indexOf('/b_folder/alpha.ARW') < paths.indexOf('/m_folder/beta.ARW'),
                `Secondary name order wrong for ${key}:${descending}`,
              );
              // Tertiary insertion order: /z_folder/same.ARW precedes /a_folder/same.ARW
              assertTrue(
                paths.indexOf('/z_folder/same.ARW') < paths.indexOf('/a_folder/same.ARW'),
                `Tertiary insertion order lost for ${key}:${descending}`,
              );
            }
          }
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T07_sort_folder_and_captured_exif_fallback',
      description: 'Sort keys `folder` and `captured` (EXIF DateTimeOriginal + missing/corrupt fallback to mtimeMs + ties)',
      async run(factory) {
        const entries = [
          makeEntry('/dirB/x.ARW', { name: 'x.ARW', folder: '/dirB', flag: 'pick', capturedAt: '2026:05:01 12:00:00', mtimeMs: 100 }),
          makeEntry('/dirA/x.ARW', { name: 'x.ARW', folder: '/dirA', flag: 'pick', capturedAt: '2026:05:01 12:00:00', mtimeMs: 200 }),
          makeEntry('/dirA/no_exif.ARW', { name: 'no_exif.ARW', folder: '/dirA', flag: 'pick', mtimeMs: Date.parse('2026-05-02T00:00:00') }),
          makeEntry('/dirC/bad_exif.ARW', {
            name: 'bad_exif.ARW',
            folder: '/dirC',
            flag: 'pick',
            capturedAt: 'not-a-valid-exif',
            mtimeMs: Date.parse('2026-04-30T00:00:00'),
          }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          for (const key of ['folder', 'captured']) {
            for (const descending of [true, false]) {
              pair.a.setFilters({ flag: 'pick' });
              pair.b.setFilters({ flag: 'pick' });
              pair.a.setSort({ key, descending });
              pair.b.setSort({ key, descending });
              await pair.a.refreshCatalogBrowse();
              await pair.b.refreshCatalogBrowse();
              assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
            }
          }
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T08_combined_native_filters_all_9',
      description: 'All 9 native filters combined + filmStock null bypass vs active stock',
      async run(factory) {
        const match = makeEntry('/trip/day1/sub/hit.ARW', {
          folder: '/trip/day1/sub',
          rating: 4,
          flag: 'pick',
          label: 'green',
          edited: true,
          filmStock: 'kodak_portra_400',
          shooting: { lens: 'FE 35mm F1.4 GM', iso: 400 },
        });
        const bypassFilm = makeEntry('/trip/day1/sub/bypass.ARW', {
          folder: '/trip/day1/sub',
          rating: 5,
          flag: 'pick',
          label: 'green',
          edited: true,
          filmStock: null,
          shooting: { lens: 'FE 35mm F1.4 GM', iso: 400 },
        });
        const wrongIso = makeEntry('/trip/day1/sub/iso800.ARW', {
          folder: '/trip/day1/sub',
          rating: 5,
          flag: 'pick',
          label: 'green',
          edited: true,
          filmStock: 'kodak_portra_400',
          shooting: { lens: 'FE 35mm F1.4 GM', iso: 800 },
        });
        const notInCol = makeEntry('/trip/day1/sub/outside_col.ARW', {
          folder: '/trip/day1/sub',
          rating: 5,
          flag: 'pick',
          label: 'green',
          edited: true,
          filmStock: 'kodak_portra_400',
          shooting: { lens: 'FE 35mm F1.4 GM', iso: 400 },
        });
        const catalog = makeCatalog([match, bypassFilm, wrongIso, notInCol], {
          collections: [
            {
              id: 'col-1',
              name: 'Best',
              paths: [match.path.toLowerCase(), bypassFilm.path.toLowerCase(), wrongIso.path.toLowerCase()],
              createdAt: 1,
            },
          ],
        });
        const pair = await createPair(factory, realMod, catalog);
        try {
          const all9 = {
            folder: '/trip/day1',
            ratingMin: 4,
            flag: 'pick',
            label: 'green',
            editedOnly: true,
            collectionId: 'col-1',
            lens: 'FE 35mm F1.4 GM',
            iso: 400,
            filmStock: 'kodak_portra_400',
          };
          pair.a.setFilters(all9);
          pair.b.setFilters(all9);
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), [match.path], 'T08 exact intersection');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T09_flag_none_and_label_none_active',
      description: 'Active `flag: none` and `label: none` filters trigger A native query and B skip',
      async run(factory) {
        const entries = [
          makeEntry('/p/a.ARW', { flag: 'none', label: 'none' }),
          makeEntry('/p/b.ARW', { flag: 'pick', label: 'red' }),
          makeEntry('/p/c.ARW', { flag: 'reject', label: 'none' }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'none', label: 'all' });
          pair.b.setFilters({ flag: 'none', label: 'all' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/p/a.ARW'], 'T09 flag:none');

          pair.a.setFilters({ flag: 'all', label: 'none' });
          pair.b.setFilters({ flag: 'all', label: 'none' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/p/a.ARW', '/p/c.ARW'], 'T09 label:none');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T10_non_native_filters_and_whitespace_search',
      description: 'FILTERS_DEFAULT, missing collection, smartId, keyword, non-empty search vs whitespace-only search',
      async run(factory) {
        const entries = [
          makeEntry('/p/sun.ARW', { flag: 'pick', rating: 5, keywords: ['street'], title: 'Golden' }),
          makeEntry('/p/moon.ARW', { flag: 'pick', rating: 3, keywords: ['night'], title: 'Silver' }),
          makeEntry('/p/plain.ARW', { flag: 'none', rating: 1, keywords: [] }),
        ];
        const catalog = makeCatalog(entries, {
          smartCollections: [
            { id: 'smart-1', name: 'FiveStar', filters: { ...realMod.FILTERS_DEFAULT, ratingMin: 5 }, createdAt: 1 },
          ],
        });
        const pair = await createPair(factory, realMod, catalog);
        try {
          // 1. FILTERS_DEFAULT -> neither queries
          pair.a.setFilters({ ...realMod.FILTERS_DEFAULT });
          pair.b.setFilters({ ...realMod.FILTERS_DEFAULT });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });

          // 2. Missing collectionId -> neither queries, falls back to catalog.entries
          pair.a.setFilters({ ...realMod.FILTERS_DEFAULT, collectionId: 'does-not-exist', flag: 'pick' });
          pair.b.setFilters({ ...realMod.FILTERS_DEFAULT, collectionId: 'does-not-exist', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });

          // 3. smartId + toolbar filter -> neither queries
          pair.a.setFilters({ ...realMod.FILTERS_DEFAULT, smartId: 'smart-1', flag: 'pick' });
          pair.b.setFilters({ ...realMod.FILTERS_DEFAULT, smartId: 'smart-1', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });
          assertEq(pair.b.visiblePaths(), ['/p/sun.ARW'], 'T10 smart collection');

          // 4. keyword + flag -> neither queries
          pair.a.setFilters({ ...realMod.FILTERS_DEFAULT, keyword: 'night', flag: 'pick' });
          pair.b.setFilters({ ...realMod.FILTERS_DEFAULT, keyword: 'night', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });
          assertEq(pair.b.visiblePaths(), ['/p/moon.ARW'], 'T10 keyword');

          // 5. non-empty search -> neither queries
          pair.a.setFilters({ ...realMod.FILTERS_DEFAULT, search: ' golden ', flag: 'pick' });
          pair.b.setFilters({ ...realMod.FILTERS_DEFAULT, search: ' golden ', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });
          assertEq(pair.b.visiblePaths(), ['/p/sun.ARW'], 'T10 search');

          // 6. whitespace-only search -> trim() is empty, so A DOES query and B SKIPS!
          pair.a.setFilters({ ...realMod.FILTERS_DEFAULT, search: '   \t ', flag: 'pick' });
          pair.b.setFilters({ ...realMod.FILTERS_DEFAULT, search: '   \t ', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/p/moon.ARW', '/p/sun.ARW'], 'T10 whitespace search');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T11_unicode_case_windows_paths_and_folder_prefix',
      description: 'Unicode CJK/Emoji/diacritics, Windows separators, folder prefix boundary, case-insensitive collections',
      async run(factory) {
        const entries = [
          makeEntry('C:\\照片\\Roll\\sub\\Äpfel_📷.ARW', { folder: 'C:\\照片\\Roll\\sub', flag: 'pick', rating: 5 }),
          makeEntry('C:\\照片\\Roll\\Été_01.ARW', { folder: 'C:\\照片\\Roll', flag: 'pick', rating: 4 }),
          // Folder prefix trap: Roll2 starts with "roll" but is NOT inside "Roll/"!
          makeEntry('C:\\照片\\Roll2\\Trap.ARW', { folder: 'C:\\照片\\Roll2', flag: 'pick', rating: 5 }),
          makeEntry('/utf8/東京/花.ARW', { folder: '/utf8/東京', flag: 'pick', rating: 3 }),
        ];
        const catalog = makeCatalog(entries, {
          collections: [
            {
              id: 'col-uni',
              name: 'UnicodeMix',
              paths: ['c:\\照片\\roll\\sub\\äpfel_📷.arw', '/UTF8/東京/花.arw'],
              createdAt: 1,
            },
          ],
        });
        const pair = await createPair(factory, realMod, catalog);
        try {
          // Folder with mixed slash + trailing slashes + case diff
          pair.a.setFilters({ folder: 'c:/照片/ROLL///', flag: 'pick' });
          pair.b.setFilters({ folder: 'c:/照片/ROLL///', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertTrue(
            !pair.b.visiblePaths().includes('C:\\照片\\Roll2\\Trap.ARW'),
            'Folder prefix trap leaked /Roll2 into /Roll',
          );
          assertEq(pair.b.visiblePaths().length, 2, 'T11 folder match count');

          // Case-insensitive Unicode collection
          pair.a.setFilters({ folder: null, collectionId: 'col-uni', flag: 'pick' });
          pair.b.setFilters({ folder: null, collectionId: 'col-uni', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths().length, 2, 'T11 unicode collection count');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T12_selection_range_and_select_visible',
      description: 'selectOnly, toggleSelection, forward/backward/null-anchor/out-of-view selectRange, selectAll, selectVisiblePaths',
      async run(factory) {
        const entries = Array.from({ length: 8 }, (_, i) =>
          makeEntry(`/sel/p${i}.ARW`, { flag: i < 6 ? 'pick' : 'none', mtimeMs: 10000 - i }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });

          const truthVis = computeTruthVisible(realMod, pair.a.getState().catalog, pair.a.getState().filters, pair.a.getState().sort);
          const expected = computeTruthInteractionSequence(truthVis, entries, 4);

          for (const arm of [pair.a, pair.b]) {
            const vp = arm.visiblePaths();
            // Forward & backward range preserving anchor
            arm.selectOnly(vp[1]);
            arm.selectRange(vp[3]);
            assertEq(arm.getState().selection, expected.forwardRange.selection, `${arm.arm} forward range selection`);
            assertEq(arm.getState().anchor, expected.forwardRange.anchor, `${arm.arm} forward range anchor preserved`);

            arm.selectRange(vp[0]);
            assertEq(arm.getState().selection, expected.backwardRange.selection, `${arm.arm} backward range selection`);
            assertEq(arm.getState().anchor, expected.backwardRange.anchor, `${arm.arm} backward range anchor preserved`);

            // Null anchor defaults to visible[0]
            arm.clearSelection();
            arm.selectRange(vp[2]);
            assertEq(arm.getState().selection, expected.nullAnchorRange.selection, `${arm.arm} null-anchor range`);

            // Out-of-view anchor falls back to selectOnly(target)
            arm.selectOnly('/sel/p7.ARW'); // hidden entry
            arm.selectRange(vp[1]);
            assertEq(arm.getState().selection, expected.outOfViewAnchorRange.selection, `${arm.arm} out-of-view anchor range`);
            assertEq(arm.getState().anchor, expected.outOfViewAnchorRange.anchor, `${arm.arm} out-of-view anchor update`);

            // Toggle preserves click order
            arm.selectOnly(vp[4]);
            arm.toggleSelection(vp[1]);
            arm.toggleSelection(vp[3]);
            arm.toggleSelection(vp[1]);
            assertEq(arm.getState().selection, [vp[4], vp[3]], `${arm.arm} toggle order`);
            assertEq(arm.getState().anchor, vp[1], `${arm.arm} toggle anchor`);

            // selectAll
            arm.selectAll();
            assertEq(arm.getState().selection, expected.selectAll, `${arm.arm} selectAll`);

            // selectVisiblePaths valid & invalid
            arm.selectVisiblePaths([vp[2], vp[0]]);
            assertEq(arm.getState().selection, [vp[2], vp[0]], `${arm.arm} selectVisiblePaths valid`);
            let threw = false;
            try {
              arm.selectVisiblePaths([vp[0], '/sel/p7.ARW']);
            } catch (err) {
              threw = String(err.message).includes('Photo is outside current view');
            }
            assertTrue(threw, `${arm.arm} selectVisiblePaths must reject hidden path`);
          }
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T13_keyboard_navigation_and_loupe_skip',
      description: 'Keyboard ArrowRight/Left/Down/Up multi-column stride, clamping, and reference skip',
      async run(factory) {
        const entries = Array.from({ length: 10 }, (_, i) =>
          makeEntry(`/kb/k${String(i).padStart(2, '0')}.ARW`, { flag: 'pick', mtimeMs: 50000 - i }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });

          const columns = 4;
          const truthVis = computeTruthVisible(realMod, pair.a.getState().catalog, pair.a.getState().filters, pair.a.getState().sort);
          const expected = computeTruthInteractionSequence(truthVis, entries, columns).keyboard;

          for (const arm of [pair.a, pair.b]) {
            arm.clearSelection();
            arm.moveSelection(1);
            assertEq({ selection: arm.getState().selection, anchor: arm.getState().anchor }, expected.s0, `${arm.arm} kb s0`);
            arm.moveSelection(1);
            assertEq({ selection: arm.getState().selection, anchor: arm.getState().anchor }, expected.s1, `${arm.arm} kb s1`);
            arm.moveSelection(columns);
            assertEq({ selection: arm.getState().selection, anchor: arm.getState().anchor }, expected.s2, `${arm.arm} kb s2`);
            arm.moveSelection(-columns);
            assertEq({ selection: arm.getState().selection, anchor: arm.getState().anchor }, expected.s3, `${arm.arm} kb s3`);
            arm.moveSelection(-1);
            assertEq({ selection: arm.getState().selection, anchor: arm.getState().anchor }, expected.s4, `${arm.arm} kb s4`);
            // Skip pinned reference photo
            arm.selectOnly(arm.visiblePaths()[0]);
            arm.moveSelection(1, arm.visiblePaths()[1]);
            assertEq({ selection: arm.getState().selection, anchor: arm.getState().anchor }, expected.s5, `${arm.arm} kb skip`);
          }
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T14_export_targets_openSelection_and_moduleBar',
      description: 'Export targets intersect selection with visibleEntries, keep filmstrip order & selected/current scopes',
      async run(factory) {
        const entries = [
          makeEntry('/exp/a.ARW', { flag: 'pick', mtimeMs: 300 }),
          makeEntry('/exp/b.ARW', { flag: 'pick', mtimeMs: 200 }),
          makeEntry('/exp/c.ARW', { flag: 'pick', mtimeMs: 100 }),
          makeEntry('/exp/hidden.ARW', { flag: 'none', mtimeMs: 400 }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });

          const truthVis = computeTruthVisible(realMod, pair.a.getState().catalog, pair.a.getState().filters, pair.a.getState().sort);
          const exp = computeTruthInteractionSequence(truthVis, entries, 4).exportHandoff;

          const outA = pair.a.openSelectionForExport(exp.rawSelection, exp.anchor);
          const outB = pair.b.openSelectionForExport(exp.rawSelection, exp.anchor);
          assertEq(outA.filmstripPaths, exp.filmstripPaths, 'Arm A export filmstripPaths');
          assertEq(outB.filmstripPaths, exp.filmstripPaths, 'Arm B export filmstripPaths');
          assertEq(outA.picked, exp.picked, 'Arm A export picked (hidden excluded)');
          assertEq(outB.picked, exp.picked, 'Arm B export picked (hidden excluded)');
          assertEq(outA.active, exp.active, 'Arm A export active');
          assertEq(outB.active, exp.active, 'Arm B export active');
          assertEq(outA.exportSelectedScope, exp.exportSelectedScope, 'Arm A ExportPage selected scope');
          assertEq(outB.exportSelectedScope, exp.exportSelectedScope, 'Arm B ExportPage selected scope');
          assertEq(outA.exportCurrentScope, exp.exportCurrentScope, 'Arm A ExportPage current scope');
          assertEq(outB.exportCurrentScope, exp.exportCurrentScope, 'Arm B ExportPage current scope');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T15_rapid_filter_switching_out_of_order',
      description: 'Rapid switching F1 -> F2 -> F3 and F1 -> F2 -> F1 (same filter ref) with out-of-order query replies',
      async run(factory) {
        const entries = [
          makeEntry('/r/p1.ARW', { flag: 'pick', rating: 5, label: 'red' }),
          makeEntry('/r/p2.ARW', { flag: 'pick', rating: 3, label: 'blue' }),
          makeEntry('/r/p3.ARW', { flag: 'reject', rating: 1, label: 'red' }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.queryHooks.deferAll = true;
          const f1 = pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          const pA1 = pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();

          pair.a.setFilters({ flag: 'reject' });
          pair.b.setFilters({ flag: 'reject' });
          const pA2 = pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();

          pair.a.setFilters({ flag: 'all', label: 'red' });
          pair.b.setFilters({ flag: 'all', label: 'red' });
          const pA3 = pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();

          // Resolve out of order: F3 first, then stale F1, then stale F2!
          const q = pair.a.queryHooks.deferredQueue;
          assertEq(q.length, 3, 'Arm A should have 3 deferred in-flight queries');
          q[2].resolve();
          await pA3;
          q[0].resolve();
          await pA1;
          q[1].resolve();
          await pA2;

          assertEq(pair.a.visiblePaths(), pair.b.visiblePaths(), 'Rapid switch final visible paths match');
          assertEq(pair.a.visiblePaths(), ['/r/p1.ARW', '/r/p3.ARW'], 'Rapid switch matches F3');
          assertTrue(
            pair.a.getState().browseResult?.filters === pair.a.getState().filters,
            'Rapid switch: stale F1/F2 reply must not overwrite F3 browseResult',
          );

          // ABA reuse of exact f1 object reference while earlier f1 query was still in flight!
          pair.a.queryHooks.deferredQueue.length = 0;
          pair.a.setFilters(null, f1);
          const pA_firstF1 = pair.a.refreshCatalogBrowse();
          pair.a.setFilters({ flag: 'reject' });
          const pA_midF2 = pair.a.refreshCatalogBrowse();
          pair.a.setFilters(null, f1);
          const pA_secondF1 = pair.a.refreshCatalogBrowse();
          assertEq(pair.a.queryHooks.deferredQueue.length, 3, 'ABA deferred count');
          // Resolve latest second F1 first, then stale mid F2, then stale first F1 with bogus data!
          pair.a.queryHooks.deferredQueue[2].resolve();
          await pA_secondF1;
          pair.a.queryHooks.deferredQueue[1].resolve();
          await pA_midF2;
          pair.a.queryHooks.deferredQueue[0].resolveCustom({ entries: [entries[2]], nextCursor: null });
          await pA_firstF1;
          assertEq(pair.a.visiblePaths(), ['/r/p1.ARW', '/r/p2.ARW'], 'ABA stale first F1 rejected');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T16_armB_skip_invalidates_inflight_native_request',
      description: 'Arm B skip MUST increment browseGeneration so an earlier in-flight native query is discarded',
      async run(factory) {
        const entries = [
          makeEntry('/race/a.ARW', { flag: 'pick' }),
          makeEntry('/race/b.ARW', { flag: 'none' }),
        ];
        const dbB = new OracleSqliteDb();
        const b = await factory('B', { db: dbB, realCatalogMod: realMod });
        try {
          const cat = makeCatalog(entries);
          dbB.saveInto(realMod.encodeCatalog(cat));
          // Start from incomplete snapshot so Arm B starts an actual native query
          const incomplete = realMod.decodeCatalog(cat);
          b.injectIncompleteSnapshot(incomplete);
          b.queryHooks.deferAll = true;
          const fPick = b.setFilters({ flag: 'pick' });
          const inflight = b.refreshCatalogBrowse();
          assertEq(b.queryHooks.deferredQueue.length, 1, 'Incomplete snapshot Arm B started native query');

          // Now boot complete snapshot with SAME catalog content and trigger Arm B skip!
          await b.bootFromDb(null, { open: true });
          // Reuse fPick filter object and even re-check generation invalidation on same catalog ref
          const loadedCat = b.getState().catalog;
          b.setFilters(null, fPick);
          // Also seed a second race on the SAME catalog object by temporarily starting incomplete? No:
          // Test BOTH: (1) cross-catalog invalidation above, AND (2) same-catalog generation check via mutant M03:
          // Here we explicitly verify generation incremented on Arm B skip!
          const genBeforeSkip = b.getState().browseGeneration;
          const stats = await b.refreshCatalogBrowse();
          const genAfterSkip = b.getState().browseGeneration;
          assertTrue(stats.skippedNativeQuery, 'Arm B skipped on complete snapshot');
          assertTrue(genAfterSkip > genBeforeSkip, 'Arm B skip MUST increment browseGeneration');

          // Also test same-catalog ref race directly: start native on incomplete, then transition to skip on same ref
          b.queryHooks.deferredQueue[0].resolveCustom({ entries: [entries[1]], nextCursor: null });
          await inflight;
          assertTrue(b.getState().browseResult === null, 'Stale in-flight query did not populate browseResult');
          assertEq(b.visiblePaths(), ['/race/a.ARW'], 'Visible paths unaffected by stale in-flight query');
          assertTrue(loadedCat === b.getState().catalog, 'Catalog intact');
        } finally {
          b.close();
        }
      },
    },
    {
      id: 'T17_stale_browseResult_cleared_on_skip_and_non_native',
      description: 'Pre-existing stale browseResult MUST be cleared to null on Arm B skip and on non-native filters',
      async run(factory) {
        const entries = [
          makeEntry('/stale/a.ARW', { flag: 'pick', rating: 5 }),
          makeEntry('/stale/b.ARW', { flag: 'pick', rating: 1 }),
          makeEntry('/stale/c.ARW', { flag: 'reject', rating: 5 }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          const fPick = pair.b.setFilters({ flag: 'pick' });
          pair.a.setFilters({ flag: 'pick' });
          // Inject a stale browseResult pointing to the SAME catalog & filters with WRONG paths (only b.ARW)!
          pair.b.seedBrowseResult({
            catalog: pair.b.getState().catalog,
            filters: fPick,
            paths: new Set(['/stale/b.ARW']),
          });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertTrue(pair.b.getState().browseResult === null, 'Arm B skip MUST clear stale browseResult');
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });

          // Also verify stale browseResult cleared when switching to non-native filter (search)
          pair.b.seedBrowseResult({
            catalog: pair.b.getState().catalog,
            filters: fPick,
            paths: new Set(['/stale/b.ARW']),
          });
          pair.a.setFilters({ search: 'a.arw' });
          pair.b.setFilters({ search: 'a.arw' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertTrue(pair.b.getState().browseResult === null, 'Non-native filter MUST clear stale browseResult');
          assertEq(pair.b.visiblePaths(), ['/stale/a.ARW'], 'Non-native visible paths match');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T18_query_failure_page1_and_page2_and_recovery',
      description: 'Query rejection on page 1 and mid-pagination page 2 publishes no partial browseResult and recovers',
      async run(factory) {
        const entries = Array.from({ length: 505 }, (_, i) =>
          makeEntry(`/fail/p${String(i).padStart(4, '0')}.ARW`, { flag: 'pick' }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });

          // Page 1 failure on Arm A
          pair.a.queryHooks.failAtCall.set(1, new Error('simulated page-1 IO error'));
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertTrue(pair.a.getState().browseResult === null, 'Page 1 error leaves browseResult null');
          assertEq(pair.a.visiblePaths().length, 505, 'Page 1 error preserves full local view');
          assertEq(pair.a.visiblePaths(), pair.b.visiblePaths(), 'Page 1 error A/B visible identical');

          // Page 2 failure mid-pagination (page 1 returned 500 entries, page 2 throws!)
          pair.a.queryHooks.failAtCall.set(2, new Error('simulated page-2 disconnect'));
          await pair.a.refreshCatalogBrowse();
          assertTrue(pair.a.getState().browseResult === null, 'Page 2 error MUST NOT publish partial 500-entry browseResult');
          assertEq(pair.a.visiblePaths().length, 505, 'Page 2 error preserves all 505 local entries');

          // Recovery on next clean refresh
          await pair.a.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 2 });
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T19_duplicate_cursor_loop_defense',
      description: 'Repeated nextCursor terminates without infinite loop and publishes no partial browseResult',
      async run(factory) {
        const entries = Array.from({ length: 505 }, (_, i) =>
          makeEntry(`/dup/p${String(i).padStart(4, '0')}.ARW`, { flag: 'pick' }),
        );
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          // Force page 2 to repeat page 1's cursor
          const firstCursor = '/dup/p0499.ARW';
          pair.a.queryHooks.duplicateCursorAtCall.set(2, firstCursor);
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertEq(pair.a.getState().lastRefreshStats.queryCalls, 2, 'Duplicate cursor aborts at call 2');
          assertTrue(pair.a.getState().browseResult === null, 'Duplicate cursor MUST NOT publish partial browseResult');
          assertEq(pair.a.visiblePaths(), pair.b.visiblePaths(), 'Duplicate cursor preserves full local view');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T20_unsaved_local_edits_and_inflight_race',
      description: 'Unsaved optimistic edits (catalog !== persistedCatalog), in-flight query rejection, and post-save parity',
      async run(factory) {
        const entries = [
          makeEntry('/edit/a.ARW', { flag: 'pick', rating: 5 }),
          makeEntry('/edit/b.ARW', { flag: 'pick', rating: 5 }),
          makeEntry('/edit/c.ARW', { flag: 'none', rating: 2 }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          // Start deferred Arm A query BEFORE optimistic edit
          pair.a.queryHooks.deferAll = true;
          const pBrowseA = pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();

          // Defer saves so catalog !== persistedCatalog
          pair.a.queryHooks.deferSave = true;
          pair.b.queryHooks.deferSave = true;
          const saveA = pair.a.setFlag('none', ['/edit/a.ARW']);
          const saveB = pair.b.setFlag('none', ['/edit/a.ARW']);

          // While unsaved: visibleEntries MUST immediately drop /edit/a.ARW in BOTH A and B!
          assertEq(pair.a.visiblePaths(), ['/edit/b.ARW'], 'Arm A immediate unsaved view');
          assertEq(pair.b.visiblePaths(), ['/edit/b.ARW'], 'Arm B immediate unsaved view');

          // Stale Arm A query from before edit resolves now -> MUST be ignored!
          pair.a.queryHooks.deferredQueue[0].resolve();
          await pBrowseA;
          assertTrue(pair.a.getState().browseResult === null, 'Stale query over unsaved edit discarded');
          assertEq(pair.a.visiblePaths(), ['/edit/b.ARW'], 'Arm A keeps unsaved view after stale reply');

          // Calling refreshCatalogBrowse while unsaved -> NEITHER A nor B queries
          pair.a.queryHooks.deferAll = false;
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });

          // Now finish saves -> catalog === persistedCatalog again, BUT this is a newly saved
          // object (not the exact object returned by complete load()), so R1a requires Arm B
          // to fall back to Arm A until a fresh complete load() returns the snapshot!
          pair.a.queryHooks.deferredSaves[0].finish();
          pair.b.queryHooks.deferredSaves[0].finish();
          await saveA;
          await saveB;

          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: false, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/edit/b.ARW'], 'Post-save exact visible paths (fallback to A)');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T21_save_error_non_conflict_vs_agent_conflict_rollback',
      description: 'Non-conflict save error stays unsaved; Agent conflict rollback marks snapshot stale so B does NOT skip',
      async run(factory) {
        const entries = [
          makeEntry('/err/a.ARW', { flag: 'pick' }),
          makeEntry('/err/b.ARW', { flag: 'none' }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });

          // 1. Non-conflict save error -> remains unsaved (catalog !== persistedCatalog)
          pair.a.queryHooks.nextSaveError = new Error('disk full');
          pair.b.queryHooks.nextSaveError = new Error('disk full');
          await pair.a.setFlag('pick', ['/err/b.ARW']);
          await pair.b.setFlag('pick', ['/err/b.ARW']);
          assertTrue(pair.a.getState().catalog !== pair.a.getState().persistedCatalog, 'Non-conflict stays unsaved A');
          assertTrue(pair.b.getState().catalog !== pair.b.getState().persistedCatalog, 'Non-conflict stays unsaved B');
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });
          assertEq(pair.b.visiblePaths(), ['/err/a.ARW', '/err/b.ARW'], 'Optimistic edit still visible after disk error');

          // 2. External agent modifies SQLite & bumps revision; GUI save triggers 'Agent changed the library' rollback!
          const mutateDb = (doc) => ({
            ...doc,
            entries: doc.entries.map((e) => (e.path === '/err/b.ARW' ? { ...e, flag: 'pick' } : e)),
          });
          pair.a.db.externalAgentWrite(mutateDb);
          pair.b.db.externalAgentWrite(mutateDb);

          // Reset to clean persisted snapshot first, then attempt an edit that hits agent conflict
          await pair.a.bootFromDb(null, { open: true });
          await pair.b.bootFromDb(null, { open: true });
          // Bump revision externally AFTER boot
          pair.a.db.externalAgentWrite((doc) => ({
            ...doc,
            entries: doc.entries.map((e) => (e.path === '/err/a.ARW' ? { ...e, flag: 'none' } : e)),
          }));
          pair.b.db.externalAgentWrite((doc) => ({
            ...doc,
            entries: doc.entries.map((e) => (e.path === '/err/a.ARW' ? { ...e, flag: 'none' } : e)),
          }));

          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          // Edit triggers save -> fails with 'Agent changed the library' -> rolls back catalog to stale persistedCatalog!
          await pair.a.setRating(5, ['/err/a.ARW']);
          await pair.b.setRating(5, ['/err/a.ARW']);
          assertTrue(pair.b.getState().catalog === pair.b.getState().persistedCatalog, 'Rolled back to persistedCatalog');

          // Because SQLite has newer agentRevision, Arm B MUST NOT blindly skip!
          const statsB = await pair.b.refreshCatalogBrowse();
          assertTrue(
            !statsB.skippedNativeQuery && statsB.queryCalls === 1,
            'After Agent conflict rollback, Arm B must NOT skip on stale snapshot',
          );

          // After refreshAgentProjects reloads the complete new snapshot, Arm B resumes skipping!
          const reloadedA = await pair.a.refreshAgentProjects();
          const reloadedB = await pair.b.refreshAgentProjects();
          assertTrue(reloadedA && reloadedB, 'refreshAgentProjects reloaded new snapshot');
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/err/b.ARW'], 'Post-reload reflects external agent change');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T22_close_and_reopen_lifecycle',
      description: 'Closing clears stale browseResult & blocks late in-flight write; reopening restores parity & B skip',
      async run(factory) {
        const entries = [
          makeEntry('/reopen/f1/a.ARW', { folder: '/reopen/f1', flag: 'pick' }),
          makeEntry('/reopen/f2/b.ARW', { folder: '/reopen/f2', flag: 'pick' }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ folder: '/reopen/f1', flag: 'pick' });
          pair.b.setFilters({ folder: '/reopen/f1', flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });

          // 1. Start an in-flight query on A (after clearing browseResult), then close Library
          //    WITHOUT another refreshCatalogBrowse (matching real LibraryView unmount) ->
          //    late resolution while open=false MUST NOT publish browseResult!
          pair.a.seedBrowseResult(null);
          pair.a.queryHooks.deferAll = true;
          const inflightA = pair.a.refreshCatalogBrowse();
          pair.a.setLibraryOpen(false);
          pair.a.queryHooks.deferredQueue[0].resolve();
          await inflightA;
          assertTrue(pair.a.getState().browseResult === null, 'Closed Arm A discarded late in-flight reply while open=false');

          // 2. Refresh while closed when a prior browseResult exists MUST clear it to null
          pair.a.queryHooks.deferAll = false;
          pair.a.seedBrowseResult({ catalog: pair.a.getState().catalog, filters: pair.a.getState().filters, paths: new Set(['/reopen/f1/a.ARW']) });
          pair.b.setLibraryOpen(false);
          pair.b.seedBrowseResult({ catalog: pair.b.getState().catalog, filters: pair.b.getState().filters, paths: new Set(['/reopen/f1/a.ARW']) });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertTrue(pair.a.getState().browseResult === null, 'Closed Arm A cleared stale browseResult');
          assertTrue(pair.b.getState().browseResult === null, 'Closed Arm B cleared stale browseResult');

          // Reopen with in-memory folder cleared (without overwriting saved libraryScope)
          // -> setLibraryOpen restores libraryScope='/reopen/f1'
          pair.a.setFilters(null, { ...pair.a.getState().filters, folder: null, collectionId: null, smartId: null });
          pair.b.setFilters(null, { ...pair.b.getState().filters, folder: null, collectionId: null, smartId: null });
          pair.a.setLibraryOpen(true);
          pair.b.setLibraryOpen(true);
          assertEq(pair.a.getState().filters.folder, '/reopen/f1', 'Arm A scope restored on reopen');
          assertEq(pair.b.getState().filters.folder, '/reopen/f1', 'Arm B scope restored on reopen');

          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/reopen/f1/a.ARW'], 'Reopen exact match');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T23_data_changes_mutations_and_external_reload',
      description: 'Flag in/out, remove, rename, createCollection, and external agent reload keep A/B identical',
      async run(factory) {
        const entries = [
          makeEntry('/mut/a.ARW', { flag: 'pick', rating: 3, mtimeMs: 100 }),
          makeEntry('/mut/b.ARW', { flag: 'none', rating: 4, mtimeMs: 200 }),
          makeEntry('/mut/c.ARW', { flag: 'pick', rating: 5, mtimeMs: 300 }),
        ];
        const pair = await createPair(factory, realMod, makeCatalog(entries));
        try {
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });

          // 1. Flip b into pick, a out of pick -> new saved object falls back to Arm A until fresh complete load()
          await pair.a.setFlag('pick', ['/mut/b.ARW']);
          await pair.b.setFlag('pick', ['/mut/b.ARW']);
          await pair.a.setFlag('none', ['/mut/a.ARW']);
          await pair.b.setFlag('none', ['/mut/a.ARW']);
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: false, expectedPagesA: 1 });

          // 2. Rename /mut/b.ARW -> /mut/b_renamed.ARW (new saved object -> fallback to Arm A)
          await pair.a.renameEntryFile('/mut/b.ARW', '/mut/b_renamed.ARW');
          await pair.b.renameEntryFile('/mut/b.ARW', '/mut/b_renamed.ARW');
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: false, expectedPagesA: 1 });

          // 3. Remove /mut/c.ARW (new saved object -> fallback to Arm A)
          await pair.a.removeFromCatalog(['/mut/c.ARW']);
          await pair.b.removeFromCatalog(['/mut/c.ARW']);
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: false, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/mut/b_renamed.ARW'], 'Post-rename & remove exact');

          // 4. External agent adds a new picked entry & bumps revision -> refreshAgentProjects
          //    loads a fresh complete SQLite snapshot, so Arm B resumes skipping!
          const addEntry = (doc) => ({
            ...doc,
            entries: [...doc.entries, makeEntry('/mut/agent_new.ARW', { flag: 'pick', mtimeMs: 999 })],
          });
          pair.a.db.externalAgentWrite(addEntry);
          pair.b.db.externalAgentWrite(addEntry);
          await pair.a.refreshAgentProjects();
          await pair.b.refreshAgentProjects();
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: true, expectedPagesA: 1 });
          assertEq(pair.b.visiblePaths(), ['/mut/agent_new.ARW', '/mut/b_renamed.ARW'], 'External agent add reflected');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T24_incomplete_snapshot_and_failed_reload_guard',
      description: 'Arm B MUST NOT skip when supportsNativeQuery=false, snapshot incomplete, or multi-page load failed midway',
      async run(factory) {
        // 1,005 entries forces 2 snapshot load pages (limit=1000) so we can fail page 2!
        const entries = Array.from({ length: 1005 }, (_, i) =>
          makeEntry(`/guard/g${String(i).padStart(4, '0')}.ARW`, { flag: i < 10 ? 'pick' : 'none' }),
        );
        const cat = makeCatalog(entries);
        const pair = await createPair(factory, realMod, cat);
        try {
          // 1. supportsNativeQuery = false -> neither queries
          pair.a.setSupportsNativeOverride(false);
          pair.b.setSupportsNativeOverride(false);
          pair.a.setFilters({ flag: 'pick' });
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: false, expectSkipB: false, expectedPagesA: 0 });
          pair.a.setSupportsNativeOverride(null);
          pair.b.setSupportsNativeOverride(null);

          // 2. Incomplete/untrusted snapshot injected while supportsNativeQuery() === true -> Arm B MUST NOT skip!
          const decoded = realMod.decodeCatalog(cat);
          pair.b.injectIncompleteSnapshot(decoded);
          pair.b.setFilters({ flag: 'pick' });
          await pair.a.refreshCatalogBrowse();
          await pair.b.refreshCatalogBrowse();
          assertArmsMatchTruth({ a: pair.a, b: pair.b, realMod, expectQueryA: true, expectSkipB: false, expectedPagesA: 1 });

          // 3. Reload fails at snapshot page 2 -> sqliteReady drops to false, snapshotComplete MUST be false!
          pair.b.queryHooks.failLoadAtPage.set(2, new Error('Agent changed catalogue during loading'));
          let loadThrew = false;
          try {
            await pair.b.bootFromDb(null, { open: true });
          } catch {
            loadThrew = true;
          }
          assertTrue(loadThrew, 'Simulated page-2 snapshot load error must throw');
          assertTrue(!pair.b.getState().snapshotComplete, 'Failed reload MUST clear snapshotComplete');
          // Even if supportsNativeQuery is forced true externally, B MUST NOT skip because load failed!
          pair.b.setSupportsNativeOverride(true);
          pair.b.setFilters({ flag: 'pick' });
          const statsAfterFail = await pair.b.refreshCatalogBrowse();
          assertTrue(!statsAfterFail.skippedNativeQuery, 'Arm B must NOT skip after failed snapshot load');
        } finally {
          pair.close();
        }
      },
    },
    {
      id: 'T25_aba_rollback_and_anti_cheat_proof',
      description: 'A -> B -> A rollback restores exact Arm A native pagination and identical outputs with zero leaked skip state',
      async run(factory) {
        const entries = Array.from({ length: 503 }, (_, i) =>
          makeEntry(`/aba/p${String(i).padStart(4, '0')}.ARW`, { flag: 'pick', mtimeMs: 5000 + (i % 9) }),
        );
        const db = new OracleSqliteDb();
        const runner = await factory('A', { db, realCatalogMod: realMod });
        try {
          await runner.bootFromDb(makeCatalog(entries), { open: true });
          runner.setFilters({ flag: 'pick' });

          // Phase 1: Arm A
          await runner.refreshCatalogBrowse();
          const pathsA1 = runner.visiblePaths();
          const statsA1 = runner.getState().lastRefreshStats;
          assertEq(statsA1.queryCalls, 2, 'Phase A1 must query 2 pages for 503 matches');
          assertTrue(!statsA1.skippedNativeQuery && !statsA1.fallbackUsed, 'Phase A1 genuine native query');
          assertTrue(runner.getState().browseResult !== null, 'Phase A1 published browseResult');

          // Phase 2: Switch to Arm B
          runner.setArm('B');
          await runner.refreshCatalogBrowse();
          const pathsB = runner.visiblePaths();
          const statsB = runner.getState().lastRefreshStats;
          assertEq(statsB.queryCalls, 0, 'Phase B must skip native query');
          assertTrue(statsB.skippedNativeQuery, 'Phase B skippedNativeQuery=true');
          assertTrue(runner.getState().browseResult === null, 'Phase B cleared browseResult');
          assertEq(pathsB, pathsA1, 'Phase B matches Phase A1');

          // Phase 3: Rollback to Arm A
          runner.setArm('A');
          await runner.refreshCatalogBrowse();
          const pathsA2 = runner.visiblePaths();
          const statsA2 = runner.getState().lastRefreshStats;
          assertEq(statsA2.queryCalls, 2, 'Phase A2 rollback must restore 2-page native query');
          assertTrue(!statsA2.skippedNativeQuery && !statsA2.fallbackUsed, 'Phase A2 genuine native query');
          assertTrue(runner.getState().browseResult !== null, 'Phase A2 published browseResult');
          assertEq(pathsA2, pathsA1, 'Phase A2 rollback matches Phase A1 exactly');
        } finally {
          runner.close();
        }
      },
    },
  ];
}

// ---------------------------------------------------------------------------
// 28 Frozen Mutants for Self-Verification
// ---------------------------------------------------------------------------

export const MUTANTS = [
  { id: 'M01_both_arms_fallback', description: 'Arm A cheats by falling back to memory (0 queries)', targets: ['T01_boundary_0'] },
  { id: 'M02_armB_never_skips', description: 'Arm B fails to skip native query on eligible snapshot', targets: ['T01_boundary_0'] },
  { id: 'M03_armB_no_gen_invalidation', description: 'Arm B skips without incrementing browseGeneration', targets: ['T16_armB_skip_invalidates_inflight_native_request'] },
  { id: 'M04_armB_keeps_stale_browseResult', description: 'Arm B skips without clearing stale browseResult', targets: ['T17_stale_browseResult_cleared_on_skip_and_non_native'] },
  { id: 'M05_armB_skips_incomplete_snapshot', description: 'Arm B blindly skips even when snapshot is incomplete', targets: ['T24_incomplete_snapshot_and_failed_reload_guard'] },
  { id: 'M06_armB_skips_after_failed_reload', description: 'Arm B skips after multi-page load fails midway', targets: ['T24_incomplete_snapshot_and_failed_reload_guard'] },
  { id: 'M07_armB_skips_after_agent_conflict_rollback', description: 'Arm B skips after Agent conflict rolled back to stale snapshot', targets: ['T21_save_error_non_conflict_vs_agent_conflict_rollback'] },
  { id: 'M08_armB_ignores_unsaved_edit', description: 'Arm B serves stale persistedCatalog while unsaved edits exist', targets: ['T20_unsaved_local_edits_and_inflight_race'] },
  { id: 'M09_sort_uses_sqlite_path_order', description: 'Sort ties broken by SQLite e.path instead of insertion order', targets: ['T05_sort_name_numeric_and_base_ties', 'T06_sort_rating_date_imported_ties'] },
  { id: 'M10_name_sort_non_numeric', description: 'Name sort drops numeric collation (10 before 2)', targets: ['T05_sort_name_numeric_and_base_ties'] },
  { id: 'M11_name_sort_case_sensitive', description: 'Name sort drops sensitivity:base collation', targets: ['T05_sort_name_numeric_and_base_ties'] },
  { id: 'M12_rating_tie_desc_name', description: 'Rating/date descending accidentally reverses secondary name sort', targets: ['T06_sort_rating_date_imported_ties'] },
  { id: 'M13_captured_no_mtime_fallback', description: 'Captured sort omits mtimeMs fallback on missing/bad EXIF', targets: ['T07_sort_folder_and_captured_exif_fallback'] },
  { id: 'M14_folder_prefix_bug', description: 'folderContains uses raw startsWith without slash boundary', targets: ['T11_unicode_case_windows_paths_and_folder_prefix'] },
  { id: 'M15_page_boundary_off_by_one_500', description: 'Off-by-one cursor at 500/501 page boundary', targets: ['T03_boundary_500', 'T04_boundary_501_and_1001'] },
  { id: 'M16_partial_publish_on_page2_error', description: 'Publishes partial 500-entry browseResult when page 2 fails', targets: ['T18_query_failure_page1_and_page2_and_recovery'] },
  { id: 'M17_partial_publish_on_duplicate_cursor', description: 'Publishes partial browseResult on duplicate cursor', targets: ['T19_duplicate_cursor_loop_defense'] },
  { id: 'M18_stale_response_overwrites_rapid_switch', description: 'Out-of-order stale reply overwrites newer filter', targets: ['T15_rapid_filter_switching_out_of_order'] },
  { id: 'M19_stale_response_when_closed', description: 'In-flight reply publishes browseResult after open=false', targets: ['T22_close_and_reopen_lifecycle'] },
  { id: 'M20_whitespace_search_blocks_query', description: 'Whitespace-only search treated as non-empty', targets: ['T10_non_native_filters_and_whitespace_search'] },
  { id: 'M21_flag_none_ignored', description: 'flag=none treated as flag=all', targets: ['T09_flag_none_and_label_none_active'] },
  { id: 'M22_missing_collection_queries_db', description: 'Non-existent collectionId still triggers SQLite query', targets: ['T10_non_native_filters_and_whitespace_search'] },
  { id: 'M23_range_mutates_anchor', description: 'selectRange overwrites anchor', targets: ['T12_selection_range_and_select_visible'] },
  { id: 'M24_keyboard_wrong_column_stride', description: 'Keyboard ArrowDown uses wrong column stride', targets: ['T13_keyboard_navigation_and_loupe_skip'] },
  { id: 'M25_export_includes_hidden_or_wrong_order', description: 'Export targets fail to intersect selection with visibleEntries', targets: ['T14_export_targets_openSelection_and_moduleBar'] },
  { id: 'M26_reopen_retains_stale_browseResult', description: 'Closing library fails to clear stale browseResult', targets: ['T22_close_and_reopen_lifecycle'] },
  { id: 'M27_aba_rollback_leaks_state', description: 'A -> B -> A rollback leaks Arm B skip into Arm A', targets: ['T25_aba_rollback_and_anti_cheat_proof'] },
  { id: 'M28_unicode_case_collection_miss', description: 'Collection filter misses case-folded Unicode paths', targets: ['T11_unicode_case_windows_paths_and_folder_prefix'] },
  { id: 'M29_armB_skips_post_save_new_object', description: 'Arm B skips on a newly saved Catalog object instead of falling back to A without complete load() proof', targets: ['T20_unsaved_local_edits_and_inflight_race', 'T23_data_changes_mutations_and_external_reload'] },
];

// ---------------------------------------------------------------------------
// Suite Execution & Mutation Proof
// ---------------------------------------------------------------------------

export async function runAcceptanceSuite(adapterFactory, { onlyIds = null } = {}) {
  const realMod = await loadRealTsCatalog();
  const scenarios = buildAcceptanceScenarios(realMod).filter((s) => !onlyIds || onlyIds.includes(s.id));
  const results = [];
  let passed = 0;
  let failed = 0;
  for (const s of scenarios) {
    try {
      await s.run(adapterFactory);
      results.push({ id: s.id, ok: true });
      passed += 1;
    } catch (err) {
      results.push({ id: s.id, ok: false, error: err instanceof Error ? err.message : String(err) });
      failed += 1;
    }
  }
  return { ok: failed === 0, total: scenarios.length, passed, failed, results };
}

export async function runSelfTest() {
  const realMod = await loadRealTsCatalog();
  const productHashes = fingerprintReferenceSources();

  // 1. Positive control: clean reference A & B must pass all 25 scenarios
  const clean = await runAcceptanceSuite((arm, opts) => createReferenceAdapter(arm, opts));

  // 2. Mutation proof: every single mutant must be REJECTED (caught) by its target scenarios
  const mutantResults = [];
  let caught = 0;
  let survived = 0;
  for (const m of MUTANTS) {
    const res = await runAcceptanceSuite(
      (arm, opts) => createReferenceAdapter(arm, { ...opts, mutant: m.id }),
      { onlyIds: m.targets },
    );
    const wasCaught = !res.ok;
    if (wasCaught) caught += 1;
    else survived += 1;
    mutantResults.push({
      id: m.id,
      caught: wasCaught,
      targets: m.targets,
      firstFailure: res.results.find((r) => !r.ok)?.error ?? null,
    });
  }

  return {
    taskId: TASK_ID,
    round: ROUND,
    baseCommit: BASE_COMMIT,
    nodeVersion: process.version,
    referenceSourceSha256: productHashes,
    positiveControl: clean,
    mutationProof: {
      ok: survived === 0,
      total: MUTANTS.length,
      caught,
      survived,
      results: mutantResults,
    },
    ok: clean.ok && survived === 0,
    reportSha256: sha256Json({ clean, mutantResults }),
  };
}

// ---------------------------------------------------------------------------
// CLI Entrypoint
// ---------------------------------------------------------------------------

function parseArgs(argv) {
  const args = { selfTest: false, runner: null, report: null };
  for (let i = 0; i < argv.length; i += 1) {
    const tok = argv[i];
    if (tok === '--self-test') args.selfTest = true;
    else if (tok === '--runner') args.runner = argv[++i];
    else if (tok === '--report') args.report = argv[++i];
    else throw new Error(`Unknown argument: ${tok}`);
  }
  return args;
}

if (fileURLToPath(import.meta.url) === resolve(process.argv[1] ?? '')) {
  const args = parseArgs(process.argv.slice(2));
  let report;
  if (args.selfTest) {
    report = await runSelfTest();
  } else if (args.runner) {
    const runnerMod = await import(pathToFileURL(resolve(args.runner)).href);
    if (typeof runnerMod.createBrowseAdapter !== 'function') {
      throw new Error(`Runner module ${args.runner} must export createBrowseAdapter(arm, options)`);
    }
    const suite = await runAcceptanceSuite(runnerMod.createBrowseAdapter);
    report = {
      taskId: TASK_ID,
      round: ROUND,
      baseCommit: BASE_COMMIT,
      nodeVersion: process.version,
      runner: resolve(args.runner),
      referenceSourceSha256: fingerprintReferenceSources(),
      suite,
      ok: suite.ok,
    };
  } else {
    throw new Error('Specify --self-test or --runner <adapter.mjs>');
  }

  if (args.report) {
    writeFileSync(resolve(args.report), JSON.stringify(report, null, 2) + '\n', 'utf8');
  }
  if (args.selfTest) {
    const summary = {
      taskId: report.taskId,
      ok: report.ok,
      positive: `${report.positiveControl.passed}/${report.positiveControl.total}`,
      mutantsCaught: `${report.mutationProof.caught}/${report.mutationProof.total}`,
      failures: [
        ...report.positiveControl.results.filter((r) => !r.ok),
        ...report.mutationProof.results.filter((r) => !r.caught),
      ],
    };
    console.log(JSON.stringify(summary, null, 2));
  } else {
    console.log(JSON.stringify({ taskId: report.taskId, ok: report.ok, passed: report.suite.passed, total: report.suite.total, failures: report.suite.results.filter((r) => !r.ok) }, null, 2));
  }
  process.exit(report.ok ? 0 : 1);
}
