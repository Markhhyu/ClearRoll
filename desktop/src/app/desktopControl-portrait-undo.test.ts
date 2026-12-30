import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import type * as PortraitBatchModule from '../state/portraitBatch';
import { desktopAction, startDesktopControl } from './desktopControl';

const mock = vi.hoisted(() => ({
  path: '/synthetic/portrait.png', second: '/synthetic/other.png',
  library: { ready: true, open: true, catalog: { entries: [] } },
  scan: vi.fn(), swap: vi.fn(), invoke: vi.fn(),
}));
const sidecar = newSidecar();
vi.mock('@tauri-apps/api/core', () => ({ invoke: mock.invoke }));
vi.mock('../platform', () => ({
  platform: () => ({ workspaceBegin: async () => 7, workspaceEnd: vi.fn(), portraitSwap: mock.swap }),
}));
vi.mock('../state/session', () => ({
  sessionStore: { getState: () => ({ selection: null, sidecar }), setState: vi.fn() },
  hasPendingEdits: () => false,
}));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => mock.library },
  indexPortraitEdits: vi.fn(),
  visibleEntries: () => [mock.path, mock.second].map(path => ({ path, flag: 'none', rating: 0 })),
}));
vi.mock('../ports/host', () => ({ hostPort: () => ({}) }));
vi.mock('../state/portraitLight', () => ({ previewPortrait: vi.fn() }));
vi.mock('../state/portraitBatch', async importOriginal => ({
  ...await importOriginal<typeof PortraitBatchModule>(), scanPortraits: mock.scan,
}));
vi.mock('./sampleControl', () => ({ sampleControl: vi.fn() }));
vi.mock('./liveImages', () => ({ sheet: () => ({ contactSheet: 'synthetic' }) }));

beforeEach(() => {
  mock.invoke.mockReset().mockResolvedValue(undefined);
  mock.swap.mockReset().mockResolvedValue('written');
  mock.scan.mockReset().mockImplementation(async (paths: string[]) => ({
    rows: paths.map(path => ({
      path, revision: 'previewed', previous: null, next: newSidecar(),
      before: 'before', after: 'after', report: {},
    })), skipped: [],
  }));
  vi.stubGlobal('Image', class {
    src = '';
    naturalWidth = 1;
    naturalHeight = 1;
    async decode() { /* synthetic image */ }
  });
  vi.stubGlobal('document', { createElement: () => ({
    width: 0, height: 0, getContext: () => ({ drawImage: vi.fn() }),
  }) });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function preview(access: string, paths = [mock.path]) {
  return await desktopAction('live_grade', { paths, autoPortrait: {} }, access) as { token: string };
}

it('does not claim an undo or replace the last confirmed undo when every portrait row was skipped', async () => {
  const access = 'success-then-skip';
  const first = await desktopAction('live_apply', await preview(access), access) as { undoToken: string };
  expect(first.undoToken).toEqual(expect.any(String));

  const skipped = [{ path: mock.second, reason: 'newer revision' }];
  mock.swap.mockRejectedValueOnce(new Error('newer revision'));
  const next = await preview(access, [mock.second]);
  expect(await desktopAction('live_apply', next, access)).toMatchObject({ changed: 0, skipped, undoToken: null });
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ undoToken: first.undoToken, planToken: undefined });
  await expect(desktopAction('live_apply', next, access)).rejects.toThrow('Expired plan');
  expect(await desktopAction('live_undo', { token: first.undoToken }, access)).toMatchObject({ restored: 1 });
  expect(mock.swap).toHaveBeenCalledTimes(3);
  expect(mock.swap).toHaveBeenLastCalledWith(mock.path, 'written', null, access);
});

it('reports null undo for an entirely skipped first apply and leaves no live undo', async () => {
  const access = 'skip-first';
  const skipped = [{ path: mock.path, reason: 'source conflict' }];
  mock.swap.mockRejectedValueOnce(new Error('source conflict'));
  expect(await desktopAction('live_apply', await preview(access), access)).toMatchObject({ changed: 0, skipped, undoToken: null });
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ undoToken: undefined });
  expect(mock.swap).toHaveBeenCalledOnce();
});

it('replaces the old undo with only the confirmed writes when another row was skipped', async () => {
  const access = 'partial';
  const previous = await desktopAction('live_apply', await preview(access, [mock.second]), access) as { undoToken: string };
  const skipped = [{ path: mock.second, reason: 'newer revision' }];
  mock.swap.mockResolvedValueOnce('confirmed').mockRejectedValueOnce(new Error('newer revision'));
  const result = await desktopAction('live_apply', await preview(access, [mock.path, mock.second]), access) as { undoToken: string };
  expect(result).toMatchObject({ changed: 1, skipped, undoToken: expect.any(String) });
  await expect(desktopAction('live_undo', { token: previous.undoToken }, access)).rejects.toThrow('Expired undo');
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ undoToken: result.undoToken });
  expect(await desktopAction('live_undo', { token: result.undoToken }, access)).toMatchObject({ restored: 1 });
  expect(mock.swap).toHaveBeenCalledTimes(4);
  expect(mock.swap).toHaveBeenLastCalledWith(mock.path, 'confirmed', null, access);
});

it('keeps the previous revision check when an all-skipped reply is lost and the user edits the first photo', async () => {
  const access = 'reply-lost';
  const { undoToken } = await desktopAction('live_apply', await preview(access), access) as { undoToken: string };
  const { token } = await preview(access, [mock.second]);
  mock.swap.mockRejectedValueOnce(new Error('conflict'));
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout });
  mock.invoke.mockImplementation(async (command: string) => {
    if (command === 'desktop_take') return { id: 'apply', name: 'live_apply', args: { token }, access };
    if (command === 'desktop_reply') throw new Error('Stale desktop response');
  });
  startDesktopControl();
  await vi.advanceTimersByTimeAsync(0);
  expect(mock.invoke).toHaveBeenCalledWith('desktop_reply', {
    response: { id: 'apply', result: expect.objectContaining({ changed: 0, undoToken: null }) },
  });
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ planToken: undefined, undoToken });
  await expect(desktopAction('live_apply', { token }, access)).rejects.toThrow('Expired plan');

  mock.swap.mockRejectedValueOnce(new Error('manual edit'));
  expect(await desktopAction('live_undo', { token: undoToken }, access)).toMatchObject({
    restored: 0, skipped: [{ path: mock.path, reason: 'manual edit' }],
  });
  expect(mock.swap).toHaveBeenCalledTimes(3);
  expect(mock.swap).toHaveBeenLastCalledWith(mock.path, 'written', null, access);
});

it('expires the retained undo when access changes after an all-skipped batch', async () => {
  const access = 'old-grant';
  const { undoToken } = await desktopAction('live_apply', await preview(access), access) as { undoToken: string };
  mock.swap.mockRejectedValueOnce(new Error('AGENT_ACCESS_CHANGED'));
  expect(await desktopAction('live_apply', await preview(access, [mock.second]), access)).toMatchObject({
    changed: 0, undoToken: null, skipped: [{ path: mock.second, reason: 'AGENT_ACCESS_CHANGED' }],
  });
  await expect(desktopAction('live_undo', { token: undoToken }, 'new-grant')).rejects.toThrow('Expired undo');
  expect(mock.swap).toHaveBeenCalledTimes(2);
});
