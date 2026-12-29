import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { libraryStore } from '../state/library';
import { sessionStore } from '../state/session';
import { desktopAction, startDesktopControl } from './desktopControl';

const { save, invoke } = vi.hoisted(() => ({ save: vi.fn(), invoke: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('../ports/catalog', () => ({ catalogPort: () => ({ save }) }));

const paths = ['/synthetic/a.jpg', '/synthetic/b.jpg'];
const access = 'mailbox-test';
const sourceReply = (command: string, args?: { paths?: string[] }) =>
  command === 'desktop_review_sources' ? args?.paths?.map(path => `synthetic-revision:${path}`) : undefined;

beforeEach(() => {
  save.mockReset().mockResolvedValue(undefined);
  invoke.mockReset().mockImplementation(async (command, args) => sourceReply(command, args));
  const catalog = addImportedFiles(emptyCatalog(), '/synthetic',
    paths.map(path => ({ path, name: path.split('/').at(-1)!, size: 100, mtime_ms: 123 })), 1000).catalog;
  libraryStore.setState({ ready: true, open: true, catalog, persistedCatalog: catalog,
    selection: [], filters: { ...FILTERS_DEFAULT }, busy: null, error: null });
  sessionStore.setState({ batchExporting: false });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function mailbox(name: string, args: object, fail: boolean) {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout });
  invoke.mockImplementation(async (command: string, invokeArgs?: { paths?: string[] }) => {
    if (command === 'desktop_take') return { id: 'request-1', name, args, access };
    if (command === 'desktop_reply' && fail) throw new Error('Stale desktop response');
    return sourceReply(command, invokeArgs);
  });
  startDesktopControl();
  await vi.advanceTimersByTimeAsync(0);
  expect(invoke).toHaveBeenCalledWith('desktop_reply', expect.objectContaining({
    response: expect.objectContaining({ id: 'request-1', result: expect.any(Object) }),
  }));
  const reply = invoke.mock.calls.find(([command]) => command === 'desktop_reply')![1].response.result;
  invoke.mockReset().mockImplementation(async (command, args) => sourceReply(command, args));
  return reply;
}

it('expires a newly armed plan when the mailbox rejects the preview response', async () => {
  const { token } = await mailbox('live_mark', { paths, flag: 'reject' }, true);
  expect(token).toEqual(expect.any(String));
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ planToken: undefined });
  await expect(desktopAction('live_apply', { token }, access)).rejects.toThrow('Expired plan');
  expect(save).not.toHaveBeenCalled();
});

it('preserves the applied operation undo and an earlier delivered preview after a read-only reply failure', async () => {
  const initial = await desktopAction('live_mark', { paths, rating: 3 }, access) as { token: string };
  const { undoToken } = await desktopAction('live_apply', { token: initial.token }, access) as { undoToken: string };
  const { token } = await desktopAction('live_mark', { paths, flag: 'reject' }, access) as { token: string };
  await mailbox('live_state', {}, true);
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ planToken: token, undoToken });
  expect(save).toHaveBeenCalledTimes(1);
});

it('retains the token of a successfully delivered preview', async () => {
  const { token } = await mailbox('live_mark', { paths, rating: 4 }, false);
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ planToken: token });
  await desktopAction('live_apply', { token }, access);
  expect(save).toHaveBeenCalledTimes(1);
});

it('keeps the undo receipt when the write succeeds but its reply is lost', async () => {
  const { token } = await desktopAction('live_mark', { paths, rating: 2 }, access) as { token: string };
  const { undoToken } = await mailbox('live_apply', { token }, true);
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ planToken: undefined, undoToken });
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([2, 2]);
  expect(save).toHaveBeenCalledTimes(1);
  await desktopAction('live_undo', { token: undoToken }, access);
  expect(libraryStore.getState().catalog.entries.map(e => e.rating)).toEqual([0, 0]);
});
