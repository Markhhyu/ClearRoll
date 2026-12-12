import { expect, it } from 'vitest';
import { ADJUSTMENTS_DEFAULT, decodeAdjustments, gradeRequest, isNeutral } from './adjustments';
import { capturePhotoSnapshot, decodeSidecar, encodeSidecar, newSidecar, restorePhotoSnapshot } from './sidecar';

const pin = { id: 'org.example.look', version: '1.0.0', strength: 37 };
const grade = { ...ADJUSTMENTS_DEFAULT, lookLut: pin };

it('sends only the exact PV2 look pin and keeps ungraded and PV1 payloads unchanged', () => {
  const plain = gradeRequest(ADJUSTMENTS_DEFAULT, 2);
  expect(gradeRequest(grade, 2)).toEqual({ ...plain, look_lut: pin });
  expect(isNeutral(grade)).toBe(false);
  expect(gradeRequest(grade, 1)).toEqual(plain);
  expect(gradeRequest(grade)).toEqual(plain);
  expect(gradeRequest({ ...grade, enabled: false }, 2)).not.toHaveProperty('look_lut');
  const off = { ...grade, lookLut: { ...pin, strength: 0 } };
  expect(gradeRequest(off, 2)).toEqual(plain);
  expect(isNeutral(off)).toBe(true);
  expect(decodeAdjustments(off).lookLut).toEqual(off.lookLut);
});

it('restores an exact LUT from a saved snapshot and removes the dependency on reset', () => {
  const sc = { ...newSidecar(), processVersion: 2, adjustments: grade };
  const saved = encodeSidecar(sc);
  expect(saved.packs).toEqual({ lut: { id: pin.id, version: pin.version } });
  const loaded = decodeSidecar(JSON.parse(JSON.stringify(saved)));
  expect(loaded.adjustments.lookLut).toEqual(pin);
  const captured = capturePhotoSnapshot(loaded, 'first', 'First', '2026-12-12T00:00:00Z');
  const after = encodeSidecar({ ...captured, adjustments: ADJUSTMENTS_DEFAULT });
  expect(after.packs).toBeUndefined();
  expect(decodeSidecar(after).adjustments.lookLut).toBeUndefined();
  expect(restorePhotoSnapshot(decodeSidecar(after), 'first')?.adjustments.lookLut).toEqual(pin);
});

it('keeps legacy dependency metadata inert and never restores table samples from JSON', () => {
  const legacy = { lut: { id: pin.id, version: pin.version } };
  const old = decodeSidecar({ ...encodeSidecar(newSidecar()), packs: legacy });
  expect(old.adjustments.lookLut).toBeUndefined();
  expect(encodeSidecar(old).packs).toEqual(legacy);
  expect(decodeAdjustments({ lookLut: { ...pin, rgb: [1, 2, 3] } }).lookLut).toEqual(pin);
  const untrusted = decodeSidecar({ ...encodeSidecar(old), adjustments: { lookLut: { ...pin, rgb: [1] } } });
  expect(encodeSidecar(untrusted).adjustments).not.toHaveProperty('lookLut.rgb');
  for (const field of [{ id: '' }, { version: null }, { strength: NaN }, { strength: -1 }, { strength: 101 }]) {
    expect(decodeAdjustments({ lookLut: { ...pin, ...field } }).lookLut).toBeUndefined();
  }
});
