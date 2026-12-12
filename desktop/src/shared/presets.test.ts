// presets.test.ts — create, encode/decode round trip and tolerance.

import en from '../../../assets/i18n/en.json';
import zh from '../../../assets/i18n/zh-Hans.json';
import { describe, expect, it } from 'vitest';
import schema from '../../mock-host/schema-fields.json';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
import { ADJUSTMENTS_DEFAULT } from './adjustments';
import { ALL_FEATURES, FILM_PARAMS_DEFAULT, wire } from './params';
import {
  BUILTIN_FILM_PRESETS,
  EMPTY_PRESETS,
  PRESETS_SCHEMA_VERSION,
  createPreset,
  decodePresets,
  encodePresets,
  patchFromBuiltinPreset,
  patchFromPreset,
  presetId,
} from './presets';
import { StockCatalog } from './stocks';

const fields = new Map((schema as { name: string; type: string; range?: number[] }[]).map((f) => [f.name, f]));
const catalog = new StockCatalog(stockData.stocks);

describe('presets', () => {
  it('creates a deep copy of the live settings', () => {
    const params = { ...FILM_PARAMS_DEFAULT, filmStock: 'kodak_portra_800' };
    const adjustments = { ...ADJUSTMENTS_DEFAULT, contrast: 12 };
    const preset = createPreset('Warm street', { params, adjustments }, 1000);
    expect(preset.name).toBe('Warm street');
    expect(preset.id).toMatch(/^preset-/);
    params.filmStock = 'velvia_100';
    adjustments.contrast = 0;
    expect(preset.params.filmStock).toBe('kodak_portra_800');
    expect(preset.adjustments.contrast).toBe(12);
  });

  it('round-trips through the store encoding', () => {
    const preset = createPreset('Look', { params: FILM_PARAMS_DEFAULT, adjustments: ADJUSTMENTS_DEFAULT }, 1000);
    const file = encodePresets({ schemaVersion: PRESETS_SCHEMA_VERSION, presets: [preset] });
    const decoded = decodePresets(JSON.parse(JSON.stringify(file)));
    expect(decoded.presets).toHaveLength(1);
    expect(decoded.presets[0]).toEqual(preset);
  });

  it('keeps pre-versioning presets distinct from malformed or unsupported process versions', () => {
    const data = { name: 'Look', params: {}, adjustments: { lookLut: { id: 'look', version: '2.0.0', strength: 12 } } };
    const file = decodePresets({ presets: [
      { ...data, id: 'old' }, { ...data, id: 'invalid', processVersion: '2' }, { ...data, id: 'future', processVersion: 99 },
    ] });
    const stored = decodePresets(JSON.parse(JSON.stringify(encodePresets(file))));
    expect(stored.presets.map((p) => p.processVersion)).toEqual([undefined, 1, 99]);
    expect(stored.presets[0]?.adjustments.lookLut).toEqual(data.adjustments.lookLut);
  });

  it('decodes tolerantly', () => {
    expect(decodePresets(null).presets).toEqual([]);
    expect(decodePresets({ presets: 'nope' }).presets).toEqual([]);
    const good = createPreset('One', { params: FILM_PARAMS_DEFAULT, adjustments: ADJUSTMENTS_DEFAULT }, 1);
    const decoded = decodePresets({ presets: [good, { id: good.id, name: 'dupe' }, null, { id: 'x' }, { ...good, id: 'two', name: 42 }] });
    expect(decoded.presets.map((p) => p.id)).toEqual([good.id]);
  });

  it('decodes an older preset (no hsl, no parametric record) into the complete live shape', () => {
    const good = createPreset('Old', { params: FILM_PARAMS_DEFAULT, adjustments: ADJUSTMENTS_DEFAULT }, 1);
    const raw = JSON.parse(JSON.stringify(good)) as {
      adjustments: { curves: Record<string, unknown>; hsl?: unknown };
    };
    delete raw.adjustments.curves.parametric;
    delete raw.adjustments.hsl;
    raw.adjustments.curves.luma = { points: [[0, 0], [0.5, 0.8], [1, 1]] };
    const [preset] = decodePresets({ presets: [raw] }).presets;
    expect(preset!.adjustments.curves.parametric).toEqual({ highlights: 0, lights: 0, darks: 0, shadows: 0 });
    // Zeros never derive: the user's manual luma curve survives the reopen.
    expect(preset!.adjustments.curves.luma.points).toEqual([[0, 0], [0.5, 0.8], [1, 1]]);
    expect(preset!.adjustments.hsl.hue).toHaveLength(8);
  });

  it('exposes a detached patch and deterministic ids', () => {
    const preset = createPreset('P', { params: FILM_PARAMS_DEFAULT, adjustments: ADJUSTMENTS_DEFAULT }, 1);
    const patch = patchFromPreset(preset);
    patch.params.filmStock = 'changed';
    expect(preset.params.filmStock).toBe(FILM_PARAMS_DEFAULT.filmStock);
    expect(presetId(1, 0.5)).toBe(presetId(1, 0.5));
    expect(EMPTY_PRESETS.presets).toEqual([]);
  });

  it('ships valid, schema-checked curated built-in presets with compatible stocks', () => {
    const ids = new Set<string>();
    expect(BUILTIN_FILM_PRESETS.length).toBeGreaterThanOrEqual(6);
    for (const preset of BUILTIN_FILM_PRESETS) {
      expect(ids.has(preset.id), preset.id).toBe(false);
      ids.add(preset.id);
      expect(en[preset.name].trim()).not.toBe('');
      expect(zh[preset.name].trim()).not.toBe('');
      expect(en[preset.description].trim()).not.toBe('');
      expect(zh[preset.description].trim()).not.toBe('');
      expect(catalog.stock(preset.params.filmStock), preset.params.filmStock).toBeDefined();
      expect(catalog.stock(preset.params.printStock), preset.params.printStock).toBeDefined();
      expect(catalog.canPrint(preset.params.filmStock, preset.params.printStock), preset.id).toBe(true);
      if (preset.params.extendedDynamicRange) {
        expect(preset.params.filmStock, `${preset.id}:edr`).toBe('kodak_portra_400');
      }
      for (const f of wire(preset.params, ALL_FEATURES, catalog)) {
        const s = fields.get(f.name);
        expect(s, `${preset.id}:${f.name}`).toBeDefined();
        if (s?.range && typeof f.value === 'number') {
          expect(f.value, `${preset.id}:${f.name}`).toBeGreaterThanOrEqual(s.range[0]!);
          expect(f.value, `${preset.id}:${f.name}`).toBeLessThanOrEqual(s.range[1]!);
        }
      }
      const patch = patchFromBuiltinPreset(preset);
      patch.params.filmStock = 'changed';
      expect(preset.params.filmStock).not.toBe('changed');
    }
  });
});
