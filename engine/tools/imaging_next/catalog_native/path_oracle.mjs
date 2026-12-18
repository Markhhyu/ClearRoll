#!/usr/bin/env node
/**
 * Independent ground-truth oracle, positive controls, and mutation counterexample
 * verifier for CR-65F-PATHS-80D7 (Node 26, zero external dependencies).
 *
 * Derived from:
 *   - desktop/src-tauri/src/catalog_db.rs (query_entries, catalog_db_query, save_into)
 *   - desktop/src/adapters/catalog/sqliteCatalog.ts (query)
 *   - desktop/src/shared/catalog.ts (decodeCatalog, entryOf)
 *   - desktop/src/state/library.ts (refreshCatalogBrowse)
 *
 * Native fixture protocol:
 *   Invocation: <exe> path-fixture A   and   <exe> path-fixture B
 *   stdin JSON: {"entries":[...],"collections":[...],"patches":[{"path":"...","json":"..."}],"queries":[...]}
 *   stdout JSON: [{"ok":<raw page>}|{"error":"<text>"}, ...]
 *     A raw page: {"entries":[<Value>...],"nextCursor":<string|null>}
 *     B raw page: {"paths":[<string>...],"nextCursor":<string|null>} (all string entry.path values, raw/untrimmed/un-deduped)
 *
 * Usage:
 *   node path_oracle.mjs --self-test [--report <path>]
 *   node path_oracle.mjs --bin <exe> [--report <path>]
 */

import { spawnSync } from 'node:child_process';
import { existsSync, writeFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const FREEZE_SPEC = '0a4e9a2';
const VALID_FLAGS = new Set(['none', 'pick', 'reject']);
const VALID_LABELS = new Set(['none', 'red', 'yellow', 'green', 'blue', 'purple']);

const ERR_LIMIT = 'catalog query limit must be 1\u20131000';
const ERR_RATING = 'catalog rating must be 0\u20135';
const ERR_ISO = 'catalog ISO must be positive and finite';
const ERR_FLAG = 'invalid catalog flag filter';
const ERR_LABEL = 'invalid catalog label filter';
const EXACT_ERRORS = new Set([ERR_LIMIT, ERR_RATING, ERR_ISO, ERR_FLAG, ERR_LABEL]);

// ---------------------------------------------------------------------------
// Load real TypeScript decodeCatalog from desktop/src/shared/catalog.ts
// ---------------------------------------------------------------------------

let realTsCatalogMod = null;

async function loadRealTsCatalog() {
  if (realTsCatalogMod) return realTsCatalogMod;
  const here = dirname(fileURLToPath(import.meta.url));
  const sharedDir = resolve(here, '../../../../desktop/src/shared');
  const target = resolve(sharedDir, 'catalog.ts');
  if (!existsSync(target)) {
    throw new Error('Could not locate desktop/src/shared/catalog.ts relative to path_oracle.mjs');
  }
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
  realTsCatalogMod = await import(pathToFileURL(target).href);
  if (typeof realTsCatalogMod.decodeCatalog !== 'function') {
    throw new Error('Loaded catalog.ts but decodeCatalog is not a function');
  }
  return realTsCatalogMod;
}

// ---------------------------------------------------------------------------
// SQLite / Rust / JS equivalence helpers
// ---------------------------------------------------------------------------

/** SQLite BINARY collation: UTF-8 byte order (= Unicode scalar value order). */
function compareUtf8(a, b) {
  return Buffer.compare(Buffer.from(a, 'utf8'), Buffer.from(b, 'utf8'));
}

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

/** Rust f64::round (ties away from zero). */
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

function catalogKey(s) {
  return s.toLowerCase();
}

function catalogFolderContains(queryFolder, entryFolder) {
  const key = (p) => p.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
  const f = key(queryFolder);
  const e = key(entryFolder);
  return e === f || (e.startsWith(f) && e.slice(f.length).startsWith('/'));
}

function parseRawJson(text) {
  if (typeof text !== 'string') return { valid: false, value: null };
  try {
    return { valid: true, value: JSON.parse(text) };
  } catch {
    return { valid: false, value: null };
  }
}

function extractVirtualColumns(rawJsonText) {
  const { valid, value } = parseRawJson(rawJsonText);
  if (!valid || !isPlainObject(value)) return { lens: null, iso: null, filmStock: null };
  const shooting = isPlainObject(value.shooting) ? value.shooting : null;
  const lens = shooting && typeof shooting.lens === 'string' ? shooting.lens : null;
  const iso =
    shooting && typeof shooting.iso === 'number' && Number.isFinite(shooting.iso) && shooting.iso > 0
      ? shooting.iso
      : null;
  const filmStock = typeof value.filmStock === 'string' ? value.filmStock : null;
  return { lens, iso, filmStock };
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
  if (Array.isArray(actual) !== Array.isArray(expected)) {
    return `${path}: array vs object mismatch`;
  }
  if (Array.isArray(actual)) {
    if (actual.length !== expected.length) {
      return `${path}: length mismatch (actual=${actual.length}, expected=${expected.length})`;
    }
    for (let i = 0; i < actual.length; i++) {
      const diff = strictJsonEqual(actual[i], expected[i], `${path}[${i}]`);
      if (diff) return diff;
    }
    return null;
  }
  if (typeof actual === 'object') {
    const aKeys = Object.keys(actual).sort();
    const eKeys = Object.keys(expected).sort();
    if (aKeys.length !== eKeys.length || aKeys.some((k, i) => k !== eKeys[i])) {
      return `${path}: keys mismatch (actual=${JSON.stringify(aKeys)}, expected=${JSON.stringify(eKeys)})`;
    }
    for (const k of eKeys) {
      const diff = strictJsonEqual(actual[k], expected[k], `${path}.${k}`);
      if (diff) return diff;
    }
    return null;
  }
  return `${path}: value mismatch (actual=${JSON.stringify(actual)}, expected=${JSON.stringify(expected)})`;
}

// ---------------------------------------------------------------------------
// Independent Ground-Truth Oracle
// ---------------------------------------------------------------------------

function buildOracleDb(fixture) {
  const entriesByPath = new Map();
  for (const row of fixture.entries ?? []) {
    const id = asRustString(row, 'path');
    if (id.length === 0) continue;
    entriesByPath.set(id, {
      ePath: id,
      folder: asRustString(row, 'folder'),
      rating: normalizeRating(row),
      flag: normalizeFlag(isPlainObject(row) ? row.flag : null) ?? 'none',
      label: normalizeLabel(isPlainObject(row) ? row.label : null) ?? 'none',
      edited: isPlainObject(row) && row.edited === true ? 1 : 0,
      rawJson: JSON.stringify(row),
    });
  }

  const collectionsById = new Map();
  for (const col of fixture.collections ?? []) {
    const id = asRustString(col, 'id');
    if (id.length === 0) continue;
    collectionsById.set(id, JSON.stringify(col));
  }

  for (const patch of fixture.patches ?? []) {
    if (!entriesByPath.has(patch.path)) {
      throw new Error(`Invalid fixture: patch target ${JSON.stringify(patch.path)} does not exist`);
    }
    entriesByPath.get(patch.path).rawJson = patch.json;
  }

  return { entries: [...entriesByPath.values()], collectionsById };
}

function validateQuery(q) {
  if (!isPlainObject(q)) return { error: 'invalid type: expected CatalogQuery object' };
  if (q.limit !== undefined && q.limit !== null) {
    if (typeof q.limit !== 'number' || !Number.isInteger(q.limit) || q.limit < 0 || q.limit > 0xffffffff) {
      return { error: `invalid limit deserialization: ${JSON.stringify(q.limit)}` };
    }
  }
  if (q.ratingMin !== undefined && q.ratingMin !== null) {
    if (typeof q.ratingMin !== 'number' || !Number.isInteger(q.ratingMin) || q.ratingMin < 0 || q.ratingMin > 0xffffffff) {
      return { error: `invalid ratingMin deserialization: ${JSON.stringify(q.ratingMin)}` };
    }
  }
  if (q.iso !== undefined && q.iso !== null && typeof q.iso !== 'number') {
    return { error: `invalid iso deserialization: ${JSON.stringify(q.iso)}` };
  }

  const limit = q.limit === undefined || q.limit === null ? 200 : q.limit;
  if (limit < 1 || limit > 1000) return { error: ERR_LIMIT };
  if (q.ratingMin !== undefined && q.ratingMin !== null && q.ratingMin > 5) return { error: ERR_RATING };
  if (q.iso !== undefined && q.iso !== null && (!Number.isFinite(q.iso) || q.iso <= 0)) return { error: ERR_ISO };

  let flagFilter = null;
  if (q.flag !== undefined && q.flag !== null) {
    if (typeof q.flag !== 'string') return { error: 'invalid flag type' };
    flagFilter = normalizeFlag(q.flag);
    if (flagFilter === null) return { error: ERR_FLAG };
  }

  let labelFilter = null;
  if (q.label !== undefined && q.label !== null) {
    if (typeof q.label !== 'string') return { error: 'invalid label type' };
    labelFilter = normalizeLabel(q.label);
    if (labelFilter === null) return { error: ERR_LABEL };
  }

  return {
    error: null,
    parsed: {
      folder: q.folder ?? null,
      ratingMin: q.ratingMin ?? null,
      flag: flagFilter,
      label: labelFilter,
      editedOnly: q.editedOnly === true,
      collectionId: q.collectionId ?? null,
      lens: typeof q.lens === 'string' && q.lens.length > 0 ? q.lens : null,
      iso: q.iso ?? null,
      filmStock: typeof q.filmStock === 'string' && q.filmStock.length > 0 ? q.filmStock : null,
      after: typeof q.after === 'string' ? q.after : '',
      limit,
    },
  };
}

function oracleQuery(db, q) {
  const checked = validateQuery(q);
  if (checked.error) return { error: checked.error };
  const p = checked.parsed;

  let collectionKeys = null;
  if (p.collectionId !== null) {
    collectionKeys = new Set();
    const rawCol = db.collectionsById.get(p.collectionId);
    if (rawCol !== undefined) {
      const parsedCol = parseRawJson(rawCol);
      if (parsedCol.valid && isPlainObject(parsedCol.value) && Array.isArray(parsedCol.value.paths)) {
        for (const member of parsedCol.value.paths) {
          if (typeof member === 'string') collectionKeys.add(catalogKey(member));
        }
      }
    }
  }

  const matched = [];
  for (const row of db.entries) {
    if (compareUtf8(row.ePath, p.after) <= 0) continue;
    const parsed = parseRawJson(row.rawJson);
    if (!parsed.valid) continue;

    if (p.folder !== null && !catalogFolderContains(p.folder, row.folder)) continue;
    if (p.ratingMin !== null && p.ratingMin > 0 && row.rating < p.ratingMin) continue;
    if (p.flag !== null && row.flag !== p.flag) continue;
    if (p.label !== null && row.label !== p.label) continue;
    if (p.editedOnly && row.edited !== 1) continue;

    const virt = extractVirtualColumns(row.rawJson);
    if (p.lens !== null && virt.lens !== p.lens) continue;
    if (p.iso !== null && virt.iso !== p.iso) continue;
    if (p.filmStock !== null && virt.filmStock !== p.filmStock) continue;
    if (collectionKeys !== null && !collectionKeys.has(catalogKey(row.ePath))) continue;

    matched.push({ ePath: row.ePath, parsedValue: parsed.value });
  }

  matched.sort((a, b) => compareUtf8(a.ePath, b.ePath));

  const rawEntries = [];
  const rawPaths = [];
  let lastPath = null;
  let nextCursor = null;

  for (let i = 0; i < matched.length && i < p.limit + 1; i++) {
    const item = matched[i];
    if (rawEntries.length === p.limit) {
      nextCursor = lastPath;
      break;
    }
    rawEntries.push(item.parsedValue);
    if (isPlainObject(item.parsedValue) && typeof item.parsedValue.path === 'string') {
      rawPaths.push(item.parsedValue.path);
    }
    lastPath = item.ePath;
  }

  return {
    ok: {
      rawEntries,
      rawPaths,
      visiblePaths: decodeVisiblePathsSpec(rawPaths),
      nextCursor,
    },
  };
}

/** JS trim + per-page case-insensitive dedup matching catalog.ts decodeCatalog + entryOf. */
function decodeVisiblePathsSpec(rawPaths) {
  const out = [];
  const seen = new Set();
  for (const raw of rawPaths) {
    if (typeof raw !== 'string') continue;
    const trimmed = raw.trim();
    const id = trimmed.toLowerCase();
    if (!trimmed || !id || seen.has(id)) continue;
    seen.add(id);
    out.push(trimmed);
  }
  return out;
}

// ---------------------------------------------------------------------------
// Arm A / Arm B raw-page contract & equivalence verifiers
// ---------------------------------------------------------------------------

function decodeAndValidateArmA(rawPage, limit, realDecodeCatalog) {
  if (!isPlainObject(rawPage)) return { error: 'Arm A raw page must be a JSON object' };
  const keys = Object.keys(rawPage).sort();
  if (keys.length !== 2 || keys[0] !== 'entries' || keys[1] !== 'nextCursor') {
    return { error: `Arm A raw page keys mismatch: ${JSON.stringify(keys)}` };
  }
  if (!Array.isArray(rawPage.entries)) return { error: 'Arm A rawPage.entries must be an array' };
  if (rawPage.entries.length > limit) {
    return { error: `Arm A rawPage.entries length ${rawPage.entries.length} exceeds limit ${limit}` };
  }
  if (rawPage.nextCursor !== null && typeof rawPage.nextCursor !== 'string') {
    return { error: `Arm A nextCursor must be string|null, got ${typeof rawPage.nextCursor}` };
  }
  const decoded = realDecodeCatalog({ entries: rawPage.entries });
  return {
    ok: {
      visiblePaths: decoded.entries.map((e) => e.path),
      nextCursor: rawPage.nextCursor,
    },
  };
}

function decodeAndValidateArmB(rawPage, limit, jsDecodeB = decodeVisiblePathsSpec) {
  if (!isPlainObject(rawPage)) return { error: 'Arm B raw page must be a JSON object' };
  const keys = Object.keys(rawPage).sort();
  if (keys.length !== 2 || keys[0] !== 'nextCursor' || keys[1] !== 'paths') {
    return { error: `Arm B raw page keys mismatch: ${JSON.stringify(keys)}` };
  }
  if (!Array.isArray(rawPage.paths)) return { error: 'Arm B rawPage.paths must be an array' };
  if (rawPage.paths.length > limit) {
    return { error: `Arm B rawPage.paths length ${rawPage.paths.length} exceeds limit ${limit}` };
  }
  for (let i = 0; i < rawPage.paths.length; i++) {
    if (typeof rawPage.paths[i] !== 'string') {
      return {
        error: `Arm B rawPage.paths[${i}] must be string, got ${rawPage.paths[i] === null ? 'null' : typeof rawPage.paths[i]}`,
      };
    }
  }
  if (rawPage.nextCursor !== null && typeof rawPage.nextCursor !== 'string') {
    return { error: `Arm B nextCursor must be string|null, got ${typeof rawPage.nextCursor}` };
  }
  return {
    ok: {
      rawPaths: rawPage.paths,
      visiblePaths: jsDecodeB(rawPage.paths),
      nextCursor: rawPage.nextCursor,
    },
  };
}

function verifyFixtureResponses({ fixture, arm, responses, realDecodeCatalog, jsDecodeB = decodeVisiblePathsSpec }) {
  const db = buildOracleDb(fixture);
  const queries = fixture.queries;
  if (!Array.isArray(responses) || responses.length !== queries.length) {
    return {
      ok: false,
      reason: `response array length mismatch (actual=${Array.isArray(responses) ? responses.length : typeof responses}, expected=${queries.length})`,
    };
  }

  const pageSummaries = [];
  for (let i = 0; i < queries.length; i++) {
    const q = queries[i];
    const expected = oracleQuery(db, q);
    const actual = responses[i];

    if (!isPlainObject(actual)) return { ok: false, reason: `query[${i}]: response item must be object` };
    const itemKeys = Object.keys(actual);
    if (itemKeys.length !== 1 || (itemKeys[0] !== 'ok' && itemKeys[0] !== 'error')) {
      return { ok: false, reason: `query[${i}]: response item must have sole key 'ok' or 'error', got ${JSON.stringify(itemKeys)}` };
    }

    if (expected.error !== undefined) {
      if (typeof actual.error !== 'string' || actual.error.length === 0) {
        return { ok: false, reason: `query[${i}]: expected error ${JSON.stringify(expected.error)}, got ${JSON.stringify(actual)}` };
      }
      if (EXACT_ERRORS.has(expected.error) && actual.error !== expected.error) {
        return { ok: false, reason: `query[${i}]: error text mismatch (actual=${JSON.stringify(actual.error)}, expected=${JSON.stringify(expected.error)})` };
      }
      pageSummaries.push({ queryIndex: i, error: actual.error });
      continue;
    }

    if (actual.error !== undefined) {
      return { ok: false, reason: `query[${i}]: unexpected error ${JSON.stringify(actual.error)}` };
    }

    const effectiveLimit = q.limit === undefined || q.limit === null ? 200 : q.limit;
    const decoded =
      arm === 'A'
        ? decodeAndValidateArmA(actual.ok, effectiveLimit, realDecodeCatalog)
        : decodeAndValidateArmB(actual.ok, effectiveLimit, jsDecodeB);
    if (decoded.error) return { ok: false, reason: `query[${i}]: ${decoded.error}` };

    if (arm === 'B') {
      // Frozen B invariant: raw paths array preserves all string entry.path values (including whitespace, "", duplicates).
      const rawDiff = strictJsonEqual(decoded.ok.rawPaths, expected.ok.rawPaths, `query[${i}].rawPaths`);
      if (rawDiff) return { ok: false, reason: rawDiff };
    }

    const curDiff = strictJsonEqual(decoded.ok.nextCursor, expected.ok.nextCursor, `query[${i}].nextCursor`);
    if (curDiff) return { ok: false, reason: curDiff };

    const pathsDiff = strictJsonEqual(decoded.ok.visiblePaths, expected.ok.visiblePaths, `query[${i}].visiblePaths`);
    if (pathsDiff) return { ok: false, reason: pathsDiff };

    pageSummaries.push({
      queryIndex: i,
      nextCursor: decoded.ok.nextCursor,
      visiblePaths: decoded.ok.visiblePaths,
    });
  }

  for (const seq of fixture.sequences ?? []) {
    const collected = new Set();
    const seenCursors = new Set();
    let expectedAfter = seq.initialAfter ?? null;

    for (let step = 0; step < seq.queryIndices.length; step++) {
      const qi = seq.queryIndices[step];
      const actualAfter = queries[qi].after ?? null;
      if (actualAfter !== expectedAfter) {
        return { ok: false, reason: `sequence ${seq.name} step ${step}: after mismatch` };
      }
      const summary = pageSummaries[qi];
      if (summary.error !== undefined) {
        return { ok: false, reason: `sequence ${seq.name} step ${step}: unexpected error ${summary.error}` };
      }
      for (const vp of summary.visiblePaths) collected.add(vp);
      const nc = summary.nextCursor;
      if (step < seq.queryIndices.length - 1) {
        if (nc === null) return { ok: false, reason: `sequence ${seq.name} step ${step}: premature null nextCursor` };
        if (seenCursors.has(nc)) return { ok: false, reason: `sequence ${seq.name} step ${step}: duplicate nextCursor` };
        seenCursors.add(nc);
        expectedAfter = nc;
      } else if (nc !== null) {
        return { ok: false, reason: `sequence ${seq.name} final step: expected null nextCursor, got ${JSON.stringify(nc)}` };
      }
    }

    const setDiff = strictJsonEqual(
      [...collected].sort(compareUtf8),
      [...seq.expectedFinalSet].sort(compareUtf8),
      `sequence(${seq.name}).finalSet`,
    );
    if (setDiff) return { ok: false, reason: setDiff };
  }

  return { ok: true, pageSummaries };
}

// ---------------------------------------------------------------------------
// refreshCatalogBrowse state-machine model (desktop/src/state/library.ts)
// ---------------------------------------------------------------------------

function createBrowseHarness(initialState, port, opts = {}) {
  let state = { open: true, browseResult: null, ...initialState };
  let browseGeneration = 0;

  async function refreshCatalogBrowse() {
    const generation = ++browseGeneration;
    const { catalog, filters, open, persistedCatalog, browseResult } = state;
    if (browseResult && (browseResult.catalog !== catalog || browseResult.filters !== filters || !open)) {
      state = { ...state, browseResult: null };
    }
    if (!open || catalog !== persistedCatalog || !port.supportsNativeQuery?.()) return;
    if (filters.smartId || filters.keyword || filters.search.trim()) return;
    const { folder, ratingMin, collectionId, flag, label, editedOnly, lens, iso, filmStock } = filters;
    const hasFlag = flag !== 'all';
    const hasLabel = label !== 'all';
    if (!folder && !ratingMin && !collectionId && !hasFlag && !hasLabel && !editedOnly && !lens && iso === undefined && !filmStock) return;
    if (collectionId && !catalog.collections.some((c) => c.id === collectionId)) return;

    const query = {
      limit: opts.limit ?? 500,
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
      if (opts.ignoreStaleGeneration) return true;
      const live = state;
      return (
        generation === browseGeneration &&
        live.open &&
        live.catalog === catalog &&
        live.persistedCatalog === catalog &&
        live.filters === filters
      );
    };

    const paths = new Set();
    const seenLower = new Set();
    const cursors = new Set();
    let maxGuard = 0;

    try {
      let after = null;
      do {
        if (++maxGuard > 16) throw new Error('infinite pagination loop detected');
        const page = await port.query(after === null ? query : { ...query, after });
        if (!current()) return;
        for (const p of page.visiblePaths) {
          if (opts.caseInsensitiveFinalSet) {
            const lo = p.toLowerCase();
            if (seenLower.has(lo)) continue;
            seenLower.add(lo);
          }
          paths.add(p);
        }
        after = page.nextCursor;
        if (after !== null) {
          if (!opts.ignoreDupCursor && cursors.has(after)) return;
          cursors.add(after);
        }
      } while (after !== null);
      state = { ...state, browseResult: { catalog, filters, paths } };
    } catch {
      if (opts.commitPartialOnError && paths.size > 0) {
        state = { ...state, browseResult: { catalog, filters, paths } };
      }
    }
  }

  return {
    getState: () => state,
    setState: (patch) => { state = { ...state, ...patch }; },
    refreshCatalogBrowse,
  };
}

// ---------------------------------------------------------------------------
// 9 Query Fixtures (S01-S09) + Browse Controls (S10-S12)
// ---------------------------------------------------------------------------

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

function buildQueryFixtures() {
  const fixtures = [];

  // S01: Missing & non-string path, entry.path != e.path conflict, untrimmed cursor, duplicate JSON key
  fixtures.push({
    id: 'S01_missing_and_conflict',
    entries: [
      makeEntry(' /s01/00_ws.ARW ', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/01_missing.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/02_num_path.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/02b_null_path.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/02c_bool_path.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/02d_arr_path.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/02e_obj_path.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/03_conflict_sql.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/04_dupkey.ARW', { folder: '/s01', flag: 'pick' }),
      makeEntry('/s01/05_tail.ARW', { folder: '/s01', flag: 'pick' }),
    ],
    collections: [
      { id: 'c-conflict', name: 'Conflict', paths: ['/s01/03_conflict_sql.arw'], createdAt: 1 },
    ],
    patches: [
      { path: '/s01/01_missing.ARW', json: '{}' },
      { path: '/s01/02_num_path.ARW', json: '{"path":123,"flag":"pick"}' },
      { path: '/s01/02b_null_path.ARW', json: '{"path":null}' },
      { path: '/s01/02c_bool_path.ARW', json: '{"path":true}' },
      { path: '/s01/02d_arr_path.ARW', json: '{"path":["/s01/02d.ARW"]}' },
      { path: '/s01/02e_obj_path.ARW', json: '{"path":{"nested":"/s01/02e.ARW"}}' },
      { path: '/s01/03_conflict_sql.ARW', json: '{"path":"/s01/99_visible.ARW"}' },
      { path: '/s01/04_dupkey.ARW', json: '{"path":"/s01/first.ARW","path":"/s01/second.ARW"}' },
    ],
    queries: [
      { flag: 'pick', limit: 1 },
      { flag: 'pick', limit: 6, after: ' /s01/00_ws.ARW ' },
      { flag: 'pick', limit: 2, after: '/s01/02e_obj_path.ARW' },
      { flag: 'pick', limit: 2, after: '/s01/04_dupkey.ARW' },
      { collectionId: 'c-conflict', limit: 10 },
    ],
    sequences: [
      {
        name: 's01_walk',
        queryIndices: [0, 1, 2, 3],
        expectedFinalSet: ['/s01/00_ws.ARW', '/s01/99_visible.ARW', '/s01/second.ARW', '/s01/05_tail.ARW'],
      },
    ],
  });

  // S02: Valid JSON non-entries + all-non-entry pages advancing nextCursor
  fixtures.push({
    id: 'S02_valid_non_entries',
    entries: [
      makeEntry('/s02/01_null.ARW', { folder: '/s02', flag: 'pick' }),
      makeEntry('/s02/02_array.ARW', { folder: '/s02', flag: 'pick' }),
      makeEntry('/s02/03_bool.ARW', { folder: '/s02', flag: 'pick' }),
      makeEntry('/s02/04_num.ARW', { folder: '/s02', flag: 'pick' }),
      makeEntry('/s02/05_str.ARW', { folder: '/s02', flag: 'pick' }),
      makeEntry('/s02/06_arr_obj.ARW', { folder: '/s02', flag: 'pick' }),
      makeEntry('/s02/07_valid.ARW', { folder: '/s02', flag: 'pick' }),
    ],
    collections: [],
    patches: [
      { path: '/s02/01_null.ARW', json: 'null' },
      { path: '/s02/02_array.ARW', json: '[]' },
      { path: '/s02/03_bool.ARW', json: 'true' },
      { path: '/s02/04_num.ARW', json: '42' },
      { path: '/s02/05_str.ARW', json: '"/s02/05_str.ARW"' },
      { path: '/s02/06_arr_obj.ARW', json: '[{"path":"/s02/06_arr_obj.ARW"}]' },
    ],
    queries: [
      { flag: 'pick', limit: 2 },
      { flag: 'pick', limit: 2, after: '/s02/02_array.ARW' },
      { flag: 'pick', limit: 2, after: '/s02/04_num.ARW' },
      { flag: 'pick', limit: 2, after: '/s02/06_arr_obj.ARW' },
    ],
    sequences: [
      { name: 's02_all_non_entry_pages', queryIndices: [0, 1, 2, 3], expectedFinalSet: ['/s02/07_valid.ARW'] },
    ],
  });

  // S03: Corrupt JSON skipped by json_valid(e.json)
  fixtures.push({
    id: 'S03_corrupt_json',
    entries: [
      makeEntry('/s03/01_ok.ARW', { folder: '/s03', flag: 'pick' }),
      makeEntry('/s03/02_brace.ARW', { folder: '/s03', flag: 'pick' }),
      makeEntry('/s03/03_empty.ARW', { folder: '/s03', flag: 'pick' }),
      makeEntry('/s03/04_nan.ARW', { folder: '/s03', flag: 'pick' }),
      makeEntry('/s03/05_ok.ARW', { folder: '/s03', flag: 'pick' }),
      makeEntry('/s03/06_trunc.ARW', { folder: '/s03', flag: 'pick' }),
      makeEntry('/s03/07_ok.ARW', { folder: '/s03', flag: 'pick' }),
    ],
    collections: [],
    patches: [
      { path: '/s03/02_brace.ARW', json: '{' },
      { path: '/s03/03_empty.ARW', json: '' },
      { path: '/s03/04_nan.ARW', json: 'NaN' },
      { path: '/s03/06_trunc.ARW', json: '{"path":"/s03/06_trunc.ARW"' },
    ],
    queries: [
      { flag: 'pick', limit: 2 },
      { flag: 'pick', limit: 2, after: '/s03/05_ok.ARW' },
      { flag: 'pick', limit: 3 },
    ],
    sequences: [
      { name: 's03_skip_corrupt', queryIndices: [0, 1], expectedFinalSet: ['/s03/01_ok.ARW', '/s03/05_ok.ARW', '/s03/07_ok.ARW'] },
    ],
  });

  // S04: Unicode UTF-8 vs UTF-16 order (U+E000 < U+1F4F7), JS vs Rust trim (BOM vs NEL), CJK, NFC/NFD, escapes
  fixtures.push({
    id: 'S04_unicode_and_trim',
    entries: [
      makeEntry('/s04/01_nel_prefix.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/02_nel_only.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/03_bom_ws.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/04_bom_only.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/05_cafe_\u00E9.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/06_cafe_e\u0301.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/07_\u{1F4F7}_cam.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/07_\uE000_pua.ARW', { folder: '/s04/京都', flag: 'pick' }),
      makeEntry('/s04/08_escaped.ARW', { folder: 'C:\\S04\\京都\\Sub', flag: 'pick' }),
    ],
    collections: [],
    patches: [
      { path: '/s04/01_nel_prefix.ARW', json: JSON.stringify({ path: '\u0085/s04/nel_kept.ARW\u0085' }) },
      { path: '/s04/02_nel_only.ARW', json: JSON.stringify({ path: '\u0085' }) },
      { path: '/s04/03_bom_ws.ARW', json: JSON.stringify({ path: '\uFEFF\u3000\u00A0/s04/bom_trimmed.ARW\u00A0\uFEFF' }) },
      { path: '/s04/04_bom_only.ARW', json: JSON.stringify({ path: '\uFEFF\u3000\u00A0 \t\n' }) },
      { path: '/s04/08_escaped.ARW', json: '{"path":"/s04/\\u4E2D\\u6587/\\uD83D\\uDCF7.ARW"}' },
    ],
    queries: [
      { flag: 'pick', limit: 4 },
      { flag: 'pick', limit: 4, after: '/s04/04_bom_only.ARW' },
      { flag: 'pick', limit: 4, after: '/s04/07_\u{1F4F7}_cam.ARW' },
      { folder: 'c:/s04/京都/', limit: 10 },
    ],
    sequences: [
      {
        name: 's04_utf8_order_and_trim',
        queryIndices: [0, 1, 2],
        expectedFinalSet: [
          '\u0085/s04/nel_kept.ARW\u0085',
          '\u0085',
          '/s04/bom_trimmed.ARW',
          '/s04/05_cafe_\u00E9.ARW',
          '/s04/06_cafe_e\u0301.ARW',
          '/s04/07_\uE000_pua.ARW',
          '/s04/07_\u{1F4F7}_cam.ARW',
          '/s04/中文/\u{1F4F7}.ARW',
        ],
      },
    ],
  });

  // S05: Duplicates (same-page case dedup, cross-page case survival, trim/conflict/Unicode ẞ/ß & Σ/ς)
  fixtures.push({
    id: 'S05_duplicates_page_vs_cross',
    entries: [
      makeEntry('/s05/00_upsert.ARW', { folder: '/s05', flag: 'none' }),
      makeEntry('/s05/00_upsert.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/01_A.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/01_a.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry(' /s05/02_Trim.ARW ', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/02_trim.arw', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/03_\u00DF.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/03_\u1E9E.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/03b_A\u03A3.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/03b_a\u03C2.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/03b_a\u03C3.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/04_c1.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/04_c2.ARW', { folder: '/s05', flag: 'pick' }),
      makeEntry('/s05/X_A.ARW', { folder: '/s05', flag: 'reject' }),
      makeEntry('/s05/X_B.ARW', { folder: '/s05', flag: 'reject' }),
      makeEntry('/s05/X_a.ARW', { folder: '/s05', flag: 'reject' }),
    ],
    collections: [],
    patches: [
      { path: '/s05/04_c1.ARW', json: '{"path":"/s05/Collide.ARW"}' },
      { path: '/s05/04_c2.ARW', json: '{"path":"/s05/collide.arw"}' },
    ],
    queries: [
      { flag: 'pick', limit: 20 },
      { flag: 'reject', limit: 2 },
      { flag: 'reject', limit: 2, after: '/s05/X_B.ARW' },
    ],
    sequences: [
      { name: 's05_cross_page_case_survival', queryIndices: [1, 2], expectedFinalSet: ['/s05/X_A.ARW', '/s05/X_B.ARW', '/s05/X_a.ARW'] },
    ],
  });

  // S06: Empty/null/zero values & default limit = 200
  {
    const entries = [makeEntry('', { folder: '/s06', flag: 'pick' })];
    for (let i = 0; i < 201; i++) {
      const id = String(i).padStart(4, '0');
      entries.push(
        makeEntry(`/s06/row_${id}.ARW`, {
          folder: i === 0 ? '' : '/s06',
          flag: 'pick',
          rating: i % 6,
          edited: i % 2 === 0,
          filmStock: i === 1 ? null : 'Portra 400',
          shooting: i === 2 ? { iso: 0, lens: '35mm' } : i === 3 ? { iso: -100 } : { iso: 400, lens: '50mm' },
        }),
      );
    }
    fixtures.push({
      id: 'S06_empty_and_null_values',
      entries,
      collections: [],
      patches: [
        { path: '/s06/row_0000.ARW', json: '{"path":""}' },
        { path: '/s06/row_0001.ARW', json: '{"path":"   \\t\\n\\u00A0\\u3000\\uFEFF"}' },
      ],
      queries: [
        { flag: 'pick' },
        { flag: 'pick', after: '/s06/row_0199.ARW' },
        { flag: 'pick', after: '', lens: '', filmStock: '', ratingMin: 0, editedOnly: false, limit: 5 },
        { folder: '', limit: 3 },
        { collectionId: '', limit: 10 },
        { collectionId: 'does-not-exist', limit: 10 },
        { filmStock: 'Portra 400', limit: 5 },
        { iso: 400, limit: 5 },
      ],
      sequences: [
        {
          name: 's06_default_limit_200',
          queryIndices: [0, 1],
          expectedFinalSet: Array.from({ length: 199 }, (_, i) => `/s06/row_${String(i + 2).padStart(4, '0')}.ARW`),
        },
      ],
    });
  }

  // S07: All 9 filters combined, folder prefix trap, virtual vs stored columns on patch, fractional ISO
  {
    const allNine = {
      folder: '/s07/trip/',
      ratingMin: 4,
      flag: 'pick',
      label: 'red',
      editedOnly: true,
      collectionId: 'col-all',
      lens: 'FE 35mm F1.4 GM',
      iso: 400,
      filmStock: 'Kodak Gold 200',
      limit: 2,
    };
    fixtures.push({
      id: 'S07_combined_filters',
      entries: [
        makeEntry('/s07/trip/01_match.ARW', {
          folder: '/s07/Trip', rating: 4, flag: 'pick', label: 'red', edited: true,
          filmStock: 'Kodak Gold 200', shooting: { lens: 'FE 35mm F1.4 GM', iso: 400 },
        }),
        makeEntry('/s07/trip/sub/02_match.ARW', {
          folder: '\\s07\\trip\\sub\\', rating: 5, flag: 'pick', label: 'red', edited: true,
          filmStock: 'Kodak Gold 200', shooting: { lens: 'FE 35mm F1.4 GM', iso: 400.0 },
        }),
        makeEntry('/s07/trip2/03_trap.ARW', {
          folder: '/s07/Trip2', rating: 5, flag: 'pick', label: 'red', edited: true,
          filmStock: 'Kodak Gold 200', shooting: { lens: 'FE 35mm F1.4 GM', iso: 400 },
        }),
        makeEntry('/s07/trip/04_virt_patch.ARW', {
          folder: '/s07/Trip', rating: 4, flag: 'pick', label: 'red', edited: true,
          filmStock: 'Old Stock', shooting: { lens: 'Old Lens', iso: 100 },
        }),
        makeEntry('/s07/trip/05_frac_iso.ARW', {
          folder: '/s07/Trip', rating: 4, flag: 'pick', label: 'red', edited: true,
          filmStock: 'Kodak Gold 200', shooting: { lens: 'FE 35mm F1.4 GM', iso: 800.5 },
        }),
      ],
      collections: [
        {
          id: 'col-all',
          name: 'All',
          paths: [
            123, null, '/S07/TRIP/01_MATCH.ARW', '/s07/trip/sub/02_match.arw',
            '/s07/trip2/03_trap.arw', '/s07/trip/04_virt_patch.arw', '/s07/trip/05_frac_iso.arw',
          ],
          createdAt: 1,
        },
      ],
      patches: [
        {
          path: '/s07/trip/04_virt_patch.ARW',
          json: JSON.stringify({
            path: '/s07/trip/04_virt_visible.ARW', flag: 'reject', rating: 0,
            filmStock: 'Kodak Gold 200', shooting: { lens: 'FE 35mm F1.4 GM', iso: 400 },
          }),
        },
      ],
      queries: [allNine, { ...allNine, after: '/s07/trip/04_virt_patch.ARW' }, { ...allNine, iso: 800.5, limit: 10 }],
      sequences: [
        {
          name: 's07_all_nine_paged',
          queryIndices: [0, 1],
          expectedFinalSet: ['/s07/trip/01_match.ARW', '/s07/trip/04_virt_visible.ARW', '/s07/trip/sub/02_match.ARW'],
        },
      ],
    });
  }

  // S08: Exact 0 / 499 / 500 / 501 last-page boundaries + corrupt & non-entry at boundary (limit=500)
  {
    const makeSeries = (prefix, count, flag, label) =>
      Array.from({ length: count }, (_, i) =>
        makeEntry(`/${prefix}/${String(i).padStart(4, '0')}.ARW`, { folder: `/${prefix}`, flag, label }),
      );
    fixtures.push({
      id: 'S08_boundary_0_499_500_501',
      entries: [
        ...makeSeries('b499', 499, 'pick', 'blue'),
        ...makeSeries('b500', 500, 'pick', 'green'),
        ...makeSeries('b501', 501, 'pick', 'yellow'),
        ...makeSeries('b501c', 501, 'pick', 'red'),
        ...makeSeries('b501n', 501, 'reject', 'red'),
      ],
      collections: [],
      patches: [
        { path: '/b501c/0250.ARW', json: '{corrupt' },
        { path: '/b501n/0499.ARW', json: '{}' },
      ],
      queries: [
        { flag: 'pick', label: 'purple', limit: 500 },
        { flag: 'pick', label: 'blue', limit: 500 },
        { flag: 'pick', label: 'green', limit: 500 },
        { flag: 'pick', label: 'yellow', limit: 500 },
        { flag: 'pick', label: 'yellow', limit: 500, after: '/b501/0499.ARW' },
        { flag: 'pick', label: 'red', limit: 500 },
        { flag: 'reject', label: 'red', limit: 500 },
        { flag: 'reject', label: 'red', limit: 500, after: '/b501n/0499.ARW' },
      ],
      sequences: [
        { name: 'b0', queryIndices: [0], expectedFinalSet: [] },
        { name: 'b499', queryIndices: [1], expectedFinalSet: Array.from({ length: 499 }, (_, i) => `/b499/${String(i).padStart(4, '0')}.ARW`) },
        { name: 'b500', queryIndices: [2], expectedFinalSet: Array.from({ length: 500 }, (_, i) => `/b500/${String(i).padStart(4, '0')}.ARW`) },
        { name: 'b501', queryIndices: [3, 4], expectedFinalSet: Array.from({ length: 501 }, (_, i) => `/b501/${String(i).padStart(4, '0')}.ARW`) },
        {
          name: 'b501_with_1_corrupt',
          queryIndices: [5],
          expectedFinalSet: Array.from({ length: 501 }, (_, i) => `/b501c/${String(i).padStart(4, '0')}.ARW`).filter((p) => p !== '/b501c/0250.ARW'),
        },
        {
          name: 'b501_with_row500_non_entry',
          queryIndices: [6, 7],
          expectedFinalSet: Array.from({ length: 501 }, (_, i) => `/b501n/${String(i).padStart(4, '0')}.ARW`).filter((p) => p !== '/b501n/0499.ARW'),
        },
      ],
    });
  }

  // S09: Validation & deserialization errors + empty DB
  fixtures.push({
    id: 'S09_errors_and_empty_db',
    entries: [],
    collections: [],
    patches: [],
    queries: [
      { limit: 500 },
      { limit: 0 },
      { limit: 1001 },
      { limit: -1 },
      { ratingMin: 6 },
      { ratingMin: -1 },
      { iso: 0 },
      { iso: -100 },
      { flag: 'all' },
      { flag: 'PICK' },
      { flag: '' },
      { label: 'all' },
      { label: 'orange' },
      { label: '' },
    ],
    sequences: [],
  });

  return fixtures;
}

function runReferenceFixture(fixture, arm) {
  const db = buildOracleDb(fixture);
  return fixture.queries.map((q) => {
    const res = oracleQuery(db, q);
    if (res.error !== undefined) return { error: res.error };
    return arm === 'A'
      ? { ok: { entries: res.ok.rawEntries, nextCursor: res.ok.nextCursor } }
      : { ok: { paths: res.ok.rawPaths, nextCursor: res.ok.nextCursor } };
  });
}

function runNativeFixture(binPath, fixture, arm) {
  const payload = JSON.stringify({
    entries: fixture.entries,
    collections: fixture.collections,
    patches: fixture.patches,
    queries: fixture.queries,
  });
  const proc = spawnSync(binPath, ['path-fixture', arm], {
    input: payload,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
    timeout: 60_000,
  });
  if (proc.error) throw new Error(`Failed spawning ${binPath}: ${proc.error.message}`);
  if (proc.status !== 0) {
    throw new Error(`${binPath} path-fixture ${arm} exited ${proc.status}: ${(proc.stderr || proc.stdout).trim()}`);
  }
  return JSON.parse(proc.stdout);
}

async function runBrowseControls(opts = {}) {
  const baseCatalog = {
    entries: [makeEntry('/p/1.ARW', { flag: 'pick' }), makeEntry('/p/2.ARW', { flag: 'pick' })],
    collections: [{ id: 'keep', name: 'Keep', paths: ['/p/1.arw'], createdAt: 1 }],
  };
  const baseFilters = {
    folder: null, ratingMin: 0, flag: 'pick', label: 'all', editedOnly: false,
    collectionId: null, smartId: null, keyword: null, search: '', lens: null, iso: undefined, filmStock: null,
  };
  const results = [];

  // S10a: Repeating cursor c1 -> c1 aborts immediately on page 2
  {
    const replies = [
      { visiblePaths: ['/p/1.ARW'], nextCursor: '/p/1.ARW' },
      { visiblePaths: ['/p/2.ARW'], nextCursor: '/p/1.ARW' },
    ];
    let calls = 0;
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      { supportsNativeQuery: () => true, query: async () => replies[Math.min(calls++, replies.length - 1)] },
      opts,
    );
    await h.refreshCatalogBrowse();
    const ok = h.getState().browseResult === null && calls === 2;
    results.push({ id: 'S10a_dup_cursor_abort', ok, reason: ok ? null : `calls=${calls}, committed=${Boolean(h.getState().browseResult)}` });
  }

  // S10b: Cyclic cursor c1 -> c2 -> c1 aborts immediately on page 3
  {
    const replies = [
      { visiblePaths: ['/p/1.ARW'], nextCursor: '/p/1.ARW' },
      { visiblePaths: ['/p/2.ARW'], nextCursor: '/p/2.ARW' },
      { visiblePaths: ['/p/1.ARW'], nextCursor: '/p/1.ARW' },
    ];
    let calls = 0;
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      { supportsNativeQuery: () => true, query: async () => replies[Math.min(calls++, replies.length - 1)] },
      opts,
    );
    await h.refreshCatalogBrowse();
    const ok = h.getState().browseResult === null && calls === 3;
    results.push({ id: 'S10b_cycle_cursor_abort', ok, reason: ok ? null : `calls=${calls}, committed=${Boolean(h.getState().browseResult)}` });
  }

  // S10c: Mid-stream error on page 2 does not commit partial paths
  {
    let call = 0;
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      {
        supportsNativeQuery: () => true,
        query: async () => {
          if (++call === 1) return { visiblePaths: ['/p/1.ARW'], nextCursor: '/p/1.ARW' };
          throw new Error('sqlite busy');
        },
      },
      opts,
    );
    await h.refreshCatalogBrowse();
    const ok = h.getState().browseResult === null;
    results.push({ id: 'S10c_midstream_error_no_partial', ok, reason: ok ? null : 'partial paths committed after error' });
  }

  // S11a: Newer generation supersedes older in-flight query
  {
    const resolvers = [];
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      { supportsNativeQuery: () => true, query: () => new Promise((res) => resolvers.push(res)) },
      opts,
    );
    const p1 = h.refreshCatalogBrowse();
    const p2 = h.refreshCatalogBrowse();
    resolvers[1]({ visiblePaths: ['/p/2.ARW'], nextCursor: null });
    await p2;
    resolvers[0]({ visiblePaths: ['/p/1.ARW'], nextCursor: null });
    await p1;
    const got = h.getState().browseResult ? [...h.getState().browseResult.paths] : null;
    const ok = strictJsonEqual(got, ['/p/2.ARW']) === null;
    results.push({ id: 'S11a_stale_generation', ok, reason: ok ? null : `got ${JSON.stringify(got)}` });
  }

  // S11b-d: Unsaved edit, filter change, library close mid-flight invalidate response
  for (const [id, mutateState] of [
    ['S11b_unsaved_edit_invalidates', (h) => h.setState({ catalog: { ...baseCatalog, entries: [...baseCatalog.entries] } })],
    ['S11c_filter_change_invalidates', (h) => h.setState({ filters: { ...baseFilters, flag: 'reject' } })],
    ['S11d_close_invalidates', (h) => h.setState({ open: false })],
  ]) {
    let resolvePage;
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      { supportsNativeQuery: () => true, query: () => new Promise((res) => { resolvePage = res; }) },
      opts,
    );
    const p = h.refreshCatalogBrowse();
    mutateState(h);
    resolvePage({ visiblePaths: ['/p/1.ARW'], nextCursor: null });
    await p;
    const ok = h.getState().browseResult === null;
    results.push({ id, ok, reason: ok ? null : 'stale browseResult committed' });
  }

  // S12a: Page 1 error falls back cleanly
  {
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      { supportsNativeQuery: () => true, query: async () => { throw new Error('old shell'); } },
      opts,
    );
    await h.refreshCatalogBrowse();
    const ok = h.getState().browseResult === null;
    results.push({ id: 'S12a_page1_error_fallback', ok, reason: ok ? null : 'expected null browseResult' });
  }

  // S12b: Bypass cases never call native query
  {
    let calls = 0;
    for (const bc of [
      { filters: { ...baseFilters, search: '1.ARW' } },
      { filters: { ...baseFilters, keyword: 'film' } },
      { filters: { ...baseFilters, smartId: 'smart-1' } },
      { filters: { ...baseFilters, flag: 'all' } },
      { filters: { ...baseFilters, flag: 'all', collectionId: 'missing-col' } },
      { filters: baseFilters, native: false },
    ]) {
      const h = createBrowseHarness(
        { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: bc.filters },
        { supportsNativeQuery: () => bc.native ?? true, query: async () => { calls++; return { visiblePaths: [], nextCursor: null }; } },
        opts,
      );
      await h.refreshCatalogBrowse();
    }
    const ok = calls === 0;
    results.push({ id: 'S12b_bypass_skips_native', ok, reason: ok ? null : `native query called ${calls} times` });
  }

  // S12c: Cross-page case-sensitive final Set survival
  {
    const pages = [
      { visiblePaths: ['/p/A.ARW', '/p/B.ARW'], nextCursor: '/p/B.ARW' },
      { visiblePaths: ['/p/a.ARW'], nextCursor: null },
    ];
    let idx = 0;
    const h = createBrowseHarness(
      { catalog: baseCatalog, persistedCatalog: baseCatalog, filters: baseFilters },
      { supportsNativeQuery: () => true, query: async () => pages[idx++] },
      opts,
    );
    await h.refreshCatalogBrowse();
    const got = h.getState().browseResult ? [...h.getState().browseResult.paths].sort(compareUtf8) : null;
    const ok = strictJsonEqual(got, ['/p/A.ARW', '/p/B.ARW', '/p/a.ARW']) === null;
    results.push({ id: 'S12c_cross_page_case_set', ok, reason: ok ? null : `got ${JSON.stringify(got)}` });
  }

  return results;
}

// ---------------------------------------------------------------------------
// 30 Mutation Counterexamples (every single one MUST be rejected)
// ---------------------------------------------------------------------------

function buildMutations(fixtures) {
  const byId = new Map(fixtures.map((f) => [f.id, f]));

  function runMutatedB(fixture, mode) {
    const db = buildOracleDb(fixture);
    return fixture.queries.map((q) => {
      if (mode === 'wrong_error_dash' && q.limit === 0) return { error: 'catalog query limit must be 1-1000' };
      if (mode === 'accept_zero_iso' && q.iso === 0) return { ok: { paths: [], nextCursor: null } };
      const qEff = mode === 'default_limit_500' && q.limit === undefined ? { ...q, limit: 500 } : q;
      const checked = validateQuery(qEff);
      if (checked.error) return { error: checked.error };
      const p = checked.parsed;

      let collectionKeys = null;
      if (p.collectionId !== null) {
        collectionKeys = new Set();
        const rawCol = db.collectionsById.get(p.collectionId);
        if (rawCol !== undefined) {
          const parsedCol = parseRawJson(rawCol);
          if (parsedCol.valid && isPlainObject(parsedCol.value) && Array.isArray(parsedCol.value.paths)) {
            for (const m of parsedCol.value.paths) if (typeof m === 'string') collectionKeys.add(catalogKey(m));
          }
        }
      }

      const matched = [];
      for (const row of db.entries) {
        if (compareUtf8(row.ePath, p.after) <= 0) continue;
        const parsed = parseRawJson(row.rawJson);
        if (!parsed.valid) {
          if (mode === 'include_corrupt_json') {
            matched.push({ ePath: row.ePath, parsedValue: { path: row.ePath }, rawJson: row.rawJson });
            continue;
          }
          if (mode === 'error_on_corrupt_json') return { error: 'malformed JSON in entries' };
          continue;
        }
        if (p.folder !== null) {
          if (mode === 'folder_prefix_no_slash') {
            const k = (s) => s.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
            if (!k(row.folder).startsWith(k(p.folder))) continue;
          } else if (!catalogFolderContains(p.folder, row.folder)) continue;
        }
        if (p.ratingMin !== null && p.ratingMin > 0 && row.rating < p.ratingMin) continue;
        if (p.flag !== null && row.flag !== p.flag) continue;
        if (p.label !== null && row.label !== p.label) continue;
        if (p.editedOnly && row.edited !== 1) continue;

        const virt = extractVirtualColumns(row.rawJson);
        if (p.lens !== null && virt.lens !== p.lens) continue;
        if (p.iso !== null && virt.iso !== p.iso) continue;
        if (p.filmStock !== null && virt.filmStock !== p.filmStock) continue;

        if (collectionKeys !== null) {
          const keyTarget =
            mode === 'collection_uses_entry_path' && isPlainObject(parsed.value) && typeof parsed.value.path === 'string'
              ? parsed.value.path
              : row.ePath;
          if (!collectionKeys.has(catalogKey(keyTarget))) continue;
        }
        if (mode === 'filter_missing_before_limit' && (!isPlainObject(parsed.value) || typeof parsed.value.path !== 'string')) continue;
        if (mode === 'filter_non_entries_before_limit' && !isPlainObject(parsed.value)) continue;

        matched.push({ ePath: row.ePath, parsedValue: parsed.value, rawJson: row.rawJson });
      }

      if (mode === 'utf16_order') matched.sort((a, b) => (a.ePath < b.ePath ? -1 : a.ePath > b.ePath ? 1 : 0));
      else matched.sort((a, b) => compareUtf8(a.ePath, b.ePath));

      const paths = [];
      let rowsTaken = 0;
      let lastCursor = null;
      let nextCursor = null;

      for (let i = 0; i < matched.length && i < p.limit + 1; i++) {
        const item = matched[i];
        if (rowsTaken === p.limit) { nextCursor = lastCursor; break; }
        rowsTaken++;
        let extracted = null;
        if (mode === 'return_e_path') extracted = item.ePath;
        else if (mode === 'dup_key_first_wins') {
          const m = /"path"\s*:\s*"([^"]*)"/.exec(item.rawJson);
          extracted = m ? m[1] : null;
        } else if (mode === 'coerce_numeric_path') {
          if (isPlainObject(item.parsedValue) && item.parsedValue.path !== undefined && item.parsedValue.path !== null) {
            extracted = String(item.parsedValue.path);
          }
        } else if (isPlainObject(item.parsedValue) && typeof item.parsedValue.path === 'string') {
          extracted = item.parsedValue.path;
        }

        if (mode === 'rust_trim_nel' && typeof extracted === 'string') {
          extracted = extracted.replace(/^[\u0085]+|[\u0085]+$/g, '');
        }
        if (mode === 'rust_drop_empty_string' && extracted === '') {
          extracted = null;
        }

        if (mode === 'wire_null_in_paths') paths.push(extracted);
        else if (extracted !== null) paths.push(extracted);

        if (mode === 'cursor_from_entry_path') lastCursor = extracted ?? item.ePath;
        else if (mode === 'cursor_trimmed') lastCursor = item.ePath.trim();
        else lastCursor = item.ePath;
      }

      if (mode === 'stop_on_empty_visible' && decodeVisiblePathsSpec(paths).length === 0) nextCursor = null;
      if (mode === 'spurious_cursor_at_limit' && rowsTaken === p.limit && nextCursor === null) nextCursor = lastCursor;
      if (mode === 'drop_lookahead') nextCursor = null;
      if (mode === 'wire_extra_field') return { ok: { paths, nextCursor, extra: true } };
      return { ok: { paths, nextCursor } };
    });
  }

  const queryMutations = [
    { id: 'M01_return_e_path_instead_of_entry_path', target: 'S01_missing_and_conflict', mode: 'return_e_path' },
    { id: 'M02_cursor_from_entry_path', target: 'S01_missing_and_conflict', mode: 'cursor_from_entry_path' },
    { id: 'M03_cursor_trimmed', target: 'S01_missing_and_conflict', mode: 'cursor_trimmed' },
    { id: 'M04_filter_missing_path_before_limit', target: 'S01_missing_and_conflict', mode: 'filter_missing_before_limit' },
    { id: 'M05_filter_non_entries_before_limit', target: 'S02_valid_non_entries', mode: 'filter_non_entries_before_limit' },
    { id: 'M06_stop_on_empty_visible_page', target: 'S02_valid_non_entries', mode: 'stop_on_empty_visible' },
    { id: 'M07_include_corrupt_json', target: 'S03_corrupt_json', mode: 'include_corrupt_json' },
    { id: 'M08_error_on_corrupt_json', target: 'S03_corrupt_json', mode: 'error_on_corrupt_json' },
    { id: 'M09_rust_trim_strips_nel', target: 'S04_unicode_and_trim', mode: 'rust_trim_nel' },
    {
      id: 'M10_sqlite_ascii_trim_only',
      target: 'S04_unicode_and_trim',
      jsDecodeB: (rawPaths) => {
        const out = [];
        const seen = new Set();
        for (const r of rawPaths) {
          const t = r.replace(/^ +| +$/g, '');
          const id = t.toLowerCase();
          if (!t || seen.has(id)) continue;
          seen.add(id);
          out.push(t);
        }
        return out;
      },
    },
    { id: 'M11_utf16_order_instead_of_utf8', target: 'S04_unicode_and_trim', mode: 'utf16_order' },
    { id: 'M12_skip_page_dedup', target: 'S05_duplicates_page_vs_cross', jsDecodeB: (rawPaths) => rawPaths.map((r) => r.trim()).filter(Boolean) },
    { id: 'M13_case_sensitive_page_dedup', target: 'S05_duplicates_page_vs_cross', jsDecodeB: (rawPaths) => [...new Set(rawPaths.map((r) => r.trim()).filter(Boolean))] },
    {
      id: 'M14_keep_last_instead_of_first_dedup',
      target: 'S05_duplicates_page_vs_cross',
      jsDecodeB: (rawPaths) => {
        const map = new Map();
        for (const r of rawPaths) { const t = r.trim(); if (t) map.set(t.toLowerCase(), t); }
        return [...map.values()];
      },
    },
    { id: 'M16_sqlite_json_extract_first_dup_key', target: 'S01_missing_and_conflict', mode: 'dup_key_first_wins' },
    { id: 'M17_coerce_numeric_path_to_string', target: 'S01_missing_and_conflict', mode: 'coerce_numeric_path' },
    { id: 'M18_exact_500_spurious_cursor', target: 'S08_boundary_0_499_500_501', mode: 'spurious_cursor_at_limit' },
    { id: 'M19_501_truncates_last_page', target: 'S08_boundary_0_499_500_501', mode: 'drop_lookahead' },
    { id: 'M20_folder_prefix_without_slash', target: 'S07_combined_filters', mode: 'folder_prefix_no_slash' },
    { id: 'M21_collection_uses_entry_path_not_e_path', target: 'S01_missing_and_conflict', mode: 'collection_uses_entry_path' },
    { id: 'M22a_wrong_error_message_dash', target: 'S09_errors_and_empty_db', mode: 'wrong_error_dash' },
    { id: 'M22b_accept_zero_iso', target: 'S09_errors_and_empty_db', mode: 'accept_zero_iso' },
    { id: 'M23_wire_null_in_paths_array', target: 'S02_valid_non_entries', mode: 'wire_null_in_paths' },
    { id: 'M24_wire_extra_field', target: 'S01_missing_and_conflict', mode: 'wire_extra_field' },
    { id: 'M28_default_limit_500_not_200', target: 'S06_empty_and_null_values', mode: 'default_limit_500' },
    { id: 'M29_rust_drops_empty_string_path', target: 'S06_empty_and_null_values', mode: 'rust_drop_empty_string' },
  ];

  const browseMutations = [
    { id: 'M15_cross_page_case_dedup', browseOpts: { caseInsensitiveFinalSet: true }, expectFailId: 'S12c_cross_page_case_set' },
    { id: 'M25_browse_ignores_duplicate_cursor', browseOpts: { ignoreDupCursor: true }, expectFailId: 'S10a_dup_cursor_abort' },
    { id: 'M26_browse_commits_partial_on_error', browseOpts: { commitPartialOnError: true }, expectFailId: 'S10c_midstream_error_no_partial' },
    { id: 'M27_browse_commits_stale_generation', browseOpts: { ignoreStaleGeneration: true }, expectFailId: 'S11a_stale_generation' },
  ];

  return { byId, runMutatedB, queryMutations, browseMutations };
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
  const fixtures = buildQueryFixtures();

  const report = {
    freezeSpec: FREEZE_SPEC,
    mode: binPath ? 'native-bin' : 'self-test',
    nodeVersion: process.version,
    realTsDecodeLoaded: true,
    positiveControls: { queryFixtures: [], browseControls: [] },
    mutations: [],
    summary: { positivePassed: 0, positiveFailed: 0, mutationsRejected: 0, mutationsEscaped: 0 },
  };

  for (const fixture of fixtures) {
    for (const arm of ['A', 'B']) {
      const responses = binPath ? runNativeFixture(binPath, fixture, arm) : runReferenceFixture(fixture, arm);
      const check = verifyFixtureResponses({ fixture, arm, responses, realDecodeCatalog });
      report.positiveControls.queryFixtures.push({
        fixture: fixture.id,
        arm,
        queries: fixture.queries.length,
        sequences: (fixture.sequences ?? []).length,
        ok: check.ok,
        reason: check.ok ? null : check.reason,
      });
      if (check.ok) report.summary.positivePassed++;
      else report.summary.positiveFailed++;
    }
  }

  const browseResults = await runBrowseControls();
  for (const br of browseResults) {
    report.positiveControls.browseControls.push(br);
    if (br.ok) report.summary.positivePassed++;
    else report.summary.positiveFailed++;
  }

  const { byId, runMutatedB, queryMutations, browseMutations } = buildMutations(fixtures);
  for (const mut of queryMutations) {
    const fixture = byId.get(mut.target);
    const responses = mut.mode ? runMutatedB(fixture, mut.mode) : runReferenceFixture(fixture, 'B');
    const check = verifyFixtureResponses({
      fixture,
      arm: 'B',
      responses,
      realDecodeCatalog,
      jsDecodeB: mut.jsDecodeB ?? decodeVisiblePathsSpec,
    });
    const rejected = !check.ok;
    report.mutations.push({
      id: mut.id,
      target: mut.target,
      rejected,
      reason: rejected ? check.reason : 'ESCAPED: mutation was NOT rejected!',
    });
    if (rejected) report.summary.mutationsRejected++;
    else report.summary.mutationsEscaped++;
  }

  for (const bmut of browseMutations) {
    const res = await runBrowseControls(bmut.browseOpts);
    const failedTarget = res.find((r) => r.id === bmut.expectFailId && !r.ok);
    const rejected = Boolean(failedTarget);
    report.mutations.push({
      id: bmut.id,
      target: bmut.expectFailId,
      rejected,
      reason: rejected ? failedTarget.reason : 'ESCAPED: browse mutation was NOT rejected!',
    });
    if (rejected) report.summary.mutationsRejected++;
    else report.summary.mutationsEscaped++;
  }

  if (reportPath) {
    writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  }

  const s = report.summary;
  console.log(`[path_oracle] mode=${report.mode} node=${report.nodeVersion} realTsDecode=${report.realTsDecodeLoaded}`);
  console.log(
    `[path_oracle] positive: ${s.positivePassed} passed, ${s.positiveFailed} failed | mutations: ${s.mutationsRejected} rejected, ${s.mutationsEscaped} escaped`,
  );
  if (s.positiveFailed > 0) {
    for (const f of [...report.positiveControls.queryFixtures, ...report.positiveControls.browseControls].filter((x) => !x.ok)) {
      console.error(`  FAIL positive ${f.fixture ?? f.id}${f.arm ? ` [${f.arm}]` : ''}: ${f.reason}`);
    }
  }
  if (s.mutationsEscaped > 0) {
    for (const m of report.mutations.filter((x) => !x.rejected)) {
      console.error(`  FAIL escaped mutation ${m.id}: ${m.reason}`);
    }
  }
  if (s.positiveFailed > 0 || s.mutationsEscaped > 0) process.exitCode = 1;
}

export { buildQueryFixtures, decodeVisiblePathsSpec, loadRealTsCatalog, verifyFixtureResponses };

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`[path_oracle] FATAL: ${err.stack || err.message || err}`);
    process.exitCode = 1;
  });
}
