import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { decodeSidecar } from '@shared/sidecar';
import type { Adjustments } from '@shared/adjustments';
import { desktopAction } from './desktopControl';

const mock = vi.hoisted(() => ({
  path: '/synthetic/one.png',
  editor: { selection: '/synthetic/one.png', engineSession: 1, sidecar: {} as ReturnType<typeof decodeSidecar> },
  library: { ready: true, open: false, catalog: { entries: [] } },
  preview: vi.fn(), sheet: vi.fn(), scan: vi.fn(), set: vi.fn(), flush: vi.fn(), undo: vi.fn(),
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn().mockResolvedValue(undefined) }));
vi.mock('../state/session', () => ({
  sessionStore: { getState: () => mock.editor },
  canEditPhotoVariants: () => true, hasPendingEdits: () => false,
  previewLiveGrade: mock.preview, setAdjustments: mock.set, flushSave: mock.flush, undoBoundary: mock.undo,
}));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => mock.library },
  visibleEntries: () => [{ path: mock.path, flag: 'none', rating: 0, edited: false, label: 'none' }],
}));
vi.mock('../ports/host', () => ({ hostPort: () => ({}) }));
vi.mock('../state/portraitLight', () => ({ previewPortrait: vi.fn() }));
vi.mock('../state/portraitBatch', () => ({ scanPortraits: mock.scan, applyPortraits: vi.fn() }));
vi.mock('./sampleControl', () => ({ sampleControl: vi.fn() }));
vi.mock('./liveImages', () => ({ source: (value: unknown) => value, sheet: mock.sheet }));

function picture(value: number) {
  return { width: 1, height: 1, colorSpace: 'srgb', data: new Uint8Array([value, value, value, 255]) };
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.editor.sidecar = decodeSidecar({});
  mock.preview.mockImplementation(async (a: Adjustments) => picture(a.exposure ? 180 : 100));
  mock.sheet.mockReset().mockReturnValue({ columns: 2, contactSheet: 'synthetic' });
  mock.scan.mockResolvedValue({ rows: [{ path: mock.path, before: 'before', after: 'after', report: {} }], skipped: [] });
});
afterEach(() => vi.unstubAllGlobals());

it('does not retain a single-photo confirmation token when its final contact sheet fails', async () => {
  const successful = await desktopAction('live_grade', { exposure: 25 }, 'test-access') as { token: string };
  expect(successful).toMatchObject({ token: expect.any(String), contactSheet: 'synthetic' });
  mock.sheet.mockImplementationOnce(() => { throw new Error('sheet failed'); });
  await expect(desktopAction('live_grade', { exposure: 50 }, 'test-access')).rejects.toThrow('sheet failed');
  expect(await desktopAction('live_state', {}, 'test-access')).toMatchObject({ planToken: undefined });
  await expect(desktopAction('live_apply', { token: successful.token }, 'test-access')).rejects.toThrow('Expired plan');
  expect(mock.set).not.toHaveBeenCalled();
  expect(mock.flush).not.toHaveBeenCalled();
  expect(mock.undo).not.toHaveBeenCalled();
});

it('does not retain a portrait batch confirmation token when an image cannot decode', async () => {
  vi.stubGlobal('Image', class {
    src = '';
    async decode() { throw new Error('image decode failed'); }
  });
  await expect(desktopAction('live_grade', { paths: [mock.path], autoPortrait: {} }, 'test-access'))
    .rejects.toThrow('image decode failed');
  expect(await desktopAction('live_state', {}, 'test-access')).toMatchObject({ planToken: undefined });
  expect(mock.set).not.toHaveBeenCalled();
  expect(mock.flush).not.toHaveBeenCalled();
});

it('arms a portrait batch only after its contact sheet is successfully produced', async () => {
  vi.stubGlobal('Image', class {
    src = '';
    naturalWidth = 1;
    naturalHeight = 1;
    async decode() { /* synthetic image */ }
  });
  vi.stubGlobal('document', { createElement: () => ({
    width: 0, height: 0, getContext: () => ({ drawImage: vi.fn() }),
  }) });
  mock.sheet.mockImplementationOnce(() => { throw new Error('batch sheet failed'); });
  await expect(desktopAction('live_grade', { paths: [mock.path], autoPortrait: {} }, 'test-access'))
    .rejects.toThrow('batch sheet failed');
  expect(await desktopAction('live_state', {}, 'test-access')).toMatchObject({ planToken: undefined });
  const result = await desktopAction('live_grade', { paths: [mock.path], autoPortrait: {} }, 'test-access');
  expect(result).toMatchObject({ token: expect.any(String), contactSheet: 'synthetic' });
  expect(mock.set).not.toHaveBeenCalled();
  expect(mock.flush).not.toHaveBeenCalled();
});
