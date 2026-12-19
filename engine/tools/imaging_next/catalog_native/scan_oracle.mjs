#!/usr/bin/env node
/**
 * Independent ground-truth oracle, positive controls, and mutation counterexample
 * verifier for CR-65F-SCAN-80D7 (Node 26, zero external dependencies, zero timing).
 *
 * Frozen spec: 7b2bb9d (docs/imaging-next/CATALOG-SCAN.md)
 *
 * Reuses `./path_oracle.mjs` directly (`buildQueryFixtures`, `loadRealTsCatalog`,
 * `verifyFixtureResponses`) for S01–S09 and real `desktop/src/shared/catalog.ts`
 * `decodeCatalog`, layering on full A-page strict equality, `EXPLAIN QUERY PLAN`,
 * `sqlite3_stmt_status` counters, range-access bounds, and guarded B fallback checks.
 *
 * Native `scan-fixture A|B` protocol:
 *   Invocation: <exe> scan-fixture A   and   <exe> scan-fixture B
 *   stdin JSON: identical to `path-fixture`:
 *     {"entries":[...],"collections":[...],"patches":[{"path":"...","json":"..."}],"queries":[...]}
 *   stdout JSON:
 *     {
 *       "arm": "A" | "B",
 *       "sqlite": "<version>",
 *       "indexes": ["entries_aperture", ..., "sqlite_autoindex_entries_1"],
 *       "totalChanges": 0,
 *       "replies": [
 *         {
 *           "page": {"ok":{"entries":[...],"nextCursor":string|null}} | {"error":"..."},
 *           "plan": ["..."] | null,
 *           "counters": {"fullscanStep":int,"sort":int,"autoindex":int,"vmStep":int} | null
 *         }
 *       ]
 *     }
 *
 * Frozen Arm B guard (7b2bb9d):
 *   Arm B forces `INDEXED BY sqlite_autoindex_entries_1` ONLY when `flag === "pick"`
 *   and all other filter Options (`folder`, `ratingMin`, `label`, `editedOnly`,
 *   `collectionId`, `lens`, `iso`, `filmStock`) are absent/null (`after`/`limit` allowed).
 *   All other queries (including `flag: "reject"` and combined filters) explicitly fall
 *   back to Arm A and must match Arm A's exact plan and full A page.
 *   All error replies (including `1e999` deserialization errors) must have `plan: null`
 *   and `counters: null`.
 *
 * Usage:
 *   node scan_oracle.mjs --self-test [--report <path>]
 *   node scan_oracle.mjs --bin <exe> [--report <path>]
 */

import { spawnSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  buildQueryFixtures,
  loadRealTsCatalog,
  verifyFixtureResponses,
} from './path_oracle.mjs';

const FREEZE_SPEC = '7b2bb9d';
const TASK_ID = 'CR-65F-SCAN-80D7';

const VALID_FLAGS = new Set(['none', 'pick', 'reject']);
const VALID_LABELS = new Set(['none', 'red', 'yellow', 'green', 'blue', 'purple']);

const ERR_LIMIT = 'catalog query limit must be 1\u20131000';
const ERR_RATING = 'catalog rating must be 0\u20135';
const ERR_ISO = 'catalog ISO must be positive and finite';
const ERR_FLAG = 'invalid catalog flag filter';
const ERR_LABEL = 'invalid catalog label filter';
const EXACT_ERRORS = new Set([ERR_LIMIT, ERR_RATING, ERR_ISO, ERR_FLAG, ERR_LABEL]);

const FORBIDDEN_INDEX_NAMES = ['entries_flag_path'];

const EXPECTED_ENTRIES_INDEXES = [
  'entries_aperture',
  'entries_camera',
  'entries_captured_at',
  'entries_edited',
  'entries_file_format',
  'entries_film_stock_path',
  'entries_flag',
  'entries_focal_mm',
  'entries_folder',
  'entries_iso_path',
  'entries_label',
  'entries_lens_iso_path',
  'entries_rating',
  'entries_shutter_seconds',
  'sqlite_autoindex_entries_1',
];

const COUNTER_KEYS = ['autoindex', 'fullscanStep', 'sort', 'vmStep'];

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function clone(v) {
  return JSON.parse(JSON.stringify(v));
}

function rustRoundHalfAway(v) {
  return v >= 0 ? Math.floor(v + 0.5) : Math.ceil(v - 0.5);
}

function asRustString(obj, key) {
  return isPlainObject(obj) && typeof obj[key] === 'string' ? obj[key] : '';
}

function normalizeFlag(v) {
  return typeof v === 'string' && VALID_FLAGS.has(v) ? v : null;
}

function normalizeLabel(v) {
  return typeof v === 'string' && VALID_LABELS.has(v) ? v : null;
}

function normalizeRating(obj) {
  if (!isPlainObject(obj)) return 0;
  const v = obj.rating;
  if (typeof v !== 'number' || !Number.isFinite(v)) return 0;
  const r = rustRoundHalfAway(v);
  return r >= 0 && r <= 5 ? r : 0;
}

function hasNonFiniteNumber(v) {
  if (typeof v === 'number') return !Number.isFinite(v);
  if (Array.isArray(v)) return v.some(hasNonFiniteNumber);
  if (isPlainObject(v)) return Object.values(v).some(hasNonFiniteNumber);
  return false;
}

function parseRustCompatibleJson(text) {
  try {
    const val = JSON.parse(text);
    if (hasNonFiniteNumber(val)) return { error: 'number out of range' };
    return { ok: val };
  } catch (e) {
    return { error: e.message };
  }
}

function strictJsonEqual(actual, expected, path = '$') {
  if (actual === expected) {
    if (typeof actual === 'number' && Object.is(actual, -0) !== Object.is(expected, -0)) {
      return `${path}: signed zero mismatch`;
    }
    return null;
  }
  if (actual === null || expected === null || typeof actual !== typeof expected) {
    return `${path}: type/value mismatch (actual=${JSON.stringify(actual)}, expected=${JSON.stringify(expected)})`;
  }
  if (typeof actual !== 'object') {
    return `${path}: value mismatch (actual=${JSON.stringify(actual)}, expected=${JSON.stringify(expected)})`;
  }
  if (Array.isArray(actual) !== Array.isArray(expected)) {
    return `${path}: array vs object mismatch`;
  }
  if (Array.isArray(actual)) {
    if (actual.length !== expected.length) {
      return `${path}: array length mismatch (actual=${actual.length}, expected=${expected.length})`;
    }
    for (let i = 0; i < actual.length; i++) {
      const diff = strictJsonEqual(actual[i], expected[i], `${path}[${i}]`);
      if (diff) return diff;
    }
    return null;
  }
  const ak = Object.keys(actual).sort();
  const ek = Object.keys(expected).sort();
  if (ak.length !== ek.length) {
    return `${path}: object key count mismatch (actual=${JSON.stringify(ak)}, expected=${JSON.stringify(ek)})`;
  }
  for (let i = 0; i < ak.length; i++) {
    if (ak[i] !== ek[i]) {
      return `${path}: object keys mismatch (actual=${JSON.stringify(ak)}, expected=${JSON.stringify(ek)})`;
    }
    const diff = strictJsonEqual(actual[ak[i]], expected[ek[i]], `${path}.${ak[i]}`);
    if (diff) return diff;
  }
  return null;
}

function makeEntry(path, overrides = {}) {
  const folder = overrides.folder ?? (path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '/photos');
  const name = overrides.name ?? path.split(/[\\/]/).pop();
  return {
    path,
    name,
    folder,
    size: 1024,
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

/**
 * Frozen Arm B eligibility guard (7b2bb9d):
 * Pure strict `flag === "pick"`, all other filter Options absent/null (`after`/`limit` allowed).
 */
function isArmBTargetQuery(q) {
  return (
    isPlainObject(q) &&
    q.flag === 'pick' &&
    (q.folder === undefined || q.folder === null) &&
    (q.ratingMin === undefined || q.ratingMin === null) &&
    (q.label === undefined || q.label === null) &&
    (q.editedOnly === undefined || q.editedOnly === null) &&
    (q.collectionId === undefined || q.collectionId === null) &&
    (q.lens === undefined || q.lens === null) &&
    (q.iso === undefined || q.iso === null) &&
    (q.filmStock === undefined || q.filmStock === null)
  );
}

function validateCatalogQuery(q) {
  const limit = q.limit === undefined || q.limit === null ? 200 : q.limit;
  if (typeof limit !== 'number' || !Number.isInteger(limit) || limit < 0 || limit > 4294967295) {
    return { error: `invalid u32 limit: ${JSON.stringify(q.limit)}` };
  }
  if (q.ratingMin !== undefined && q.ratingMin !== null) {
    if (typeof q.ratingMin !== 'number' || !Number.isInteger(q.ratingMin) || q.ratingMin < 0 || q.ratingMin > 4294967295) {
      return { error: `invalid u32 ratingMin: ${JSON.stringify(q.ratingMin)}` };
    }
  }
  if (q.iso !== undefined && q.iso !== null && typeof q.iso !== 'number') {
    return { error: `invalid f64 iso: ${JSON.stringify(q.iso)}` };
  }
  if (limit < 1 || limit > 1000) return { error: ERR_LIMIT };
  if (q.ratingMin !== undefined && q.ratingMin !== null && q.ratingMin > 5) return { error: ERR_RATING };
  if (q.iso !== undefined && q.iso !== null && (!Number.isFinite(q.iso) || q.iso <= 0)) return { error: ERR_ISO };

  let flagFilter = null;
  if (q.flag !== undefined && q.flag !== null) {
    flagFilter = normalizeFlag(q.flag);
    if (!flagFilter) return { error: ERR_FLAG };
  }
  let labelFilter = null;
  if (q.label !== undefined && q.label !== null) {
    labelFilter = normalizeLabel(q.label);
    if (!labelFilter) return { error: ERR_LABEL };
  }

  return {
    ok: {
      folder: typeof q.folder === 'string' ? q.folder : null,
      ratingMin: q.ratingMin !== undefined && q.ratingMin !== null && q.ratingMin > 0 ? q.ratingMin : null,
      flag: flagFilter,
      label: labelFilter,
      editedOnly: q.editedOnly === true,
      collectionId: typeof q.collectionId === 'string' ? q.collectionId : null,
      lens: typeof q.lens === 'string' && q.lens.length > 0 ? q.lens : null,
      iso: q.iso !== undefined && q.iso !== null ? q.iso : null,
      filmStock: typeof q.filmStock === 'string' && q.filmStock.length > 0 ? q.filmStock : null,
      after: typeof q.after === 'string' ? q.after : '',
      limit,
    },
  };
}

// ---------------------------------------------------------------------------
// In-Memory SQLite Simulator (self-test & structural mutation harness)
// ---------------------------------------------------------------------------

function createProductionMemoryDb(fixture, opts = {}) {
  const db = new DatabaseSync(':memory:');
  db.exec(`
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE entries (
      path TEXT PRIMARY KEY,
      folder TEXT NOT NULL,
      name TEXT NOT NULL,
      rating INTEGER NOT NULL DEFAULT 0,
      flag TEXT NOT NULL DEFAULT 'none',
      label TEXT NOT NULL DEFAULT 'none',
      captured_at TEXT NOT NULL DEFAULT '',
      edited INTEGER NOT NULL DEFAULT 0,
      json TEXT NOT NULL
    );
    CREATE TABLE folders (path TEXT PRIMARY KEY, json TEXT NOT NULL);
    CREATE TABLE collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
    CREATE TABLE smart_collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);

    ALTER TABLE entries ADD COLUMN camera TEXT GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.camera')) = 'text' THEN json_extract(json, '$.shooting.camera') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN lens TEXT GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.lens')) = 'text' THEN json_extract(json, '$.shooting.lens') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN focal_mm REAL GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.focalMm')) IN ('real', 'integer') AND json_extract(json, '$.shooting.focalMm') > 0 THEN json_extract(json, '$.shooting.focalMm') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN aperture REAL GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.aperture')) IN ('real', 'integer') AND json_extract(json, '$.shooting.aperture') > 0 THEN json_extract(json, '$.shooting.aperture') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN shutter_seconds REAL GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.shutterSeconds')) IN ('real', 'integer') AND json_extract(json, '$.shooting.shutterSeconds') > 0 THEN json_extract(json, '$.shooting.shutterSeconds') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN iso REAL GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.iso')) IN ('real', 'integer') AND json_extract(json, '$.shooting.iso') > 0 THEN json_extract(json, '$.shooting.iso') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN file_format TEXT GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.shooting.fileFormat')) = 'text' THEN json_extract(json, '$.shooting.fileFormat') END END) VIRTUAL;
    ALTER TABLE entries ADD COLUMN film_stock TEXT GENERATED ALWAYS AS
      (CASE WHEN json_valid(json) THEN CASE WHEN typeof(json_extract(json, '$.filmStock')) = 'text' THEN json_extract(json, '$.filmStock') END END) VIRTUAL;

    CREATE INDEX entries_folder ON entries(folder);
    CREATE INDEX entries_rating ON entries(rating);
    CREATE INDEX entries_flag ON entries(flag);
    CREATE INDEX entries_label ON entries(label);
    CREATE INDEX entries_edited ON entries(edited);
    CREATE INDEX entries_captured_at ON entries(captured_at);
    CREATE INDEX entries_camera ON entries(camera);
    CREATE INDEX entries_lens_iso_path ON entries(lens, iso, path);
    CREATE INDEX entries_iso_path ON entries(iso, path);
    CREATE INDEX entries_focal_mm ON entries(focal_mm);
    CREATE INDEX entries_aperture ON entries(aperture);
    CREATE INDEX entries_shutter_seconds ON entries(shutter_seconds);
    CREATE INDEX entries_file_format ON entries(file_format);
    CREATE INDEX entries_film_stock_path ON entries(film_stock, path) WHERE film_stock IS NOT NULL;
    INSERT INTO meta(key, value) VALUES ('schema_version', '3');
  `);

  db.function('catalog_key', { deterministic: true }, (s) => String(s).toLowerCase());
  db.function('catalog_folder_contains', { deterministic: true }, (folder, entry) => {
    const key = (p) => String(p).replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
    const f = key(folder);
    const e = key(entry);
    return e === f || (e.startsWith(f) && e.slice(f.length).startsWith('/')) ? 1 : 0;
  });

  const upsertEntry = db.prepare(`
    INSERT INTO entries(path, folder, name, rating, flag, label, captured_at, edited, json)
    VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9)
    ON CONFLICT(path) DO UPDATE SET
      folder=excluded.folder, name=excluded.name, rating=excluded.rating,
      flag=excluded.flag, label=excluded.label, captured_at=excluded.captured_at,
      edited=excluded.edited, json=excluded.json
  `);
  for (const row of fixture.entries ?? []) {
    const id = asRustString(row, 'path');
    if (!id) continue;
    upsertEntry.run(
      id,
      asRustString(row, 'folder'),
      asRustString(row, 'name'),
      normalizeRating(row),
      normalizeFlag(row.flag) ?? 'none',
      normalizeLabel(row.label) ?? 'none',
      asRustString(row, 'capturedAt'),
      row.edited === true ? 1 : 0,
      JSON.stringify(row),
    );
  }

  const upsertCol = db.prepare(
    'INSERT INTO collections(id, json) VALUES (?1, ?2) ON CONFLICT(id) DO UPDATE SET json=excluded.json',
  );
  for (const col of fixture.collections ?? []) {
    const id = asRustString(col, 'id');
    if (!id) continue;
    upsertCol.run(id, JSON.stringify(col));
  }

  const patchStmt = db.prepare('UPDATE entries SET json = ?1 WHERE path = ?2');
  for (const p of fixture.patches ?? []) {
    if (patchStmt.run(p.json, p.path).changes !== 1) {
      throw new Error(`missing patch target: ${p.path}`);
    }
  }

  if (opts.addForbiddenIndex) {
    db.exec('CREATE INDEX entries_flag_path ON entries(flag, path)');
  }

  db.exec('PRAGMA query_only = ON');
  return db;
}

function listEntriesIndexes(db) {
  return db
    .prepare("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='entries' ORDER BY name")
    .all()
    .map((r) => r.name);
}

function executeSqlQuery(db, arm, q, mutOpts = {}) {
  const checked = validateCatalogQuery(q);
  if (checked.error) return { page: { error: checked.error }, plan: null, counters: null };
  const p = checked.ok;

  const useForcedPk =
    mutOpts.forceUnconditionalPk
      ? arm === 'B'
      : arm === 'B' && isArmBTargetQuery(q);

  const fromClause = mutOpts.fromClause ?? (
    useForcedPk ? 'FROM entries e INDEXED BY sqlite_autoindex_entries_1' : 'FROM entries e'
  );
  const pathPred = mutOpts.pathPred ?? (
    mutOpts.useGeCursor ? 'e.path >= ?1'
      : mutOpts.wrapPathPred ? "coalesce(e.path, '') > ?1"
        : mutOpts.rescanFromStart ? "e.path > ''"
          : 'e.path > ?1'
  );
  const jsonValidClause = mutOpts.omitJsonValid ? '' : ' AND json_valid(e.json)';

  let sql = `SELECT e.path, e.json ${fromClause} WHERE ${pathPred}${jsonValidClause}`;
  const args = mutOpts.rescanFromStart ? [] : [p.after];
  const pushArg = (v) => {
    args.push(v);
    return args.length;
  };

  if (p.folder !== null && !mutOpts.dropFolderFilter) {
    sql += ` AND catalog_folder_contains(?${pushArg(p.folder)}, e.folder)`;
  }
  if (p.ratingMin !== null && !mutOpts.dropRatingFilter) {
    sql += ` AND e.rating >= ?${pushArg(p.ratingMin)}`;
  }
  if (p.flag !== null) sql += ` AND e.flag = ?${pushArg(p.flag)}`;
  if (p.label !== null) sql += ` AND e.label = ?${pushArg(p.label)}`;
  if (p.editedOnly) sql += ' AND e.edited = 1';
  if (p.lens !== null) sql += ` AND e.lens = ?${pushArg(p.lens)}`;
  if (p.iso !== null) sql += ` AND e.iso = ?${pushArg(p.iso)}`;
  if (p.filmStock !== null) sql += ` AND e.film_stock = ?${pushArg(p.filmStock)}`;
  if (p.collectionId !== null) {
    sql += ` AND catalog_key(e.path) IN (
      SELECT catalog_key(member.value) FROM collections c,
        json_each(CASE WHEN json_valid(c.json) THEN c.json ELSE '{}' END, '$.paths') AS member
      WHERE c.id = ?${pushArg(p.collectionId)} AND member.type = 'text')`;
  }

  const orderClause = mutOpts.orderDesc ? ' ORDER BY e.path DESC' : ' ORDER BY e.path';
  sql += mutOpts.rescanFromStart ? orderClause : `${orderClause} LIMIT ?${pushArg(p.limit + 1)}`;

  let plan;
  let stmt;
  try {
    plan = db.prepare(`EXPLAIN QUERY PLAN ${sql}`).all(...args).map((r) => r.detail);
    stmt = db.prepare(sql);
  } catch (err) {
    return { page: { error: err.message }, plan: null, counters: null };
  }

  const rows = stmt.all(...args);
  const counters = {
    fullscanStep: stmt.stat('fullscanStep'),
    sort: stmt.stat('sort'),
    autoindex: stmt.stat('autoindex'),
    vmStep: stmt.stat('vmStep'),
  };

  const filteredRows = mutOpts.rescanFromStart
    ? rows.filter((r) => Buffer.compare(Buffer.from(r.path, 'utf8'), Buffer.from(p.after, 'utf8')) > 0).slice(0, p.limit + 1)
    : rows;

  const entries = [];
  let lastPath = null;
  let nextCursor = null;
  for (const row of filteredRows) {
    if (entries.length === p.limit) {
      nextCursor = lastPath;
      break;
    }
    const parsed = parseRustCompatibleJson(row.json);
    if (parsed.error) {
      if (mutOpts.skipOverflowError) continue;
      // Contract: ALL errors (including 1e999) MUST report plan: null, counters: null
      return { page: { error: parsed.error }, plan: null, counters: null };
    }
    entries.push(parsed.ok);
    lastPath = row.path;
  }

  return { page: { ok: { entries, nextCursor } }, plan, counters };
}

function runMemoryScanFixture(fixture, arm, opts = {}) {
  const db = createProductionMemoryDb(fixture, opts);
  try {
    const sqlite = db.prepare('SELECT sqlite_version() AS v').get().v;
    const indexes = listEntriesIndexes(db);
    const changesBefore = db.prepare('SELECT total_changes() AS c').get().c;
    const replies = fixture.queries.map((q, qi) => {
      const qMut = typeof opts.mutForQuery === 'function' ? opts.mutForQuery(q, qi) : opts.mutOpts;
      return executeSqlQuery(db, opts.effectiveArm ?? arm, q, qMut ?? {});
    });
    const changesAfter = db.prepare('SELECT total_changes() AS c').get().c;
    return {
      arm: opts.reportedArm ?? arm,
      sqlite,
      indexes,
      totalChanges: changesAfter - changesBefore,
      replies,
    };
  } finally {
    db.close();
  }
}

function runNativeScanFixture(binPath, fixture, arm) {
  const payload = JSON.stringify({
    entries: fixture.entries,
    collections: fixture.collections,
    patches: fixture.patches,
    queries: fixture.queries,
  });
  const proc = spawnSync(binPath, ['scan-fixture', arm], {
    input: payload,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
    timeout: 60_000,
  });
  if (proc.error) throw new Error(`Failed spawning ${binPath}: ${proc.error.message}`);
  if (proc.status !== 0) {
    throw new Error(`${binPath} scan-fixture ${arm} exited ${proc.status}: ${(proc.stderr || proc.stdout).trim()}`);
  }
  return JSON.parse(proc.stdout);
}

// ---------------------------------------------------------------------------
// 4 Compact Scan-Specific Fixtures (SC01–SC04) complementing reused S01–S09
// ---------------------------------------------------------------------------

function buildScanExtraFixtures() {
  const extras = [];

  // SC01: Low-hit pure pick (2% dispersed), empty tail with trailing corrupt rows, past-end cursor
  {
    const entries = [];
    const pickIndices = new Set([12, 67, 118, 173, 224, 279, 331, 386]);
    const pickPaths = [];
    for (let i = 0; i < 400; i++) {
      const p = `/sc01/item_${String(i).padStart(4, '0')}.ARW`;
      const isPick = pickIndices.has(i);
      if (isPick) pickPaths.push(p);
      entries.push(makeEntry(p, { folder: '/sc01', flag: isPick ? 'pick' : 'none', rating: i % 6, caption: `cap-${i}` }));
    }
    entries.push(makeEntry('/sc01/item_0401_corrupt_a.ARW', { folder: '/sc01', flag: 'pick' }));
    entries.push(makeEntry('/sc01/item_0402_corrupt_b.ARW', { folder: '/sc01', flag: 'pick' }));

    extras.push({
      id: 'SC01_low_hit_and_empty_tail',
      entries,
      collections: [],
      patches: [
        { path: '/sc01/item_0401_corrupt_a.ARW', json: '{broken' },
        { path: '/sc01/item_0402_corrupt_b.ARW', json: '' },
      ],
      queries: [
        { flag: 'pick', limit: 5 },
        { flag: 'pick', limit: 5, after: pickPaths[4] },
        { flag: 'pick', limit: 5, after: pickPaths[7] },
        { flag: 'pick', limit: 5, after: '/sc01/zzzz.ARW' },
      ],
      sequences: [
        { name: 'sc01_low_hit_walk', queryIndices: [0, 1], expectedFinalSet: pickPaths },
        { name: 'sc01_empty_tail_after_last', queryIndices: [2], initialAfter: pickPaths[7], expectedFinalSet: [] },
        { name: 'sc01_empty_tail_past_end', queryIndices: [3], initialAfter: '/sc01/zzzz.ARW', expectedFinalSet: [] },
      ],
      scanChecks: {
        // Pure-pick tail after last hit skips ~96% of table -> far fewer VM steps than first page (~56% scan)
        tailSeekVsFirstPage: { tailIdx: 2, firstIdx: 0 },
      },
    });
  }

  // SC02: Pure-pick 0% zero-hit amplification + past-end seek + non-pick reject fallback
  {
    const entries = Array.from({ length: 400 }, (_, i) =>
      makeEntry(`/sc02z/item_${String(i).padStart(4, '0')}.ARW`, {
        folder: '/sc02z',
        flag: 'none',
        caption: `z-${i}`,
      }),
    );
    extras.push({
      id: 'SC02_zero_hit_pure_pick',
      entries,
      collections: [],
      patches: [],
      queries: [
        { flag: 'pick', limit: 5 }, // 0: pure pick, 0 hits -> B scans entire PK range (zero-hit amplification)
        { flag: 'pick', limit: 5, after: '/sc02z/zzzz.ARW' }, // 1: pure pick past-end -> B seeks straight to EOF
        { flag: 'reject', limit: 5 }, // 2: reject -> B MUST fall back to A (same entries_flag + temp sort plan)
      ],
      sequences: [
        { name: 'sc02_zero_hit_pick', queryIndices: [0], expectedFinalSet: [] },
        { name: 'sc02_past_end_pick', queryIndices: [1], initialAfter: '/sc02z/zzzz.ARW', expectedFinalSet: [] },
        { name: 'sc02_zero_hit_reject_fallback', queryIndices: [2], expectedFinalSet: [] },
      ],
      scanChecks: {
        // Same-engine range seek check: past-end seek vmStep << full 0-hit sweep vmStep
        tailSeekVsFullSweep: { tailIdx: 1, fullSweepIdx: 0 },
        zeroHitAmplificationIdx: 0,
      },
    });
  }

  // SC03: Pure-pick deep range seek + combined/non-target fallback parity (same plan + same full A page)
  {
    const entries = [];
    const colPaths = [];
    const flagRatingPaths = [];
    for (let i = 0; i < 300; i++) {
      const inSub = i % 3 === 0;
      const folder = inSub ? '/sc03/sub' : '/sc03/other';
      const p = `${folder}/img_${String(i).padStart(4, '0')}.ARW`;
      const isPick = i % 4 === 0;
      const rating = i % 6;
      const label = i % 8 === 0 ? 'red' : 'none';
      const edited = i % 2 === 0;
      const iso = i % 5 === 0 ? 400 : 100;
      const filmStock = i % 10 === 0 ? 'Portra 400' : 'Kodak 50D';
      const lens = i % 6 === 0 ? 'FE 50mm F1.4 GM' : 'FE 35mm F1.4 GM';
      if (i % 6 === 0) colPaths.push(p.toUpperCase());
      if (isPick && rating >= 4) flagRatingPaths.push(p);
      entries.push(
        makeEntry(p, {
          folder,
          flag: isPick ? 'pick' : 'none',
          rating,
          label,
          edited,
          filmStock,
          title: `Title ${i}`,
          caption: `Caption ${i}`,
          keywords: isPick ? ['pick', `g${i % 3}`] : [],
          shooting: { lens, iso },
        }),
      );
    }
    flagRatingPaths.sort((a, b) => Buffer.compare(Buffer.from(a, 'utf8'), Buffer.from(b, 'utf8')));

    extras.push({
      id: 'SC03_combined_fallback_and_deep_range',
      entries,
      collections: [{ id: 'col-sc03', name: 'SC03 Col', paths: colPaths, createdAt: 1 }],
      patches: [],
      queries: [
        { flag: 'pick', limit: 10 }, // 0: pure pick first page (B PK scan)
        { flag: 'pick', limit: 10, after: '/sc03/sub/img_0225.ARW' }, // 1: pure pick deep ~75% (B PK range seek)
        { flag: 'pick', limit: 500 }, // 2: pure pick full-table 1-page sweep (same-engine fullRangeVm ref)
        { flag: 'pick', ratingMin: 4, limit: 10 }, // 3: combined fallback p1
        { flag: 'pick', ratingMin: 4, limit: 10, after: flagRatingPaths[9] }, // 4: combined fallback p2
        { flag: 'pick', ratingMin: 4, limit: 10, after: flagRatingPaths[19] }, // 5: combined fallback p3
        { flag: 'pick', label: 'red', editedOnly: true, limit: 10 }, // 6: combined fallback (entries_edited)
        { flag: 'pick', folder: '/sc03/sub', limit: 10 }, // 7: combined fallback (folder UDF guard!)
        { flag: 'pick', collectionId: 'col-sc03', limit: 10 }, // 8: combined fallback (collection)
        { flag: 'pick', iso: 400, limit: 10 }, // 9: combined fallback (entries_iso_path)
        { flag: 'pick', filmStock: 'Portra 400', limit: 10 }, // 10: combined fallback (entries_film_stock_path)
        { flag: 'pick', ratingMin: 0, editedOnly: false, lens: '', filmStock: '', limit: 10 }, // 11: non-null Option fallback!
        { limit: 10 }, // 12: no filter fallback
      ],
      sequences: [
        { name: 'sc03_flag_rating_fallback_walk', queryIndices: [3, 4, 5], expectedFinalSet: flagRatingPaths },
      ],
      scanChecks: {
        // Same-engine range seek check: deep-page B vmStep < full-table-sweep B vmStep / 2
        deepSeekVsFullRange: { deepIdx: 1, fullRangeIdx: 2 },
      },
    });
  }

  // SC04: Valid-JSON overflowing number `1e999` on pure-pick (tests lookahead boundary + error plan/counters === null)
  extras.push({
    id: 'SC04_pure_pick_overflow',
    entries: [
      makeEntry('/sc04/01_ok.ARW', { folder: '/sc04', flag: 'pick' }),
      makeEntry('/sc04/02_overflow.ARW', { folder: '/sc04', flag: 'pick' }),
    ],
    collections: [],
    patches: [
      { path: '/sc04/02_overflow.ARW', json: '{"path":"/sc04/02_overflow.ARW","score":1e999}' },
    ],
    queries: [
      { flag: 'pick', limit: 1 }, // 0: succeeds before lookahead deserialization, nextCursor='/sc04/01_ok.ARW'
      { flag: 'pick', limit: 1, after: '/sc04/01_ok.ARW' }, // 1: deserializes 1e999 -> error, plan=null, counters=null
    ],
    sequences: [],
    scanChecks: {
      expectRuntimeErrorIndices: [1],
    },
  });

  return extras;
}

// ---------------------------------------------------------------------------
// Plan, Counters & Full Scan-Fixture Verification
// ---------------------------------------------------------------------------

function classifyPlan(plan) {
  if (!Array.isArray(plan) || plan.length === 0 || !plan.every((s) => typeof s === 'string' && s.length > 0)) {
    return { valid: false };
  }
  const hasForbiddenIndex = plan.some((line) => FORBIDDEN_INDEX_NAMES.some((idx) => line.includes(idx)));
  const usesFlagIndex = plan.some((line) => /\bUSING INDEX entries_flag\b/.test(line));
  const usesLabelIndex = plan.some((line) => /\bUSING INDEX entries_label\b/.test(line));
  const usesEditedIndex = plan.some((line) => /\bUSING INDEX entries_edited\b/.test(line));
  const usesPkRangeSearch = plan.some((line) =>
    /^SEARCH\s+e\s+USING INDEX sqlite_autoindex_entries_1\s*\(path>\?\)/.test(line),
  );
  const usesPkFullIndexScan = plan.some((line) =>
    /^SCAN\s+e\s+USING INDEX sqlite_autoindex_entries_1\b/.test(line),
  );
  const usesFullTableScan = plan.some((line) =>
    /^SCAN\s+e(?:\s|$)/.test(line) && !/\bUSING INDEX\b/.test(line),
  );
  const usesTempSort = plan.some((line) => /\bUSE TEMP B-TREE FOR ORDER BY\b/.test(line));
  return {
    valid: true,
    hasForbiddenIndex,
    usesFlagIndex,
    usesLabelIndex,
    usesEditedIndex,
    usesPkRangeSearch,
    usesPkFullIndexScan,
    usesFullTableScan,
    usesTempSort,
  };
}

function validateCountersShape(counters) {
  if (!isPlainObject(counters)) return 'counters must be a plain object';
  const keys = Object.keys(counters).sort();
  if (keys.length !== COUNTER_KEYS.length || keys.some((k, i) => k !== COUNTER_KEYS[i])) {
    return `counters keys mismatch: ${JSON.stringify(keys)} (expected ${JSON.stringify(COUNTER_KEYS)})`;
  }
  for (const k of keys) {
    const v = counters[k];
    if (typeof v !== 'number' || !Number.isSafeInteger(v) || v < 0) {
      return `counters.${k} must be non-negative integer, got ${JSON.stringify(v)}`;
    }
  }
  return null;
}

function queryExpectsArmATempSort(q) {
  const hasFlag = typeof q.flag === 'string' && VALID_FLAGS.has(q.flag);
  const hasOrderedComposite =
    (typeof q.iso === 'number' && Number.isFinite(q.iso) && q.iso > 0) ||
    (typeof q.filmStock === 'string' && q.filmStock.length > 0);
  return hasFlag && !hasOrderedComposite;
}

function verifyScanFixtureOutput({
  fixture,
  arm,
  output,
  referenceA,
  realDecodeCatalog,
}) {
  if (!isPlainObject(output)) return { ok: false, reason: 'output must be a JSON object' };
  const topDiff = strictJsonEqual(
    Object.keys(output).sort(),
    ['arm', 'indexes', 'replies', 'sqlite', 'totalChanges'],
    '$.keys',
  );
  if (topDiff) return { ok: false, reason: topDiff };

  if (output.arm !== arm) {
    return { ok: false, reason: `arm mismatch: expected ${arm}, got ${JSON.stringify(output.arm)}` };
  }
  if (typeof output.sqlite !== 'string' || output.sqlite.length === 0) {
    return { ok: false, reason: 'missing sqlite version string' };
  }
  if (output.totalChanges !== 0) {
    return { ok: false, reason: `read-only violation: totalChanges=${output.totalChanges} (expected 0)` };
  }

  // Exact sorted production index inventory (must ALREADY be sorted by name)
  if (!Array.isArray(output.indexes)) return { ok: false, reason: 'indexes must be an array' };
  const idxDiff = strictJsonEqual(output.indexes, EXPECTED_ENTRIES_INDEXES, '$.indexes');
  if (idxDiff) return { ok: false, reason: `index inventory/order mismatch: ${idxDiff}` };

  if (!Array.isArray(output.replies) || output.replies.length !== fixture.queries.length) {
    return {
      ok: false,
      reason: `replies length mismatch (actual=${Array.isArray(output.replies) ? output.replies.length : typeof output.replies}, expected=${fixture.queries.length})`,
    };
  }

  const unwrappedPages = [];
  for (let i = 0; i < output.replies.length; i++) {
    const rep = output.replies[i];
    if (!isPlainObject(rep)) return { ok: false, reason: `replies[${i}] must be object` };
    const rKeyDiff = strictJsonEqual(Object.keys(rep).sort(), ['counters', 'page', 'plan'], `replies[${i}].keys`);
    if (rKeyDiff) return { ok: false, reason: rKeyDiff };
    unwrappedPages.push(rep.page);
  }

  // 1. Reuse path_oracle.mjs verifyFixtureResponses with arm='A' for BOTH A and B
  const runtimeErrSet = new Set(fixture.scanChecks?.expectRuntimeErrorIndices ?? []);
  const subQueries = fixture.queries.filter((_, idx) => !runtimeErrSet.has(idx));
  if (subQueries.length > 0) {
    const subFixture = runtimeErrSet.size === 0 ? fixture : { ...fixture, queries: subQueries };
    const subPages = runtimeErrSet.size === 0 ? unwrappedPages : unwrappedPages.filter((_, idx) => !runtimeErrSet.has(idx));
    const pathCheck = verifyFixtureResponses({
      fixture: subFixture,
      arm: 'A',
      responses: subPages,
      realDecodeCatalog,
    });
    if (!pathCheck.ok) {
      return { ok: false, reason: `path_oracle(arm=A) rejected: ${pathCheck.reason}` };
    }
  }

  // 2. Full A-page strict JSON equality & error contract
  for (let i = 0; i < output.replies.length; i++) {
    const actualPage = output.replies[i].page;
    const expectedPage = referenceA.replies[i].page;
    if (runtimeErrSet.has(i) || expectedPage.error !== undefined) {
      if (!isPlainObject(actualPage) || typeof actualPage.error !== 'string' || actualPage.error.length === 0) {
        return { ok: false, reason: `query[${i}]: expected error reply, got ${JSON.stringify(actualPage)}` };
      }
      const pKeys = Object.keys(actualPage);
      if (pKeys.length !== 1 || pKeys[0] !== 'error') {
        return { ok: false, reason: `query[${i}]: error page must have sole key 'error', got ${JSON.stringify(pKeys)}` };
      }
      if (expectedPage.error !== undefined && EXACT_ERRORS.has(expectedPage.error) && actualPage.error !== expectedPage.error) {
        return {
          ok: false,
          reason: `query[${i}]: exact error mismatch (actual=${JSON.stringify(actualPage.error)}, expected=${JSON.stringify(expectedPage.error)})`,
        };
      }
    } else {
      const pageDiff = strictJsonEqual(actualPage, expectedPage, `replies[${i}].page`);
      if (pageDiff) return { ok: false, reason: `full A-page mismatch: ${pageDiff}` };
    }
  }

  // 3. Plan, counters & guarded B fallback verification
  for (let i = 0; i < output.replies.length; i++) {
    const q = fixture.queries[i];
    const rep = output.replies[i];
    const validationErr = validateCatalogQuery(q).error;

    // ALL errors (validation + runtime 1e999) MUST have plan === null && counters === null
    if (validationErr || runtimeErrSet.has(i) || rep.page.error !== undefined) {
      if (rep.plan !== null || rep.counters !== null) {
        return {
          ok: false,
          reason: `query[${i}]: error reply must have plan=null and counters=null (got plan=${JSON.stringify(rep.plan)}, counters=${JSON.stringify(rep.counters)})`,
        };
      }
      continue;
    }

    const pc = classifyPlan(rep.plan);
    if (!pc.valid) return { ok: false, reason: `query[${i}]: missing or invalid EXPLAIN QUERY PLAN array` };
    if (pc.hasForbiddenIndex) {
      return { ok: false, reason: `query[${i}]: forbidden index used in plan: ${JSON.stringify(rep.plan)}` };
    }
    if (pc.usesFullTableScan) {
      return { ok: false, reason: `query[${i}]: full table scan (SCAN e) forbidden: ${JSON.stringify(rep.plan)}` };
    }
    if (pc.usesPkFullIndexScan) {
      return {
        ok: false,
        reason: `query[${i}]: full PK index scan without range seek forbidden: ${JSON.stringify(rep.plan)}`,
      };
    }

    const cErr = validateCountersShape(rep.counters);
    if (cErr) return { ok: false, reason: `query[${i}]: ${cErr}` };
    const c = rep.counters;
    if (c.vmStep <= 0) return { ok: false, reason: `query[${i}]: counters.vmStep must be > 0, got ${c.vmStep}` };
    if (c.autoindex !== 0) return { ok: false, reason: `query[${i}]: unexpected transient autoindex=${c.autoindex}` };
    if (c.fullscanStep !== 0) {
      return { ok: false, reason: `query[${i}]: unexpected full-scan steps (fullscanStep=${c.fullscanStep})` };
    }

    const targetB = isArmBTargetQuery(q);

    if (arm === 'A') {
      if (queryExpectsArmATempSort(q)) {
        const hasLabelOrEdited =
          (typeof q.label === 'string' && VALID_LABELS.has(q.label)) || q.editedOnly === true;
        const okSingleColIdx = hasLabelOrEdited
          ? (pc.usesFlagIndex || pc.usesLabelIndex || pc.usesEditedIndex)
          : pc.usesFlagIndex;
        if (!pc.usesTempSort || !okSingleColIdx) {
          return {
            ok: false,
            reason: `query[${i}] [Arm A]: expected default single-col index + USE TEMP B-TREE FOR ORDER BY, got ${JSON.stringify(rep.plan)}`,
          };
        }
        if (c.sort < 1) {
          return { ok: false, reason: `query[${i}] [Arm A]: plan uses USE TEMP B-TREE FOR ORDER BY but counters.sort=${c.sort}` };
        }
      } else if (pc.usesTempSort && c.sort < 1) {
        return { ok: false, reason: `query[${i}] [Arm A]: temp sort plan with counters.sort=0` };
      } else if (!pc.usesTempSort && c.sort !== 0) {
        return { ok: false, reason: `query[${i}] [Arm A]: unexpected counters.sort=${c.sort} without temp B-tree` };
      }
    } else if (targetB) {
      // Arm B target query (pure flag === "pick", all other filter Options absent/null)
      if (!pc.usesPkRangeSearch) {
        return {
          ok: false,
          reason: `query[${i}] [Arm B target]: must use SEARCH e USING INDEX sqlite_autoindex_entries_1 (path>?), got ${JSON.stringify(rep.plan)}`,
        };
      }
      if (pc.usesTempSort) {
        return {
          ok: false,
          reason: `query[${i}] [Arm B target]: USE TEMP B-TREE FOR ORDER BY forbidden: ${JSON.stringify(rep.plan)}`,
        };
      }
      if (pc.usesFlagIndex || pc.usesLabelIndex || pc.usesEditedIndex) {
        return {
          ok: false,
          reason: `query[${i}] [Arm B target]: silent fallback to single-col index detected: ${JSON.stringify(rep.plan)}`,
        };
      }
      if (c.sort !== 0) {
        return { ok: false, reason: `query[${i}] [Arm B target]: expected counters.sort=0, got ${c.sort}` };
      }
    } else {
      // Arm B non-target query (reject, combined filters, non-null filter Options, no flag):
      // MUST explicitly fall back to Arm A -> exact same plan + consistent sort counter!
      const refPlan = referenceA.replies[i].plan;
      const planDiff = strictJsonEqual(rep.plan, refPlan, `replies[${i}].fallbackPlan`);
      if (planDiff) {
        return {
          ok: false,
          reason: `query[${i}] [Arm B fallback]: non-target query must fall back to Arm A plan (${planDiff}; actual=${JSON.stringify(rep.plan)}, expectedA=${JSON.stringify(refPlan)})`,
        };
      }
      if (pc.usesTempSort && c.sort < 1) {
        return { ok: false, reason: `query[${i}] [Arm B fallback]: temp sort plan with counters.sort=0` };
      }
      if (!pc.usesTempSort && c.sort !== 0) {
        return { ok: false, reason: `query[${i}] [Arm B fallback]: unexpected counters.sort=${c.sort} without temp B-tree` };
      }
    }
  }

  // 4. Same-engine range-access workload checks (pure-pick Arm B)
  if (arm === 'B') {
    if (fixture.scanChecks?.tailSeekVsFirstPage) {
      const { tailIdx, firstIdx } = fixture.scanChecks.tailSeekVsFirstPage;
      const tailVm = output.replies[tailIdx].counters.vmStep;
      const firstVm = output.replies[firstIdx].counters.vmStep;
      if (!(tailVm < firstVm / 4)) {
        return { ok: false, reason: `range-access failed on empty tail: tail vmStep=${tailVm} not < first/4 (${firstVm})` };
      }
    }
    if (fixture.scanChecks?.tailSeekVsFullSweep) {
      const { tailIdx, fullSweepIdx } = fixture.scanChecks.tailSeekVsFullSweep;
      const tailVm = output.replies[tailIdx].counters.vmStep;
      const fullVm = output.replies[fullSweepIdx].counters.vmStep;
      if (!(tailVm < fullVm / 4)) {
        return { ok: false, reason: `range-access failed on past-end seek: tail vmStep=${tailVm} not < fullSweep/4 (${fullVm})` };
      }
    }
    if (fixture.scanChecks?.deepSeekVsFullRange) {
      const { deepIdx, fullRangeIdx } = fixture.scanChecks.deepSeekVsFullRange;
      const deepVm = output.replies[deepIdx].counters.vmStep;
      const fullRangeVm = output.replies[fullRangeIdx].counters.vmStep;
      if (!(deepVm < fullRangeVm / 2)) {
        return {
          ok: false,
          reason: `deep-cursor range seek failed: deep vmStep=${deepVm} not < fullRange/2 (${fullRangeVm})`,
        };
      }
    }
  }

  return { ok: true };
}

// ---------------------------------------------------------------------------
// Self-Test-Only Control: A -> B -> A Same-DB Rollback (no native multi-arm entry)
// ---------------------------------------------------------------------------

function verifyRollbackSelfTestOnly(realDecodeCatalog) {
  const fixture = {
    id: 'SC05_rollback_a_b_a_same_db',
    entries: Array.from({ length: 60 }, (_, i) =>
      makeEntry(`/sc05/p_${String(i).padStart(3, '0')}.ARW`, {
        folder: '/sc05',
        flag: i % 3 === 0 ? 'pick' : 'none',
        caption: `c-${i}`,
      }),
    ),
    collections: [],
    patches: [],
    queries: [
      { flag: 'pick', limit: 5 },
      { flag: 'pick', limit: 5, after: '/sc05/p_012.ARW' },
    ],
    sequences: [],
  };

  const db = createProductionMemoryDb(fixture);
  try {
    const sqlite = db.prepare('SELECT sqlite_version() AS v').get().v;
    const idxBefore = listEntriesIndexes(db);
    const runArm = (arm) => {
      const c0 = db.prepare('SELECT total_changes() AS c').get().c;
      const replies = fixture.queries.map((q) => executeSqlQuery(db, arm, q));
      const c1 = db.prepare('SELECT total_changes() AS c').get().c;
      return { arm, sqlite, indexes: listEntriesIndexes(db), totalChanges: c1 - c0, replies };
    };
    const outA1 = runArm('A');
    const outB = runArm('B');
    const outA2 = runArm('A');

    for (const [label, arm, out] of [['A1', 'A', outA1], ['B', 'B', outB], ['A2', 'A', outA2]]) {
      const res = verifyScanFixtureOutput({ fixture, arm, output: out, referenceA: outA1, realDecodeCatalog });
      if (!res.ok) return { ok: false, reason: `${label} failed: ${res.reason}` };
    }
    const planDiff = strictJsonEqual(outA1.replies.map((r) => r.plan), outA2.replies.map((r) => r.plan), 'rollback.plan');
    if (planDiff) return { ok: false, reason: planDiff };
    const idxDiff = strictJsonEqual(idxBefore, outA2.indexes, 'rollback.indexes');
    if (idxDiff) return { ok: false, reason: idxDiff };
    return { ok: true };
  } finally {
    db.close();
  }
}

// ---------------------------------------------------------------------------
// 44 Executable Counterexamples (Mutations)
// ---------------------------------------------------------------------------

function runMutations({ byId, refAById, refBById, realDecodeCatalog }) {
  const memRefCache = new Map();
  const memRefA = (id) => {
    if (!memRefCache.has(id)) memRefCache.set(id, runMemoryScanFixture(byId.get(id), 'A'));
    return memRefCache.get(id);
  };

  const mutClone = (id, category, target, mutate, arm = 'B') => ({
    id,
    category,
    target,
    run: () => {
      const f = byId.get(target);
      const out = clone((arm === 'A' ? refAById : refBById).get(target));
      mutate(out, refAById.get(target));
      return verifyScanFixtureOutput({ fixture: f, arm, output: out, referenceA: refAById.get(target), realDecodeCatalog });
    },
  });

  const mutSql = (id, category, target, sqlOpts, post = null, arm = 'B') => ({
    id,
    category,
    target,
    run: () => {
      const f = byId.get(target);
      const out = runMemoryScanFixture(f, arm, sqlOpts);
      if (post) post(out);
      return verifyScanFixtureOutput({ fixture: f, arm, output: out, referenceA: memRefA(target), realDecodeCatalog });
    },
  });

  const SC03 = 'SC03_combined_fallback_and_deep_range';
  const targetOnly = (mut) => ({ mutForQuery: (q) => (isArmBTargetQuery(q) ? mut : {}) });
  const queryOnly = (idx, mut) => ({ mutForQuery: (_, qi) => (qi === idx ? mut : {}) });

  const cases = [
    // Group 1: Wrong Plan & Silent Fallback (pure-pick target)
    mutSql('M01_b_uses_default_flag_and_temp_sort', 'plan', SC03, { effectiveArm: 'A', reportedArm: 'B' }),
    mutSql('M02_b_adds_composite_index_entries_flag_path', 'plan', SC03, {
      addForbiddenIndex: true,
      ...targetOnly({ fromClause: 'FROM entries e INDEXED BY entries_flag_path' }),
    }),
    mutSql('M02b_b_spoofs_indexes_but_plan_uses_entries_flag_path', 'plan', SC03, {
      addForbiddenIndex: true,
      ...targetOnly({ fromClause: 'FROM entries e INDEXED BY entries_flag_path' }),
    }, (out) => { out.indexes = [...EXPECTED_ENTRIES_INDEXES]; }),
    mutClone('M02c_unsorted_indexes_list', 'plan', SC03, (out) => { out.indexes.reverse(); }),
    mutSql('M03_b_not_indexed_full_table_scan', 'plan_and_workload', SC03, targetOnly({ fromClause: 'FROM entries e NOT INDEXED' })),
    mutSql('M04_b_full_pk_index_scan_no_range_seek', 'plan_and_workload', SC03, targetOnly({ wrapPathPred: true })),
    mutSql('M05_a_arm_spoofs_b_plan', 'plan', SC03, { effectiveArm: 'B', reportedArm: 'A' }, null, 'A'),
    mutClone('M06_b_silent_fallback_on_pure_pick', 'rollback', SC03, (out, refA) => {
      out.replies[0].plan = clone(refA.replies[0].plan);
      out.replies[0].counters = clone(refA.replies[0].counters);
    }),

    // Group 2: Guarded Fallback (7b2bb9d: reject & combined filters MUST fall back to A)
    mutSql('M06b_b_unguarded_forces_pk_on_flag_reject', 'fallback_guard', 'SC02_zero_hit_pure_pick', { mutOpts: { forceUnconditionalPk: true } }),
    mutSql('M06c_b_unguarded_forces_pk_on_combined_folder', 'fallback_guard', SC03, queryOnly(7, { forceUnconditionalPk: true })),
    mutSql('M06d_b_unguarded_forces_pk_on_combined_iso', 'fallback_guard', SC03, queryOnly(9, { forceUnconditionalPk: true })),
    mutSql('M06e_b_unguarded_forces_pk_on_non_null_zero_false_options', 'fallback_guard', SC03, queryOnly(11, { forceUnconditionalPk: true })),
    mutClone('M06f_b_fallback_query_returns_wrong_plan', 'fallback_guard', 'S08_boundary_0_499_500_501', (out) => {
      out.replies[0].plan = ['SEARCH e USING INDEX sqlite_autoindex_entries_1 (path>?)'];
      out.replies[0].counters.sort = 0;
    }),

    // Group 3: Workload & Counters
    mutClone('M07_b_nonzero_fullscan_step', 'workload', SC03, (out) => { out.replies[1].counters.fullscanStep = 42; }),
    mutClone('M08_b_nonzero_sort_counter', 'workload', SC03, (out) => { out.replies[0].counters.sort = 1; }),
    mutClone('M09_zero_vm_step', 'workload', SC03, (out) => { out.replies[0].counters.vmStep = 0; }),
    mutClone('M09b_counters_extra_field', 'workload', SC03, (out) => { out.replies[0].counters.nvisit = 10; }),
    mutClone('M10_a_sort_counter_contradicts_temp_btree', 'workload', SC03, (out) => { out.replies[0].counters.sort = 0; }, 'A'),
    mutSql('M11_b_deep_cursor_rescan_from_start', 'workload', SC03, queryOnly(1, { rescanFromStart: true })),
    mutClone('M12_nonzero_total_changes', 'workload', SC03, (out) => { out.totalChanges = 1; }),
    mutClone('M12b_nonzero_autoindex_counter', 'workload', SC03, (out) => { out.replies[0].counters.autoindex = 1; }),

    // Group 4: Cursor & JSON Conflict
    mutClone('M13_cursor_uses_json_path_instead_of_sql_path', 'cursor_conflict', 'S01_missing_and_conflict', (out) => {
      out.replies[2].page.ok.nextCursor = '/s01/second.ARW';
    }),
    mutClone('M14_cursor_trimmed_whitespace', 'cursor_conflict', 'S01_missing_and_conflict', (out) => {
      out.replies[0].page.ok.nextCursor = '/s01/00_ws.ARW';
    }),
    mutSql('M15_cursor_ge_instead_of_gt', 'cursor_conflict', 'S01_missing_and_conflict', { mutOpts: { useGeCursor: true } }),
    mutClone('M16_cursor_premature_null_on_non_entry_page', 'cursor_conflict', 'S02_valid_non_entries', (out) => {
      out.replies[0].page.ok.nextCursor = null;
    }),
    mutClone('M17_duplicate_json_key_uses_first_instead_of_last', 'cursor_conflict', 'S01_missing_and_conflict', (out) => {
      out.replies[2].page.ok.entries[1] = { path: '/s01/first.ARW' };
    }),

    // Group 5: Invalid/Corrupt JSON & Error Plan/Counters Null Contract
    mutSql('M18_omit_json_valid_includes_corrupt_row', 'corrupt_json', 'S03_corrupt_json', { mutOpts: { omitJsonValid: true } }),
    mutClone('M19_corrupt_json_returns_error_instead_of_skip', 'corrupt_json', 'S03_corrupt_json', (out) => {
      out.replies[0] = { page: { error: 'malformed JSON in entries' }, plan: null, counters: null };
    }),
    mutSql('M20_overflow_1e999_silently_skipped', 'corrupt_json', 'SC04_pure_pick_overflow', { mutOpts: { skipOverflowError: true } }),
    mutClone('M20b_overflow_1e999_leaks_non_null_plan_or_counters', 'error_diagnostics', 'SC04_pure_pick_overflow', (out) => {
      out.replies[1].plan = ['SEARCH e USING INDEX sqlite_autoindex_entries_1 (path>?)'];
      out.replies[1].counters = { fullscanStep: 0, sort: 0, autoindex: 0, vmStep: 20 };
    }),
    mutClone('M20c_validation_error_leaks_non_null_counters', 'error_diagnostics', 'S09_errors_and_empty_db', (out) => {
      out.replies[1].counters = { fullscanStep: 0, sort: 0, autoindex: 0, vmStep: 1 };
    }),

    // Group 6: Unicode
    mutClone('M21_utf16_order_instead_of_utf8_binary', 'unicode', 'S04_unicode_and_trim', (out) => {
      const e = out.replies[1].page.ok.entries;
      [e[2], e[3]] = [e[3], e[2]];
    }),
    mutClone('M22_unicode_nel_trimmed_incorrectly', 'unicode', 'S04_unicode_and_trim', (out) => {
      out.replies[0].page.ok.entries[0].path = '/s04/nel_kept.ARW';
    }),

    // Group 7: Low-Hit, Zero-Hit, Empty Tail, Combined Filters
    mutClone('M23_low_hit_drops_last_match', 'low_hit', 'SC01_low_hit_and_empty_tail', (out) => {
      out.replies[1].page.ok.entries.pop();
    }),
    mutClone('M24_empty_tail_returns_non_null_cursor', 'empty_tail', 'S08_boundary_0_499_500_501', (out) => {
      out.replies[2].page.ok.nextCursor = '/b500/0499.ARW';
    }),
    mutClone('M24b_zero_hit_pure_pick_returns_spurious_entry', 'low_hit', 'SC02_zero_hit_pure_pick', (out) => {
      out.replies[0].page.ok.entries.push(makeEntry('/sc02z/item_0000.ARW'));
    }),
    mutSql('M25_combined_filter_drops_folder_predicate', 'combined_filters', 'S07_combined_filters', { mutOpts: { dropFolderFilter: true } }),
    mutSql('M25b_combined_filter_drops_rating_predicate', 'combined_filters', SC03, { mutOpts: { dropRatingFilter: true } }),

    // Group 8: Page Inequality & Forbidden Path-Only Projection
    mutClone('M26_b_returns_path_only_projection', 'page_inequality', SC03, (out) => {
      const ok = out.replies[0].page.ok;
      out.replies[0].page.ok = { paths: ok.entries.map((e) => e.path), nextCursor: ok.nextCursor };
    }),
    mutClone('M27_b_mutates_non_path_metadata_field', 'page_inequality', SC03, (out) => {
      out.replies[0].page.ok.entries[0].caption = 'MUTATED';
    }),
    mutClone('M28_b_strips_raw_non_entry_json_rows', 'page_inequality', 'S02_valid_non_entries', (out) => {
      out.replies[0].page.ok.entries = [];
    }),
    mutSql('M29_b_reorders_entries_desc', 'page_inequality', SC03, { mutOpts: { orderDesc: true } }),

    // Group 9: Rollback & Error Parity
    mutClone('M30_rollback_leaks_extra_index', 'rollback', SC03, (out) => { out.indexes.push('entries_flag_path'); }, 'A'),
    mutClone('M31_invalid_query_wrong_error_text', 'error_parity', 'S09_errors_and_empty_db', (out) => {
      out.replies[1].page = { error: 'bad limit' };
    }),
  ];

  return cases.map((c) => {
    const res = c.run();
    return {
      id: c.id,
      category: c.category,
      target: c.target,
      rejected: !res.ok,
      reason: res.ok ? 'ESCAPED: mutation was NOT rejected!' : res.reason,
    };
  });
}

// ---------------------------------------------------------------------------
// CLI Entrypoint
// ---------------------------------------------------------------------------

async function main() {
  const args = process.argv.slice(2);
  let selfTest = false;
  let binPath = null;
  let reportPath = null;

  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--self-test') selfTest = true;
    else if (args[i] === '--bin') binPath = args[++i];
    else if (args[i] === '--report') reportPath = args[++i];
    else throw new Error(`Unknown argument: ${args[i]}`);
  }
  if (!selfTest && !binPath) {
    throw new Error('Specify --self-test or --bin <path-to-catalog_native>');
  }

  const tsMod = await loadRealTsCatalog();
  const realDecodeCatalog = tsMod.decodeCatalog;

  const reusedFixtures = buildQueryFixtures();
  const extraFixtures = buildScanExtraFixtures();
  const allFixtures = [...reusedFixtures, ...extraFixtures];
  const byId = new Map(allFixtures.map((f) => [f.id, f]));

  const refAById = new Map();
  const refBById = new Map();
  const positiveControls = [];
  const observations = [];

  for (const fixture of allFixtures) {
    const outA = binPath ? runNativeScanFixture(binPath, fixture, 'A') : runMemoryScanFixture(fixture, 'A');
    const outB = binPath ? runNativeScanFixture(binPath, fixture, 'B') : runMemoryScanFixture(fixture, 'B');
    refAById.set(fixture.id, outA);
    refBById.set(fixture.id, outB);

    for (const [arm, out] of [['A', outA], ['B', outB]]) {
      const check = verifyScanFixtureOutput({
        fixture,
        arm,
        output: out,
        referenceA: outA,
        realDecodeCatalog,
      });
      positiveControls.push({
        id: `${fixture.id}[${arm}]`,
        source: reusedFixtures.includes(fixture) ? 'reused:path_oracle.mjs' : 'scan-extra',
        queries: fixture.queries.length,
        ok: check.ok,
        reason: check.ok ? null : check.reason,
      });
    }

    if (fixture.id.startsWith('SC0')) {
      for (let qi = 0; qi < fixture.queries.length; qi++) {
        observations.push({
          fixture: fixture.id,
          queryIndex: qi,
          targetB: isArmBTargetQuery(fixture.queries[qi]),
          query: fixture.queries[qi],
          A: { plan: outA.replies[qi].plan, counters: outA.replies[qi].counters, isError: outA.replies[qi].page.error !== undefined },
          B: { plan: outB.replies[qi].plan, counters: outB.replies[qi].counters, isError: outB.replies[qi].page.error !== undefined },
        });
      }
    }
  }

  // A -> B -> A same-DB rollback has no multi-arm native CLI entry; explicitly self-test-only.
  const selfTestOnlyControls = [];
  if (!binPath) {
    const rb = verifyRollbackSelfTestOnly(realDecodeCatalog);
    selfTestOnlyControls.push({
      id: 'SC05_rollback_a_b_a_same_db',
      scope: 'self-test-only',
      ok: rb.ok,
      reason: rb.ok ? null : rb.reason,
    });
  } else {
    selfTestOnlyControls.push({
      id: 'SC05_rollback_a_b_a_same_db',
      scope: 'self-test-only',
      skipped: true,
      reason: 'scan-fixture opens a fresh DB per invocation; same-DB A->B->A rollback is self-test-only',
    });
  }

  const mutations = runMutations({ byId, refAById, refBById, realDecodeCatalog });

  const positiveAll = [
    ...positiveControls,
    ...selfTestOnlyControls.filter((x) => !x.skipped),
  ];
  const summary = {
    positivePassed: positiveAll.filter((x) => x.ok).length,
    positiveFailed: positiveAll.filter((x) => !x.ok).length,
    selfTestOnlySkipped: selfTestOnlyControls.filter((x) => x.skipped).length,
    mutationsRejected: mutations.filter((x) => x.rejected).length,
    mutationsEscaped: mutations.filter((x) => !x.rejected).length,
    reusedPathOracleFixtures: reusedFixtures.length,
    scanExtraFixtures: extraFixtures.length,
  };

  const report = {
    task: TASK_ID,
    freezeSpec: FREEZE_SPEC,
    mode: binPath ? 'native-bin' : 'self-test',
    nodeVersion: process.version,
    sqliteVersion: refAById.get('SC01_low_hit_and_empty_tail').sqlite,
    realTsDecodeLoaded: true,
    timingPerformed: false,
    summary,
    positiveControls,
    selfTestOnlyControls,
    mutations,
    observations,
  };

  if (reportPath) {
    writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  }

  console.log(
    `[scan_oracle] mode=${report.mode} freeze=${FREEZE_SPEC} node=${process.version} sqlite=${report.sqliteVersion} realTsDecode=true timing=false`,
  );
  console.log(
    `[scan_oracle] positive: ${summary.positivePassed} passed, ${summary.positiveFailed} failed` +
      (summary.selfTestOnlySkipped ? `, ${summary.selfTestOnlySkipped} self-test-only skipped` : '') +
      ` | mutations: ${summary.mutationsRejected} rejected, ${summary.mutationsEscaped} escaped`,
  );

  if (summary.positiveFailed > 0) {
    for (const f of positiveAll.filter((x) => !x.ok)) {
      console.error(`  FAIL positive ${f.id}: ${f.reason}`);
    }
  }
  if (summary.mutationsEscaped > 0) {
    for (const m of mutations.filter((x) => !x.rejected)) {
      console.error(`  FAIL escaped mutation ${m.id}: ${m.reason}`);
    }
  }
  if (summary.positiveFailed > 0 || summary.mutationsEscaped > 0) {
    process.exitCode = 1;
  }
}

export {
  COUNTER_KEYS,
  EXPECTED_ENTRIES_INDEXES,
  buildScanExtraFixtures,
  classifyPlan,
  isArmBTargetQuery,
  runMemoryScanFixture,
  runNativeScanFixture,
  verifyScanFixtureOutput,
};

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`[scan_oracle] FATAL: ${err.stack || err.message || err}`);
    process.exitCode = 1;
  });
}
