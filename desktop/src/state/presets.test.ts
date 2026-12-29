// presets-state.test.ts — save/apply/delete presets without a host.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT, type Adjustments } from '@shared/adjustments';
import { cleanFilmRecipe } from '@shared/filmLook';
import type { BuiltinPreset } from '@shared/presets';
import { newSidecar } from '@shared/sidecar';
import { FILM_PARAMS_DEFAULT } from '@shared/params';

const writes: { area: string; name: string; value: unknown }[] = [];

const original = {
  params: { ...FILM_PARAMS_DEFAULT, filmStock: 'kodak_portra_800' },
  adjustments: { ...ADJUSTMENTS_DEFAULT, contrast: 12 },
};

const look = { id: 'org.example.look', version: '2.0.0', strength: 37 };
const other = { ...look, version: '3.0.0', strength: 85 };
let sidecar: { params: typeof original.params; processVersion?: number; adjustments: Adjustments } = original;

const setParams = vi.fn();
const setAdjustments = vi.fn();
const sessionFake = vi.hoisted(() => ({ setPresetPackRef: vi.fn() }));
const packFake = vi.hoisted(() => ({ presets: vi.fn() }));
vi.mock('../ports/packs', () => ({ packPort: () => packFake }));

vi.mock('../platform', () => ({
  platform: () => ({
    storeRead: async (area: string, name: string) => writes.find((w) => w.area === area && w.name === name)?.value ?? null,
    storeWrite: async (area: string, name: string, value: unknown) => {
      writes.push({ area, name, value });
    },
  }),
}));

vi.mock('./session', () => ({
  sessionStore: { getState: () => ({ sidecar }) },
  setPresetPackRef: sessionFake.setPresetPackRef,
  selectFilmLook: (preset: BuiltinPreset) => {
    const next = cleanFilmRecipe({ ...newSidecar(), ...sidecar }, preset);
    setParams(next.params);
    setAdjustments(next.adjustments);
    return true;
  },
  setParams: (fn: (p: typeof sidecar.params) => typeof sidecar.params) => {
    const next = fn(sidecar.params);
    setParams(next);
    return true;
  },
  setAdjustments: (fn: (a: typeof sidecar.adjustments) => typeof sidecar.adjustments) => {
    const next = fn(sidecar.adjustments);
    setAdjustments(next);
  },
}));

import { applyBuiltinPreset, applyPreset, bootPresets, deletePreset, presetsStore, saveCurrentPreset } from './presets';

describe('presets state', () => {
  beforeEach(() => {
    sidecar = original;
    writes.length = 0;
    setParams.mockClear();
    setAdjustments.mockClear();
    sessionFake.setPresetPackRef.mockClear();
    packFake.presets.mockResolvedValue([]);
    presetsStore.setState({ presets: [], ready: false, error: null });
  });

  it('boots from the store and tolerates a missing entry', async () => {
    await bootPresets();
    expect(presetsStore.getState().ready).toBe(true);
    expect(presetsStore.getState().presets).toEqual([]);
  });

  it('saves the open photograph and persists the file', async () => {
    await bootPresets();
    const id = await saveCurrentPreset('Warm eight hundred');
    expect(id).toMatch(/^preset-/);
    expect(presetsStore.getState().presets[0]?.name).toBe('Warm eight hundred');
    const written = writes.filter((w) => w.area === 'Presets' && w.name === 'presets.json');
    expect(written.length).toBeGreaterThan(0);
    const value = written[written.length - 1]!.value as { presets: { id: string }[] };
    expect(value.presets[0]?.id).toBe(id);
  });

  it('applies a preset through the session setters', async () => {
    await bootPresets();
    const id = (await saveCurrentPreset('Look'))!;
    expect(applyPreset(id)).toBe(true);
    expect(setParams).toHaveBeenCalledWith(expect.objectContaining({ filmStock: 'kodak_portra_800' }));
    expect(setAdjustments).toHaveBeenCalledWith(expect.objectContaining({ contrast: 12 }));
    expect(applyPreset('missing')).toBe(false);
  });

  it('saves a PV1 preset without a dormant LUT and leaves the PV2 target look alone after reload', async () => {
    sidecar = { ...original, adjustments: { ...original.adjustments, lookLut: look } };
    const id = (await saveCurrentPreset('Legacy'))!;
    const saved = (writes[0]!.value as { presets: typeof sidecar[] }).presets[0]!;
    expect(saved.adjustments).not.toHaveProperty('lookLut');
    expect(saved.processVersion).toBe(1);
    expect(sidecar.adjustments.lookLut).toEqual(look);
    await bootPresets();
    sidecar = { ...original, processVersion: 2, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut: other } };
    expect(applyPreset(id)).toBe(true);
    expect(setAdjustments).toHaveBeenCalledWith(expect.objectContaining({ contrast: 12, lookLut: other }));
  });

  it('keeps a PV1 target look dormant when applying saved and built-in presets', async () => {
    sidecar = { ...original, processVersion: 2, adjustments: { ...original.adjustments, lookLut: look } };
    const id = (await saveCurrentPreset('Linear'))!;
    await bootPresets();
    sidecar = { ...original, processVersion: 1, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut: other } };
    expect(applyPreset(id)).toBe(true);
    expect(setAdjustments).toHaveBeenLastCalledWith(expect.objectContaining({ contrast: 12, lookLut: other }));
    expect(applyBuiltinPreset('builtin:portra-minilab-soft')).toBe(true);
    expect(setAdjustments).toHaveBeenLastCalledWith(expect.objectContaining({ contrast: 0, lookLut: other }));
  });

  it('restores an exact PV2 look at zero strength and allows an explicit PV2 clear', async () => {
    const off = { ...look, strength: 0 };
    sidecar = { ...original, processVersion: 2, adjustments: { ...original.adjustments, lookLut: off } };
    const id = (await saveCurrentPreset('Off'))!;
    await bootPresets();
    sidecar = { ...original, processVersion: 2 };
    expect(applyPreset(id)).toBe(true);
    expect(setAdjustments.mock.lastCall?.[0].lookLut).toEqual(off);
    const clear = (await saveCurrentPreset('Clear'))!;
    sidecar = { ...original, processVersion: 2, adjustments: { ...original.adjustments, lookLut: other } };
    expect(applyPreset(clear)).toBe(true);
    expect(setAdjustments.mock.lastCall?.[0].lookLut).toBeUndefined();
  });

  it('applies legacy pack looks only to PV2 and ignores incompatible source versions', async () => {
    const entry = {
      pack: { id: 'org.example.presets', version: '1.0.0' },
      payload: { kind: 'edit', params: {}, adjustments: { lookLut: look, contrast: 7 } },
    };
    packFake.presets.mockResolvedValue([entry, { ...entry, payload: { ...entry.payload, processVersion: 99 } }]);
    await bootPresets();
    const [legacy, future] = presetsStore.getState().presets;
    expect(applyPreset(legacy!.id)).toBe(true);
    expect(setAdjustments.mock.lastCall?.[0].lookLut).toBeUndefined();
    sidecar = { ...original, processVersion: 2, adjustments: { ...original.adjustments, lookLut: other } };
    expect(applyPreset(legacy!.id)).toBe(true);
    expect(setAdjustments.mock.lastCall?.[0].lookLut).toEqual(look);
    expect(applyPreset(future!.id)).toBe(true);
    expect(setAdjustments).toHaveBeenLastCalledWith(expect.objectContaining({ contrast: 7, lookLut: other }));
  });

  it('lists a pack preset and records its ref when applied', async () => {
    packFake.presets.mockResolvedValue([{
      pack: { id: 'org.example.looks', version: '1.0.0', name: 'Looks' },
      payload: { schemaVersion: 1, kind: 'edit', name: 'Warm negative', params: { filmStock: 'kodak_portra_400' }, adjustments: {} },
    }]);
    await bootPresets();
    const preset = presetsStore.getState().presets[0]!;
    expect(preset.pack).toEqual({ id: 'org.example.looks', version: '1.0.0' });
    expect(preset.name).toBe('Warm negative');
    expect(preset.params.filmStock).toBe('kodak_portra_400');
    expect(applyPreset(preset.id)).toBe(true);
    expect(sessionFake.setPresetPackRef).toHaveBeenCalledWith({ id: 'org.example.looks', version: '1.0.0' });
    await deletePreset(preset.id);
    expect(presetsStore.getState().presets.some((p) => p.id === preset.id)).toBe(true);
  });

  it('deletes a preset and persists the removal', async () => {
    await bootPresets();
    const id = (await saveCurrentPreset('Temp'))!;
    await deletePreset(id);
    expect(presetsStore.getState().presets).toEqual([]);
    const value = writes[writes.length - 1]!.value as { presets: { id: string }[] };
    expect(value.presets).toEqual([]);
  });

  it('applies a curated built-in preset and ignores unknown built-in ids', () => {
    expect(applyBuiltinPreset('builtin:portra-minilab-soft')).toBe(true);
    expect(setParams).toHaveBeenCalledWith(expect.objectContaining({
      filmStock: 'kodak_portra_400',
      printStock: 'kodak_portra_endura',
      extendedDynamicRange: true,
    }));
    expect(setAdjustments).toHaveBeenCalledWith(expect.objectContaining({ contrast: 0 }));
    expect(applyBuiltinPreset('builtin:missing')).toBe(false);
  });
});
