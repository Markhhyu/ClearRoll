// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { PresetSection } from './PresetSection';
import { bootPresets, presetsStore } from '../state/presets';

const selectFilmLook = vi.hoisted(() => vi.fn());
const writes = vi.hoisted(() => vi.fn());
vi.mock('../platform', () => ({ platform: () => ({ storeRead: async () => null, storeWrite: writes }) }));
vi.mock('../ports/packs', () => ({ packPort: () => ({ presets: async () => [{
  pack: { id: 'org.example.warm', version: '1.0.0' },
  payload: { kind: 'edit', params: {}, name: 'Installed look' },
}] }) }));
vi.mock('../state/session', () => ({
  useSession: (select: (state: { selection: string; batchExporting: boolean }) => unknown) =>
    select({ selection: 'photo.tif', batchExporting: false }),
  sessionStore: { getState: () => ({ selection: 'photo.tif', sidecar: newSidecar() }) },
  selectFilmLook, setParams: vi.fn(), setAdjustments: vi.fn(), setPresetPackRef: vi.fn(),
}));

it('manages a saved personal edit without exposing rename or delete for an installed pack', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  const container = document.createElement('div');
  document.body.append(container);
  const root = createRoot(container);
  const query = <T extends HTMLElement>(selector: string) => container.querySelector<T>(selector)!;
  const type = (input: HTMLInputElement, value: string) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  };
  try {
    await bootPresets();
    await act(async () => root.render(<PresetSection />));
    const installed = query<HTMLButtonElement>('button[title="org.example.warm 1.0.0"]').closest('li')!;
    expect(installed.querySelector('[aria-label="Rename"], [aria-label="Delete"]')).toBeNull();

    await act(async () => type(query('[data-testid="preset-name"]'), 'Morning edit'));
    await act(async () => query('[data-testid="preset-save"]').click());
    expect(presetsStore.getState().presets.some((item) => item.name === 'Morning edit')).toBe(true);
    await act(async () => query('[aria-label="Rename"]').click());
    await act(async () => type(query('[data-testid="preset-rename"]'), 'Renamed edit'));
    await act(async () => query('[data-testid="preset-rename"]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
    expect(presetsStore.getState().presets.some((item) => item.name === 'Renamed edit')).toBe(true);
    await act(async () => query('[aria-label="Delete"]').click());
    expect(presetsStore.getState().presets.map((item) => item.name)).toEqual(['Installed look']);
    expect(writes).toHaveBeenLastCalledWith('Presets', 'presets.json', expect.objectContaining({ presets: [] }));

    const builtinButtons = container.querySelectorAll<HTMLButtonElement>('[data-testid="builtin-preset-list"] [data-testid="builtin-preset-apply"]');
    expect(builtinButtons.length).toBeGreaterThanOrEqual(6);
    const firstBuiltinRow = builtinButtons[0]!.closest('li')!;
    expect(firstBuiltinRow.querySelector('[aria-label="Rename"], [aria-label="Delete"]')).toBeNull();
    await act(async () => builtinButtons[0]!.click());
    expect(selectFilmLook).toHaveBeenCalledWith(expect.objectContaining({ id: 'builtin:portra-minilab-soft' }));
  } finally {
    await act(async () => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  }
});
