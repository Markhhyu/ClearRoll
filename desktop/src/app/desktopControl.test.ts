import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { libraryStore, setFilters, setRating } from '../state/library';
import { sessionStore } from '../state/session';
import { desktopAction } from './desktopControl';

const { save, invoke } = vi.hoisted(() => ({ save: vi.fn(), invoke: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ save }) }));

const paths = ['/photos/a.jpg', '/photos/b.jpg'];
beforeEach(() => {
  invoke.mockReset().mockResolvedValue(undefined);
  save.mockReset().mockResolvedValue(undefined);
  const catalog = addImportedFiles(emptyCatalog(), '/photos',
    paths.map(path => ({ path, name: path.slice(8), size: 100, mtime_ms: 123 })), 1000).catalog;
  catalog.entries[1]!.rating = 4;
  libraryStore.setState({ ready: true, open: true, catalog, persistedCatalog: catalog,
    selection: [], filters: { ...FILTERS_DEFAULT }, busy: null, error: null });
  sessionStore.setState({ batchExporting: false });
});
const mark = async () => (await desktopAction('live_mark', { paths, flag: 'reject', rating: 2 }, 'first') as { token: string }).token;
const apply = async (token: string) => await desktopAction('live_apply', { token }, 'first') as { undoToken: string };

it('previews without saving, persists once and undoes mixed marks even after filtering', async () => {
  const token = await mark();
  expect(save).not.toHaveBeenCalled();
  const { undoToken } = await apply(token);
  expect(save).toHaveBeenCalledTimes(1);
  expect(libraryStore.getState().catalog.entries.map(e => e.flag)).toEqual(['reject', 'reject']);
  await expect(apply(token)).rejects.toThrow();
  setFilters({ flag: 'none' });
  await desktopAction('live_undo', { token: undoToken }, 'first');
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([0, 4]);
  expect(save).toHaveBeenCalledTimes(2);
});

it('refuses stale plans, scope escapes, concurrent edits and export conflicts', async () => {
  await expect(desktopAction('live_mark', { paths: ['/other.jpg'], rating: 3 }, 'first')).rejects.toThrow();
  const token = await mark();
  sessionStore.setState({ batchExporting: true });
  await expect(apply(token)).rejects.toThrow();
  sessionStore.setState({ batchExporting: false });
  await setRating(1, paths);
  await expect(apply(token)).rejects.toThrow();
  const { undoToken } = await apply(await mark());
  await setRating(5, paths);
  await expect(desktopAction('live_undo', { token: undoToken }, 'first')).rejects.toThrow();
  expect(libraryStore.getState().catalog.entries[0]!.rating).toBe(5);
});

it('expires both tokens across grants even if no request ran while disabled', async () => {
  const { undoToken } = await apply(await mark());
  const { token } = await desktopAction('live_mark', { paths, rating: 5 }, 'first') as { token: string };
  expect(token).toEqual(expect.any(String));
  expect(await desktopAction('live_state', {}, 'first')).toMatchObject({ planToken: token, undoToken });
  expect(await desktopAction('live_state', {}, 'second')).toMatchObject({ planToken: undefined, undoToken: undefined });
  await expect(desktopAction('live_apply', { token }, 'second')).rejects.toThrow('Expired plan');
  await expect(desktopAction('live_undo', { token: undoToken }, 'second')).rejects.toThrow('Expired undo');
  expect(save).toHaveBeenCalledTimes(1);
});

it('checks the grant again before applying or undoing without a live_state round trip', async () => {
  const token = await mark();
  invoke.mockRejectedValueOnce(new Error('access changed'));
  await expect(apply(token)).rejects.toThrow('access changed');
  expect(save).not.toHaveBeenCalled();
  const { undoToken } = await apply(await mark());
  await expect(desktopAction('live_undo', { token: undoToken }, 'second')).rejects.toThrow('Expired undo');
  const next = await desktopAction('live_mark', { paths, rating: 4 }, 'second') as { token: string };
  await expect(desktopAction('live_apply', { token: next.token }, 'third')).rejects.toThrow('Expired plan');
  expect(save).toHaveBeenCalledTimes(1);
});

it('restores the clean UI after persistence fails', async () => {
  save.mockRejectedValueOnce(new Error('disk full'));
  await expect(apply(await mark())).rejects.toThrow('disk full');
  expect(libraryStore.getState().catalog.entries[0]!.flag).toBe('none');
});

it('does not create a write plan or replace undo for an unchanged review mark', async () => {
  const preview = await desktopAction('live_mark', { paths, rating: 4 }, 'first') as { token: string; count: number };
  expect(preview.count).toBe(1);
  const result = await desktopAction('live_apply', { token: preview.token }, 'first') as { changed: number; undoToken: string };
  expect(result.changed).toBe(1);
  expect(save).toHaveBeenCalledTimes(1);

  const repeat = await desktopAction('live_mark', { paths, rating: 4 }, 'first');
  expect(repeat).toMatchObject({ token: null, count: 0 });
  expect(await desktopAction('live_state', {}, 'first')).toMatchObject({ undoToken: result.undoToken, planToken: undefined });
  expect(save).toHaveBeenCalledTimes(1);

  await desktopAction('live_undo', { token: result.undoToken }, 'first');
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([0, 4]);
  expect(save).toHaveBeenCalledTimes(2);
});

it('an unchanged mark replaces an older pending plan without authorizing a write', async () => {
  const old = await mark();
  expect(await desktopAction('live_mark', { paths: [paths[0]!], rating: 0 }, 'first'))
    .toMatchObject({ token: null, count: 0 });
  await expect(apply(old)).rejects.toThrow('Expired plan');
  expect(save).not.toHaveBeenCalled();
});
