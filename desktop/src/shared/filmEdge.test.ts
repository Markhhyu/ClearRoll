import { describe, expect, it } from 'vitest';
import { ALL_FEATURES, FILM_PARAMS_DEFAULT, fullDelta } from './params';
import { GEOMETRY_DEFAULT, fits, outputSize, straightened } from './geometry';
import { StockCatalog } from './stocks';
import { captureDate, shootingText, edgeText, resolveFilmEdgeParams, canvasGeometryFor, sourceGeometryFor, gateFramed, datePrints, dateEffective, edgeEffective, geometryInNegative } from './filmEdge';
import { decodeSidecar, encodeSidecar, newSidecar } from './sidecar';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
const catalog = new StockCatalog(stockData.stocks);
const native = { width: 6000, height: 4000 };
const crop = { ...GEOMETRY_DEFAULT, crop: { x: .1, y: .1, width: .6, height: .7 }, angle: 3, quarterTurns: 1, flipH: true };

describe('the camera gate and date back contract', () => {
  it('keeps a snapped 135 gate fixed across repeated renders and source upgrades', () => {
    const edge = { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, format: '135' };
    const full = { width: 7028, height: 4688 };
    const half = { width: 3514, height: 2344 };
    const first = gateFramed(GEOMETRY_DEFAULT, edge, full);
    expect(first.lockedRatio).toBe(1.5);
    expect(first.crop.width).toBe(1);
    expect(first.crop.height).toBeLessThan(1);
    let current = first;
    for (let n = 0; n < 20; n++) {
      current = gateFramed(current, edge, n % 2 ? full : half);
      expect(current).toStrictEqual(first);
    }
    const flipped = gateFramed(first, edge, full, false);
    expect(flipped.lockedRatio).toBe(2 / 3);
    expect(flipped.crop.width).toBeLessThan(1);
    expect(gateFramed(flipped, edge, full)).toStrictEqual(flipped);
    const halfFrame = gateFramed(first, { ...edge, format: '135_half' }, full);
    expect(halfFrame.lockedRatio).toBe(4 / 3);
    expect(gateFramed(halfFrame, { ...edge, format: '120_6x6' }, full).lockedRatio).toBe(1);
  });
  it('retains a valid straighten intent and repairs a stale gate even with the right lock', () => {
    const edge = { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, format: '135' };
    const tilted = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5, angle: 6, quarterTurns: 1, flipV: true,
      crop: { x: .1, y: .1, width: .8, height: .8 }, intendedSize: { width: .97, height: .97 } };
    expect(gateFramed(tilted, edge, native)).toStrictEqual(tilted);
    expect(straightened(gateFramed(tilted, edge, native), 0, native).crop.width).toBeCloseTo(.97, 12);
    const other = { width: 4000, height: 3000 };
    for (const original of [
      { ...GEOMETRY_DEFAULT, lockedRatio: 1.5 },
      { ...tilted, crop: { x: 0, y: 0, width: .9, height: .8 } },
    ]) {
      const fitted = gateFramed(original, edge, other);
      expect(fitted.crop).not.toEqual(original.crop);
      expect(fits(fitted, other)).toBe(true);
      expect(fitted.crop.width * other.width / (fitted.crop.height * other.height)).toBeCloseTo(1.5, 5);
      expect(gateFramed(fitted, edge, other)).toStrictEqual(fitted);
    }
  });
  it('keeps a snapped gate through straighten, save, reopen and return to zero', () => {
    const edge = { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, format: '135' };
    const size = { width: 7028, height: 4688 };
    const before = gateFramed(GEOMETRY_DEFAULT, edge, size);
    const tilted = gateFramed(straightened(before, 6, size), edge, size);
    expect(tilted.crop.width).toBeLessThan(.9);
    const saved = { ...newSidecar(), geometry: tilted };
    const reopened = gateFramed(decodeSidecar(encodeSidecar(saved)).geometry, edge, size);
    const restored = gateFramed(straightened(reopened, 0, size), edge, size);
    expect(restored).toStrictEqual(before);
  });
  it('snaps out-of-bounds edges, leaving the same inset alone inside the frame', () => {
    const edge = { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, format: '135' };
    for (const x of [-.0000005, .0000005, .1999995, .2000005]) {
      const g = { ...GEOMETRY_DEFAULT, lockedRatio: 1.5, crop: { x, y: .1, width: .8, height: .8 } };
      const framed = gateFramed(g, edge, native);
      expect(framed.crop.x).toBeGreaterThanOrEqual(0);
      expect(framed.crop.x + framed.crop.width).toBeLessThanOrEqual(1);
      if (x > 0 && x < .2) expect(framed).toStrictEqual(g);
      expect(gateFramed(framed, edge, native)).toStrictEqual(framed);
    }
  });
  it('bypasses the film edge and date back without losing normal crop, rotation or saved parameters', () => {
    const p = structuredClone(FILM_PARAMS_DEFAULT);
    p.filmEdge.active = true; p.dateBack.active = true;
    const saved = structuredClone(p);
    expect(edgeEffective(p.filmEdge, ALL_FEATURES, true)).toBe(false);
    expect(dateEffective(p.dateBack, p.filmEdge, ALL_FEATURES, true)).toBe(false);
    expect(geometryInNegative(p, ALL_FEATURES, true)).toBe(false);
    expect(sourceGeometryFor(p, crop, ALL_FEATURES, true)).toBeNull();
    expect(canvasGeometryFor(p, crop, ALL_FEATURES, true)).toBe(crop);
    expect(sourceGeometryFor(p, crop, ALL_FEATURES, false)).toBe(crop);
    expect(canvasGeometryFor(p, crop, ALL_FEATURES, false)).toEqual(GEOMETRY_DEFAULT);
    expect(p).toEqual(saved);
  });
  it('accepts host ISO and EXIF dates without inventing unavailable or invalid shooting data', () => {
    expect(captureDate('2026-10-01T12:34:56', 'japan')).toBe("'26 10 1");
    expect(captureDate('2026:10:01 12:34:56', 'us')).toBe("10 1 '26");
    expect(captureDate('2026-02-29T12:00:00', 'japan')).toBe('');
    expect(captureDate('2024-02-29', 'japan')).toBe("'24 2 29");
    expect(shootingText(null)).toBe('');
    expect(shootingText({ focal_mm: 50 })).toBe(''); // not equivalent focal length
    expect(shootingText({ shutter_s: 1 / 250, aperture: 2.8, exposure_program: 3, exposure_bias_ev: .3, focal_35mm: 50 })).toBe('1/250 F2.8 A +0.3 50mm');
  });
  it('uses released silver-stock lettering and resolves metadata identically on repeated passes', () => {
    expect(edgeText(catalog.stock('kodak_tri_x_400'), '135')).toBe('KODAK 400TX');
    expect(edgeText(catalog.stock('fujifilm_neopan_acros_100_ii'), '120_6x6')).toBe('FUJI 100 ACROS II');
    const p = { ...FILM_PARAMS_DEFAULT, filmStock: 'kodak_tri_x_400' };
    const metadata = { datetime_original: '2026-10-01T12:00:00', aperture: 4 };
    const resolved = resolveFilmEdgeParams(p, crop, metadata, catalog, native);
    expect(resolveFilmEdgeParams(resolved, crop, metadata, catalog, native)).toEqual(resolved);
    expect(resolved).toMatchObject({ filmEdge: { edgeText: 'KODAK 400TX', fNumber: 4 }, dateBack: { text: "'26 10 1", framing: expect.any(String) } });
  });
  it('holds a physical gate ratio, with post geometry identity and original crop retained in the sidecar', () => {
    const p = { ...FILM_PARAMS_DEFAULT, filmEdge: { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, format: '135_half' } };
    const g = gateFramed(crop, p.filmEdge, native);
    expect(g.crop.width * native.width / (g.crop.height * native.height)).toBeCloseTo(4 / 3, 8);
    expect(sourceGeometryFor(p, g)).toBe(g);
    expect(canvasGeometryFor(p, g)).toEqual(GEOMETRY_DEFAULT);
    const sc = { ...newSidecar(), params: p, geometry: g, heldCrop: crop };
    expect(decodeSidecar(encodeSidecar(sc))).toMatchObject({ geometry: g, heldCrop: crop });
    expect(encodeSidecar({ ...sc, heldCrop: null })).not.toHaveProperty('heldCrop');
    expect(sourceGeometryFor(p, g, { ...ALL_FEATURES, overscan: false })).toBeNull();
  });
  it('allows bare 135 dates, requires an edge for data/120, and refuses panoramic backs', () => {
    const d = { ...FILM_PARAMS_DEFAULT.dateBack, active: true };
    const e = FILM_PARAMS_DEFAULT.filmEdge;
    expect(dateEffective(d, e)).toBe(true);
    expect(datePrints('data', d, e)).toBe(false);
    expect(dateEffective({ ...d, camera: '120_645' }, e)).toBe(false);
    expect(dateEffective(d, { ...e, active: true, format: '120_645' })).toBe(true);
    expect(dateEffective(d, { ...e, active: true, format: '135_xpan' })).toBe(false);
    const p = { ...FILM_PARAMS_DEFAULT, dateBack: d };
    expect(sourceGeometryFor(p, GEOMETRY_DEFAULT)).toBeNull();
    expect(sourceGeometryFor(p, crop)).toBe(crop);
  });
  it('scales date-only physical pitch on the cut and emits real metadata, never a stale other-frame date', () => {
    const p = { ...FILM_PARAMS_DEFAULT, filmFormatMM: 36, dateBack: { ...FILM_PARAMS_DEFAULT.dateBack, active: true, withData: true } };
    const cut = { ...GEOMETRY_DEFAULT, crop: { x: .25, y: .25, width: .5, height: .5 } };
    const resolved = resolveFilmEdgeParams(p, cut, { datetime_original: '2026-10-01T00:00:00' }, catalog, native);
    expect(fullDelta(resolved)).toMatchObject({ date_imprint_active: true, date_imprint_text: "'26 10 1", date_imprint_data_text: '', film_format_mm: 18 });
    expect(outputSize(cut, native)).toEqual({ width: 3000, height: 2000 });
    expect(fullDelta(resolveFilmEdgeParams(resolved, cut, null, catalog, native))).toHaveProperty('date_imprint_text', '');
  });
});

// 1.3.4's 0f71c4c9: the date alone cuts the frame only once the crop is not the whole frame, so
// the first ratio chosen in the crop tool turned framing on mid-session and the Mac's canvas
// jumped under the crop. Here the canvas frames on `geometryInNegative`, which does not depend
// on the crop: it shows the decode for the whole tool session, before and after that first ratio,
// while the engine's cut (`sourceGeometryFor`) follows the crop.
it('frames the decode for the whole crop session under the date alone, so the first ratio cannot jolt the canvas', () => {
  const p = { ...FILM_PARAMS_DEFAULT, dateBack: { ...FILM_PARAMS_DEFAULT.dateBack, active: true, face: 'lcd', placement: 'frame' } };
  expect(dateEffective(p.dateBack, p.filmEdge, ALL_FEATURES)).toBe(true);
  const whole = GEOMETRY_DEFAULT;
  const firstRatio = { ...GEOMETRY_DEFAULT, crop: { x: 0, y: 0.0833, width: 1, height: 0.8333 }, lockedRatio: 16 / 9 };
  expect(sourceGeometryFor(p, whole, ALL_FEATURES)).toBeNull();
  expect(sourceGeometryFor(p, firstRatio, ALL_FEATURES)).toEqual(firstRatio);
  // The canvas's framing switch (Canvas.tsx: cropping && geometryInNegative) is the same on both sides.
  expect(geometryInNegative(p, ALL_FEATURES)).toBe(true);
});
