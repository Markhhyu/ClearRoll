import { beforeEach, expect, it, vi } from 'vitest';
import { decodeSidecar } from '@shared/sidecar';
import type { Adjustments } from '@shared/adjustments';
import { desktopAction } from './desktopControl';

const mock = vi.hoisted(() => ({
  editor: { selection: '/synthetic/current.png', engineSession: 1, sidecar: {} as ReturnType<typeof decodeSidecar> },
  preview: vi.fn(), set: vi.fn(), flush: vi.fn(), undo: vi.fn(), thumbnail: vi.fn(),
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn().mockResolvedValue(undefined) }));
vi.mock('../state/session', () => ({
  sessionStore: { getState: () => mock.editor },
  canEditPhotoVariants: () => true,
  previewLiveGrade: mock.preview, setAdjustments: mock.set, flushSave: mock.flush, undoBoundary: mock.undo,
}));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => ({ ready: true, open: false }) },
}));
vi.mock('../ports/host', () => ({ hostPort: () => ({ thumbnail: mock.thumbnail }) }));
vi.mock('../state/portraitLight', () => ({ previewPortrait: vi.fn() }));
vi.mock('../state/portraitBatch', () => ({ scanPortraits: vi.fn(), applyPortraits: vi.fn() }));
vi.mock('./sampleControl', () => ({ sampleControl: vi.fn() }));
vi.mock('./liveImages', () => ({ source: (v: unknown) => v, sheet: () => ({}) }));

function image(value: number) {
  return { width: 1, height: 1, colorSpace: 'srgb', data: new Uint8Array([value, value, value, 255]) };
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.editor.sidecar = decodeSidecar({ adjustments: { enabled: false, exposure: 1.4, temperature: 25 } });
  // Simulate the renderer honoring disabled adjustments; activating them
  // would visibly change the preview, even with unchanged slider values.
  mock.preview.mockImplementation(async (a: Adjustments) => image(a.enabled ? 180 : 100));
  mock.thumbnail.mockResolvedValue(image(180));
});

it('does not issue an apply token for a zero-strength comparison of a disabled grade', async () => {
  const result = await desktopAction('live_grade', { references: ['/synthetic/reference.png'], strength: 0 }, 'test-access');
  expect(result).toMatchObject({ token: null, current: mock.editor.selection, improved: false });
  expect(mock.preview.mock.calls.every(([a]) => a.enabled === false)).toBe(true);
  await expect(desktopAction('live_apply', { token: 'not-issued' }, 'test-access')).rejects.toThrow('Expired plan');
  expect(mock.set).not.toHaveBeenCalled();
  expect(mock.flush).not.toHaveBeenCalled();
  expect(mock.undo).not.toHaveBeenCalled();
});

it('still offers an explicitly requested nonzero slider nudge at zero reference strength', async () => {
  const result = await desktopAction('live_grade', { references: ['/synthetic/reference.png'], strength: 0, exposure: 20 }, 'test-access');
  expect(result).toMatchObject({ token: expect.any(String), proposed: { exposure: 1.6 } });
  expect(mock.preview.mock.calls.at(-1)?.[0]).toMatchObject({ enabled: true, exposure: 1.6, temperature: 25 });
  expect(mock.set).not.toHaveBeenCalled();
  expect(mock.flush).not.toHaveBeenCalled();
});
