import { expect, it, vi } from 'vitest';
import { applyPagePatch, PAGES_INITIAL, type PagePatch } from './pages';

function fixture(pairComplete: boolean) {
  let state = { ...PAGES_INITIAL };
  const get = () => state;
  const set = vi.fn((patch: PagePatch & { status?: string }) => { state = { ...state, ...patch }; });
  const foregroundWork = vi.fn();
  const resumePreviewsWhenIdle = vi.fn();
  return { get, set, foregroundWork, resumePreviewsWhenIdle, pairComplete: () => pairComplete };
}

it('refuses an export page for an incomplete pair before changing other flags or preview work', () => {
  const deps = fixture(false);
  applyPagePatch({ exportOpen: true, settingsOpen: true }, deps);
  expect(deps.get()).toMatchObject({ exportOpen: false, settingsOpen: false });
  expect(deps.set).toHaveBeenCalledWith({ status: expect.any(String) });
  expect(deps.foregroundWork).not.toHaveBeenCalled();
  expect(deps.resumePreviewsWhenIdle).not.toHaveBeenCalled();
});

it('keeps previews paused until both the export page and the batch are closed', () => {
  const deps = fixture(true);
  applyPagePatch({ exportOpen: true }, deps);
  applyPagePatch({ exportOpen: false, batchExporting: true }, deps);
  expect(deps.foregroundWork).toHaveBeenCalledTimes(2);
  expect(deps.resumePreviewsWhenIdle).not.toHaveBeenCalled();
  applyPagePatch({ batchExporting: false, clipboardGroups: ['whiteBalance'] }, deps);
  expect(deps.set).toHaveBeenLastCalledWith({ batchExporting: false, clipboardGroups: ['whiteBalance'] });
  expect(deps.resumePreviewsWhenIdle).toHaveBeenCalledTimes(1);
});
