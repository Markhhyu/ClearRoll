import { expect, it } from 'vitest';
import { decodeSidecar, type Sidecar } from './sidecar';
import { previewStyle, project, safeSource } from './recipeProjection';

const versions = [1, 2];
const identity = (s: Sidecar) => s;
const clip = (s: Sidecar) => ({ settings: s, groups: ['postGrade'] as ['postGrade'], sourceName: 'A' });

it('previews only curves without arming a look, changing the grade switch or replacing local work', () => {
  const raw = {
    state: { processed: {} }, processVersion: 2,
    adjustments: { exposure: -1, enabled: false, local: [{ future: true }], tint: 5 },
    _spkRevision: { key: 'own' },
  };
  const source = decodeSidecar({ adjustments: { exposure: 2 } });
  source.adjustments = { ...source.adjustments, curves: {
    ...source.adjustments.curves, rgb: { points: [[0, 0], [0.5, 0.8], [1, 1]] },
  } };
  const before = structuredClone(raw);
  const result = previewStyle(source, decodeSidecar(raw), versions, ['curves']);
  expect(result).toEqual({ ...raw, state: { stale: {} },
    adjustments: { ...raw.adjustments, curves: source.adjustments.curves } });
  expect(raw).toEqual(before);
  expect(() => project(clip(source), decodeSidecar(raw), versions, identity)).toThrow();
});

it('compares the active row to its own baseline without dirtying the unchanged parent', () => {
  const source = decodeSidecar({ adjustments: { exposure: 0.5 } });
  const sibling = { id: 'other', recipe: { future: true } };
  const active = { id: 'own', recipe: { adjustments: { exposure: 0, local: [{ unknown: 3 }] }, state: { processed: {} } } };
  const raw = { adjustments: { exposure: 0.5 }, activeVariantId: 'own', variants: [sibling, active],
    state: { processed: {} }, snapshots: [{ unknown: 3, recipe: active.recipe }] };
  expect(project(clip(source), decodeSidecar(raw), versions, identity)).toEqual({ ...raw, variants: [
    sibling, { id: 'own', recipe: { adjustments: { ...active.recipe.adjustments, exposure: 0.5 }, state: { stale: {} } } },
  ] });
});

it('checks incompatibilities before and after a partial edit', () => {
  const di = { params: { digitalIntermediate: true } };
  const pv2 = decodeSidecar({ processVersion: 2 });
  expect(safeSource(pv2, versions, true)).toBe(false);
  expect(safeSource(decodeSidecar({ ...di, processVersion: 2 }), versions)).toBe(false);
  expect(() => project({ ...clip(decodeSidecar(di)), groups: ['filmAndPaper'] }, pv2, versions, identity)).toThrow();
  const bad = { id: 'bad', recipe: { ...di, processVersion: 2 } };
  expect(safeSource(decodeSidecar({ variants: [bad] }), versions)).toBe(false);
});

it('allows a confirmed live curve edit to differ from its saved points', () => {
  const source = decodeSidecar({ adjustments: { curves: { rgb: { points: [[0, 0], [1, 1]] } } } });
  source.adjustments = { ...source.adjustments, curves: {
    ...source.adjustments.curves, rgb: { points: [[0, 0], [0.4, 0.7], [1, 1]] },
  } };
  expect(project(clip(source), decodeSidecar({}), versions, identity)).toMatchObject({
    adjustments: { curves: source.adjustments.curves },
  });
});

it('guards malformed source versions even when the decoder would use a current schema', () => {
  for (const schemaVersion of [0, false, '2', null, 1.5]) {
    const active = { id: 'selected', recipe: { schemaVersion } };
    expect(safeSource(decodeSidecar({ variants: [active] }), versions)).toBe(false);
  }
});

it('does not remove an unknown legacy crop extension when applying geometry', () => {
  const source = decodeSidecar({ geometry: { quarterTurns: 2 } });
  const target = decodeSidecar({ crop: { x: 0, y: 0, width: 1, height: 1, legacyData: 7 } });
  expect(() => project({ ...clip(source), groups: ['geometry'] }, target, versions, identity)).toThrow();
  expect(target.raw.crop).toMatchObject({ legacyData: 7 });
});
