import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { libraryStore, setFilters, setRating } from '../state/library';
import { sessionStore } from '../state/session';
import { desktopAction } from './desktopControl';

const save = vi.hoisted(() => vi.fn());
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ save }) }));

const paths = ['/photos/a.jpg', '/photos/b.jpg'];
beforeEach(() => {
  save.mockReset().mockResolvedValue(undefined);
  const catalog = addImportedFiles(emptyCatalog(), '/photos',
    paths.map(path => ({ path, name: path.slice(8), size: 100, mtime_ms: 123 })), 1000).catalog;
  catalog.entries[1]!.rating = 4;
  libraryStore.setState({ ready: true, open: true, catalog, persistedCatalog: catalog,
    selection: [], filters: { ...FILTERS_DEFAULT }, busy: null, error: null });
  sessionStore.setState({ batchExporting: false });
});
const mark = async () => (await desktopAction('live_mark', { paths, flag: 'reject', rating: 2 }) as { token: string }).token;
const apply = async (token: string) => await desktopAction('live_apply', { token }) as { undoToken: string };

it('previews without saving, persists once and undoes mixed marks even after filtering', async () => {
  const token = await mark();
  expect(save).not.toHaveBeenCalled();
  const { undoToken } = await apply(token);
  expect(save).toHaveBeenCalledTimes(1);
  expect(libraryStore.getState().catalog.entries.map(e => e.flag)).toEqual(['reject', 'reject']);
  await expect(apply(token)).rejects.toThrow();
  setFilters({ flag: 'none' });
  await desktopAction('live_undo', { token: undoToken });
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([0, 4]);
  expect(save).toHaveBeenCalledTimes(2);
});

it('refuses stale plans, scope escapes, concurrent edits and export conflicts', async () => {
  await expect(desktopAction('live_mark', { paths: ['/other.jpg'], rating: 3 })).rejects.toThrow();
  const token = await mark();
  sessionStore.setState({ batchExporting: true });
  await expect(apply(token)).rejects.toThrow();
  sessionStore.setState({ batchExporting: false });
  await setRating(1, paths);
  await expect(apply(token)).rejects.toThrow();
  const { undoToken } = await apply(await mark());
  await setRating(5, paths);
  await expect(desktopAction('live_undo', { token: undoToken })).rejects.toThrow();
  expect(libraryStore.getState().catalog.entries[0]!.rating).toBe(5);
});

it('restores the clean UI after persistence fails', async () => {
  save.mockRejectedValueOnce(new Error('disk full'));
  await expect(apply(await mark())).rejects.toThrow('disk full');
  expect(libraryStore.getState().catalog.entries[0]!.flag).toBe('none');
});
