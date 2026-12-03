import { describe, expect, it } from 'vitest';
import { applyClip, clipChanges, CLIPBOARD_GROUPS } from './clipboard';
import { newSidecar } from './sidecar';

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
});
