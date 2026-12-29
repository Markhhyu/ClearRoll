// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { beforeEach, expect, it, vi } from 'vitest';
import { t } from '../i18n';
import { SyncPreviewButton } from './SyncPreview';

const fake = vi.hoisted(() => ({ preview: vi.fn(), deselect: vi.fn(), subscribe: vi.fn() }));
vi.mock('../state/syncPreview', () => ({ previewLibrarySync: fake.preview, deselectSyncTargets: fake.deselect }));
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
    const checkbox = dialog.querySelector('input')!;
    expect(checkbox.getAttribute('aria-label')).toContain('b/001.raw');
    await act(async () => { checkbox.click(); });
    expect(fake.deselect).not.toHaveBeenCalled();
    await act(async () => { fake.subscribe.mock.calls[0]![0]({ open: true, selection: [] }); });
    expect(dialog.querySelector('details')).toBeNull();
    expect(fake.preview.mock.calls[0]![0].aborted).toBe(true);
    await act(async () => { dialog.querySelector('button')!.click(); });
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(unsubscribe).toHaveBeenCalled();
    expect(fake.deselect).not.toHaveBeenCalled();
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
  const color = { path: 'adjustments.colorBalance', active: false, details: [
    { kind: 'wheel', zone: 'shadows', axis: 'hue', before: '210', after: '0' },
    { kind: 'balance', before: '-12', after: '0' },
  ] };
  const vignette = { path: 'adjustments.vignette', active: true, details: [
    { kind: 'vignette', axis: 'amount', before: '-30', after: '0' },
    { kind: 'vignette', axis: 'midpoint', before: '65', after: '50' },
  ] };
  const rows = [
    ...Array.from({ length: 24 }, (_, i) => ({ path: String(i), status: 'unchanged', changes: [] })),
    { path: 'new.raw', status: 'fresh', changes: [exposure, color] },
    { path: 'old.raw', status: 'saved', variant: 'Print', changes: [exposure, { ...exposure, active: true }, hsl] },
    { path: 'tone.raw', status: 'saved', variant: 'Soft', changes: [color, { ...color, active: true }, vignette] },
    { path: 'edges.raw', status: 'saved', changes: [{ ...vignette, active: false }] },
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
    await filter('syncPreview.field.colorBalance');
    expect(select.selectedOptions[0]?.textContent).toContain('(1)');
    expect(dialog.querySelectorAll('summary')).toHaveLength(1);
    expect(dialog.querySelector('summary')?.textContent).toContain('tone.raw');
    const details = dialog.querySelector('dl')!.textContent;
    expect(details).toContain([t('syncPreview.active'), t('syncPreview.field.colorBalance'),
      t('exposureShadows'), t('gradeTab.hue')].join(' · '));
    expect(details).toContain('210 → 0');
    expect(details).toContain(t('colorBalance.balance'));
    expect(details).toContain('-12 → 0');
    expect(details).toContain(t('syncPreview.field.midpoint'));
    expect(details).toContain('65 → 50');
    await filter('syncPreview.field.vignette');
    expect(select.selectedOptions[0]?.textContent).toContain('(2)');
    expect(dialog.querySelectorAll('summary')).toHaveLength(2);
    expect(dialog.textContent).toContain('edges.raw');
    expect(dialog.textContent).toContain('-30 → 0');
    await filter('unavailable');
    expect(dialog.querySelector('.sync-preview-row')?.textContent).toContain(t('syncPreview.stale'));
    await act(async () => { dialog.querySelector('input')!.click(); });
    expect(dialog.querySelector('.sync-preview-tools button')?.textContent).toBe(t('syncPreview.refreshReset'));
    expect(fake.preview).toHaveBeenCalledTimes(1);
    await act(async () => { dialog.querySelector<HTMLButtonElement>('.sync-preview-tools button')!.click(); });
    expect(fake.preview).toHaveBeenCalledTimes(2);
    expect(fake.preview.mock.calls[0]![0].aborted).toBe(true);
    expect(dialog.querySelector('select')!.value).toBe('all');
    expect(dialog.querySelector('input')!.checked).toBe(false);
    expect(dialog.querySelector<HTMLButtonElement>('.sync-preview-actions button')!.disabled).toBe(true);
    expect(fake.deselect).not.toHaveBeenCalled();
    expect(dialog.querySelector('.sync-preview-row')?.textContent).toContain(t('syncPreview.unchanged'));
  } finally {
    await act(async () => { root.unmount(); });
    host.remove();
    vi.unstubAllGlobals();
  }
});

it('keeps marks across pages and filters, applies only on confirmation, and discards them on close', async () => {
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const host = document.body.appendChild(document.createElement('div'));
  const root = createRoot(host);
  const report = { source: 'first.raw', rows: [
    ...Array.from({ length: 24 }, (_, i) => ({ path: 'set' + i + '/01.raw', status: 'unchanged', changes: [] })),
    { path: 'last/01.raw', status: 'stale', changes: [] },
  ] };
  fake.preview.mockResolvedValue(report);
  fake.deselect.mockReturnValue(true);
  try {
    await act(async () => { root.render(<SyncPreviewButton />); });
    const click = async (element: HTMLElement) => act(async () => { element.click(); });
    const trigger = host.querySelector('button')!;
    await click(trigger);
    await click(document.querySelector<HTMLInputElement>('.sync-preview-list input')!);
    await click(document.querySelector<HTMLButtonElement>('.sync-preview-header button')!);
    expect(fake.deselect).not.toHaveBeenCalled();
    await click(trigger);
    const dialog = document.querySelector('[role="dialog"]')!;
    const first = dialog.querySelector('input')!;
    const apply = dialog.querySelector<HTMLButtonElement>('.sync-preview-actions button')!;
    expect(first.checked).toBe(false);
    expect(apply.disabled).toBe(true);
    await click(first);
    await click(dialog.querySelector<HTMLButtonElement>('.sync-preview-list button')!);
    await click(dialog.querySelectorAll('input')[24]!);
    const select = dialog.querySelector('select')!;
    await act(async () => {
      select.value = 'excluded';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(dialog.querySelectorAll('input')).toHaveLength(2);
    expect(dialog.querySelector('.sync-preview-actions span')?.textContent).toBe(t('syncPreview.selection', { count: 2, left: 23 }));
    await click(dialog.querySelector('input')!);
    expect(fake.deselect).not.toHaveBeenCalled();
    await click(apply);
    expect(fake.deselect).toHaveBeenCalledExactlyOnceWith(report, new Set(['last/01.raw']));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  } finally {
    await act(async () => { root.unmount(); });
    host.remove();
    vi.unstubAllGlobals();
  }
});
