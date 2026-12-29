// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { beforeEach, expect, it, vi } from 'vitest';
import { t } from '../i18n';
import { SyncPreviewButton } from './SyncPreview';

const fake = vi.hoisted(() => ({ preview: vi.fn(), subscribe: vi.fn() }));
vi.mock('../state/syncPreview', () => ({ previewLibrarySync: fake.preview }));
vi.mock('../state/library', () => ({
  libraryStore: { getState: () => ({ open: true }), subscribe: fake.subscribe },
}));
vi.mock('../platform', () => ({ baseName: (path: string) => path.split('/').at(-1) }));

beforeEach(() => {
  vi.resetAllMocks();
  fake.subscribe.mockReturnValue(vi.fn());
});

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
    expect(dialog.querySelectorAll('button')).toHaveLength(2);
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

it('filters saved differences by photo without reading again and refreshes the original selection', async () => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const host = document.body.appendChild(document.createElement('div'));
  const root = createRoot(host);
  const exposure = { path: 'adjustments.exposure', active: false, before: '1', after: '0' };
  const hsl = { path: 'adjustments.hsl', active: false, details: [
    { kind: 'hsl', band: 'orange', axis: 'hue', before: '0', after: '-8' },
  ] };
  const rows = [
    ...Array.from({ length: 24 }, (_, i) => ({ path: String(i), status: 'unchanged', changes: [] })),
    { path: 'new.raw', status: 'fresh', changes: [exposure] },
    { path: 'old.raw', status: 'saved', variant: 'Print', changes: [exposure, { ...exposure, active: true }, hsl] },
    { path: 'stale.raw', status: 'stale', changes: [] },
  ];
  fake.preview.mockResolvedValueOnce({ source: 'first.raw', rows })
    .mockResolvedValueOnce({ source: 'first.raw', rows: [{ path: 'stale.raw', status: 'unchanged', changes: [] }] });
  try {
    await act(async () => { root.render(<SyncPreviewButton />); });
    await act(async () => { host.querySelector('button')!.click(); });
    const dialog = document.querySelector('[role="dialog"]')!;
    const select = dialog.querySelector('select')!;
    const filter = async (value: string) => act(async () => {
      select.value = value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(dialog.querySelectorAll('.sync-preview-row')).toHaveLength(24);
    expect(select.querySelector('[value="clipExposure"]')?.textContent).toContain('(1)');
    await filter('clipExposure');
    expect(dialog.querySelectorAll('summary')).toHaveLength(1);
    expect(dialog.textContent).toContain('old.raw');
    expect(dialog.textContent).not.toContain('new.raw');
    await filter('syncPreview.field.hsl');
    expect(dialog.querySelector('dl')?.textContent).toContain(t('hslMixer.band.orange'));
    expect(dialog.querySelector('dl')?.textContent).toContain('0 → -8');
    await filter('unavailable');
    expect(dialog.querySelector('.sync-preview-row')?.textContent).toContain(t('syncPreview.stale'));
    expect(fake.preview).toHaveBeenCalledTimes(1);
    await act(async () => { dialog.querySelector<HTMLButtonElement>('.sync-preview-tools button')!.click(); });
    expect(fake.preview).toHaveBeenCalledTimes(2);
    expect(fake.preview.mock.calls[0]![0].aborted).toBe(true);
    expect(dialog.querySelector('select')!.value).toBe('all');
    expect(dialog.querySelector('.sync-preview-row')?.textContent).toContain(t('syncPreview.unchanged'));
  } finally {
    await act(async () => { root.unmount(); });
    host.remove();
    vi.unstubAllGlobals();
  }
});
