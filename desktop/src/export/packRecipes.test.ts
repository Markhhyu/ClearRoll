import { describe, expect, it } from 'vitest';
import { packedExportRecipe, packedWatermark } from './packRecipes';

const pack = { id: 'org.example.delivery', version: '1.0.0', name: 'Delivery' };

describe('export pack recipes', () => {
  it('copies settings to a local recipe without trusting pack-provided identity or folders', () => {
    const recipe = packedExportRecipe({ pack, payload: {
      schemaVersion: 1, kind: 'export', name: 'Proof JPEG',
      recipe: { id: 'pretend-builtin', name: 'ignored', format: 'jpeg', quality: 85, longEdge: 1600,
        folder: { kind: 'fixed', path: 'D:/Elsewhere' }, subfolder: '..' },
    } });
    expect(recipe).toMatchObject({ name: 'Proof JPEG', format: 'jpeg', quality: 85, longEdge: 1600,
      folder: { kind: 'besideOriginal' }, subfolder: 'ClearRoll' });
    expect(recipe).not.toHaveProperty('id');
  });

  it('ignores edit presets and unrecognised output formats', () => {
    for (const payload of [
      { schemaVersion: 1, kind: 'edit', params: {} },
      { schemaVersion: 1, kind: 'export', recipe: { format: 'unknown' } },
    ]) expect(packedExportRecipe({ pack, payload })).toBeNull();
  });

  it('copies a literal watermark supported by the existing host and refuses invalid settings', () => {
    const payload = { text: '{filmStock} Ada', position: 'top-left', opacity: 0.5, size: 0.03 };
    expect(packedWatermark({ pack, payload })).toEqual(payload);
    expect(packedWatermark({ pack, payload: { ...payload, font: 'cjk', text: '小清新' } })).toEqual({ ...payload, font: 'cjk', text: '小清新' });
    expect(packedWatermark({ pack, payload: { ...payload, font: 'unknown' } })).toBeNull();
    expect(packedWatermark({ pack, payload: { ...payload, opacity: 1.2 } })).toBeNull();
    expect(packedWatermark({ pack, payload: { ...payload, text: '中'.repeat(100) } })).toBeNull();
  });
});
