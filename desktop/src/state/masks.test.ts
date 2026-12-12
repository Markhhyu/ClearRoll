import { expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT, withDodgeBurn } from '@shared/adjustments';
import { createDodgeBurnLayer, createLocalAdjustment, type DodgeBurnLayer, type LocalAdjustment } from '@shared/localAdjust';
import {
  createMaskActions,
  dodgeBurnCanvasVisible,
  hasDrawableMask,
  MASK_INITIAL,
  maskLayers,
  maskTargetOf,
  patchMaskLayer,
  resolveCanvasMasks,
} from './masks';

it('switches mask tools without keeping compare active or clearing the wrong mask', () => {
  let state = { ...MASK_INITIAL, showingOriginal: true, comparing: true };
  const choose = vi.fn();
  const actions = createMaskActions({
    get: () => state,
    set: (patch) => { state = { ...state, ...patch }; },
    selectTool: choose,
  });
  actions.editShapeMask('radial');
  expect(state).toEqual({ ...MASK_INITIAL, shapeMaskId: 'radial', selectedMaskId: 'radial', showingOriginal: false, comparing: false });
  actions.editBrushMask('brush');
  actions.editShapeMask(null);
  expect(state).toMatchObject({ shapeMaskId: null, brushMaskId: 'brush' });
  expect(choose).toHaveBeenCalledTimes(2);
  actions.clearMaskEditing();
  expect(state).toMatchObject({ ...MASK_INITIAL, selectedMaskId: 'brush' });
});

it('keeps the dodge/burn brush mode in the session, not on a layer', () => {
  let state = { ...MASK_INITIAL };
  const actions = createMaskActions({
    get: () => state,
    set: (patch) => { state = { ...state, ...patch }; },
    selectTool: vi.fn(),
  });
  expect(state.dodgeBrushErase).toBe(false);
  actions.setDodgeBrushErase(true);
  expect(state.dodgeBrushErase).toBe(true);
  actions.setDodgeBrushErase(false);
  expect(state.dodgeBrushErase).toBe(false);
});

const local = (id: string, kind: LocalAdjustment['kind'] = 'radial'): LocalAdjustment =>
  ({ ...createLocalAdjustment(kind), id });
const dodge = (id: string, kind: DodgeBurnLayer['kind'] = 'radial', ev = 1): DodgeBurnLayer =>
  ({ ...createDodgeBurnLayer(kind), id, ev });

const document = (localLayers: LocalAdjustment[], dodgeLayers: DodgeBurnLayer[]) => ({
  ...ADJUSTMENTS_DEFAULT,
  local: localLayers,
  dodgeBurn: dodgeLayers,
});

it('resolves the canvas handles exactly as before for local masks', () => {
  const a = document([local('local-a'), local('local-b'), local('brush-b', 'brush')], []);
  // A selected layer wins, even when it is not the first one.
  expect(resolveCanvasMasks(a, { shapeMaskId: 'local-b', brushMaskId: null, selectedMaskId: 'local-b' }, { dodgeBurnVisible: true }))
    .toEqual({
      shapeMask: a.local![1], shapeTarget: 'local',
      brushMask: null, brushTarget: 'local',
      overlayMask: a.local![1],
    });
  // With no selection the first local mask is drawn, as it always was.
  expect(resolveCanvasMasks(a, { shapeMaskId: null, brushMaskId: null, selectedMaskId: null }, { dodgeBurnVisible: false }).overlayMask)
    .toBe(a.local![0]);
  // kind is part of the contract: a brush id never becomes a shape handle.
  expect(resolveCanvasMasks(a, { shapeMaskId: 'brush-b', brushMaskId: null, selectedMaskId: null }, { dodgeBurnVisible: true }).shapeMask)
    .toBeNull();
  expect(resolveCanvasMasks(a, { shapeMaskId: null, brushMaskId: 'brush-b', selectedMaskId: null }, { dodgeBurnVisible: true }).brushMask)
    .toBe(a.local![2]);
});

it('draws dodge/burn handles and the O overlay only where the print stage can run', () => {
  const a = document([local('local-a')], [dodge('dodge-a'), dodge('dodge-brush', 'brush')]);
  const ids = { shapeMaskId: 'dodge-a', brushMaskId: 'dodge-brush', selectedMaskId: 'dodge-a' };

  // PV2 + capability: the dodge/burn layer is a first-class canvas citizen.
  const visible = resolveCanvasMasks(a, ids, { dodgeBurnVisible: true });
  expect(visible.shapeMask).toBe(a.dodgeBurn![0]);
  expect(visible.shapeTarget).toBe('dodgeBurn');
  expect(visible.brushMask).toBe(a.dodgeBurn![1]);
  expect(visible.brushTarget).toBe('dodgeBurn');
  expect(visible.overlayMask).toBe(a.dodgeBurn![0]);

  // PV1, a host without the capability, or no film: no handles, and the overlay
  // stays empty instead of falling back to a local mask nobody selected.
  const hidden = resolveCanvasMasks(a, ids, { dodgeBurnVisible: false });
  expect(hidden.shapeMask).toBeNull();
  expect(hidden.brushMask).toBeNull();
  expect(hidden.overlayMask).toBeNull();
  // An unselected document still shows its first local mask.
  expect(resolveCanvasMasks(a, { shapeMaskId: null, brushMaskId: null, selectedMaskId: null }, { dodgeBurnVisible: false }).overlayMask)
    .toBe(a.local![0]);
});

it('gates the dodge/burn canvas on PV2, the host capability and film being on', () => {
  expect(dodgeBurnCanvasVisible({ processVersion: 1, viewOptions: ['optical_dodge_burn'], noFilm: false })).toBe(false);
  expect(dodgeBurnCanvasVisible({ processVersion: 2, viewOptions: undefined, noFilm: false })).toBe(false);
  expect(dodgeBurnCanvasVisible({ processVersion: 2, viewOptions: ['no_film'], noFilm: false })).toBe(false);
  expect(dodgeBurnCanvasVisible({ processVersion: 2, viewOptions: ['optical_dodge_burn'], noFilm: true })).toBe(false);
  expect(dodgeBurnCanvasVisible({ processVersion: 2, viewOptions: ['optical_dodge_burn'], noFilm: false })).toBe(true);
});

it('knows where a mask layer lives and patches only that list', () => {
  const a = document([local('local-a')], [dodge('dodge-a', 'linear')]);
  expect(maskLayers(a).map((layer) => layer.id)).toEqual(['local-a', 'dodge-a']);
  expect(maskTargetOf(a, 'dodge-a')).toBe('dodgeBurn');
  expect(maskTargetOf(a, 'local-a')).toBe('local');
  expect(maskTargetOf(a, 'missing')).toBe('local');
  expect(hasDrawableMask(ADJUSTMENTS_DEFAULT)).toBe(false);
  expect(hasDrawableMask(document([], [dodge('dodge-only')]))).toBe(true);

  const moved = patchMaskLayer(a, 'dodgeBurn', 'dodge-a', { x0: 0.2, x1: 0.7 });
  expect(moved.dodgeBurn![0]).toMatchObject({ id: 'dodge-a', ev: 1, x0: 0.2, x1: 0.7 });
  expect(moved.local).toBe(a.local);
  const shaped = patchMaskLayer(a, 'local', 'local-a', { cx: 0.3 });
  expect(shaped.local![0]!.cx).toBe(0.3);
  expect(shaped.dodgeBurn).toBe(a.dodgeBurn);
});

it('appends a brush stroke to the layer as it is stored right now', () => {
  const a = document([], [dodge('dodge-brush', 'brush')]);
  const stroke = { points: [[0.1, 0.2] as [number, number]], radius: 0.04, feather: 0.5 };
  const first = patchMaskLayer(a, 'dodgeBurn', 'dodge-brush', (layer) => ({ strokes: [...(layer.strokes ?? []), stroke] }));
  const second = patchMaskLayer(first, 'dodgeBurn', 'dodge-brush', (layer) => ({
    strokes: [...(layer.strokes ?? []), { ...stroke, erase: true }],
  }));
  expect(second.dodgeBurn![0]!.strokes).toHaveLength(2);
  expect(second.dodgeBurn![0]!.strokes![1]).toMatchObject({ erase: true });
  // The stroke keeps the layer's own field: nothing is invented or dropped.
  expect(second.dodgeBurn![0]!.ev).toBe(1);
});

it('leaves the list alone for an unknown id, and the removal path drops the key', () => {
  const a = document([], [dodge('dodge-gone')]);
  const untouched = patchMaskLayer(a, 'dodgeBurn', 'nobody', { cx: 0.9 });
  expect(untouched.dodgeBurn![0]!.cx).toBe(0.5);
  // Removing the last layer goes through `withDodgeBurn`, which drops the key so
  // the sidecar returns to its pre-WP-3E shape.
  const empty = withDodgeBurn(a, []);
  expect(empty).not.toHaveProperty('dodgeBurn');
  expect(empty.local).toBe(a.local);
});
