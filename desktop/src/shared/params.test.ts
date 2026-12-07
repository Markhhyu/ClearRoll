import { describe, expect, it } from 'vitest';
import schema from '../../mock-host/schema-fields.json';
import {
  ALL_FEATURES,
  FILM_PARAMS_DEFAULT,
  aeMethodOf,
  applyAEMethod,
  decodeFilmParams,
  delta,
  effectiveEDR,
  featureGate,
  filmFormatMM,
  fullDelta,
  printExposure,
  wire,
} from './params';

const fields = new Map((schema as { name: string; layer: string; type: string; range?: number[] }[]).map((f) => [f.name, f]));

describe('the wire', () => {
  it('names only fields the engine schema declares, on the engine layer, with the right types', () => {
    // Every feature on, every optional row present.
    const p = {
      ...FILM_PARAMS_DEFAULT,
      filmEdge: { ...FILM_PARAMS_DEFAULT.filmEdge, active: true },
      dateBack: { ...FILM_PARAMS_DEFAULT.dateBack, active: true },
    };
    for (const f of wire(p, ALL_FEATURES)) {
      const s = fields.get(f.name);
      expect(s, f.name).toBeDefined();
      expect(f.layer, f.name).toBe(s!.layer);
      const t = typeof f.value;
      const want = s!.type === 'bool' ? 'boolean' : s!.type === 'str' ? 'string' : 'number';
      expect(t, f.name).toBe(want);
      if (s!.range && typeof f.value === 'number') {
        expect(f.value).toBeGreaterThanOrEqual(s!.range[0]!);
        expect(f.value).toBeLessThanOrEqual(s!.range[1]!);
      }
    }
  });

  it('round-trips the measured Tri-X process only for 135 and restores the saved push settings', () => {
    const old = decodeFilmParams({ filmStock: 'kodak_tri_x_400', development: { active: true, pushStops: 1 } });
    expect(old.development.trixD76Minutes).toBe(0);
    const measured = decodeFilmParams({ ...old, development: { ...old.development, trixD76Minutes: 10 } });
    expect(fullDelta(measured)).toMatchObject({ trix_d76_minutes: 10, development_active: false });
    for (const patch of [{ filmFrame: '120' }, { filmStock: 'kodak_portra_400' }])
      expect(fullDelta({ ...measured, ...patch })).toMatchObject({ trix_d76_minutes: 0, development_active: true });
    const on120 = { ...measured, filmEdge: { ...measured.filmEdge, active: true, format: '120_645' as const } };
    expect(fullDelta(on120).trix_d76_minutes).toBe(0);
    const invalid = decodeFilmParams({ ...old, development: { trixD76Minutes: 9 } });
    expect(invalid.development.trixD76Minutes).toBe(0);
  });

  it('sends no row for a feature the host cannot do', () => {
    const gate = featureGate(['digital_intermediate', 'scene_latitude_mapping', 'contrast_mask', 'overscan', 'date_imprint']);
    const names = new Set(wire({ ...FILM_PARAMS_DEFAULT, digitalIntermediate: true }, gate).map((f) => f.name));
    for (const n of ['digital_intermediate', 'scene_latitude_active', 'contrast_mask_active', 'overscan_active', 'date_imprint_active'])
      expect(names.has(n), n).toBe(false);
    expect(names.has('film_stock')).toBe(true);
  });

  it('clamps and sends the shutter time for reciprocity', () => {
    expect(decodeFilmParams({ exposureTimeS: 9999 }).exposureTimeS).toBe(3600);
    expect(decodeFilmParams({ exposureTimeS: -1 }).exposureTimeS).toBe(0);
    const row = wire({ ...FILM_PARAMS_DEFAULT, exposureTimeS: 16 }).find((f) => f.name === 'exposure_time_s');
    expect(row).toMatchObject({ value: 16, layer: 'shoot' });
  });

  it('encodes and validates Phase 2 surface, glare model, print grain and halation base fields', () => {
    const decoded = decodeFilmParams({
      paperSurface: 'baryta',
      glareModel: 'legacy',
      printGrainAmount: 5,
      halationBaseMaterial: 'pet',
    });
    expect(decoded.paperSurface).toBe('baryta');
    expect(decoded.glareModel).toBe('legacy');
    expect(decoded.printGrainAmount).toBe(2);
    expect(decoded.halationBaseMaterial).toBe('pet');
    expect(decodeFilmParams({ paperSurface: 'bad', glareModel: 'bad', halationBaseMaterial: 'bad' })).toMatchObject({
      paperSurface: 'off',
      glareModel: 'veiling_psf',
      halationBaseMaterial: 'auto',
    });
    const rows = new Map(wire(decoded, ALL_FEATURES).map((f) => [f.name, f]));
    expect(rows.get('paper_surface')).toMatchObject({ value: 'baryta', layer: 'print' });
    expect(rows.get('glare_model')).toMatchObject({ value: 'legacy', layer: 'print' });
    expect(rows.get('print_grain_amount')).toMatchObject({ value: 2, layer: 'print' });
    expect(rows.get('halation_base_material')).toMatchObject({ value: 'pet', layer: 'shoot' });
  });

  it('encodes and validates Phase 3 Callier Q, silver tone, camera SSF, Fuji 4th layer and Boolean grain fields', () => {
    const decoded = decodeFilmParams({
      enlargerCallierQ: 2.2,
      bwSilverTone: 'warm_chlorobromide',
      cameraSsfProfile: 'sony_a7m4',
      fujiFourthLayer: 'on',
      grainModel: 'boolean_disc',
    });
    expect(decoded.enlargerCallierQ).toBe(1.6);
    expect(decoded.bwSilverTone).toBe('warm_chlorobromide');
    expect(decoded.cameraSsfProfile).toBe('sony_a7m4');
    expect(decoded.fujiFourthLayer).toBe('on');
    expect(decoded.grainModel).toBe('boolean_disc');
    expect(decodeFilmParams({
      bwSilverTone: 'bad',
      cameraSsfProfile: 'bad',
      fujiFourthLayer: 'bad',
      grainModel: 'bad',
    })).toMatchObject({
      bwSilverTone: 'neutral',
      cameraSsfProfile: 'off',
      fujiFourthLayer: 'auto',
      grainModel: 'physical_layers',
    });
    const rows = new Map(wire(decoded, ALL_FEATURES).map((f) => [f.name, f]));
    expect(rows.get('enlarger_callier_q')).toMatchObject({ value: 1.6, layer: 'print' });
    expect(rows.get('bw_silver_tone')).toMatchObject({ value: 'warm_chlorobromide', layer: 'print' });
    expect(rows.get('camera_ssf_profile')).toMatchObject({ value: 'sony_a7m4', layer: 'shoot' });
    expect(rows.get('fuji_fourth_layer')).toMatchObject({ value: 'on', layer: 'shoot' });
    expect(rows.get('grain_model')).toMatchObject({ value: 'boolean_disc', layer: 'shoot' });
  });

  it('sends the Decode curve as one five-row table, and nothing when it is the identity', () => {
    const rows = new Map(wire(FILM_PARAMS_DEFAULT).map((f) => [f.name, f]));
    expect(rows.get('scene_curve')?.value).toBe('');
    expect(rows.get('scene_curve')?.layer).toBe('shoot');
    const table = Array.from({ length: 5 }, () => '0,1').join(',');
    const w = new Map(wire({ ...FILM_PARAMS_DEFAULT, decodeCurveText: table }).map((f) => [f.name, f]));
    expect(w.get('scene_curve')?.value).toBe(table);
  });

  it('drops a Decode-curve table the host would refuse', () => {
    expect(decodeFilmParams({ filmStock: 'x', decodeCurveText: '1,2,3' }).decodeCurveText).toBe('');
    expect(decodeFilmParams({ filmStock: 'x', decodeCurveText: '0,2' }).decodeCurveText).toBe('');
    const good = Array.from({ length: 5 }, () => '0,1').join(',');
    expect(decodeFilmParams({ filmStock: 'x', decodeCurveText: good }).decodeCurveText).toBe(good);
  });

  it('sends the film edge\'s lens falloff with the edge', () => {
    const p = {
      ...FILM_PARAMS_DEFAULT,
      filmEdge: { ...FILM_PARAMS_DEFAULT.filmEdge, active: true, format: '135', falloff: 0.8 },
    };
    const rows = new Map(wire(p, ALL_FEATURES).map((f) => [f.name, f]));
    expect(rows.get('overscan_falloff')?.value).toBe(0.8);
    expect(rows.get('overscan_falloff')?.layer).toBe('shoot');
  });

  it('sends grain_seed as a shoot-layer int, and 0 by default', () => {
    const rows = new Map(wire(FILM_PARAMS_DEFAULT).map((f) => [f.name, f]));
    expect(rows.get('grain_seed')?.value).toBe(0);
    expect(rows.get('grain_seed')?.layer).toBe('shoot');
    const fixed = new Map(wire({ ...FILM_PARAMS_DEFAULT, filmSeed: 12345 }).map((f) => [f.name, f]));
    expect(fixed.get('grain_seed')?.value).toBe(12345);
  });

  it('a print-side edit is a print-layer delta; a film change touches both layers', () => {
    const a = FILM_PARAMS_DEFAULT;
    const b = { ...a, printBrightnessStops: 1 };
    const d = delta(b, a);
    expect(Object.keys(d.delta)).toEqual(['print_exposure']);
    expect([...d.layers]).toEqual(['print']);
    expect(d.delta.print_exposure).toBeCloseTo(0.5);
    const c = { ...a, filmStock: 'kodak_gold_200' };
    expect([...delta(c, a).layers].sort()).toEqual(['print', 'shoot']);
    expect(Object.keys(delta(a, a).delta)).toHaveLength(0);
  });

  it('print exposure is 2^-stops, clamped', () => {
    expect(printExposure(0)).toBe(1);
    expect(printExposure(-10)).toBe(20);
    expect(printExposure(10)).toBe(0.05);
  });

  it('a legacy sidecar (no method) sends no auto_exposure_method', () => {
    const legacy = decodeFilmParams({ ...FILM_PARAMS_DEFAULT, autoExposureMethod: undefined });
    expect(legacy.autoExposureMethod).toBeNull();
    expect('auto_exposure_method' in fullDelta(legacy)).toBe(false);
    expect(aeMethodOf(legacy)).toBe('legacy');
    expect(aeMethodOf(applyAEMethod(legacy, 'custom'))).toBe('custom');
    expect(aeMethodOf(applyAEMethod(legacy, 'center'))).toBe('center');
  });

  it('decodes a sparse sidecar with defaults for the newer fields', () => {
    const p = decodeFilmParams({ filmStock: 'kodak_gold_200', printStock: 'x', autoExposureMethod: 'balanced', effects: { grain: 1.5 } });
    expect(p.filmStock).toBe('kodak_gold_200');
    expect(p.effects.grain).toBe(1.5);
    expect(p.effects.halation).toBe(1);
    expect(p.contrastMask.scale).toBe(0.03);
  });

  it('derives the long edge from the side and the photograph', () => {
    expect(filmFormatMM('short', 24, 1.5)).toBeCloseTo(36);
    expect(filmFormatMM('long', 36, 1.5)).toBe(36);
    expect(filmFormatMM('short', 56, 1)).toBe(56);
    expect(filmFormatMM('short', 56, 70 / 56)).toBeCloseTo(70);
  });

  it('sends the path detail the engine already had but no panel exposed', () => {
    const names = new Set(wire(FILM_PARAMS_DEFAULT, ALL_FEATURES).map((f) => f.name));
    for (const n of ['camera_filter', 'lens_blur_um', 'density_curve_gamma', 'overscan_carrier',
      'scanner_white_correction', 'scanner_black_correction', 'scanner_lens_blur'])
      expect(names.has(n), n).toBe(true);
    const w = new Map(wire({ ...FILM_PARAMS_DEFAULT, cameraFilter: 'w21', lensBlurUm: 900,
      densityCurveGamma: 40, scannerLensBlur: 99, scannerWhiteCorrection: true }, ALL_FEATURES)
      .map((f) => [f.name, f.value]));
    expect(w.get('camera_filter')).toBe('w21');
    expect(w.get('lens_blur_um')).toBe(200);
    expect(w.get('density_curve_gamma')).toBe(4);
    expect(w.get('scanner_lens_blur')).toBe(20);
    expect(w.get('scanner_white_correction')).toBe(true);
  });

  it('drops a filter or carrier name the host would refuse', () => {
    const p = decodeFilmParams({ ...FILM_PARAMS_DEFAULT, cameraFilter: 'w99', overscanCarrier: 'cardboard' });
    expect([p.cameraFilter, p.overscanCarrier]).toEqual(['', 'none']);
  });
  it('sends the scan unsharp mask under the print layer, off by default', () => {
    const rows = new Map(wire(FILM_PARAMS_DEFAULT).map((f) => [f.name, f]));
    expect(rows.get('scanner_unsharp_amount')?.value).toBe(0);
    expect(rows.get('scanner_unsharp_sigma')?.value).toBe(0.7);
    expect(rows.get('scanner_unsharp_amount')?.layer).toBe('print');
    const raised = new Map(wire({ ...FILM_PARAMS_DEFAULT, scanUnsharpAmount: 0.5,
      scanUnsharpSigma: 1.2 }).map((f) => [f.name, f]));
    expect(raised.get('scanner_unsharp_amount')?.value).toBe(0.5);
    expect(raised.get('scanner_unsharp_sigma')?.value).toBe(1.2);
  });

  it('sends the halation renormalise under the shoot layer, off in the product', () => {
    const rows = new Map(wire(FILM_PARAMS_DEFAULT).map((f) => [f.name, f]));
    expect(rows.get('halation_renormalize')?.value).toBe(false);
    expect(rows.get('halation_renormalize')?.layer).toBe('shoot');
    const on = new Map(wire({ ...FILM_PARAMS_DEFAULT, halationRenormalize: true })
      .map((f) => [f.name, f]));
    expect(on.get('halation_renormalize')?.value).toBe(true);
  });

  it('defaults new photos to kodak_portra_endura while keeping existing saved supra sidecars intact', () => {
    expect(FILM_PARAMS_DEFAULT.filmStock).toBe('kodak_portra_400');
    expect(FILM_PARAMS_DEFAULT.printStock).toBe('kodak_portra_endura');
    expect(decodeFilmParams({ filmStock: 'kodak_portra_400', printStock: 'kodak_supra_endura' }).printStock)
      .toBe('kodak_supra_endura');
  });

  it('gates EDR on shipped print papers to their calibrated film stock', () => {
    const withEdr = { ...FILM_PARAMS_DEFAULT, extendedDynamicRange: true };
    expect(effectiveEDR({ ...withEdr, filmStock: 'kodak_portra_400', printStock: 'kodak_2383' })).toBe(true);
    expect(effectiveEDR({ ...withEdr, filmStock: 'kodak_vision3_50d', printStock: 'kodak_2383' })).toBe(false);
    expect(effectiveEDR({ ...withEdr, filmStock: 'fujifilm_pro_400h', printStock: 'fujifilm_crystal_archive_typeii' })).toBe(false);
    expect(fullDelta({ ...withEdr, filmStock: 'kodak_vision3_50d', printStock: 'kodak_2383' }, ALL_FEATURES).extended_dynamic_range).toBe(false);
  });

  it('sends scanner_model and scanner_amount on print layer with safe defaults', () => {
    const rows = new Map(wire(FILM_PARAMS_DEFAULT).map((f) => [f.name, f]));
    expect(rows.get('scanner_model')?.value).toBe('off');
    expect(rows.get('scanner_model')?.layer).toBe('print');
    expect(rows.get('scanner_amount')?.value).toBe(1);
    expect(rows.get('scanner_amount')?.layer).toBe('print');
    expect(decodeFilmParams({ scannerModel: 'frontier_sp3000', scannerAmount: 0.45 }).scannerModel).toBe('frontier_sp3000');
    expect(decodeFilmParams({ scannerModel: 'frontier_sp3000', scannerAmount: 0.45 }).scannerAmount).toBeCloseTo(0.45);
    expect(decodeFilmParams({ scannerModel: 'bogus_scanner', scannerAmount: 4 }).scannerModel).toBe('off');
    expect(decodeFilmParams({ scannerAmount: 4 }).scannerAmount).toBe(1);
    expect(decodeFilmParams({ scannerAmount: -2 }).scannerAmount).toBe(0);
  });

});
