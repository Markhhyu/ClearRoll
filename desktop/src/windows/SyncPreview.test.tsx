// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import { SyncPreviewButton } from './SyncPreview';

const fake = vi.hoisted(() => ({ preview: vi.fn(), subscribe: vi.fn() }));
vi.mock('../state/syncPreview', () => ({ previewLibrarySync: fake.preview }));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => ({ open: true }), subscribe: fake.subscribe },
}));
vi.mock('../platform', () => ({ baseName: (path: string) => path.split('/').at(-1) }));

it('reads on demand, disambiguates names, discards stale results and stops on close', async () => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const host = document.body.appendChild(document.createElement('div'));
  const root = createRoot(host);
  const unsubscribe = vi.fn();
  fake.subscribe.mockReturnValue(unsubscribe);
  fake.preview.mockResolvedValue({
    source: 'a/001.raw', rows: [{
      path: 'b/001.raw', variant: 'Print', status: 'saved',
      changes: [{ path: 'adjustments.exposure', active: true, before: '1', after: '-1' }],
    }],
  });
  try {
    await act(async () => { root.render(<SyncPreviewButton wide />); });
    expect(fake.preview).not.toHaveBeenCalled();
    await act(async () => { host.querySelector('button')!.click(); });
    const dialog = document.querySelector('[role="dialog"]')!;
    expect(dialog.textContent).toContain('a/001.raw');
    expect(dialog.querySelector('summary')?.textContent).toContain('b/001.raw · Print');
    expect(dialog.querySelector('dd')?.textContent).toBe('1 → -1');
    expect(dialog.querySelectorAll('button')).toHaveLength(1);
    await act(async () => { fake.subscribe.mock.calls[0]![0]({ open: true, selection: [] }); });
    expect(dialog.querySelector('details')).toBeNull();
    expect(fake.preview.mock.calls[0]![0].aborted).toBe(true);
    await act(async () => { dialog.querySelector('button')!.click(); });
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(unsubscribe).toHaveBeenCalled();
  } finally {
    await act(async () => { root.unmount(); });
    host.remove();
    vi.unstubAllGlobals();
  }
});
