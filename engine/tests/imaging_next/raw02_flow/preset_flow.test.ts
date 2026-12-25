// RAW-02 preset/sync evidence around PV1/PV2, DI and half-frame boundaries.
// Pure state and declaration checks; no real material or host process.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { FILM_PARAMS_DEFAULT } from '@shared/params';
import { createPreset, presetProcessVersion } from '@shared/presets';
import { applyClip, DEFAULT_CLIPBOARD_GROUPS } from '@shared/clipboard';
import { encodeLibrarySync } from '@shared/librarySync';
import { newPair } from '@shared/pair';
import { newSidecar } from '@shared/sidecar';

const state = vi.hoisted(() => ({
  sidecar: null as any, pair: null as any, pairLayer: 'film' as 'film' | 'left' | 'right',
  setParams: vi.fn(), setAdjustments: vi.fn(), setPresetPackRef: vi.fn(), selectFilmLook: vi.fn(),
}));
vi.mock('../../../../desktop/src/platform', () => ({
  platform: () => ({ storeRead: async () => null, storeWrite: async () => {} }),
}));
vi.mock('../../../../desktop/src/ports/packs', () => ({
  packPort: () => ({ presets: async () => [] }),
}));
vi.mock('../../../../desktop/src/state/session', () => ({
  sessionStore: { getState: () => state },
  setPresetPackRef: state.setPresetPackRef,
  selectFilmLook: state.selectFilmLook,
  setParams: (fn: (params: any) => any, source?: string) => {
    const next = fn(state.sidecar.params);
    state.setParams(next, source);
    state.sidecar = { ...state.sidecar, params: next };
  },
  setAdjustments: (fn: (adjustments: any) => any) => {
    const next = fn(state.sidecar.adjustments);
    state.setAdjustments(next);
    state.sidecar = { ...state.sidecar, adjustments: next };
  },
}));

import { applyPreset, presetsStore } from '../../../../desktop/src/state/presets';

const lut = { id: 'org.example.look', version: '2.0.0' };
const lookLut = { ...lut, strength: 37 };
const otherLook = { ...lut, version: '3.0.0', strength: 85 };

beforeEach(() => {
  state.sidecar = { ...newSidecar() };
  state.pair = null;
  state.pairLayer = 'film';
  state.setParams.mockClear();
  state.setAdjustments.mockClear();
  state.setPresetPackRef.mockClear();
  state.selectFilmLook.mockClear();
  presetsStore.setState({ presets: [], ready: true, error: null });
});

describe('RAW-02 preset process-version and LUT boundaries', () => {
  it('keeps PV1 presets free of look tables and preserves PV2 tables', () => {
    const pv1 = createPreset('PV1', {
      params: FILM_PARAMS_DEFAULT,
      adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut },
      processVersion: 1,
    });
    expect(pv1.processVersion).toBe(1);
    expect(pv1.adjustments).not.toHaveProperty('lookLut');
    const pv2 = createPreset('PV2', {
      params: FILM_PARAMS_DEFAULT,
      adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut },
      processVersion: 2,
    });
    expect(pv2.processVersion).toBe(2);
    expect(pv2.adjustments.lookLut).toEqual(lookLut);
    expect(presetProcessVersion(undefined)).toBeUndefined();
    expect(presetProcessVersion('2')).toBe(1);
    expect(presetProcessVersion(99)).toBe(99);
  });

  it('allows PV2 look tables only on the film layer, not on a single pair hole', () => {
    const preset = createPreset('Linear', {
      params: FILM_PARAMS_DEFAULT,
      adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut },
      processVersion: 2,
    });
    presetsStore.setState({ presets: [preset], ready: true, error: null });

    state.sidecar = { ...newSidecar(), processVersion: 2, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut: otherLook } };
    state.pair = newPair('/owned');
    state.pairLayer = 'left';
    expect(applyPreset(preset.id)).toBe(true);
    expect(state.sidecar.adjustments.lookLut).toEqual(otherLook);

    state.sidecar = { ...newSidecar(), processVersion: 2, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut: otherLook } };
    state.pairLayer = 'film';
    expect(applyPreset(preset.id)).toBe(true);
    expect(state.sidecar.adjustments.lookLut).toEqual(lookLut);
  });

  it('keeps the target look when a PV1 target applies a PV2 preset', () => {
    const preset = createPreset('Linear', {
      params: FILM_PARAMS_DEFAULT,
      adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut },
      processVersion: 2,
    });
    presetsStore.setState({ presets: [preset], ready: true, error: null });
    state.sidecar = { ...newSidecar(), processVersion: 1, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut: otherLook } };
    expect(applyPreset(preset.id)).toBe(true);
    expect(state.sidecar.adjustments.lookLut).toEqual(otherLook);
  });
});

describe('RAW-02 library sync LUT boundaries', () => {
  it('syncs look tables only when both source and target are PV2', () => {
    const anchor = { ...newSidecar(), processVersion: 2, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut } };
    const target = { ...newSidecar(), processVersion: 1, adjustments: { ...ADJUSTMENTS_DEFAULT, lookLut: otherLook } };
    const clip = { groups: [...DEFAULT_CLIPBOARD_GROUPS], settings: anchor, sourceName: 'anchor' };
    const out = encodeLibrarySync(clip, target) as any;
    expect(out.processVersion ?? 1).toBe(1);
    expect(out.adjustments.lookLut).toEqual(otherLook);
    expect(out.packs?.lut).toEqual({ id: otherLook.id, version: otherLook.version });

    const pv2Target = { ...newSidecar(), processVersion: 2 };
    const synced = encodeLibrarySync(clip, pv2Target) as any;
    expect(synced.processVersion).toBe(2);
    expect(synced.adjustments.lookLut).toEqual(lookLut);
    expect(synced.packs).toEqual({ lut });
  });
});

describe('RAW-02 DI and half-frame recipe boundary gaps', () => {
  it('reproduces library sync leaving a PV2 target with Digital Intermediate', () => {
    const anchor = { ...newSidecar(), params: { ...newSidecar().params, digitalIntermediate: true } };
    const target = { ...newSidecar(), processVersion: 2 };
    const clip = { groups: [...DEFAULT_CLIPBOARD_GROUPS], settings: anchor, sourceName: 'di' };
    const out = encodeLibrarySync(clip, target) as any;
    expect(out.processVersion).toBe(2);
    expect(out.params.digitalIntermediate).toBe(true);
  });

  it.fails('does not leave a PV2 target with Digital Intermediate after library sync', () => {
    const anchor = { ...newSidecar(), params: { ...newSidecar().params, digitalIntermediate: true } };
    const target = { ...newSidecar(), processVersion: 2 };
    const clip = { groups: [...DEFAULT_CLIPBOARD_GROUPS], settings: anchor, sourceName: 'di' };
    const out = encodeLibrarySync(clip, target) as any;
    expect(out.processVersion !== 2 || out.params.digitalIntermediate !== true).toBe(true);
  });

  it('reproduces a DI preset applied to a PV2 photo keeping PV2', () => {
    const preset = createPreset('DI', {
      params: { ...FILM_PARAMS_DEFAULT, digitalIntermediate: true },
      adjustments: ADJUSTMENTS_DEFAULT,
      processVersion: 1,
    });
    presetsStore.setState({ presets: [preset], ready: true, error: null });
    state.sidecar = { ...newSidecar(), processVersion: 2 };
    expect(applyPreset(preset.id)).toBe(true);
    expect(state.sidecar.processVersion).toBe(2);
    expect(state.sidecar.params.digitalIntermediate).toBe(true);
  });

  it.fails('blocks a DI preset from leaving a PV2 photo invalid', () => {
    const preset = createPreset('DI', {
      params: { ...FILM_PARAMS_DEFAULT, digitalIntermediate: true },
      adjustments: ADJUSTMENTS_DEFAULT,
      processVersion: 1,
    });
    presetsStore.setState({ presets: [preset], ready: true, error: null });
    state.sidecar = { ...newSidecar(), processVersion: 2 };
    expect(applyPreset(preset.id)).toBe(true);
    expect(state.sidecar.processVersion !== 2 || !state.sidecar.params.digitalIntermediate).toBe(true);
  });

  it('reproduces paste-framing leaving a PV2 photo with half-frame pairing', () => {
    const source = {
      ...newSidecar(),
      params: { ...newSidecar().params, filmEdge: { ...newSidecar().params.filmEdge, active: true, pair: true, format: '135_half' } },
    };
    const target = { ...newSidecar(), processVersion: 2 };
    const out = applyClip({ groups: ['framing'], settings: source, sourceName: 'pair' }, target) as any;
    expect(out.processVersion).toBe(2);
    expect(out.params.filmEdge.pair).toBe(true);
  });

  it.fails('does not leave a PV2 target paired after paste framing', () => {
    const source = {
      ...newSidecar(),
      params: { ...newSidecar().params, filmEdge: { ...newSidecar().params.filmEdge, active: true, pair: true, format: '135_half' } },
    };
    const target = { ...newSidecar(), processVersion: 2 };
    const out = applyClip({ groups: ['framing'], settings: source, sourceName: 'pair' }, target) as any;
    expect(out.processVersion !== 2 || out.params.filmEdge.pair !== true).toBe(true);
  });

  it('reproduces a pair preset applied to a PV2 photo keeping PV2 and pairing', () => {
    const preset = createPreset('Pair', {
      params: { ...FILM_PARAMS_DEFAULT, filmEdge: { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, pair: true, format: '135_half' } },
      adjustments: ADJUSTMENTS_DEFAULT,
      processVersion: 1,
    });
    presetsStore.setState({ presets: [preset], ready: true, error: null });
    state.sidecar = { ...newSidecar(), processVersion: 2 };
    expect(applyPreset(preset.id)).toBe(true);
    expect(state.sidecar.processVersion).toBe(2);
    expect(state.sidecar.params.filmEdge.pair).toBe(true);
  });
});
