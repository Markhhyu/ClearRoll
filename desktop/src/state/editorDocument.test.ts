import { expect, it } from 'vitest';
import { createDodgeBurnLayer, createLocalAdjustment } from '@shared/localAdjust';
import { decodeSidecar, restorePhotoSnapshot } from '@shared/sidecar';
import { encodeSidecar } from './editorDocument';

it('keeps opaque local and print layers when an open-time repair saves a claimed target', () => {
  const masks = { local: [{ unknown: 5 }], dodgeBurn: [{ kind: 'later', payload: [1, 2] }] };
  const input = { adjustments: { exposure: 0.375, ...masks }, sentinel: 6 };
  const original = structuredClone(input);
  const s = decodeSidecar(input);
  expect(s.adjustments.local).toEqual([]);
  expect(encodeSidecar({ ...s, state: 'processed' })).toMatchObject(original);
  expect(input).toEqual(original);
});

it('restores top and active opaque arrays independently without changing a sibling or a snapshot', () => {
  const top = { local: [{ unknown: 5 }], dodgeBurn: [{ unknown: 6 }] };
  const inner = { local: [{ unknown: 7 }], dodgeBurn: [{ unknown: 8 }] };
  const sibling = { id: 'peer', name: 'Peer', recipe: { adjustments: { local: [{ unknown: 9 }] } } };
  const snapshot = { id: 'opaque', extra: 'keep' };
  const raw = { adjustments: top, activeVariantId: 'self',
    variants: [sibling, { id: 'self', recipe: { adjustments: inner } }], snapshots: [snapshot] };
  const s = decodeSidecar(raw);
  const out = encodeSidecar({ ...s, adjustments: { ...s.adjustments, exposure: 0.5 } });
  expect(out).toMatchObject({ adjustments: top, variants: [sibling, { recipe: { adjustments: inner } }], snapshots: [snapshot] });
  expect(encodeSidecar(decodeSidecar(out))).toMatchObject({ adjustments: top, variants: [sibling, { recipe: { adjustments: inner } }] });
});

it('does not resurrect removed layers or replace a new layer with the original on save', () => {
  const local = createLocalAdjustment('linear');
  const burn = createDodgeBurnLayer('linear');
  const s = decodeSidecar({ adjustments: { local: [local], dodgeBurn: [burn] } });
  const cleared = encodeSidecar({ ...s, adjustments: { ...s.adjustments, local: [], dodgeBurn: [] } });
  expect(cleared.adjustments).toMatchObject({ local: [] });
  expect(cleared.adjustments).not.toHaveProperty('dodgeBurn');
  const changed = { ...local, id: 'changed' };
  expect(encodeSidecar({ ...s, adjustments: { ...s.adjustments, local: [changed] } }))
    .toMatchObject({ adjustments: { local: [changed] } });
});

it('keeps unknown keys on valid layers while editing only the other list', () => {
  const local = { ...createLocalAdjustment('linear'), future: { value: 7 } };
  const burn = { ...createDodgeBurnLayer('linear'), future: true };
  const s = decodeSidecar({ adjustments: { local: [local], dodgeBurn: [burn] } });
  const dark = encodeSidecar({ ...s, adjustments: { ...s.adjustments, local: [] } });
  expect(dark.adjustments).toMatchObject({ local: [], dodgeBurn: [burn] });
  const light = encodeSidecar({ ...s, adjustments: { ...s.adjustments, dodgeBurn: [] } });
  expect(light.adjustments).toMatchObject({ local: [local] });
  expect(light.adjustments).not.toHaveProperty('dodgeBurn');
});

it('matches generated ids only at recognized positions when saving legacy masks', () => {
  const local = [{ kind: 'linear', future: 7 }, { unknown: 5 }];
  const dodgeBurn = [{ unknown: 4 }, { kind: 'linear', future: 6 }];
  const s = decodeSidecar({ adjustments: { local, dodgeBurn } });
  expect(encodeSidecar(s)).toMatchObject({ adjustments: { local, dodgeBurn } });
  expect(encodeSidecar({ ...s, adjustments: { ...s.adjustments, local: [] } }))
    .toMatchObject({ adjustments: { local: [], dodgeBurn } });
});

it('keeps empty and absent active masks distinct from nonempty root masks on unrelated edits', () => {
  const top = { local: [createLocalAdjustment('linear')], dodgeBurn: [createDodgeBurnLayer('linear')] };
  for (const inner of [{ local: [] }, { dodgeBurn: [] }]) {
    const s = decodeSidecar({ adjustments: top, activeVariantId: 'self',
      variants: [{ id: 'self', name: 'Self', recipe: { adjustments: inner } }] });
    const out = encodeSidecar({ ...s, adjustments: { ...s.adjustments, exposure: 0.5 } });
    const active = (out.variants as { recipe: { adjustments: Record<string, unknown> } }[])[0]!.recipe.adjustments;
    expect(out.adjustments).toMatchObject(top);
    expect(active).toMatchObject(inner);
    expect(active).not.toHaveProperty('local' in inner ? 'dodgeBurn' : 'local');
  }
});

it('uses the restored snapshot instead of reviving the prior masks on a different variant', () => {
  const old = { local: [createLocalAdjustment('linear')], dodgeBurn: [createDodgeBurnLayer('linear')] };
  const input = decodeSidecar({ adjustments: {}, activeVariantId: 'a',
    variants: [{ id: 'a', name: 'A', recipe: {} }, { id: 'b', name: 'B', recipe: { adjustments: old } }],
    snapshots: [{ id: 'clean', name: 'Clean', createdAt: '2026-01-01T00:00:00Z', variantId: 'b',
      recipe: { adjustments: { local: [], dodgeBurn: [] } } }] });
  const restored = restorePhotoSnapshot(input, 'clean')!;
  const out = encodeSidecar(restored);
  expect(out.activeVariantId).toBe('b');
  const inner = (out.variants as { recipe: { adjustments: unknown } }[])[1]!.recipe.adjustments;
  expect(inner).toEqual(out.adjustments);
  expect(inner).toMatchObject({ local: [] });
  expect(inner).not.toHaveProperty('dodgeBurn');
});

it('keeps an opaque snapshot on both views when restoring the current variant', () => {
  const layers = { local: [{ unknown: 42 }], dodgeBurn: [{ kind: 'later', payload: [7] }] };
  const input = decodeSidecar({ adjustments: {}, activeVariantId: 'a',
    variants: [{ id: 'a', name: 'A', recipe: {} }],
    snapshots: [{ id: 'opaque', name: 'Opaque', createdAt: '2026-01-01T00:00:00Z', variantId: 'a',
      recipe: { adjustments: layers } }] });
  const restored = restorePhotoSnapshot(input, 'opaque')!;
  expect(encodeSidecar(restored)).toMatchObject({
    adjustments: layers, variants: [{ recipe: { adjustments: layers } }], snapshots: [{ recipe: { adjustments: layers } }],
  });
});
