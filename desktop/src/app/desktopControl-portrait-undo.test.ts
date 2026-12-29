import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { decodeSidecar } from '@shared/sidecar';
import { desktopAction } from './desktopControl';

const mock = vi.hoisted(() => ({
  path: '/synthetic/portrait.png', second: '/synthetic/other.png',
  library: { ready: true, open: true, catalog: { entries: [] } },
  scan: vi.fn(), apply: vi.fn(), undo: vi.fn(), emptyUndo: vi.fn(),
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn().mockResolvedValue(undefined) }));
vi.mock('../state/session', () => ({
  sessionStore: { getState: () => ({ selection: null, sidecar: decodeSidecar({}) }) },
  hasPendingEdits: () => false,
}));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => mock.library },
  visibleEntries: () => [mock.path, mock.second].map(path => ({ path, flag: 'none', rating: 0 })),
}));
vi.mock('../ports/host', () => ({ hostPort: () => ({}) }));
vi.mock('../state/portraitLight', () => ({ previewPortrait: vi.fn() }));
vi.mock('../state/portraitBatch', () => ({ scanPortraits: mock.scan, applyPortraits: mock.apply }));
vi.mock('./sampleControl', () => ({ sampleControl: vi.fn() }));
vi.mock('./liveImages', () => ({ sheet: () => ({ contactSheet: 'synthetic' }) }));

beforeEach(() => {
  vi.clearAllMocks();
  mock.scan.mockImplementation(async (paths: string[]) => ({
    rows: paths.map(path => ({ path, before: 'before', after: 'after', report: {} })), skipped: [],
  }));
  mock.undo.mockResolvedValue({ restored: 1, skipped: [], warnings: [] });
  mock.emptyUndo.mockResolvedValue({ restored: 0, skipped: [], warnings: [] });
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
afterEach(() => vi.unstubAllGlobals());

async function preview(access: string, paths = [mock.path]) {
  return await desktopAction('live_grade', { paths, autoPortrait: {} }, access) as { token: string };
}

it('does not claim an undo or replace the last confirmed undo when every portrait row was skipped', async () => {
  const access = 'success-then-skip';
  mock.apply.mockResolvedValueOnce({ changed: 1, skipped: [], warnings: [], undo: mock.undo });
  const first = await desktopAction('live_apply', await preview(access), access) as { undoToken: string };
  expect(first.undoToken).toEqual(expect.any(String));

  const skipped = [{ path: mock.path, reason: 'newer revision' }];
  mock.apply.mockResolvedValueOnce({ changed: 0, skipped, warnings: [], undo: mock.emptyUndo });
  const next = await preview(access);
  expect(await desktopAction('live_apply', next, access)).toMatchObject({ changed: 0, skipped, undoToken: null });
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ undoToken: first.undoToken, planToken: undefined });
  await expect(desktopAction('live_apply', next, access)).rejects.toThrow('Expired plan');
  expect(await desktopAction('live_undo', { token: first.undoToken }, access)).toMatchObject({ restored: 1 });
  expect(mock.undo).toHaveBeenCalledOnce();
  expect(mock.emptyUndo).not.toHaveBeenCalled();
});

it('reports null undo for an entirely skipped first apply and leaves no live undo', async () => {
  const access = 'skip-first';
  const skipped = [{ path: mock.path, reason: 'source conflict' }];
  mock.apply.mockResolvedValueOnce({ changed: 0, skipped, warnings: [], undo: mock.emptyUndo });
  expect(await desktopAction('live_apply', await preview(access), access)).toMatchObject({ changed: 0, skipped, undoToken: null });
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ undoToken: undefined });
  expect(mock.emptyUndo).not.toHaveBeenCalled();
});

it('still returns an undo for confirmed writes when another row was skipped', async () => {
  const access = 'partial';
  const skipped = [{ path: mock.second, reason: 'newer revision' }];
  mock.apply.mockResolvedValueOnce({ changed: 1, skipped, warnings: [], undo: mock.undo });
  const result = await desktopAction('live_apply', await preview(access, [mock.path, mock.second]), access) as { undoToken: string };
  expect(result).toMatchObject({ changed: 1, skipped, undoToken: expect.any(String) });
  expect(await desktopAction('live_state', {}, access)).toMatchObject({ undoToken: result.undoToken });
  expect(await desktopAction('live_undo', { token: result.undoToken }, access)).toMatchObject({ restored: 1 });
});
