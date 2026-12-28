import { beforeEach, describe, expect, it } from 'vitest';
import { DECODE_DEFAULT, type DecodeSettings } from '@shared/sidecar';
import {
  cameraCandidates,
  effectiveLensEffects,
  lensCandidates,
  lensOpcodesOf,
  lensSelectionOf,
  matchesLensQuery,
  noteRecentLensSelection,
  recentLensSelections,
  resetLensRecents,
  withLensEffect,
  withLensEffects,
  withLensOpcodes,
  withLensSelection,
} from './lens';

const decode = (patch: Partial<DecodeSettings> = {}): DecodeSettings => ({ ...DECODE_DEFAULT, ...patch });

beforeEach(() => resetLensRecents());

describe('the lens sub-switches', () => {
  it('treat a missing sub-switch as on, so an older sidecar keeps HEAD', () => {
    expect(effectiveLensEffects({})).toEqual({ distortion: true, tca: true, vignetting: true });
    expect(effectiveLensEffects({ lensEffects: { tca: false } })).toEqual({ distortion: true, tca: false, vignetting: true });
  });

  it('store only the switched-off corrections and delete the key when all are back on', () => {
    const off = withLensEffect(decode(), 'distortion', false);
    expect(off.lensEffects).toEqual({ distortion: false });
    const back = withLensEffect(off, 'distortion', true);
    expect('lensEffects' in back).toBe(false);
    expect(back).toEqual(decode());
  });

  it('apply several switches at once for a programmatic takeover', () => {
    const both = withLensEffects(decode(), { tca: false, vignetting: false });
    expect(both.lensEffects).toEqual({ tca: false, vignetting: false });
    expect(withLensEffects(both, { tca: true })).toEqual({ ...decode(), lensEffects: { vignetting: false } });
    expect(withLensEffects(both, {})).toEqual(both);
  });

  it('never mutates the settings it is given', () => {
    const original = decode({ lensEffects: { tca: false } });
    const copy = structuredClone(original);
    withLensEffect(original, 'distortion', false);
    withLensSelection(original, null);
    withLensOpcodes(original, 'apply');
    expect(original).toEqual(copy);
  });
});

describe('the DNG opcode opt-in', () => {
  it('is ignored until the sidecar asks for it', () => {
    expect(lensOpcodesOf({})).toBe('ignore');
    expect(lensOpcodesOf({ lensOpcodes: 'ignore' })).toBe('ignore');
    expect(lensOpcodesOf({ lensOpcodes: 'apply' })).toBe('apply');
  });

  it('writes no key when switched back to ignore', () => {
    const applied = withLensOpcodes(decode(), 'apply');
    expect(applied.lensOpcodes).toBe('apply');
    expect('lensOpcodes' in withLensOpcodes(applied, 'ignore')).toBe(false);
  });
});

describe('the manual lens pick', () => {
  it('normalizes names and keeps only the values the host matches', () => {
    expect(lensSelectionOf({ lensSelection: { camera: ' ILCE-7M4 ', lens: ' FE 50mm f/2.5 G ' } }))
      .toEqual({ camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G' });
    expect(lensSelectionOf({ lensSelection: { lens: '   ' } })).toBeUndefined();
  });

  it('clears back to automatic matching without leaving a key behind', () => {
    const picked = withLensSelection(decode(), { lens: 'FE 50mm f/2.5 G', camera: 'ILCE-7M4' });
    expect(picked.lensSelection).toEqual({ camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G' });
    const cleared = withLensSelection(picked, null);
    expect('lensSelection' in cleared).toBe(false);
    expect(withLensSelection(picked, { lens: '' })).toEqual(decode());
  });

  it('keeps a camera-only edit of an existing pick', () => {
    const picked = withLensSelection(decode(), { lens: 'FE 50mm f/2.5 G' });
    expect(withLensSelection(picked, { lens: 'FE 50mm f/2.5 G', camera: 'ILCE-7M4' }).lensSelection)
      .toEqual({ camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G' });
  });
});

describe('manual-pick candidate rows', () => {
  const metadata = {
    model: 'ILCE-7M4',
    lens: 'FE 50mm F2.5 G',
    focal_mm: 50,
    aperture: 2.5,
    lens_correction: { available: true, applied: false, profile: 'Sony FE 50mm f/2.5 G',
      distortion: true, tca: true, vignetting: false, scale: 1 },
  };

  it('offers the file’s own names, the matched profile and recent picks without duplicates', () => {
    expect(lensCandidates(metadata, [])).toEqual([
      { lens: 'FE 50mm F2.5 G', camera: 'ILCE-7M4', focalMm: 50, aperture: 2.5, source: 'exif' },
      { lens: 'Sony FE 50mm f/2.5 G', camera: 'ILCE-7M4', source: 'profile' },
    ]);
    expect(lensCandidates(metadata, [{ lens: 'Sony FE 50mm f/2.5 G', camera: 'ILCE-7M4' }])).toHaveLength(2);
    expect(cameraCandidates(metadata, [{ lens: 'L', camera: 'Sony ILCE-7M4' }]))
      .toEqual([{ camera: 'ILCE-7M4', source: 'exif' }, { camera: 'Sony ILCE-7M4', source: 'recent' }]);
  });

  it('offers one row per lens value when the same name is picked without a camera or on another body', () => {
    const history = [{ lens: metadata.lens }, { lens: metadata.lens, camera: 'ILCE-7RM5' }];
    expect(lensCandidates(metadata, history)).toEqual(lensCandidates(metadata, []));
    expect(cameraCandidates(metadata, history).map((row) => row.camera)).toEqual(['ILCE-7M4', 'ILCE-7RM5']);
  });

  it('has nothing to offer for a file with no EXIF names', () => {
    expect(lensCandidates(null, [])).toEqual([]);
    expect(cameraCandidates(undefined, [])).toEqual([]);
  });

  it('filters case-insensitively over the names the row shows', () => {
    const rows = lensCandidates(metadata, []).map((row) => `${row.lens} ${row.camera ?? ''}`);
    expect(rows.filter((row) => matchesLensQuery(row, 'fe 50'))).toHaveLength(2);
    expect(rows.filter((row) => matchesLensQuery(row, 'ilce'))).toHaveLength(2);
    expect(rows.filter((row) => matchesLensQuery(row, 'tamron'))).toHaveLength(0);
    expect(rows.filter((row) => matchesLensQuery(row, '   '))).toHaveLength(2);
  });

  it('remembers the last picks newest first, without duplicates, and a test can reset them', () => {
    noteRecentLensSelection({ lens: 'A' });
    noteRecentLensSelection({ lens: 'B' });
    noteRecentLensSelection({ lens: 'A' });
    expect(recentLensSelections().map((entry) => entry.lens)).toEqual(['A', 'B']);
    noteRecentLensSelection(null);
    expect(recentLensSelections()).toHaveLength(2);
    resetLensRecents();
    expect(recentLensSelections()).toEqual([]);
  });
});
