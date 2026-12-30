import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { libraryStore, setFilters, setRating } from '../state/library';
import { sessionStore } from '../state/session';
import { desktopAction } from './desktopControl';

const { save, invoke, inspect } = vi.hoisted(() => ({ save: vi.fn(), invoke: vi.fn(), inspect: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ save }) }));
vi.mock('./liveImages', () => ({ inspect }));

const paths = ['/photos/a.jpg', '/photos/b.jpg'];
const revisions = new Map<string, string>();
beforeEach(() => {
  revisions.clear();
  for (const path of paths) revisions.set(path, 'v1');
  invoke.mockReset().mockImplementation(async (cmd: string, args: { paths: string[] }) =>
    cmd === 'desktop_review_sources' ? args.paths.map(p => revisions.get(p) ?? null) : undefined);
  inspect.mockReset();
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

it('refuses the entire mark or undo after a source replacement, without changing the other photo', async () => {
  const token = await mark();
  revisions.set(paths[1]!, 'v2');
  await expect(apply(token)).rejects.toThrow(/photo/i);
  expect(save).not.toHaveBeenCalled();
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([0, 4]);
  const { undoToken } = await apply(await mark());
  revisions.set(paths[0]!, 'v2');
  await expect(desktopAction('live_undo', { token: undoToken }, 'first')).rejects.toThrow(/photo/i);
  expect(save).toHaveBeenCalledTimes(1);
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([2, 2]);
});

it('expires the preceding plan even when the next preview cannot read a source', async () => {
  const token = await mark();
  revisions.delete(paths[0]!);
  await expect(mark()).rejects.toThrow(/photo/i);
  revisions.set(paths[0]!, 'v1');
  await expect(apply(token)).rejects.toThrow('Expired plan');
  expect(save).not.toHaveBeenCalled();
});

it('rechecks the catalog after reading source revisions and fails closed on a missing photo', async () => {
  const token = await mark();
  invoke.mockResolvedValueOnce(undefined).mockImplementationOnce(async () => {
    await setRating(5, paths);
    return paths.map(() => 'v1');
  });
  await expect(apply(token)).rejects.toThrow(/changed/i);
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([5, 5]);
  const fresh = await mark();
  revisions.delete(paths[0]!);
  await expect(apply(fresh)).rejects.toThrow(/photo/i);
  expect(save).toHaveBeenCalledTimes(1);
});

function burstFixture() {
  const entries = libraryStore.getState().catalog.entries;
  const probe = { pixels: new Uint8ClampedArray(3072), aspect: 1, sharpness: 1, clipped: 0 };
  for (const e of entries) e.capturedAt = '2026-01-01T00:00:00Z';
  return { items: entries.map(entry => ({ entry, probe })), skipped: [] };
}

it('does not issue a cull plan for a burst that changed during image analysis', async () => {
  const burst = burstFixture();
  const previous = await mark();
  inspect.mockImplementationOnce(async () => {
    revisions.set(paths[0]!, 'another file');
    return burst;
  });
  await expect(desktopAction('live_cull', {}, 'first')).rejects.toThrow(/photo/i);
  await expect(apply(previous)).rejects.toThrow('Expired plan');
  expect(save).not.toHaveBeenCalled();
});

it('keeps a rating made while the agent catalog write was pending, even after changing back', async () => {
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  let started!: () => void;
  const saving = new Promise<void>(resolve => { started = resolve; });
  save.mockImplementationOnce(() => { started(); return waiting; });
  const pending = apply(await mark());
  await saving;
  const manual = setRating(5, [paths[0]!]);
  release();
  const { undoToken } = await pending;
  await manual;
  const revert = () => desktopAction('live_undo', { token: undoToken }, 'first');
  await expect(revert()).rejects.toThrow(/changed/i);
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([5, 2]);
  await setRating(2, [paths[0]!]);
  await expect(revert()).rejects.toThrow(/changed/i);
  expect(save).toHaveBeenCalledTimes(3);
});

it('checks the keeper too when narrowing a cull and checks only written photos on undo', async () => {
  inspect.mockResolvedValue(burstFixture());
  const cull = async () => await desktopAction('live_cull', {}, 'first') as { token: string };
  const narrowed = (token: string) => desktopAction('live_apply', { token, paths: [paths[0]!] }, 'first');
  const old = await cull();
  revisions.set(paths[1]!, 'new keeper');
  await expect(narrowed(old.token)).rejects.toThrow(/photo/i);
  expect(save).not.toHaveBeenCalled();
  const { undoToken } = await narrowed((await cull()).token) as { undoToken: string };
  revisions.set(paths[1]!, 'after application');
  await expect(desktopAction('live_undo', { token: undoToken }, 'first')).resolves.toMatchObject({ restored: 1 });
  expect(save).toHaveBeenCalledTimes(2);
});

it('stops before marking when the original grant expires during a source check', async () => {
  const token = await mark();
  invoke.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('Agent access changed'));
  await expect(apply(token)).rejects.toThrow('Agent access changed');
  expect(invoke).toHaveBeenLastCalledWith('desktop_review_sources', { paths, access: 'first' });
  expect(save).not.toHaveBeenCalled();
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
