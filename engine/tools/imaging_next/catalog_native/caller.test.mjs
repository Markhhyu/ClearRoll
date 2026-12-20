// Real browse state machine and SQLite adapter, replacing Tauri with synthetic pages.
import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';
import { compactPage } from './decode.mjs';
import { buildQueryFixtures, verifyFixtureResponses } from './path_oracle.mjs';
import { decodeCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { createSqliteCatalogPort } from '../../../../desktop/src/adapters/catalog/sqliteCatalog';
import { libraryStore, refreshCatalogBrowse, visibleEntries } from '../../../../desktop/src/state/library';

const mock = vi.hoisted(() => ({ query: vi.fn(), invoke: vi.fn() }));
vi.mock('../../../../desktop/src/ports/catalog', () => ({
  catalogPort: () => ({ supportsNativeQuery: () => true, query: mock.query }),
  createPlatformCatalogPort: () => ({}),
}));
vi.mock('../../../../desktop/src/host/transport', () => ({ inTauri: () => true }));
vi.mock('../../../../desktop/src/app/openCollection', () => ({ openCollectionFromLibrary: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: mock.invoke }));

const bin = resolve(process.env.CARGO_TARGET_DIR || resolve(import.meta.dirname, 'target'), 'debug',
  process.platform === 'win32' ? 'catalog_native.exe' : 'catalog_native');

function native(arm, { entries, collections, patches, queries }, trial = 'path') {
  const run = spawnSync(bin, [trial + '-fixture', arm], {
    input: JSON.stringify({ entries, collections, patches, queries }),
    encoding: 'utf8', timeout: 30000, maxBuffer: 32 * 1024 * 1024,
  });
  expect(run.status, run.stderr).toBe(0);
  const value = JSON.parse(run.stdout);
  return trial === 'scan' ? value.replies.map(r => r.page) : value;
}

it('checks the timed JS decoder against every independent native fixture', () => {
  for (const fixture of buildQueryFixtures()) {
    const check = verifyFixtureResponses({
      fixture, arm: 'B', responses: native('B', fixture), realDecodeCatalog: decodeCatalog,
      jsDecodeB: paths => compactPage({ paths, nextCursor: null }).entries.map(e => e.path),
    });
    expect(check.ok, check.reason).toBe(true);
  }
});

const queries = [{ flag: 'pick', limit: 500 }, { flag: 'pick', limit: 500, after: 'key-499' }];
const entries = Array.from({ length: 501 }, (_, i) => ({
  path: 'key-' + String(i).padStart(3, '0'), flag: 'pick',
}));
const patches = entries.map(({ path }, i) => ({
  path, json: JSON.stringify(i === 500 ? { path: '\uFEFF 照片 ' } : { path: null }),
}));

for (const trial of ['path', 'scan']) for (const arm of ['A', 'B']) {
  describe(trial + ' ' + arm, () => {
    let pages, partial;
    beforeAll(() => {
      pages = native(arm, { entries, collections: [], patches, queries }, trial).map(r => r.ok);
      expect(pages.map(p => p.nextCursor)).toEqual(['key-499', null]);
      partial = native(arm, { entries, collections: [], patches: patches.slice(1), queries }, trial)[0].ok;
    });
    beforeEach(() => {
      mock.query.mockReset();
      mock.invoke.mockReset();
      const catalog = decodeCatalog({ entries: ['照片', 'other'].map(path => ({ path, flag: 'pick' })) });
      libraryStore.setState({ open: true, catalog, persistedCatalog: catalog, browseResult: null,
        filters: { ...FILTERS_DEFAULT, flag: 'pick' } });
    });
    async function decode(page, q) {
      if (trial === 'path' && arm === 'B') return compactPage(page);
      mock.invoke.mockResolvedValueOnce(page);
      const result = await createSqliteCatalogPort().query(q);
      expect(mock.invoke).toHaveBeenLastCalledWith('catalog_db_query', { query: q });
      return result;
    }
    it('reads an empty visible page with a live cursor', async () => {
      expect(await decode(pages[0], queries[0])).toEqual({ entries: [], nextCursor: 'key-499' });
    });
    it('continues after an empty visible page using the SQL key', async () => {
      mock.query.mockImplementation(q => decode(pages[q.after ? 1 : 0], q));
      await refreshCatalogBrowse();
      expect(mock.query.mock.calls).toEqual(queries.map(q => [q]));
      expect([...libraryStore.getState().browseResult.paths]).toEqual(['照片']);
      expect(visibleEntries().map(e => e.path)).toEqual(['照片']);
    });
    it.each(['repeated', 'rejected', 'stale'])('does not publish a partial set on %s', async mode => {
      expect(await decode(partial, queries[0])).toEqual({
        entries: [expect.objectContaining({ path: 'key-000' })], nextCursor: 'key-499',
      });
      mock.query.mockImplementationOnce(q => decode(partial, q)).mockImplementationOnce(q => {
        if (mode === 'rejected') throw new Error('interrupted');
        if (mode === 'stale') libraryStore.setState({ filters: { ...libraryStore.getState().filters } });
        return decode(mode === 'repeated' ? pages[0] : pages[1], q);
      });
      await refreshCatalogBrowse();
      expect(mock.query.mock.calls).toEqual(queries.map(q => [q]));
      expect(libraryStore.getState().browseResult).toBeNull();
      expect(visibleEntries()).toHaveLength(2);
    });
  });
}

it('preserves lookahead, exact errors and recovery after a failed scan page', () => {
  const q = { flag: 'pick', limit: 2 };
  const fixture = {
    entries: entries.slice(0, 4), collections: [],
    patches: [
      { path: 'key-000', json: '{"path":"earlier","path":"later"}' },
      { path: 'key-002', json: '{"path":"bad","value":1e999}' },
    ],
    queries: [q, { ...q, after: 'key-001' }, q, { ...q, editedOnly: false },
      { ...q, flag: ' PICK ' }, { ...q, folder: null }],
  };
  const replies = native('B', fixture, 'scan');
  expect(replies).toEqual(native('A', fixture, 'scan'));
  expect(replies[0].ok.nextCursor).toBe('key-001');
  expect(replies[0].ok.entries[0].path).toBe('later');
  expect(replies[1].error).toContain('number out of range');
  expect(replies[2]).toEqual(replies[0]);
});

it('rejects malformed compact responses and can repeat on A', () => {
  for (const paths of [undefined, [null], [12]]) {
    expect(() => compactPage({ paths, nextCursor: null })).toThrow();
  }
  expect(() => compactPage({ paths: [] })).toThrow();
  expect(native('A', { entries: entries.slice(0, 1), collections: [], patches: [], queries: queries.slice(0, 1) })
    [0].ok.entries[0].path).toBe('key-000');
});
