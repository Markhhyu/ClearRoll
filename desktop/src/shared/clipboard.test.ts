import { describe, expect, it } from 'vitest';
import { applyClip, clipChanges, GROUP_PATHS, type SettingsClip, CLIPBOARD_GROUPS, DEFAULT_CLIPBOARD_GROUPS } from './clipboard';
import { createDodgeBurnLayer, createLocalAdjustment } from './localAdjust';
import { decodeSidecar, encodeSidecar, newSidecar, type Sidecar } from './sidecar';

describe('settings clipboard', () => {
  it('keeps film bypass per photograph even when every settings group is copied', () => {
    const source = { ...newSidecar(), noFilm: true }, target = newSidecar();
    const clip = { groups: [...CLIPBOARD_GROUPS], settings: source, sourceName: 'bypass' };
    expect(applyClip(clip, target).noFilm).toBe(false);
    expect(clipChanges(clip, target)).toBe(false);
    expect(applyClip({ ...clip, settings: target }, source).noFilm).toBe(true);
  });
  const src = newSidecar();
  src.params = { ...src.params, filmStock: 'kodak_gold_200', printBrightnessStops: 1, grainActive: false };
  src.geometry = { ...src.geometry, quarterTurns: 1 };
  it('writes only the ticked groups, never geometry', () => {
    const out = applyClip({ groups: ['filmAndPaper'], settings: src, sourceName: 'a' }, newSidecar());
    expect(out.params.filmStock).toBe('kodak_gold_200');
    expect(out.params.printBrightnessStops).toBe(0);
    expect(out.params.grainActive).toBe(true);
    expect(out.geometry.quarterTurns).toBe(0);
  });
  const film = { id: 'org.example.film', version: '1.0.0' };
  const paper = { id: 'org.example.paper', version: '2.0.0' };
  const border = { id: 'org.example.border', version: '1.0.0' };
  const preset = { id: 'org.example.preset', version: '1.0.0' };
  it('copies exact film and paper pins even when stock ids are unchanged', () => {
    const source = { ...newSidecar(), packs: { film, print: paper } };
    const target = { ...newSidecar(), packs: { film: { ...film, version: '2.0.0' }, border, preset } };
    const clip = { groups: ['filmAndPaper'] as const, settings: source, sourceName: 'packed' };
    const typedClip = { ...clip, groups: [...clip.groups] };
    expect(clipChanges(typedClip, target)).toBe(true);
    const out = applyClip(typedClip, target);
    expect(out.packs).toEqual({ film, print: paper, border, preset });
    expect(out.packs?.film).not.toBe(film);
    expect(clipChanges(typedClip, out)).toBe(false);
  });
  it('clears each absent pin instead of applying a built-in through old pack roots', () => {
    const source = { ...newSidecar(), packs: { print: paper } };
    const target = { ...newSidecar(), packs: { film, print: { ...paper, version: '1.0.0' }, border, preset } };
    expect(applyClip({ groups: ['filmAndPaper'], settings: source, sourceName: 'one pin' }, target).packs)
      .toEqual({ print: paper, border, preset });
    expect(applyClip({ groups: ['filmAndPaper'], settings: newSidecar(), sourceName: 'built-in' }, target).packs)
      .toEqual({ border, preset });
    expect(applyClip({ groups: ['filmAndPaper'], settings: newSidecar(), sourceName: 'built-in' },
      { ...newSidecar(), packs: { film, print: paper } }).packs).toBeUndefined();
    expect(applyClip({ groups: ['development', 'exposure'], settings: newSidecar(), sourceName: 'development' }, target).packs)
      .toBe(target.packs);
  });
  it('reports a no-op', () => {
    expect(clipChanges({ groups: ['printEffects'], settings: src, sourceName: 'a' }, newSidecar())).toBe(false);
    expect(clipChanges({ groups: ['exposure'], settings: src, sourceName: 'a' }, newSidecar())).toBe(true);
  });
  it('copies Scene Placement intent and leaves a fresh identity until the target is fitted', () => {
    const source = structuredClone(src);
    source.params.sceneLatitude = { ...source.params.sceneLatitude, active: true, highlightPullBack: 4, shadowPullBack: 1,
      highlightKnee: -3, highlightRoom: 7, shadowKnee: -1, shadowRoom: 4 };
    const out = applyClip({ groups: ['scenePlacement'], settings: source, sourceName: 'a' }, newSidecar());
    expect(out.placementNeedsFit).toBe(true);
    expect(out.params.sceneLatitude).toMatchObject({ active: false, highlightPullBack: 4, shadowPullBack: 1,
      highlightRoom: 0, shadowRoom: 0, highlightKnee: 2, shadowKnee: -2 });
    expect(source.params.sceneLatitude.highlightRoom).toBe(7);
  });

  it('includes postGrade and scannerAndMask by default while keeping localMasks, geometry, and framing opt-in', () => {
    expect(DEFAULT_CLIPBOARD_GROUPS).toContain('postGrade');
    expect(DEFAULT_CLIPBOARD_GROUPS).toContain('scannerAndMask');
    expect(DEFAULT_CLIPBOARD_GROUPS).not.toContain('localMasks');
    expect(DEFAULT_CLIPBOARD_GROUPS).not.toContain('geometry');
    expect(DEFAULT_CLIPBOARD_GROUPS).not.toContain('framing');
  });

  it('copies global postGrade adjustments without overwriting target local masks', () => {
    const source = newSidecar();
    source.adjustments = {
      ...source.adjustments,
      exposure: 1.4,
      contrast: 22,
      temperature: 12,
      tint: -6,
      saturation: 15,
      highlights: -30,
      shadows: 25,
      blackPoint: 5,
      whitePoint: -4,
      vignette: { amount: 0.35, midpoint: 40 },
      colorBalance: { ...source.adjustments.colorBalance, highlights: { hue: 40, saturation: 0.2, luminance: 0.1 } },
      local: [{ ...createLocalAdjustment('radial'), id: 'src-mask', exposure: 1 }],
    };
    const target = newSidecar();
    const targetLocal = [{ ...createLocalAdjustment('linear'), id: 'tgt-mask', exposure: -0.5 }];
    target.adjustments = { ...target.adjustments, local: targetLocal };

    const clip = { groups: ['postGrade'] as const, settings: source, sourceName: 'grade' };
    const typed = { ...clip, groups: [...clip.groups] };
    expect(clipChanges(typed, target)).toBe(true);
    const out = applyClip(typed, target);
    expect(out.adjustments.exposure).toBe(1.4);
    expect(out.adjustments.contrast).toBe(22);
    expect(out.adjustments.vignette).toEqual({ amount: 0.35, midpoint: 40 });
    expect(out.adjustments.colorBalance.highlights).toEqual({ hue: 40, saturation: 0.2, luminance: 0.1 });
    expect(out.adjustments.local).toEqual(targetLocal);
    expect(clipChanges(typed, out)).toBe(false);
  });

  const lut = { id: 'org.example.look', version: '2.0.0' };
  const pv2 = () => ({ ...newSidecar(), processVersion: 2 as const });
  const grade = (settings: Sidecar): SettingsClip => ({ groups: ['postGrade'], settings, sourceName: 'grade' });

  it('includes every global adjustment in postGrade, including optional look pins', () => {
    const keys = Object.keys({ ...newSidecar().adjustments, lookLut: undefined }).filter((k) => k !== 'local' && k !== 'dodgeBurn');
    expect([...GROUP_PATHS.postGrade].sort()).toEqual(keys.map((k) => 'adjustments.' + k).sort());
  });

  it('keeps optical exposure separate from global grading and local masks', () => {
    const source = newSidecar();
    source.adjustments = { ...source.adjustments, dodgeBurn: [{ ...createDodgeBurnLayer('linear'), ev: 1 }] };
    const target = newSidecar();
    const clip = grade(source);
    expect(clipChanges(clip, target)).toBe(false);
    expect(applyClip({ ...clip, groups: ['postGrade', 'localMasks'] }, target).adjustments.dodgeBurn).toEqual([]);
    expect(applyClip({ ...clip, groups: ['printDodgeBurn'] }, target).adjustments.dodgeBurn)
      .toEqual(source.adjustments.dodgeBurn);
  });

  it('detects and copies all 24 HSL values independently of local masks', () => {
    const source = newSidecar();
    const band = (n: number) => Array.from({ length: 8 }, (_, i) => i + n);
    const hsl = { hue: band(-15), sat: band(12), lum: band(64) };
    source.adjustments = { ...source.adjustments, hsl };
    const target = newSidecar();
    const clip = grade(source);
    expect(clipChanges(clip, target)).toBe(true);
    const out = applyClip(clip, target);
    expect(out.adjustments.hsl).toEqual(hsl);
    expect(out.adjustments.hsl.hue).not.toBe(hsl.hue);
    expect(clipChanges(clip, out)).toBe(false);
    expect(applyClip(grade(target), out).adjustments.hsl).toEqual(target.adjustments.hsl);
  });

  it.each([0, 37])('pastes a PV2 look at %i percent with its exact dependency and clears it on reset', (strength) => {
    const source = pv2();
    const lookLut = { ...lut, strength };
    source.adjustments = { ...source.adjustments, lookLut };
    const target = { ...pv2(), packs: { border, preset } };
    const clip = grade(source);
    expect(clipChanges(clip, target)).toBe(true);
    const out = applyClip(clip, target);
    expect(out.adjustments.lookLut).toEqual(lookLut);
    expect(out.adjustments.lookLut).not.toBe(lookLut);
    expect(out.packs).toEqual({ border, preset, lut });
    expect(target.packs).toEqual({ border, preset });
    const reopened = decodeSidecar(encodeSidecar(out));
    expect(reopened.adjustments.lookLut).toEqual(lookLut);
    expect(clipChanges(clip, reopened)).toBe(false);
    expect(clipChanges(grade(pv2()), reopened)).toBe(true);
    const cleared = applyClip(grade(pv2()), reopened);
    expect(cleared.packs).toEqual({ border, preset });
    expect(decodeSidecar(encodeSidecar(cleared)).adjustments.lookLut).toBeUndefined();
    expect(clipChanges(grade(pv2()), cleared)).toBe(false);
  });

  it('keeps LUTs out of cross-version and local-only pastes and leaves legacy metadata inert', () => {
    const source = pv2();
    source.adjustments = { ...source.adjustments, lookLut: { ...lut, strength: 76 } };
    const legacy = { ...newSidecar(), packs: { lut } };
    expect(clipChanges(grade(source), legacy)).toBe(false);
    expect(clipChanges(grade(legacy), source)).toBe(false);
    expect(clipChanges({ ...grade(source), groups: ['localMasks'] }, pv2())).toBe(false);
    const metadata = { ...pv2(), packs: { lut } };
    expect(applyClip(grade(metadata), pv2()).adjustments.lookLut).toBeUndefined();
    expect(applyClip(grade(pv2()), metadata).packs).toEqual({ lut });
    expect(clipChanges(grade(pv2()), pv2())).toBe(false);
  });

  it('does not revive a cleared LUT when later groups update pack references', () => {
    const target = { ...pv2(), packs: { lut } };
    target.adjustments = { ...target.adjustments, lookLut: { ...lut, strength: 80 } };
    const out = applyClip({ ...grade(pv2()), groups: ['postGrade', 'filmAndPaper', 'framing'] }, target);
    expect(out.packs).toBeUndefined();
    expect(encodeSidecar(out).packs).toBeUndefined();
  });

  it('copies localMasks, scannerAndMask, geometry, and framing only when ticked', () => {
    const source = newSidecar();
    source.params = {
      ...source.params,
      scannerModel: 'noritsu_hs1800',
      scannerAmount: 0.75,
      scanUnsharpAmount: 0.6,
      enlargerCallierQ: 1.3,
      contrastMask: { ...source.params.contrastMask, active: true, highlights: 0.4 },
      filmEdge: { ...source.params.filmEdge, active: true, format: '120_6x7' },
      dateBack: { ...source.params.dateBack, active: true, text: '99 12 31' },
    };
    source.adjustments = {
      ...source.adjustments,
      local: [{ ...createLocalAdjustment('radial'), id: 'm1', exposure: 0.8 }],
    };
    source.geometry = { ...source.geometry, quarterTurns: 2, angle: 1.5 };
    source.border = 'copper';
    source.instant = { captionEnabled: true, captionText: 'Tokyo', development: 0.9, gloss: 0.2 };
    source.packs = { border: { id: 'org.example.border', version: '2.0.0' } };

    const target = newSidecar();
    const outScan = applyClip({ groups: ['scannerAndMask'], settings: source, sourceName: 's' }, target);
    expect(outScan.params.scannerModel).toBe('noritsu_hs1800');
    expect(outScan.params.contrastMask.active).toBe(true);
    expect(outScan.geometry.quarterTurns).toBe(0);
    expect(outScan.border).toBeUndefined();

    const outLocal = applyClip({ groups: ['localMasks'], settings: source, sourceName: 's' }, target);
    expect(outLocal.adjustments.local).toHaveLength(1);
    expect(outLocal.adjustments.local?.[0]?.id).toBe('m1');

    const outGeom = applyClip({ groups: ['geometry'], settings: source, sourceName: 's' }, target);
    expect(outGeom.geometry).toEqual(source.geometry);

    const outFrame = applyClip({ groups: ['framing'], settings: source, sourceName: 's' }, target);
    expect(outFrame.params.filmEdge.active).toBe(true);
    expect(outFrame.params.dateBack.text).toBe('99 12 31');
    expect(outFrame.border).toBe('copper');
    expect(outFrame.instant).toEqual(source.instant);
    expect(outFrame.packs?.border).toEqual({ id: 'org.example.border', version: '2.0.0' });
    expect(clipChanges({ groups: ['framing'], settings: source, sourceName: 's' }, outFrame)).toBe(false);
  });
});
