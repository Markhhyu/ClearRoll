import { beforeEach, describe, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT, type Catalog } from '@shared/catalog';
import { notifyLibraryRecipeSaved } from '../app/libraryActions';
import { newSidecar } from '@shared/sidecar';

const fake = vi.hoisted(() => ({
  load: vi.fn(),
  agentRevision: vi.fn(),
  save: vi.fn(),
  query: vi.fn(),
  upsertEntries: vi.fn(),
  deleteEntries: vi.fn(),
  native: true,
}));

vi.mock('../ports/catalog', () => ({
  catalogPort: () => ({
    pendingOutputStatus: async () => ['matched'],
    outputStatus: async () => ['matched'],
    supportsNativeQuery: () => fake.native,
    load: fake.load,
    agentRevision: fake.agentRevision,
    save: fake.save,
    query: fake.query,
    upsertEntries: fake.upsertEntries,
    deleteEntries: fake.deleteEntries,
    thumbSave: async () => '',
    thumbRead: async () => null,
    thumbRemove: async () => undefined,
  }),
}));

import {
  bootLibrary,
  holdProjectForm,
  refreshAgentProjects,
  saveProject,
  saveProjectOutputs,
  assignProjectPhotos,
  libraryStore,
  markEdited,
  refreshCatalogBrowse,
  removeFromCatalog,
  setColorLabel,
  setFilters,
  setFlag,
  setRating,
  showAllPhotographs,
  visibleEntries,
} from './library';

const entryPath = (name: string) => `/photos/${name}.ARW`;
let catalog: Catalog;

beforeEach(async () => {
  fake.native = true;
  fake.save.mockReset().mockResolvedValue(undefined);
  fake.query.mockReset().mockResolvedValue({ entries: [], nextCursor: null });
  fake.upsertEntries.mockReset().mockResolvedValue(undefined);
  fake.deleteEntries.mockReset().mockResolvedValue(undefined);
  catalog = addImportedFiles(
    emptyCatalog(),
    '/photos',
    ['a', 'b', 'c'].map((name, i) => ({ path: entryPath(name), name: `${name}.ARW`, size: 10, mtime_ms: i })),
    1000,
  ).catalog;
  libraryStore.setState({ filters: { ...FILTERS_DEFAULT }, selection: [], anchor: null });
  fake.load.mockResolvedValue(catalog);
  await bootLibrary();
  showAllPhotographs();
});

describe('incremental library persistence', () => {
  it('reports each export registration separately without retrying or poisoning the save queue', async () => {
    const output = { contentSha256: 'a'.repeat(64), source: entryPath('a').toLowerCase(), path: '/out/a.jpg', exportedAt: 1, width: 60, height: 40,
      grade: { id: 'original', name: '', film: null, paper: null } };
    const unchanged = await saveProjectOutputs([output]);
    expect(fake.save).not.toHaveBeenCalled();
    const id = await saveProject('Portrait', '', [{ title: 'A' }]);
    const shotId = libraryStore.getState().catalog.collections[0]!.project!.shots[0]!.id;
    await assignProjectPhotos({ projectId: id!, shotId }, [entryPath('a')]);
    fake.save.mockClear().mockRejectedValueOnce(new Error('Agent changed the library'));
    expect(await saveProjectOutputs([output])).toBe('unconfirmed');
    expect(unchanged).toBe('unchanged');
    expect(libraryStore.getState().catalog.collections[0]!.project!.outputs).toEqual([]);
    expect(fake.save).toHaveBeenCalledOnce();
    fake.save.mockRejectedValueOnce(new Error('response lost'));
    const first = saveProjectOutputs([output]);
    const second = saveProjectOutputs([{ ...output, contentSha256: 'b'.repeat(64), exportedAt: 2 }]);
    expect(await Promise.all([first, second])).toEqual(['unconfirmed', 'saved']);
    expect(fake.save).toHaveBeenCalledTimes(3);
    expect(libraryStore.getState().persistedCatalog?.collections[0]!.project!.outputs).toEqual([{ ...output, contentSha256: 'b'.repeat(64), exportedAt: 2 }]);
  });

  it('recovers from a stale full save without claiming that the plan was saved', async () => {
    fake.save.mockRejectedValueOnce(new Error('Agent changed the library. Reload before saving.'));
    expect(await saveProject('Conflict', '', [{ title: 'A' }])).toBeNull();
    expect(libraryStore.getState().catalog).toBe(catalog);
    const next = { ...catalog, agentRevision: 2 };
    fake.agentRevision.mockResolvedValue(2);
    fake.load.mockResolvedValue(next);
    await refreshAgentProjects();
    expect(libraryStore.getState().catalog).toBe(next);
  });
  it('refreshes clean snapshots but leaves unsaved project forms alone', async () => {
    const next = { ...catalog, agentRevision: 3 };
    fake.agentRevision.mockResolvedValue(3);
    fake.load.mockResolvedValue(next);
    holdProjectForm(true);
    try {
      await refreshAgentProjects();
      expect(libraryStore.getState().catalog).toBe(catalog);
    } finally { holdProjectForm(false); }
    await refreshAgentProjects();
    expect(libraryStore.getState().catalog).toBe(next);
    await setRating(4, [entryPath('a')]);
    expect(fake.upsertEntries).toHaveBeenCalledWith(expect.any(Array), expect.any(Number), 3);
  });
  it('writes single-entry mutations through upsertEntries without a full catalog save', async () => {
    await setRating(4, [entryPath('a')]);
    await setFlag('pick', [entryPath('a')]);
    await setColorLabel('red', [entryPath('a')]);
    await markEdited([entryPath('a')]);

    expect(fake.save).not.toHaveBeenCalled();
    expect(fake.upsertEntries).toHaveBeenCalledTimes(4);
    const lastCall = fake.upsertEntries.mock.calls.at(-1)!;
    expect(lastCall[0]).toEqual([
      expect.objectContaining({ path: entryPath('a'), rating: 4, flag: 'pick', label: 'red', edited: true }),
    ]);
  });

  it('deletes removed entries incrementally via deleteEntries', async () => {
    await removeFromCatalog([entryPath('b')]);
    expect(fake.save).not.toHaveBeenCalled();
    expect(fake.deleteEntries).toHaveBeenCalledWith([entryPath('b')], expect.any(Number), 0);
  });

  it('falls back to full save when incremental upsert rejects', async () => {
    fake.upsertEntries.mockRejectedValueOnce(new Error('command missing'));
    await setRating(5, [entryPath('c')]);
    expect(fake.save).toHaveBeenCalledTimes(1);
  });

  it('forwards flag, label, and editedOnly filters to native SQLite queries', async () => {
    setFilters({ flag: 'pick', label: 'green', editedOnly: true });
    const target = { ...catalog.entries[0]!, flag: 'pick' as const, label: 'green' as const, edited: true };
    fake.query.mockResolvedValueOnce({ entries: [target], nextCursor: null });
    await refreshCatalogBrowse();
    expect(fake.query).toHaveBeenCalledWith({
      flag: 'pick',
      label: 'green',
      editedOnly: true,
      limit: 500,
    });
    expect(visibleEntries().map((e) => e.path)).toEqual([target.path]);
  });

  it('indexes the saved film recipe and clears it for a film-bypass save', async () => {
    const photo = entryPath('a');
    const sidecar = newSidecar();
    sidecar.params = { ...sidecar.params, filmStock: 'kodak_gold_200' };
    await notifyLibraryRecipeSaved(photo, sidecar);
    expect(fake.upsertEntries).toHaveBeenLastCalledWith([
      expect.objectContaining({ path: photo, filmStock: 'kodak_gold_200', edited: true }),
    ], expect.any(Number), 0);
    setFilters({ filmStock: 'kodak_gold_200' });
    expect(visibleEntries().map((entry) => entry.path)).toEqual([photo]);
    await notifyLibraryRecipeSaved(photo, { ...sidecar, noFilm: true });
    expect(fake.upsertEntries).toHaveBeenLastCalledWith([
      expect.objectContaining({ path: photo, filmStock: null, edited: true }),
    ], expect.any(Number), 0);
    expect(visibleEntries()).toEqual([]);
  });
});

it('persists removal of project membership together with deleted entries', async () => {
  const id = await saveProject('A', '', [{ title: 'B' }]);
  const shotId = libraryStore.getState().catalog.collections[0]!.project!.shots[0]!.id;
  await assignProjectPhotos({ projectId: id!, shotId }, [entryPath('a')]);
  fake.save.mockClear();
  await removeFromCatalog([entryPath('a')]);
  expect(fake.deleteEntries).not.toHaveBeenCalled();
  expect(fake.save).toHaveBeenCalledWith(expect.objectContaining({
    collections: [expect.objectContaining({ paths: [], project: expect.objectContaining({
      shots: [expect.objectContaining({ paths: [] })],
    }) })],
  }));
});
