import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import type * as PortraitBatchModule from '../state/portraitBatch';
import { desktopAction } from './desktopControl';

const f = vi.hoisted(() => ({
  paths: Array.from({ length: 7 }, (_, i) => `/synthetic/${i + 1}.jpg`),
  drawn: [] as string[],
  scan: vi.fn(), sheet: vi.fn(), swap: vi.fn(),
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));
vi.mock('../platform', () => ({
  platform: () => ({ workspaceBegin: async () => 7, workspaceEnd: vi.fn(), portraitSwap: f.swap }),
}));
vi.mock('../state/session', () => ({
  sessionStore: { getState: () => ({}), setState: vi.fn() }, hasPendingEdits: () => false,
}));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => ({ ready: true }) },
  visibleEntries: () => f.paths.map(path => ({ path })), indexPortraitEdits: vi.fn(),
}));
vi.mock('../state/portraitBatch', async importOriginal => ({
  ...await importOriginal<typeof PortraitBatchModule>(), scanPortraits: f.scan,
}));
vi.mock('../state/portraitLight', () => ({ previewPortrait: vi.fn() }));
vi.mock('../ports/host', () => ({ hostPort: () => ({}) }));
vi.mock('./sampleControl', () => ({ sampleControl: vi.fn() }));
vi.mock('./liveImages', () => ({ sheet: f.sheet }));

const access = 'test-portrait-scope';
const shown = f.paths.slice(0, 6);
const seventh = f.paths[6]!;
const sent = () => f.swap.mock.calls.map(([path]) => path);
const apply = (token: string, paths?: string[]) =>
  desktopAction('live_apply', { token, paths }, access) as Promise<{ changed: number; undoToken: string }>;
async function grade(requested = f.paths, success = requested) {
  f.scan.mockResolvedValueOnce({
    rows: success.map(path => ({
      path, revision: 'v1', previous: null, next: newSidecar(), report: {},
      before: 'before-' + path, after: 'after-' + path,
    })),
    skipped: requested.filter(path => !success.includes(path)).map(path => ({ path, reason: 'no face' })),
  });
  return await desktopAction('live_grade', { paths: requested, autoPortrait: {} }, access) as {
    token: string; previews: { path: string }[];
  };
}

beforeEach(() => {
  f.drawn.length = 0;
  f.sheet.mockReset().mockReturnValue({ columns: 2, contactSheet: 'synthetic' });
  f.swap.mockReset().mockResolvedValue('v2');
  vi.stubGlobal('Image', class { src = ''; naturalWidth = 1; naturalHeight = 1; async decode() {} });
  vi.stubGlobal('document', { createElement: () => ({
    getContext: () => ({ drawImage: (image: { src: string }) => f.drawn.push(image.src) }),
  }) });
});
afterEach(() => vi.unstubAllGlobals());

it.each([
  ['omitted', undefined], ['all', f.paths], ['only the last', [seventh]],
  ['one shown and one unseen', [shown[0]!, seventh]],
] as const)('rejects %s paths with an incomplete portrait sheet before any write', async (_label, paths) => {
  const { token, previews } = await grade();
  expect(previews.map(row => row.path)).toEqual(f.paths);
  expect(f.drawn).toEqual(shown.flatMap(p => ['before-' + p, 'after-' + p]));
  await expect(apply(token, paths && [...paths])).rejects.toThrow(/contact sheet/i);
  await expect(apply(token, shown)).rejects.toThrow('Expired plan');
  expect(f.swap).not.toHaveBeenCalled();
});

it('writes and undoes exactly the six approved rows, then accepts a new preview of the seventh', async () => {
  const { undoToken, changed } = await apply((await grade()).token, shown);
  expect(changed).toBe(6);
  expect(sent()).toEqual(shown);
  f.swap.mockClear();
  await expect(desktopAction('live_undo', { token: undoToken }, access)).resolves.toMatchObject({ restored: 6 });
  expect(f.swap.mock.calls).toEqual(shown.map(p => [p, 'v2', null, access]));
  f.swap.mockClear();
  const next = await grade([seventh]);
  expect(f.drawn.slice(-2)).toEqual(['before-' + seventh, 'after-' + seventh]);
  await expect(apply(next.token)).resolves.toMatchObject({ changed: 1 });
  expect(sent()).toEqual([seventh]);
});

it('counts successful pairs, not requested paths, when one of seven is skipped', async () => {
  const six = f.paths.slice(1);
  const { token } = await grade(f.paths, six);
  await expect(apply(token)).resolves.toMatchObject({ changed: 6 });
  expect(sent()).toEqual(six);
});

it('expires the previous token when the portrait canvas returns no PNG', async () => {
  const { token } = await grade();
  f.sheet.mockReturnValueOnce({ columns: 2, contactSheet: '' });
  await expect(grade()).rejects.toThrow(/contact sheet/i);
  await expect(apply(token, shown)).rejects.toThrow('Expired plan');
  expect(f.swap).not.toHaveBeenCalled();
});
